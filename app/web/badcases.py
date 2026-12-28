# -*- coding: utf-8 -*-
"""Badcase 复盘面板：用户点踩 + 自动质检不通过的统一流转。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import settings
from app.data import badcase_repo

_RERUN_TASKS: set = set()
_RERUN_RUNNING: set[int] = set()

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"


@router.get("/badcases")
def badcases_page():
    return FileResponse(WEB_DIR / "badcases.html")


@router.get("/api/badcases/overview")
def badcases_overview(status: str = "", source: str = ""):
    cases = badcase_repo.list_cases(status=status, source=source, limit=300)
    # 附加回归测试集信息与最近一次 Rerun 新结果（用于面板显示）
    try:
        from app.services import badcase_debug
        badcase_debug.attach_regression_info(cases)
    except Exception:
        pass
    return {"ok": True, "generated_at": datetime.now().astimezone().isoformat(),
            "stats": badcase_repo.stats(), "cases": cases}


class DebugExportIn(BaseModel):
    case_ids: list[int] | None = None


@router.post("/api/badcases/debug-export")
async def badcases_debug_export(body: DebugExportIn | None = None):
    """一键 Debug：把待处理 Badcase 及归因总结成可下载的 Markdown 文档，并把对话纳入测试集。"""
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式，无法导出 Badcase Debug 文档")
    from app.services import badcase_debug
    ids = (body.case_ids if body else None) or None
    res = await badcase_debug.export_debug_bundle(ids)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "没有可导出的待处理 Badcase")
    return res


class DebugRerunIn(BaseModel):
    case_ids: list[int] | None = None


@router.post("/api/badcases/rerun")
async def badcases_rerun(body: DebugRerunIn | None = None):
    """Rerun：把待处理的 Badcase 对话纳入测试集后，按回归 runner 重放并给出新结果。"""
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    from app.services import badcase_debug, badcase_diagnosis, test_runner

    all_cases = badcase_repo.list_cases(limit=500)
    if body and body.case_ids:
        wanted = {int(x) for x in body.case_ids}
        selected = [c for c in all_cases if int(c["id"]) in wanted]
    else:
        selected = [c for c in all_cases if (c.get("status") or "open") == "open"]
    if not selected:
        raise HTTPException(400, "当前没有待处理的 Badcase（status=open）")

    tc_ids: list[int] = []
    for c in selected:
        d = c.get("diagnosis")
        if not d:
            d = await badcase_diagnosis.diagnose(c, use_llm=False)
            badcase_repo.save_diagnosis(c["id"], d, d.get("attribution"))
            c["diagnosis"] = d
        tcid = badcase_debug.ensure_testcase_for_badcase(c, d)
        if tcid:
            tc_ids.append(tcid)
    if not tc_ids:
        raise HTTPException(400, "未能把 Badcase 纳入测试集")
    tc_ids = list(dict.fromkeys(tc_ids))

    import psycopg
    label = f"Badcase 回归重跑 · {len(tc_ids)} 条 · {datetime.now().strftime('%m-%d %H:%M')}"
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO test_run(project_code,name,mode,status,total) VALUES (%s,%s,'badcase','running',%s) RETURNING id",
                        [settings.project_code, label[:100], len(tc_ids)])
            run_id = int(cur.fetchone()[0])
            cur.execute("UPDATE badcase SET last_rerun_run_id=%s, last_rerun_at=now(), updated_at=now() WHERE project_code=%s AND id=ANY(%s)",
                        [run_id, settings.project_code, [int(c["id"]) for c in selected]])

    from app import main as app_main
    _RERUN_RUNNING.add(run_id)

    async def _job():
        try:
            await test_runner.execute_run(app_main.ctx, app_main.llm, run_id, tc_ids)
        finally:
            _RERUN_RUNNING.discard(run_id)

    task = asyncio.create_task(_job())
    _RERUN_TASKS.add(task)
    task.add_done_callback(lambda t: _RERUN_TASKS.discard(t))
    return {"ok": True, "run_id": run_id, "total": len(tc_ids),
            "case_ids": [int(c["id"]) for c in selected], "test_case_ids": tc_ids}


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


@router.post("/api/badcases/{case_id}/diagnose")
async def badcases_diagnose(case_id: int, use_llm: bool = True):
    """结合该 case 的日志（消息历史 / state / turn_trace_log / react_run / 质检）
    做细粒度归因：定位到 memory、route、prompt、retrieval、knowledge、tool 等具体机制。"""
    case = badcase_repo.get_case(case_id)
    if not case:
        raise HTTPException(404, "Badcase 不存在")
    from app.services import badcase_diagnosis
    diag = await badcase_diagnosis.diagnose(case, use_llm=use_llm)
    saved = badcase_repo.save_diagnosis(case_id, diag, diag.get("attribution"))
    return {"ok": True, "id": case_id, "saved": saved, "diagnosis": diag,
            "attribution": diag.get("attribution")}
