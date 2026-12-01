import io
import os
import zipfile

import pytest
from PIL import Image

from starhope.importing.pptx_helper import extract_pptx_markdown

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A14 = "http://schemas.microsoft.com/office/drawing/2010/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"


def _png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, format="PNG")
    return buffer.getvalue()


def _shape(text: str, title: bool = False) -> str:
    placeholder = '<p:nvPr><p:ph type="title"/></p:nvPr>' if title else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="形状"/>{placeholder}</p:nvSpPr>'
        f'<p:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
    )


def _table() -> str:
    return (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="表"/></p:nvGraphicFramePr>'
        f'<a:graphic><a:graphicData uri="{A}/table"><a:tbl>'
        '<a:tr><a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>项目</a:t></a:r></a:p></a:txBody></a:tc>'
        '<a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>数值</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
        '<a:tr><a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>甲</a:t></a:r></a:p></a:txBody></a:tc>'
        '<a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>3</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
        '</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
    )


def _picture() -> str:
    return (
        '<p:pic><p:nvPicPr><p:cNvPr id="3" name="图" descr="函数图"/><p:cNvPicPr/></p:nvPicPr>'
        '<p:blipFill><a:blip r:embed="rId1"/></p:blipFill><p:spPr/></p:pic>'
    )


def _body_shape(paragraphs: str) -> str:
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="5" name="正文"/></p:nvSpPr>'
        f'<p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>'
    )


def _slide(title: str, body: str) -> str:
    return (
        f'<p:sld xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}" xmlns:m="{M}" '
        f'xmlns:a14="{A14}"><p:cSld><p:spTree>'
        f'{_shape(title, title=True)}{body}'
        '</p:spTree></p:cSld></p:sld>'
    )


