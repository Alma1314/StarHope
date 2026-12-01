"""Extract PowerPoint (.pptx) slide text and pictures as a Markdown source.

The import centre treats the result as a Markdown text source, so the existing
AI paper-splitting pipeline (image mapping, formula locks, review) is reused
unchanged. Saved media is always safely normalized raster data. Optional native
rendering preserves drawing groups; ambiguous frames use labelled slide references.
"""

from __future__ import annotations

import io
import posixpath
import re
import uuid
import zipfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, MutableMapping, Optional
from urllib.parse import unquote

from defusedxml import ElementTree as SafeET

from starhope.asset_security import InvalidImageError, normalize_raster_image
from starhope.word.omml_helper import omml_element_to_latex
from starhope.paths import UPLOADS_DIR
from starhope.importing.pptx_render import PptxFigureRenderer, figure_bounds

MAX_ARCHIVE_FILES = 5_000
MAX_ARCHIVE_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ARCHIVE_MEMBER = 50 * 1024 * 1024
MAX_SLIDES = 500
MAX_MARKDOWN_BYTES = 5 * 1024 * 1024

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

_TITLE_PLACEHOLDERS = {"title", "ctrTitle"}
_SLIDE_PART = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


def _new_diagnostics() -> Dict[str, Any]:
    return {
        "source_format": "pptx",
        "slide_count": 0,
        "images_extracted": 0,
        "images_skipped": 0,
        "images_rendered": 0,
        "warnings": [],
    }


def _warn(diagnostics: MutableMapping, message: str) -> None:
    warnings = diagnostics.setdefault("warnings", [])
    if message not in warnings:
        warnings.append(message)


def _validate_archive(z: zipfile.ZipFile) -> None:
    infos = z.infolist()
    if len(infos) > MAX_ARCHIVE_FILES:
        raise ValueError(f"PPTX 压缩包文件数量异常（超过 {MAX_ARCHIVE_FILES} 个）")
    total_size = 0
    for info in infos:
        if info.file_size > MAX_ARCHIVE_MEMBER:
            raise ValueError(f"PPTX 内部文件过大：{info.filename}")
        total_size += info.file_size
        if total_size > MAX_ARCHIVE_UNCOMPRESSED:
            raise ValueError("PPTX 解压后内容超过 200MB 安全上限")
        if info.compress_size and info.file_size > 10 * 1024 * 1024:
            if info.file_size / info.compress_size > 250:
                raise ValueError(f"PPTX 内部文件压缩比异常：{info.filename}")


def _resolve_target(base_dir: str, target: str) -> Optional[str]:
    target = unquote((target or "").strip())
    if (not target or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target)
            or target.startswith("//") or any(c in target for c in "\\\x00?#")):
        return None
    resolved = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(base_dir, target))
    if not resolved.startswith("ppt/"):
        return None
    return resolved


def _rels_for(z: zipfile.ZipFile, part: str, members: set[str]) -> Dict[str, str]:
    directory, name = posixpath.split(part)
    rels_path = posixpath.join(directory, "_rels", name + ".rels")
    if rels_path not in members:
        return {}
    try:
        root = SafeET.fromstring(z.read(rels_path))
    except Exception:
        return {}
    mapping: Dict[str, str] = {}
    for rel in root:
        if rel.tag != _REL + "Relationship":
            continue
        if rel.attrib.get("TargetMode", "").lower() == "external":
            continue
        rel_id = rel.attrib.get("Id")
        resolved = _resolve_target(directory, rel.attrib.get("Target") or "")
        if rel_id and resolved:
            mapping[rel_id] = resolved
    return mapping


def _slide_parts(z: zipfile.ZipFile, members: set[str]) -> list[str]:
    order: list[str] = []
    if "ppt/presentation.xml" in members:
        try:
            root = SafeET.fromstring(z.read("ppt/presentation.xml"))
        except Exception:
            root = None
        if root is not None:
            rels = _rels_for(z, "ppt/presentation.xml", members)
            for slide_id in root.iter(_P + "sldId"):
                part = rels.get(slide_id.attrib.get(_R + "id") or "")
                if part and part in members and part not in order:
                    order.append(part)
    if not order:
        numbered = []
        for name in members:
            match = _SLIDE_PART.match(name)
            if match:
                numbered.append((int(match.group(1)), name))
        order = [name for _, name in sorted(numbered)]
    return order


def _first_alternate_branch(elem):
    choice = elem.find(_MC + "Choice")
    return choice if choice is not None else elem.find(_MC + "Fallback")


