# -*- coding: utf-8 -*-
"""增长驾驶舱：欢迎引导、前端埋点接收、漏斗概览、周报导出。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel

from app.services import growth

router = APIRouter()


@router.get("/growth")
def growth_page():
    """增长驾驶舱已合并进运营看板（每日调用趋势/活跃时段之下）；旧地址跳到锚点兼容。"""
    return RedirectResponse("/ops#growth", status_code=307)


class GrowthEventIn(BaseModel):
    event_name: str
    visitor_id: str = ""
    conversation_id: str = ""
    member_id: str | None = None
    message_id: int | None = None
    metadata: dict = {}


@router.post("/api/growth/event")
def growth_client_event(body: GrowthEventIn):
    """接收前端交互事件（点击卡片/按钮、开始填表、点击追问等），只允许白名单，失败不影响界面。"""
    if body.event_name not in growth.CLIENT_EVENTS:
        raise HTTPException(400, f"不支持的埋点事件：{body.event_name}")
    ok = growth.track(body.event_name, visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                      member_id=body.member_id, message_id=body.message_id, metadata=body.metadata)
    act = None
    if body.event_name in growth.VALUE_ACTION_EVENTS:
        act = growth.maybe_activate(body.visitor_id, body.conversation_id)
    return {"ok": True, "recorded": ok, "activated": bool(act and act.get("activated"))}


@router.get("/api/growth/bootstrap")
def growth_bootstrap(visitor_id: str = "", entry: str = ""):
    """新访客首会话/回访的欢迎语与入口场景化快捷第一步。"""
    return growth.welcome_payload(visitor_id=visitor_id, entry=entry)


@router.get("/api/growth/overview")
def growth_overview(days: int = Query(default=7, ge=1, le=90)):
    data = growth.overview(days)
    if not data.get("ok"):
        raise HTTPException(500, data.get("error") or "增长数据读取失败")
    return data


@router.get("/api/growth/weekly-report")
def growth_weekly_report(days: int = Query(default=7, ge=1, le=90), fmt: str = Query(default="md", alias="format")):
    data = growth.overview(days)
    if not data.get("ok"):
        raise HTTPException(500, data.get("error") or "周报生成失败")
    if fmt in ("md", "markdown"):
        return PlainTextResponse(data.get("report_markdown") or "", media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'inline; filename="growth-report-{days}d.md"'})
    return data