def _build_pptx() -> bytes:
    presentation = (
        f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>'
        '<p:sldId id="257" r:id="rId2"/><p:sldId id="256" r:id="rId1"/>'
        '</p:sldIdLst></p:presentation>'
    )
    presentation_rels = (
        f'<Relationships xmlns="{PR}">'
        '<Relationship Id="rId1" Type="slide" Target="slides/slide1.xml"/>'
        '<Relationship Id="rId2" Type="slide" Target="slides/slide2.xml"/>'
        '</Relationships>'
    )
    slide1_rels = (
        f'<Relationships xmlns="{PR}">'
        '<Relationship Id="rId1" Type="image" Target="../media/image1.png"/>'
        '</Relationships>'
    )
    math_body = (
        '<a:p><a14:m><m:oMath><m:r><m:t>x</m:t></m:r>'
        '<m:sSup><m:e><m:r><m:t>y</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>'
        '</m:oMath></a14:m></a:p>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", presentation_rels)
        archive.writestr("ppt/slides/slide1.xml", _slide(
            "第一页标题", _shape("第一页正文") + _table() + _picture()))
        archive.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
        archive.writestr("ppt/slides/slide2.xml", _slide("第二页标题", _body_shape(math_body)))
        archive.writestr("ppt/media/image1.png", _png_bytes())
    return buffer.getvalue()


def test_extracts_ordered_slides_text_table_image_and_math(tmp_path):
    result = extract_pptx_markdown(_build_pptx(), output_dir=tmp_path, asset_prefix="test")

    markdown = result["markdown"]
    # presentation.xml order wins over numeric slide file order.
    assert markdown.index("## 第二页标题") < markdown.index("## 第一页标题")
    assert "第一页正文" in markdown
    assert "| 项目 | 数值 |" in markdown
    assert "$x{y}^{2}$" in markdown
    assert result["title"] == "第二页标题"
    assert result["slide_count"] == 2
    assert result["diagnostics"]["images_extracted"] == 1

    assert len(result["image_mapping"]) == 1
    filename, url = next(iter(result["image_mapping"].items()))
    assert url == f"/static/uploads/{filename}"
    assert f"![函数图]({filename})" in markdown
    saved = tmp_path / filename
    assert saved.read_bytes().startswith(b"\x89PNG")


def test_rejects_missing_presentation_part(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", _slide("标题", _shape("正文")))
    with pytest.raises(ValueError):
        extract_pptx_markdown(buffer.getvalue(), output_dir=tmp_path)


def test_rejects_non_zip_bytes(tmp_path):
    with pytest.raises(ValueError):
        extract_pptx_markdown(b"not-a-zip", output_dir=tmp_path)


@pytest.fixture
def headers():
    from main import LOCAL_TOKEN

    return {"X-Local-Token": LOCAL_TOKEN}


def test_pptx_upload_endpoint_returns_markdown_source(client, headers):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("ppt/presentation.xml", (
            f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>'
            '<p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'))
        archive.writestr("ppt/_rels/presentation.xml.rels", (
            f'<Relationships xmlns="{PR}">'
            '<Relationship Id="rId1" Type="slide" Target="slides/slide1.xml"/>'
            '</Relationships>'))
        archive.writestr("ppt/slides/slide1.xml", _slide("端到端标题", _shape("端到端正文")))
    response = client.post(
        "/api/upload/pptx-source",
        files={"file": ("paper.pptx", buffer.getvalue(), "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert "端到端正文" in data["source"]
    assert data["image_mapping"] == {}
    assert data["title"] == "端到端标题"


def test_pptx_upload_rejects_other_suffixes(client, headers):
    response = client.post(
        "/api/upload/pptx-source",
        files={"file": ("paper.ppt", _build_pptx(), "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 400


def _single_slide(body, target='../media/image1.png', *, external=False):
    """Minimal native-readable OPC package; no private PowerPoint source needed."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('[Content_Types].xml', '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            <Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>
            <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
            <Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/></Types>''')
        archive.writestr('_rels/.rels', f'<Relationships xmlns="{PR}"><Relationship Id="rId1" Type="{R}/officeDocument" Target="ppt/presentation.xml"/></Relationships>')
        archive.writestr('ppt/presentation.xml', f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst><p:sldSz cx="9144000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')
        archive.writestr('ppt/_rels/presentation.xml.rels', f'<Relationships xmlns="{PR}"><Relationship Id="rId1" Type="{R}/slide" Target="slides/slide1.xml"/></Relationships>')
        archive.writestr('ppt/slides/slide1.xml', _slide('图形题', body))
        mode = ' TargetMode="External"' if external else ''
        archive.writestr('ppt/slides/_rels/slide1.xml.rels', f'<Relationships xmlns="{PR}"><Relationship Id="rId1" Type="{R}/image" Target="{target}"{mode}/></Relationships>')
        media_name = 'with space.png' if '%20' in target else 'image1.png'
        archive.writestr('ppt/media/' + media_name, _png_bytes())
    return buffer.getvalue()


@pytest.mark.parametrize('target', ['../media/image1.png', '/ppt/media/image1.png', '../media/with%20space.png'])
def test_internal_image_targets_and_shape_picture_fills_are_extracted(tmp_path, target):
    filled = '<p:sp><p:nvSpPr><p:cNvPr id="6" name="配图"/></p:nvSpPr><p:spPr><a:blipFill><a:blip r:embed="rId1"/></a:blipFill></p:spPr></p:sp>'
    result = extract_pptx_markdown(_single_slide(_shape('观察图形回答问题') + _picture() + filled, target), output_dir=tmp_path)
    assert result['diagnostics']['images_extracted'] == 1
    assert result['diagnostics']['images_skipped'] == 0
    assert len(result['image_mapping']) == 1
    filename = next(iter(result['image_mapping']))
    assert result['markdown'].count('](' + filename + ')') == 2
    with Image.open(tmp_path / filename) as image:
        assert image.getpixel((4, 4)) == (255, 0, 0)


def test_unsupported_alternate_choice_uses_embedded_picture_fallback(tmp_path):
    body = f'<mc:AlternateContent xmlns:mc="{MC}"><mc:Choice Requires="a14"><a14:unsupported/></mc:Choice><mc:Fallback>{_picture()}</mc:Fallback></mc:AlternateContent>'
    result = extract_pptx_markdown(_single_slide(body), output_dir=tmp_path)
    assert len(result['image_mapping']) == 1
    assert '![函数图]' in result['markdown']


@pytest.mark.parametrize('target, external', [
    ('../media/image1.png', True), ('file:///tmp/image1.png', False),
    ('//server/image1.png', False), ('../../../image1.png', False),
    ('../media/image1.png%00', False),
])
def test_external_or_escaping_picture_targets_are_not_read(tmp_path, target, external):
    result = extract_pptx_markdown(_single_slide(_picture(), target, external=external), output_dir=tmp_path)
    assert result['image_mapping'] == {}
    assert result['diagnostics']['images_skipped'] == 1
    assert list(tmp_path.iterdir()) == []


def _triangle():
    return ('<p:sp><p:nvSpPr><p:cNvPr id="7" name="三角形"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr>'
        '<a:xfrm><a:off x="0" y="0"/><a:ext cx="3000000" cy="2000000"/></a:xfrm>'
        '<a:prstGeom prst="triangle"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="0000FF"/></a:solidFill>'
        '<a:ln w="25400"><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:ln></p:spPr></p:sp>')


def _drawing_group():
    return ('<p:grpSp><p:nvGrpSpPr><p:cNvPr id="8" name="几何题图"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="1000000" y="1000000"/><a:ext cx="3000000" cy="2000000"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="3000000" cy="2000000"/></a:xfrm></p:grpSpPr>' + _triangle() + '</p:grpSp>')


def test_native_groups_use_original_slide_coordinates_and_keep_editable_text(tmp_path, monkeypatch):
    from starhope.importing import pptx_render
    from starhope.asset_security import normalize_raster_image
    calls = []
    def render(self, index, bounds=None):
        calls.append((index, bounds)); return normalize_raster_image(_png_bytes())
    monkeypatch.setattr(pptx_render.PptxFigureRenderer, 'render', render)
    result = extract_pptx_markdown(_single_slide(_shape('求三角形面积') + _drawing_group()), output_dir=tmp_path)
    assert calls == [(0, (1000000, 1000000, 4000000, 3000000))]
    assert '求三角形面积' in result['markdown'] and '![原生绘图]' in result['markdown']
    assert result['diagnostics']['images_rendered'] == 1


def test_ungrouped_geometry_keeps_explicit_full_slide_reference(tmp_path, monkeypatch):
    from starhope.importing import pptx_render
    from starhope.asset_security import normalize_raster_image
    calls = []
    def render(self, index, bounds=None):
        calls.append((index, bounds)); return normalize_raster_image(_png_bytes())
    monkeypatch.setattr(pptx_render.PptxFigureRenderer, 'render', render)
    result = extract_pptx_markdown(_single_slide(_shape('观察原图') + _triangle()), output_dir=tmp_path)
    assert calls == [(0, None)]
    assert '原幻灯片参考图' in result['markdown']
    assert any('整页参考图' in text for text in result['diagnostics']['warnings'])


def test_missing_native_renderer_and_external_media_keep_text_and_warnings(tmp_path, monkeypatch):
    from starhope.importing import pptx_render
    monkeypatch.setattr(pptx_render, 'find_docx_renderer', lambda: None)
    result = extract_pptx_markdown(_single_slide(_shape('题干保留') + _drawing_group()), output_dir=tmp_path)
    assert '题干保留' in result['markdown'] and not result['image_mapping']
    assert any('LibreOffice' in text for text in result['diagnostics']['warnings'])
    monkeypatch.setattr(pptx_render, '_native_pdf', lambda *_a, **_k: pytest.fail('external content reached native renderer'))
    result = extract_pptx_markdown(_single_slide(_drawing_group(), 'https://example.invalid/picture.png', external=True), output_dir=tmp_path)
    assert not result['image_mapping']
    assert any('外部资源' in text for text in result['diagnostics']['warnings'])


def test_pptx_images_survive_upload_and_markdown_question_mapping(client, headers, monkeypatch):
    from test_markdown_import import _parse, _question
    monkeypatch.setenv('PREFER_PARSE_MODEL', 'BAILIAN/qwen3.7-max')
    monkeypatch.setenv('ALI_BAILIAN_API_KEY', 'fake-pptx-test-key')
    monkeypatch.setenv('ALI_BAILIAN_API_BASE', 'https://pptx-test.invalid/v1/')
    uploaded = client.post('/api/upload/pptx-source', headers=headers,
        files={'file': ('images.pptx', _single_slide(_shape('根据函数图求值') + _picture(), '/ppt/media/image1.png'), 'application/octet-stream')})
    assert uploaded.status_code == 200, uploaded.text
    data = uploaded.json()
    filename, url = next(iter(data['image_mapping'].items()))
    parsed = _parse(client, headers, monkeypatch, data['source'],
        [_question(f'根据函数图求值\n![函数图]({filename})')], mapping=data['image_mapping'])
    question = parsed['questions'][0]
    assert question['image_paths'] == [url]
    assert f']({url})' in question['content']
    response = client.get(url)
    assert response.status_code == 200 and response.content.startswith(b'\x89PNG')


@pytest.mark.skipif(os.environ.get('STARHOPE_TEST_PPTX_NATIVE') != '1', reason='opt-in native PowerPoint rendering')
def test_native_group_and_ungrouped_geometry_are_visible_pngs(tmp_path):
    for grouped in (True, False):
        directory = tmp_path / str(grouped)
        result = extract_pptx_markdown(_single_slide(_shape('Synthetic question') + (_drawing_group() if grouped else _triangle())), output_dir=directory)
        assert result['diagnostics']['images_rendered'] == 1, result['diagnostics']
        assert len(result['image_mapping']) == 1
        filename = next(iter(result['image_mapping']))
        with Image.open(directory / filename) as image:
            assert sum(b > 180 and r < 50 and g < 50 for r, g, b in image.convert('RGB').get_flattened_data()) > 1000
            if grouped:
                assert image.width < 700 and image.height < 500
            else:
                assert image.width > 1000 and image.height > 800