def _math_markdown(node, diagnostics: MutableMapping) -> str:
    if node.tag in {_M + "oMath", _M + "oMathPara"}:
        math = node
    else:
        math = node.find(".//" + _M + "oMathPara") or node.find(".//" + _M + "oMath")
    if math is None:
        return ""
    try:
        latex = omml_element_to_latex(math, diagnostics)
    except Exception:
        latex = ""
    if latex and latex.strip():
        return f"${latex.strip()}$"
    fallback = "".join(text.text or "" for text in math.iter(_M + "t")).strip()
    if fallback:
        _warn(diagnostics, "部分 PowerPoint 公式未能完整转换，已保留原始文字，请对照原幻灯片核对。")
        return fallback
    return ""


def _paragraph_inline(paragraph, diagnostics: MutableMapping) -> str:
    parts: list[str] = []
    for child in paragraph:
        tag = child.tag
        if tag in {_A + "r", _A + "fld"}:
            parts.extend(text.text or "" for text in child.iter(_A + "t"))
        elif tag == _A + "br":
            parts.append("\n")
        elif tag in {_A + "pPr", _A + "endParaRPr"}:
            continue
        elif tag in {_M + "oMath", _M + "oMathPara"} or tag.endswith("}m"):
            parts.append(_math_markdown(child, diagnostics))
        elif tag == _MC + "AlternateContent":
            branch = _first_alternate_branch(child)
            if branch is not None:
                parts.append(_paragraph_inline(branch, diagnostics))
        else:
            # Keep readable runs from an unrecognised inline container.
            parts.extend(text.text or "" for text in child.iter(_A + "t"))
    return "".join(parts)


def _text_body_lines(tx_body, diagnostics: MutableMapping) -> list[str]:
    if tx_body is None:
        return []
    paragraphs = list(tx_body.findall(_A + "p"))
    if not paragraphs:
        paragraphs = list(tx_body.iter(_A + "p"))
    lines = [
        _paragraph_inline(p, diagnostics).replace("\x0b", "\n").replace("\x00", "")
        for p in paragraphs
    ]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _title_text(shape, diagnostics: MutableMapping) -> Optional[str]:
    placeholder = shape.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
    if placeholder is None or placeholder.attrib.get("type") not in _TITLE_PLACEHOLDERS:
        return None
    lines = _text_body_lines(shape.find(_P + "txBody"), diagnostics)
    return " ".join(line.strip() for line in lines if line.strip())


def _table_markdown(tbl, diagnostics: MutableMapping) -> str:
    rows: list[list[str]] = []
    for row in tbl.findall(_A + "tr"):
        cells = []
        for cell in row.findall(_A + "tc"):
            lines = _text_body_lines(cell.find(_A + "txBody"), diagnostics)
            cells.append(" ".join(line.strip() for line in lines if line.strip()))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = len(rows[0])
    if width == 0 or any(len(row) != width for row in rows):
        return "\n".join(" | ".join(row) for row in rows)
    if len(rows) == 1:
        return " | ".join(rows[0])
    lines = [
        "|" + "|".join(f" {cell} " for cell in rows[0]) + "|",
        "|" + "|".join(" --- " for _ in rows[0]) + "|",
    ]
    for row in rows[1:]:
        lines.append("|" + "|".join(f" {cell} " for cell in row) + "|")
    return "\n".join(lines)


class _SlideState:
    def __init__(self, z, members, rels, output_dir, url_prefix, asset_prefix,
                 diagnostics: MutableMapping, mapping: Dict[str, str],
                 asset_cache: MutableMapping[str, tuple[str, str]], renderer, index):
        self.z = z
        self.members = members
        self.rels = rels
        self.output_dir = output_dir
        self.url_prefix = url_prefix
        self.asset_prefix = asset_prefix
        self.diagnostics = diagnostics
        self.mapping = mapping
        self.asset_cache = asset_cache
        self.renderer, self.index = renderer, index
        self.needs_page_reference = False
        self.group_frame = None


def _write_picture(normalized, state):
    filename = f"{state.asset_prefix}_{uuid.uuid4().hex[:12]}{normalized.extension}"
    state.output_dir.mkdir(parents=True, exist_ok=True)
    (state.output_dir / filename).write_bytes(normalized.data)
    url = f"{state.url_prefix.rstrip('/')}/{filename}"
    state.mapping[filename] = url
    state.diagnostics["images_extracted"] += 1
    return filename


