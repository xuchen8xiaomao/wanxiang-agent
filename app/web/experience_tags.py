# -*- coding: utf-8 -*-
"""门店体验标签管理 API：查询、人工新增/更新、审核、删除。"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.services import experience_tags as tags_service

router = APIRouter(prefix="/api/experience-tags", tags=["experience-tags"])
_WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"


@router.get("/page", include_in_schema=False)
def experience_tags_page():
    # 实际访问路径为 /api/experience-tags/page；主入口 /experience-tags 在 main.py 直接返回同文件
    return FileResponse(_WEB_DIR / "experience_tags.html")


class TagIn(BaseModel):
    store_code: str
    dimension: str
    tag: str
    evidence: str = ""
    status: str = "pending"
    operator: str = "operator"


class ReviewIn(BaseModel):
    store_code: str
    dimension: str
    tag: str
    status: str
    operator: str = "operator"


@router.get("")
def list_experience_tags(store_code: str = "", include_all: bool = True):
    rows = tags_service.list_tags(store_code=store_code, include_all=include_all)
    return {"ok": True, "total": len(rows), "by_dimension": dict(Counter(r["dimension"] for r in rows)),
            "by_status": dict(Counter(r["review_status"] for r in rows)),
            "needs_attention": sum(1 for r in rows if r.get("review_hints")), "items": rows}


class BatchReviewIn(BaseModel):
    items: list[dict]
    status: str
    operator: str = "operator"


@router.patch("/batch-review")
def batch_review_experience_tags(body: BatchReviewIn):
    try:
        return tags_service.review_many(body.items, body.status, body.operator)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("")
def upsert_experience_tag(body: TagIn):
    try:
        return tags_service.upsert_manual(body.store_code, body.dimension, body.tag, body.evidence, body.status, body.operator)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.patch("/review")
def review_experience_tag(body: ReviewIn):
    try:
        res = tags_service.review_tag(body.store_code, body.dimension, body.tag, body.status, body.operator)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not res.get("ok"): raise HTTPException(404, "标签不存在")
    return res


@router.delete("")
def delete_experience_tag(store_code: str, dimension: str, tag: str):
    res = tags_service.delete_tag(store_code, dimension, tag)
    if not res.get("ok"): raise HTTPException(404, "标签不存在")
    return res
