import io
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
