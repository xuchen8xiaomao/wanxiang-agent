# -*- coding: utf-8 -*-
"""Tool 配置看板 API：统一注册表 + 运营覆盖配置 + ReAct 运行摘要。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.agent import registry
from app.config import settings

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"


@router.get("/tools")
def tools_page():
    return FileResponse(WEB_DIR / "tools.html")


@router.get("/api/tools/overview")
def tools_overview():
    cat = registry.get_catalog()
    runs, run_stats = [], {"total": 0, "finished": 0, "clarify": 0, "fallback": 0, "tokens": 0}
    if settings.mode == "prod":
        try:
            import psycopg
            with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT count(*), count(*) FILTER (WHERE status='finished'), count(*) FILTER (WHERE status='clarify'), count(*) FILTER (WHERE status='fallback'), coalesce(sum(input_tokens+output_tokens),0) FROM react_run WHERE project_code=%s", [settings.project_code])
                    r = cur.fetchone()
                    run_stats = {"total": int(r[0] or 0), "finished": int(r[1] or 0), "clarify": int(r[2] or 0), "fallback": int(r[3] or 0), "tokens": int(r[4] or 0)}
                    cur.execute("SELECT id, question, intent_code, status, steps, tool_calls, llm_calls, input_tokens, output_tokens, latency_ms, left(answer, 220), created_at FROM react_run WHERE project_code=%s ORDER BY id DESC LIMIT 12", [settings.project_code])
                    cols = ["id", "question", "intent_code", "status", "steps", "tool_calls", "llm_calls", "input_tokens", "output_tokens", "latency_ms", "answer_preview", "created_at"]
                    for row in cur.fetchall():
                        d = dict(zip(cols, row))
                        d["latency_ms"] = float(d.get("latency_ms") or 0)
                        d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else ""
                        d["answer_preview"] = d.get("answer_preview") or ""
                        runs.append(d)
        except Exception:
            pass
    cat["react_runs"] = runs
    cat["react_stats"] = run_stats
    cat["react_enabled"] = bool(getattr(settings, "react_enabled", True))
    cat["react_max_tools"] = int(getattr(settings, "react_max_tools", 4))
    return {"ok": True, **cat}


class ToolPatchIn(BaseModel):
    display_name: str | None = None
    description: str | None = None
    scenario: str | None = None
    enabled: bool | None = None


@router.patch("/api/tools/{tool_key:path}")
def tools_patch(tool_key: str, body: ToolPatchIn):
    try:
        res = registry.save_tool_config(tool_key, display_name=body.display_name, description=body.description,
                                        scenario=body.scenario, enabled=body.enabled)
    except Exception as exc:
        raise HTTPException(500, f"保存工具配置失败：{type(exc).__name__}: {exc}")
    if res is None:
        raise HTTPException(404, "工具未注册")
    return {"ok": True, "key": tool_key, "catalog": registry.get_catalog()["tools"]}


@router.delete("/api/tools/{tool_key:path}")
def tools_reset(tool_key: str):
    registry.reset_tool_config(tool_key)
    return {"ok": True, "key": tool_key}
