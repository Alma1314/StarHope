"""Source upload and paper-splitting routes extracted from ``main.py``.

The router keeps the original HTTP contract while the entrypoint retains boot,
the security middleware and the frozen PDF coordinator. Curriculum access and
upload directories are late-bound callables so existing application-owned
configuration (and tests that replace it) stays authoritative.
"""

from __future__ import annotations

import copy
import json
import os
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image

from starhope.ai.ai_http import post_chat_completion
from starhope.ai.ai_knowledge_points import annotate_ai_knowledge_points, load_ai_knowledge_catalog
from starhope.ai.ai_providers import apply_model_thinking_policy, resolve_text_provider
from starhope.asset_security import (
    InvalidImageError,
    MAX_PDF_BYTES,
    MAX_SINGLE_IMAGE_BYTES,
    UploadTooLargeError,
    normalize_raster_image,
    read_stream_limited,
)
from starhope.content_locks import lock_visible_math, reconcile_visible_math
from starhope.formula_notices import separate_formula_notices
from starhope.importing.import_classification import validate_import_knowledge
from starhope.importing.import_review import make_source_review_advisory
from starhope.importing.markdown_helper import (
    MAX_MARKDOWN_BYTES,
    decode_and_prepare_markdown,
    map_markdown_question_images,
    markdown_image_references,
    prepare_markdown_question_for_storage,
    prepare_markdown_source,
)
from starhope.paper_parse import (
    PAPER_SPLIT_TIMEOUT_SECONDS,
    finalize_source_answers,
    parse_paper_completion,
)
from starhope.importing.pptx_helper import extract_pptx_markdown
from starhope.ai.prompts import build_import_parse_system_prompt
from starhope.question.question_assets import markdown_literal_ranges
from starhope.importing.tex_helper import (
    MAX_TEX_BYTES,
    decode_and_prepare_tex,
    prepare_tex_source,
    tex_asset_basename,
    tex_asset_references_match,
)


