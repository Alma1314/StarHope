"""Optional, bounded rendering of original PPTX artwork, without network reads."""
from __future__ import annotations

import math
import posixpath
from pathlib import Path
import tempfile
from urllib.parse import unquote

from defusedxml import ElementTree as SafeET

from starhope.asset_security import normalize_raster_image
from starhope.word.docx_source_evidence import find_docx_renderer, _native_pdf, _EvidenceError

_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MAX_FIGURES = 40
MAX_TOTAL_PIXELS = 100_000_000
MAX_TOTAL_BYTES = 64 * 1024 * 1024


def _validate_render_package(archive):
    """Passive extraction may ignore these parts; a native reader must not see them."""
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError("压缩包含重复成员，不能安全渲染原幻灯片")
    for name in names:
        if ("\\" in name or name.startswith("/") or ".." in name.split("/")
                or any(token in name.lower() for token in ("vbaproject", "activex", "embeddings/"))):
            raise ValueError("幻灯片含不支持的活动内容或内部路径，未启动原生渲染")
        if not name.endswith((".rels", ".xml")):
            continue
        if archive.getinfo(name).file_size > 10 * 1024 * 1024:
            raise ValueError("幻灯片XML超过原生渲染检查上限")
        root = SafeET.fromstring(archive.read(name))
        if name.endswith(".rels"):
            for rel in root:
                target = unquote(rel.attrib.get("Target", ""))
                kind = rel.attrib.get("Type", "").lower()
                if any(token in kind for token in ("oleobject", "activex", "/control", "/package")):
                    raise ValueError("幻灯片含嵌入活动对象，未启动原生渲染")
                if kind.endswith("/hyperlink"):
                    continue
                if rel.attrib.get("TargetMode", "").lower() == "external":
                    if not kind.endswith("/hyperlink"):
                        raise ValueError("幻灯片含外部资源，未启动原生渲染；请先将资源嵌入PPTX")
                elif ":" in target or target.startswith("//") or "\\" in target:
                    raise ValueError("幻灯片资源路径不安全，未启动原生渲染")
                else:
                    base = posixpath.dirname(posixpath.dirname(name))
                    resolved = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(base, target))
                    if resolved not in names or resolved.startswith("../"):
                        raise ValueError("幻灯片资源不在压缩包内，未启动原生渲染")


def figure_bounds(shape):
    """Only top-level object/group frames; ambiguous rotations use the full slide."""
    path = f"{_P}grpSpPr/{_A}xfrm" if shape.tag == _P + "grpSp" else f"{_P}spPr/{_A}xfrm"
    transform = shape.find(path)
    if transform is None:
        return None
    off, ext = transform.find(_A + "off"), transform.find(_A + "ext")
    if off is None or ext is None:
        return None
    try:
        if int(transform.get("rot", "0")) % 21600000:
            return None
        x, y, width, height = (int(off.get("x", "0")), int(off.get("y", "0")),
                               int(ext.get("cx", "0")), int(ext.get("cy", "0")))
        return (x, y, x + width, y + height) if width > 0 and height > 0 else None
    except ValueError:
        return None


class PptxFigureRenderer:
    def __init__(self, data, archive, slide_count, slide_size):
        self.data, self.archive = data, archive
        self.slide_count, self.slide_size = slide_count, slide_size
        self.work = self.document = None
        self.failure = ""
        self.count = self.pixels = self.bytes = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.document is not None:
            self.document.close()
        if self.work is not None:
            self.work.cleanup()

    def _open(self):
        if self.failure:
            raise ValueError(self.failure)
        if self.document is not None:
            return
        try:
            _validate_render_package(self.archive)
            renderer = find_docx_renderer()
            if not renderer:
                raise ValueError("本机未安装LibreOffice，原生绘图/矢量图片未转换；可安装后重试或先导出PDF导入")
            self.work = tempfile.TemporaryDirectory(prefix="starhope-pptx-render-")
            work = Path(self.work.name)
            original = work / "original.pptx"
            original.write_bytes(self.data)
            pdf = _native_pdf(renderer, original, work, lambda: None,
                pdf_filter='impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}',
                document_label="PowerPoint")
            import pymupdf as fitz
            self.document = fitz.open(pdf)
            if self.document.needs_pass or len(self.document) != self.slide_count:
                raise ValueError("原生渲染页数与幻灯片顺序不一致，不能安全关联题图")
        except Exception as error:
            self.failure = str(error) if isinstance(error, (ValueError, _EvidenceError)) else "本机原生渲染未完成，请检查LibreOffice或先导出PDF导入"
            if self.document is not None:
                self.document.close(); self.document = None
            raise ValueError(self.failure) from error

    def render(self, index, bounds=None):
        if self.count >= MAX_FIGURES:
            raise ValueError("原生绘图回退超过40幅上限，请分段导入")
        self._open()
        import pymupdf as fitz
        page = self.document[index]
        clip = page.rect
        if bounds is not None and self.slide_size:
            width, height = self.slide_size
            if width <= 0 or height <= 0:
                raise ValueError("幻灯片尺寸无效，不能安全定位题图")
            if abs(page.rect.width / page.rect.height - width / height) > .01:
                raise ValueError("原生渲染页尺寸不匹配，不能安全定位题图")
            clip = fitz.Rect(bounds[0] / width * page.rect.width, bounds[1] / height * page.rect.height,
                             bounds[2] / width * page.rect.width, bounds[3] / height * page.rect.height)
            clip = fitz.Rect(clip.x0 - 6, clip.y0 - 6, clip.x1 + 6, clip.y1 + 6) & page.rect
        if clip.is_empty or clip.is_infinite:
            raise ValueError("题图范围不在幻灯片内")
        scale = min(150 / 72, math.sqrt(8_000_000 / max(1, clip.width * clip.height)))
        pixels = math.ceil(clip.width * scale) * math.ceil(clip.height * scale)
        if self.pixels + pixels > MAX_TOTAL_PIXELS:
            raise ValueError("原生题图累计像素超过安全上限，请分段导入")
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False)
        normalized = normalize_raster_image(pixmap.tobytes("png"))
        if self.bytes + len(normalized.data) > MAX_TOTAL_BYTES:
            raise ValueError("原生题图累计大小超过64MiB上限，请分段导入")
        self.count += 1; self.pixels += pixels; self.bytes += len(normalized.data)
        return normalized