def _render_picture(shape, state):
    bounds = figure_bounds(shape) if shape is not None else None
    if shape is not None and (bounds is None or not state.renderer.slide_size):
        state.needs_page_reference = True
        return None
    key = f"render:{state.index}:{bounds}"
    if key in state.asset_cache:
        return state.asset_cache[key][1]
    try:
        normalized = state.renderer.render(state.index, bounds)
    except (ValueError, OSError) as error:
        state.diagnostics["images_skipped"] += 1
        detail = str(error) if isinstance(error, ValueError) else "原生题图读取未完成，请检查本机渲染环境"
        _warn(state.diagnostics, f"PowerPoint 原生题图未转换：{detail}")
        return None
    filename = _write_picture(normalized, state)
    state.asset_cache[key] = (state.mapping[filename], filename)
    state.diagnostics["images_rendered"] += 1
    return filename


def _save_picture(shape, state: _SlideState) -> Optional[str]:
    blip = shape.find(".//" + _A + "blip")
    if blip is None:
        return None
    target = state.rels.get(blip.attrib.get(_R + "embed") or "")
    if not target or target not in state.members:
        state.diagnostics["images_skipped"] += 1
        _warn(state.diagnostics, "检测到无法定位的 PowerPoint 图片资源，已跳过，请核对原幻灯片。")
        return None
    if target in state.asset_cache:
        return state.asset_cache[target][1]
    try:
        raw = state.z.read(target)
        normalized = normalize_raster_image(raw)
    except (InvalidImageError, OSError, ValueError):
        skipped_before = state.diagnostics["images_skipped"]
        filename = _render_picture(state.group_frame if state.group_frame is not None else shape, state)
        if filename:
            return filename
        if state.needs_page_reference:
            return None
        if state.diagnostics["images_skipped"] == skipped_before:
            state.diagnostics["images_skipped"] += 1
            _warn(state.diagnostics, f"图片 {posixpath.basename(target)} 格式无法安全转换，已跳过。")
        return None
    filename = _write_picture(normalized, state)
    state.asset_cache[target] = (state.mapping[filename], filename)
    return filename


def _picture_alt(shape) -> str:
    node = shape.find(".//" + _P + "cNvPr")
    alt = (node.attrib.get("descr") or node.attrib.get("name") or "") if node is not None else ""
    alt = re.sub(r"[\r\n\[\]]+", " ", alt).strip()
    return alt[:60] or "幻灯片图片"


def _has_native_drawing(shape):
    for child in shape.iter():
        if child.tag == _P + "cxnSp":
            return True
        if child.tag != _P + "sp":
            continue
        props = child.find(_P + "spPr")
        if props is None:
            continue
        geometry = props.find(_A + "prstGeom")
        if props.find(_A + "custGeom") is not None or (geometry is not None and (
                geometry.get("prst") != "rect" or not any((t.text or "").strip() for t in child.iter(_A + "t")))):
            return True
    return False


def _shape_blocks(shape, state: _SlideState, *, pictures=True, native=True) -> list[tuple[str, str]]:
    tag = shape.tag
    if tag == _P + "sp":
        title = _title_text(shape, state.diagnostics)
        if title is not None:
            blocks = [("title", title)] if title else []
        else:
            lines = _text_body_lines(shape.find(_P + "txBody"), state.diagnostics)
            text = "\n".join(lines).strip()
            blocks = [("text", text)] if text else []
        if pictures and shape.find(f"{_P}spPr/{_A}blipFill/{_A}blip") is not None:
            filename = _save_picture(shape, state)
            if filename:
                blocks.append(("image", f"![{_picture_alt(shape)}]({filename})"))
        elif native and _has_native_drawing(shape):
            state.needs_page_reference = True
        return blocks
    if tag == _P + "pic":
        if not pictures:
            return []
        filename = _save_picture(shape, state)
        return [("image", f"![{_picture_alt(shape)}]({filename})")] if filename else []
    if tag == _P + "graphicFrame":
        table = shape.find(".//" + _A + "tbl")
        if table is not None:
            markdown = _table_markdown(table, state.diagnostics)
            return [("table", markdown)] if markdown else []
        data = shape.find(".//" + _A + "graphicData")
        uri = data.attrib.get("uri", "") if data is not None else ""
        if "chart" in uri or "diagram" in uri:
            _warn(state.diagnostics, "检测到图表或 SmartArt，暂不支持转换，请核对原幻灯片。")
        return []
    if tag == _P + "grpSp":
        filename = _render_picture(shape, state) if native and _has_native_drawing(shape) else None
        blocks: list[tuple[str, str]] = []
        previous_frame = state.group_frame
        if previous_frame is None:
            state.group_frame = shape
        try:
            for child in shape:
                blocks.extend(_shape_blocks(child, state, pictures=pictures and not filename, native=False))
        finally:
            state.group_frame = previous_frame
        if filename:
            blocks.append(("image", f"![原生绘图]({filename})"))
        return blocks
    if tag == _P + "cxnSp":
        if native:
            state.needs_page_reference = True
        return []
    if tag == _MC + "AlternateContent":
        branches = list(shape.findall(_MC + "Choice")) + list(shape.findall(_MC + "Fallback"))
        for branch in branches:
            page_reference_before = state.needs_page_reference
            blocks = []
            for child in branch:
                blocks.extend(_shape_blocks(child, state, pictures=pictures, native=native))
            if blocks:
                return blocks
            state.needs_page_reference = page_reference_before
        return []
    return []