def create_import_sources_router(*, get_curriculum, get_upload_dirs):
    """Build the upload/parse routes with late-bound application state."""
    router = APIRouter()

    @router.post("/api/upload/tex-source")
    def upload_tex_source(file: UploadFile = File(...)):
        """Decode and inspect a single TeX source file without executing it."""
        filename = file.filename or ""
        if not filename.lower().endswith(".tex"):
            return JSONResponse(
                content={"status": "error", "message": "上传文件格式不正确，必须为 .tex 格式！"},
                status_code=400,
            )
        try:
            content = read_stream_limited(file.file, MAX_TEX_BYTES)
            result = decode_and_prepare_tex(content)
            return {
                "status": "success",
                "source": result["source"],
                "title": result["title"],
                "diagnostics": result["diagnostics"],
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"TeX 文件过大，请上传 {MAX_TEX_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！"},
                status_code=413,
            )
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)

    @router.post("/api/upload/markdown-source")
    def upload_markdown_source(file: UploadFile = File(...)):
        """Decode a bounded Markdown source without reading its linked assets."""
        if not (file.filename or "").lower().endswith(".md"):
            return JSONResponse(
                content={"status": "error", "message": "上传文件格式不正确，必须为 .md 格式！"},
                status_code=400,
            )
        try:
            result = decode_and_prepare_markdown(read_stream_limited(file.file, MAX_MARKDOWN_BYTES))
            return {
                "status": "success",
                "source": result["source"],
                "title": result["title"],
                "diagnostics": result["diagnostics"],
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"Markdown 文件过大，请上传 {MAX_MARKDOWN_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！"},
                status_code=413,
            )
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)

    @router.post("/api/upload/pptx-source")
    def upload_pptx_source(file: UploadFile = File(...)):
        """Extract slide text and pictures from a PPTX as an editable Markdown source."""
        if not (file.filename or "").lower().endswith(".pptx"):
            return JSONResponse(
                content={"status": "error", "message": "上传文件格式不正确，必须为 .pptx 格式！"},
                status_code=400,
            )
        try:
            content = read_stream_limited(file.file, MAX_PDF_BYTES)
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"PPTX 文件过大，请上传 {MAX_PDF_BYTES // (1024 * 1024)}MB 以内的试卷文件！"},
                status_code=413,
            )
        if len(content) < 4 or content[:4] != b"PK\x03\x04":
            return JSONResponse(
                content={"status": "error", "message": "文件内容不是有效的 PPTX 压缩包！"},
                status_code=400,
            )
        try:
            uploads, relative = get_upload_dirs()
            result = extract_pptx_markdown(content, output_dir=Path(uploads),
                url_prefix="/" + relative.strip("/"), asset_prefix=f"pptx_{uuid.uuid4().hex[:8]}")
            return {
                "status": "success",
                "source": result["markdown"],
                "title": result["title"],
                "diagnostics": result["diagnostics"],
                "image_mapping": result["image_mapping"],
                "slide_count": result["slide_count"],
            }
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse(content={"status": "error", "message": f"PPTX 解析失败: {exc}"}, status_code=500)

    @router.post("/api/upload/batch")
    def upload_batch_images(files: list[UploadFile] = File(...)):
        try:
            if not files or len(files) > 20:
                return JSONResponse(
                    content={"status": "error", "message": "配图数量必须为 1 至 20 张。"},
                    status_code=400,
                )
            validated = []
            total_bytes = 0
            seen_names: set[str] = set()
            for file in files:
                original_name = tex_asset_basename(file.filename or "image") or "image"
                normalized_name = original_name.casefold()
                if normalized_name in seen_names:
                    raise ValueError(f"存在重名配图 {original_name}，请保留一张或先重命名。")
                seen_names.add(normalized_name)
                try:
                    raw = read_stream_limited(file.file, MAX_SINGLE_IMAGE_BYTES)
                except UploadTooLargeError as exc:
                    raise ValueError(f"图片 {original_name} 超过 {MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB。") from exc
                total_bytes += len(raw)
                if total_bytes > 50 * 1024 * 1024:
                    raise ValueError("配图总大小不能超过 50MB。")
                try:
                    normalized = normalize_raster_image(raw)
                except InvalidImageError as exc:
                    raise ValueError(f"图片 {original_name} 不是安全的栅格图片。") from exc
                validated.append((original_name, normalized))

            upload_dir, upload_dir_rel = get_upload_dirs()
            mapping = {}
            for original_name, normalized in validated:
                filename = f"{uuid.uuid4().hex}{normalized.extension}"
                filepath = os.path.join(upload_dir, filename)
                with open(filepath, "wb") as handle:
                    handle.write(normalized.data)
                mapping[original_name] = f"/{upload_dir_rel}/{filename}"

            return {"status": "success", "mapping": mapping}
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            return JSONResponse(
                content={"status": "error", "message": f"批量图片上传失败: {str(exc)}"},
                status_code=400,
            )

    @router.post("/api/ai/parse-paper")
    def ai_parse_paper(
        latex_content: str = Form(...),
        paper_title: str = Form(""),
        image_mapping_json: str = Form("{}"),
        generate_answers: str = Form("false"),
        source_format: str = Form("tex"),
    ):
        if source_format not in ("tex", "markdown"):
            return JSONResponse(
                content={"status": "error", "message": "源码格式仅支持 tex 或 markdown。"},
                status_code=400,
            )
        parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
        provider = resolve_text_provider(parse_model)

        if not provider.api_key:
            return JSONResponse(
                content={
                    "status": "error",
                    "message": f"未配置对应的 API Key ({provider.credential_label})，无法智能拆解试卷！请在工作台右上角设置面板进行配置。"
                },
                status_code=400,
            )

        try:
            image_mapping = json.loads(image_mapping_json)
            if not isinstance(image_mapping, dict):
                image_mapping = {}
        except Exception:
            image_mapping = {}

        try:
            tex_result = (prepare_markdown_source(latex_content) if source_format == "markdown"
                          else prepare_tex_source(latex_content))
            tex_diagnostics = tex_result["diagnostics"]
            model_source, math_locks = lock_visible_math(
                tex_result["model_source"],
                ("MD_" if source_format == "markdown" else "TEX_") + uuid.uuid4().hex[:16],
                literal_ranges=(markdown_literal_ranges(tex_result["model_source"])
                                if source_format == "markdown" else ()),
            )
            tex_diagnostics["math_locks_created"] = len(math_locks)
            if not paper_title.strip() and tex_result["title"]:
                paper_title = tex_result["title"]

            curriculum = copy.deepcopy(get_curriculum())
            knowledge_catalog = load_ai_knowledge_catalog()
            system_instructions = build_import_parse_system_prompt(curriculum, source_format, knowledge_catalog)

            data = {
                "model": provider.model_name,
                "messages": [
                    {"role": "system", "content": system_instructions},
                    {"role": "user", "content": model_source}
                ],
                "response_format": {
                    "type": "json_object"
                },
                "temperature": 0.2,
                "max_tokens": 65536,
            }
            data = apply_model_thinking_policy(data, provider=provider, task="parse")

            response = post_chat_completion(
                provider,
                data,
                timeout=PAPER_SPLIT_TIMEOUT_SECONDS,
                provider_name=provider.provider_label,
            )

            parsed_questions = parse_paper_completion(
                response.json(), diagnostics=tex_diagnostics,
            )
            validate_import_knowledge(parsed_questions, curriculum, diagnostics=tex_diagnostics)
            lock_report = reconcile_visible_math(
                parsed_questions, math_locks, tex_result["model_source"],
                tex_comments=source_format != "markdown",
            )
            previous_warnings = list(tex_diagnostics.get("warnings", []))
            tex_diagnostics.update(lock_report)
            tex_diagnostics["warnings"] = previous_warnings + lock_report.get("warnings", [])
            finalize_source_answers(parsed_questions, tex_result["model_source"])
            tex_diagnostics["source_review_count"] = sum(
                bool(q.get("source_review", {}).get("required")) for q in parsed_questions
            )
            tex_diagnostics["question_count_actual"] = len(parsed_questions)
            estimated_count = tex_diagnostics.get("question_count_estimate", 0)
            if estimated_count and estimated_count != len(parsed_questions):
                tex_diagnostics.setdefault("warnings", []).append(
                    f"源码约识别到 {estimated_count} 道题，但模型返回 {len(parsed_questions)} 道，请重点核对是否漏题或误拆。"
                )

            for graphic_ref in tex_diagnostics.get("referenced_graphics", []):
                graphic_ref = str(graphic_ref)
                candidates = []
                for question in parsed_questions:
                    content_graphics = (markdown_image_references(
                        question.get("content", "") + "\n" + question.get("answer_markdown", ""),
                    ) if source_format == "markdown" else re.findall(
                        r"\\includegraphics(?:\s*\[[^\]]*\])?\s*\{([^}]+)\}",
                        question.get("content", ""),
                    ))
                    question_refs = content_graphics + [
                        str(value) for value in question.get("referenced_images", [])
                    ]
                    if any(tex_asset_references_match(graphic_ref, value) for value in question_refs):
                        candidates.append(question)
                if len(candidates) == 1 and not any(
                    tex_asset_references_match(graphic_ref, existing)
                    for existing in candidates[0]["referenced_images"]
                ):
                    candidates[0]["referenced_images"].append(graphic_ref)
                elif not candidates:
                    tex_diagnostics.setdefault("unassigned_source_images", []).append(graphic_ref)

            # Translate referenced_images to server paths
            for question in parsed_questions:
                extracted_source = question.get("source")
                content_str = question.get("content", "")

                prefix_match = re.match(r'^(\s*(?:\d+[\.、\s]*)?)([\(（])([^\(（\)）\s]{4,})([\)）])', content_str)
                if prefix_match:
                    if not extracted_source:
                        extracted_source = prefix_match.group(3).strip()
                    to_remove = (prefix_match.group(1) + prefix_match.group(2)
                                 + prefix_match.group(3) + prefix_match.group(4))
                    content_str = content_str.replace(to_remove, "", 1).strip()
                    content_str = re.sub(r'^[\s、\.．]+', '', content_str)
                    question["content"] = content_str

                question["source"] = (extracted_source or paper_title).strip()

                for field in ("content", "answer_markdown"):
                    if field in question and isinstance(question[field], str):
                        text = question[field]
                        if source_format == "tex":
                            text = re.sub(r'\\n(?![a-zA-Z])', '\n', text)
                        question[field] = text

                if source_format == "markdown":
                    map_markdown_question_images(question, image_mapping, tex_diagnostics)
                    prepare_markdown_question_for_storage(question, tex_diagnostics)
                    continue

                mapped_images = []
                include_pattern = re.compile(
                    r"\\includegraphics(?:\s*\[[^\]]*\])?\s*\{\s*([^}]+?)\s*\}"
                )
                for ref_name in question.get("referenced_images", []):
                    ref_name = str(ref_name)
                    found_path = None
                    for orig_name, serv_path in image_mapping.items():
                        if tex_asset_references_match(ref_name, orig_name):
                            found_path = serv_path
                            break
                    if found_path:
                        if found_path not in mapped_images:
                            mapped_images.append(found_path)
                        question["content"] = include_pattern.sub(
                            lambda match: (
                                f"![插图]({found_path})"
                                if tex_asset_references_match(ref_name, match.group(1))
                                else match.group(0)
                            ),
                            question["content"],
                        )
                    else:
                        tex_diagnostics.setdefault("unmapped_images", []).append(str(ref_name))

                question["image_paths"] = mapped_images
                for img_path in mapped_images:
                    if img_path not in question["content"]:
                        question["content"] += f"\n\n![插图]({img_path})\n\n"

            unmapped_images = sorted(set(tex_diagnostics.get("unmapped_images", [])))
            unassigned_images = sorted(set(tex_diagnostics.get("unassigned_source_images", [])))
            tex_diagnostics["unmapped_images"] = unmapped_images
            tex_diagnostics["unassigned_source_images"] = unassigned_images
            if unmapped_images:
                tex_diagnostics.setdefault("warnings", []).append(
                    f"以下 {'Markdown' if source_format == 'markdown' else 'TeX'} 配图未找到同名上传文件：" + "、".join(unmapped_images[:8])
                )
            if unassigned_images:
                tex_diagnostics.setdefault("warnings", []).append(
                    "以下配图未能确定所属题目：" + "、".join(unassigned_images[:8])
                )
            for question in parsed_questions:
                annotate_ai_knowledge_points(question, knowledge_catalog)
            separate_formula_notices(parsed_questions)
            make_source_review_advisory(parsed_questions, tex_diagnostics)
            return {
                "status": "success",
                "questions": parsed_questions,
                "tex_diagnostics": tex_diagnostics,
                "source_format": source_format,
            }
        except Exception as exc:
            return JSONResponse(
                content={
                    "status": "error", "message": f"试卷解析失败: {str(exc)}",
                    "tex_diagnostics": locals().get("tex_diagnostics", {}),
                },
                status_code=500,
            )

    return router
