"""Local question-quality reports; question edits use the normal editor."""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import text

from starhope.database import Learner, Question, QuestionIssue, _utcnow_naive
from starhope.learning.learning import preview_excerpt, question_snapshot


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: uuid.UUID
    question_id: StrictInt = Field(gt=0, le=2**63 - 1)
    learner_id: StrictInt | None = Field(default=None, gt=0, le=2**63 - 1)
    question_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["content", "answer", "image", "metadata", "other"]
    description: str = Field(min_length=1, max_length=2000)


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: StrictInt = Field(gt=0)
    status: Literal["open", "resolved", "dismissed"]
    resolution: str = Field(default="", max_length=2000)
    current_question_revision: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


def question_revision(question):
    # Include the fields editable for content, answer, image and metadata issues.
    fields = ("content", "answer_markdown", "review", "source", "subject", "subject_topics",
              "education_stage", "question_type", "difficulty", "tags", "image_paths",
              "content_tikz_assets", "answer_tikz_assets", "tikz_code", "tikz_reference_image_path",
              "category_compulsory", "category_chapter", "category_knowledge", "image_layouts")
    value = [getattr(question, field) for field in fields]
    value.append(question_snapshot(question)["question_revision"])
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def issue_dict(row):
    return {field: getattr(row, field) for field in (
        "id", "question_id", "learner_id", "kind", "description", "status", "resolution", "revision"
    )} | {"created_at": row.created_at.isoformat() + "Z", "updated_at": row.updated_at.isoformat() + "Z"}


def create_question_issues_router(get_db):
    router = APIRouter(prefix="/api/question-issues")

    def issue(db, identifier):
        row = db.get(QuestionIssue, str(identifier))
        if row is None:
            raise HTTPException(404, "报错记录不存在")
        return row

    @router.post("")
    def report(payload: Report, db=Depends(get_db)):
        request_hash = hashlib.sha256(json.dumps(payload.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        db.execute(text("BEGIN IMMEDIATE"))
        existing = db.get(QuestionIssue, str(payload.request_id))
        if existing:
            # A replay stays valid after the question is edited or deleted.
            if existing.request_hash != request_hash:
                raise HTTPException(409, "请求标识已用于另一份报错，请回读原记录")
            return issue_dict(existing)
        question = db.get(Question, payload.question_id)
        if not question:
            raise HTTPException(404, "题目已删除")
        if question_snapshot(question)["question_revision"] != payload.question_revision:
            raise HTTPException(409, "题目已变化，请重新载入后标注问题")
        if payload.learner_id is not None and not db.get(Learner, payload.learner_id):
            raise HTTPException(404, "学习档案已删除")
        if db.query(QuestionIssue).count() >= 50000:
            raise HTTPException(400, "报错记录已达50000条上限")
        if "\x00" in payload.description:
            raise HTTPException(400, "问题说明含无效字符")
        row = QuestionIssue(id=str(payload.request_id), question_id=question.id,
            learner_id=payload.learner_id, request_hash=request_hash, question_revision=question_revision(question),
            kind=payload.kind, description=payload.description)
        db.add(row); db.commit(); db.refresh(row)
        return issue_dict(row)

    @router.get("")
    def list_issues(status: Literal["open", "resolved", "dismissed", "all"] = "open",
                    page: int = Query(1, ge=1, le=2500), db=Depends(get_db)):
        query = db.query(QuestionIssue)
        if status != "all":
            query = query.filter(QuestionIssue.status == status)
        total = query.count()
        rows = query.order_by(QuestionIssue.created_at.desc(), QuestionIssue.id).offset((page - 1) * 20).limit(20).all()
        ids = [row.question_id for row in rows if row.question_id is not None]
        excerpts = dict(db.query(Question.id, Question.content).filter(Question.id.in_(ids)).all()) if ids else {}
        return {"items": [issue_dict(row) | {"content_excerpt": preview_excerpt(excerpts.get(row.question_id, "原题已删除"), 180)} for row in rows],
                "total": total, "page": page, "total_pages": max(1, (total + 19) // 20)}

    @router.get("/{identifier}")
    def detail(identifier: uuid.UUID, db=Depends(get_db)):
        row = issue(db, identifier)
        question = db.get(Question, row.question_id) if row.question_id else None
        return issue_dict(row) | {"question": None if question is None else {
            "id": question.id, "content": question.content, "answer_markdown": question.answer_markdown,
            "source": question.source, "question_revision": question_revision(question),
            "changed_since_report": question_revision(question) != row.question_revision}}

    @router.patch("/{identifier}")
    def resolve(identifier: uuid.UUID, payload: Resolution, db=Depends(get_db)):
        db.execute(text("BEGIN IMMEDIATE")); row = issue(db, identifier)
        if row.revision != payload.revision:
            raise HTTPException(409, "报错记录已变化，请重新载入后处理")
        question = db.get(Question, row.question_id) if row.question_id else None
        current = question_revision(question) if question else ""
        if payload.current_question_revision != current:
            raise HTTPException(409, "题目已变化，请重新载入并核对修正内容")
        if payload.status != "open" and not payload.resolution:
            raise HTTPException(400, "请填写处理说明")
        if payload.status == "resolved" and (not question or current == row.question_revision):
            raise HTTPException(409, "请先保存题目修正；无需修改时请选择“核对无误／不处理”")
        if "\x00" in payload.resolution:
            raise HTTPException(400, "处理说明含无效字符")
        row.status, row.resolution = payload.status, payload.resolution
        row.revision += 1; row.updated_at = _utcnow_naive()
        db.commit(); db.refresh(row)
        return issue_dict(row)

    return router
