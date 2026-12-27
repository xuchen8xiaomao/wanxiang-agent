# -*- coding: utf-8 -*-
"""Badcase 复盘面板：用户点踩 + 自动质检不通过的统一流转。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.data import badcase_repo

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"


@router.get("/badcases")
def badcases_page():
    return FileResponse(WEB_DIR / "badcases.html")


@router.get("/api/badcases/overview")
def badcases_overview(status: str = "", source: str = ""):
    cases = badcase_repo.list_cases(status=status, source=source, limit=300)
    return {"ok": True, "generated_at": datetime.now().astimezone().isoformat(),
            "stats": badcase_repo.stats(), "cases": cases}


class CaseStatusIn(BaseModel):
    status: str = "closed"
    attribution: str | None = None


@router.post("/api/badcases/{case_id}/status")
def badcases_set_status(case_id: int, body: CaseStatusIn):
    ok = badcase_repo.set_status(case_id, body.status)
    return {"ok": ok, "id": case_id, "status": body.status}


@router.patch("/api/badcases/{case_id}")
def badcases_patch(case_id: int, body: CaseStatusIn):
    ok = False
    if body.status:
        ok = badcase_repo.set_status(case_id, body.status) or ok
    if body.attribution is not None:
        ok = badcase_repo.set_attribution(case_id, body.attribution) or ok
    return {"ok": ok, "id": case_id}