def extract_pptx_markdown(
    file_bytes: bytes,
    *,
    output_dir: Optional[Path] = None,
    url_prefix: str = "/static/uploads",
    asset_prefix: str = "pptx_img",
) -> Dict[str, Any]:
    """Return Markdown, a picture mapping and diagnostics for a PPTX file."""
    diagnostics = _new_diagnostics()
    destination = Path(output_dir or UPLOADS_DIR)
    try:
        archive = zipfile.ZipFile(io.BytesIO(file_bytes), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("文件内容不是有效的 PPTX 压缩包。") from exc
    with archive as z, ExitStack() as resources:
        _validate_archive(z)
        members = set(z.namelist())
        if "ppt/presentation.xml" not in members:
            raise ValueError("不是有效的 .pptx 文件：缺少 ppt/presentation.xml")
        slides = _slide_parts(z, members)
        if not slides:
            raise ValueError("PPTX 中未找到幻灯片。")
        if len(slides) > MAX_SLIDES:
            raise ValueError(f"幻灯片数量超过 {MAX_SLIDES} 页上限。")
        size = SafeET.fromstring(z.read("ppt/presentation.xml")).find(_P + "sldSz")
        slide_size = (int(size.get("cx", "0")), int(size.get("cy", "0"))) if size is not None else None
        renderer = resources.enter_context(PptxFigureRenderer(file_bytes, z, len(slides), slide_size))

        mapping: Dict[str, str] = {}
        asset_cache: Dict[str, tuple[str, str]] = {}
        sections: list[str] = []
        deck_title = ""
        for index, part in enumerate(slides, 1):
            state = _SlideState(z, members, _rels_for(z, part, members), destination,
                                url_prefix, asset_prefix, diagnostics, mapping, asset_cache, renderer, index - 1)
            try:
                root = SafeET.fromstring(z.read(part))
            except Exception as exc:
                _warn(diagnostics, f"第 {index} 页幻灯片结构无法读取，已跳过：{exc}")
                continue
            tree = root.find(f"{_P}cSld/{_P}spTree")
            if tree is None:
                continue
            title = ""
            chunks: list[str] = []
            for shape in tree:
                for kind, content in _shape_blocks(shape, state):
                    content = content.strip()
                    if not content:
                        continue
                    if kind == "title":
                        title = title or content
                    else:
                        chunks.append(content)
            if state.needs_page_reference:
                filename = _render_picture(None, state)
                if filename:
                    chunks.append(f"![第{index}页原幻灯片参考图]({filename})")
                    _warn(diagnostics, "未分组或范围不明确的原生绘图已保留整页参考图，请核对题图范围及所属题目。")
            if not title and not chunks:
                continue
            label = title or f"第 {index} 页"
            deck_title = deck_title or title
            sections.append("\n\n".join([f"## {label}"] + chunks))

        diagnostics["slide_count"] = len([s for s in sections])
        markdown = "\n\n".join(sections).strip()
        if not markdown:
            raise ValueError("PPTX 中未提取到可用的文字内容。")
        if len(markdown.encode("utf-8")) > MAX_MARKDOWN_BYTES:
            raise ValueError(
                f"PPTX 文字内容过大，请控制在 {MAX_MARKDOWN_BYTES // (1024 * 1024)}MB 以内。"
            )
        return {
            "success": True,
            "markdown": markdown,
            "title": deck_title,
            "image_mapping": mapping,
            "image_paths": list(mapping.values()),
            "diagnostics": diagnostics,
            "slide_count": len(sections),
        }
