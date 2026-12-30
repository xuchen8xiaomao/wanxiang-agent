# -*- coding: utf-8 -*-
"""FastAPI 入口：SSE 流式对话 + 静态页面。"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel

from app import auth
from app.web.admin import router as admin_router
from app.web.kb import router as kb_router
from app.web.kbapi import router as kbapi_router
from app.web.node import router as node_router
from app.web.pb import router as pb_router
from app.web.profiles import router as profiles_router
from app.web.badcases import router as badcases_router
from app.web.tools import router as tools_router
from app.web.prompts import router as prompts_router
from app.web.testing import router as testing_router
from app.web.datamodel import router as datamodel_router
from app.web.capabilities import router as capabilities_router
from app.web.experience_tags import router as experience_tags_router
from app.web.external import router as external_router
from app.web.growth import router as growth_router
from app.data import badcase_repo, profile_repo, shop_image_repo
from app.services import faq as faq_service
from app.services import growth as growth_service
from app.services import starter as starter_service
from app.services import parking as parking_service
from app.services import profile_kb, reply_review
from .config import settings
from app.adapters.embed import build_embedder
from app.adapters.embed_cache import wrap
from app.adapters.llm import build_llm
from .pipeline import Ctx, respond
from app.data.store import build_store

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
SHOP_IMG_DIR = Path(__file__).resolve().parent.parent / "店铺图片"

# 关闭 FastAPI 自带的 /docs 路由，让项目文档页面使用后台左侧栏的 /docs?doc=...
app = FastAPI(title="北京时尚购物中心智能体 · 最小骨架", docs_url=None, redoc_url=None)
app.include_router(admin_router)
app.include_router(pb_router)
app.include_router(kb_router)
app.include_router(kbapi_router)
app.include_router(node_router)
app.include_router(profiles_router)
app.include_router(badcases_router)
app.include_router(tools_router)
app.include_router(prompts_router)
app.include_router(testing_router)
app.include_router(datamodel_router)
app.include_router(capabilities_router)
app.include_router(experience_tags_router)
app.include_router(external_router)
app.include_router(growth_router)

# 系统身份闸门：注册在应用最外层，所有页面/接口/图片/对话 SSE 都先经过它。
# 本机请求自动为「本机管理员」，非本机或未来未登录请求一律拒绝。
app.middleware("http")(auth.auth_middleware)

def _local_shop_image(filename: str) -> Path | None:
    """本地 店铺图片/ 中存在的安全文件路径（禁止 .. / 绝对路径穿越）；不存在返回 None。"""
    if not filename or "\x00" in filename:
        return None
    try:
        base = SHOP_IMG_DIR.resolve()
        p = (SHOP_IMG_DIR / filename).resolve()
        if p.is_relative_to(base) and p.is_file():
            return p
    except (OSError, ValueError):
        pass
    return None


@app.get("/shopimg/{filename:path}")
def shop_image(filename: str):
    """店铺卡片图：本地有 店铺图片/ 时直接读磁盘；线上镜像不含版权图片目录，回退 Railway Postgres。"""
    local = _local_shop_image(filename)
    if local is not None:
        return FileResponse(local, headers={"Cache-Control": "public, max-age=86400"})
    img = shop_image_repo.get_image(filename)
    if not img:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    data, content_type = img
    return Response(content=data, media_type=content_type or "image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"})

cfg = settings
# 向量缓存：意图例句 280 条每次启动都要编码，缓存后冷启动从 ~15s 降到 ~1s
embedder = wrap(build_embedder(cfg))
store = build_store(cfg, embedder)
llm = build_llm(cfg)
ctx = Ctx(cfg=cfg, store=store, embedder=embedder, mall=store.mall_info())


class ChatIn(BaseModel):
    message: str
    conversation_id: str | None = None
    visitor_id: str = ""
    entry: str = ""
    trigger_source: str = "free_text"   # preset_scenario / free_text / hook / game_result
    starter_id: str | None = None       # 首屏 Starter：dining / route / parking（显式入口才走独立编排）


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class AdminLoginIn(BaseModel):
    token: str = ""


@app.get("/login")
def login_page():
    """线上访问口令登录页。本机回环仍自动放行，不会走到这里。"""
    return FileResponse(WEB_DIR / "login.html")


@app.post("/api/admin/login")
def admin_login(body: AdminLoginIn):
    """校验访问口令，成功则下发会话 Cookie（HttpOnly，12 小时）。"""
    if not auth.verify_access_token(body.token):
        return JSONResponse({"ok": False, "message": "口令错误"}, status_code=401)
    token = auth.create_session()
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE_NAME, token, httponly=True, samesite="lax",
                    max_age=60 * 60 * 12)
    return resp


@app.post("/api/admin/logout")
def admin_logout(request: Request):
    """退出登录：撤销会话并清除 Cookie。"""
    auth.revoke_session(request)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE_NAME)
    return resp


@app.get("/api/auth/me")
def auth_me(request: Request):
    """当前系统身份（由最外层闸门注入，前端只做展示）。"""
    return {"ok": True, "identity": auth.current_identity(request)}


@app.get("/api/faq/quicks")
def faq_quicks():
    """C 端首页默认问题：直接取自「通用问答」知识库中 quick=是 的 FAQ。"""
    try:
        items = faq_service.quick_questions(store.faq_entries())
    except Exception:
        items = []
    return {"ok": True, "items": items}


@app.get("/health")
def health(request: Request):
    ident = auth.current_identity(request) or {}
    return {
        "config": cfg.describe(),
        "embed_dim": getattr(embedder, "dim", None),
        "stats": store.stats(),
        "identity": ident.get("display_name"),
    }


class ClaimIn(BaseModel):
    conversation_id: str
    user_id: str


@app.get("/api/history")
def history(conversation_id: str, limit: int = 40):
    """当日重进页面时恢复历史对话（文档要求）。"""
    rows = store.load_history(conversation_id, days=30, limit=limit)
    state = {}
    try:
        state = store.get_state(conversation_id) or {}
    except Exception:
        state = {}
    return {
        "messages": rows,
        "turn_count": state.get("turn_count", 0),
        "summary": state.get("summary", ""),
        "compressed_turns": state.get("compressed_turns", 0),
    }


@app.post("/api/claim")
def claim(body: ClaimIn):
    """游客切登录后把当前会话认领给该用户，保留上下文。"""
    store.claim_conversation(body.conversation_id, body.user_id)
    return {"ok": True}


class LoginIn(BaseModel):
    conversation_id: str | None = None
    member_id: str | None = None      # 传 None 表示切换为游客
    visitor_id: str = ""
    entry: str = ""


class NewSessionIn(BaseModel):
    member_id: str | None = None
    conversation_id: str | None = None
    visitor_id: str = ""
    entry: str = ""


class EndSessionIn(BaseModel):
    conversation_id: str
    start_new: bool = True
    visitor_id: str = ""
    entry: str = ""


class BindPlateIn(BaseModel):
    conversation_id: str
    plate: str = ""
    visitor_id: str = ""


def _brief_finalized(result: dict | None) -> dict | None:
    """给前端/接口的画像沉淀结果摘要（不返回整份内部结构）。"""
    if not result:
        return None
    prof = result.get("profile") or {}
    return {
        "updated": bool(result.get("updated")),
        "already": bool(result.get("already")),
        "reason": result.get("reason"),
        "member_id": result.get("member_id"),
        "member_name": result.get("member_name"),
        "model": result.get("model"),
        "turns": result.get("turns"),
        "session_summary": result.get("session_summary"),
        "version": prof.get("version"),
        "profile_summary": prof.get("summary") or "",
        "preferences": prof.get("preferences") or [],
        "llm": result.get("llm") or {
            "called": False, "model": None, "models": [],
            "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
            "cached_input_tokens": 0, "calls": 0,
            "usage_source": "none", "estimated": False,
        },
    }


def _member_payload(member: dict | None) -> dict | None:
    if not member:
        return None
    return {
        "id": member["id"],
        "nickname": member["nickname"],
        "level": member["level"],
        "points": member["points"],
        "tags": member["tags"],
        "has_plate": bool(member.get("plate_no")),
    }


@app.post("/api/login")
async def login(body: LoginIn):
    """切换身份（模拟登录/登出）。

    Memory 按身份隔离；切换身份前，先对「上一位用户的当前会话」调用画像沉淀：
    基于整段对话总结、提炼并更新用户画像知识库。新身份拿到全新会话，
    下一次该用户进入时 pipeline 会加载这份最新画像并注入提示词。
    直接刷新页面且身份未变、会话也未结束时，仍复用原会话恢复历史。
    """
    target = body.member_id or None
    member = store.get_member(target) if target else None
    if target and not member:
        return JSONResponse({"ok": False, "message": "会员不存在"}, status_code=404)

    old_conv = body.conversation_id
    current = None
    if old_conv:
        try:
            current = store.conversation_member(old_conv)
        except Exception:
            current = None
        current = current or None

    switched = bool(old_conv) and current != target
    finalized = None
    # 只有真正切换身份才结束旧会话；同一身份刷新页面不算结束
    if switched:
        try:
            growth_service.track("session_end", visitor_id=body.visitor_id, conversation_id=old_conv,
                                 member_id=current, entry=body.entry or "console_embed",
                                 metadata={"reason": "identity_switch"})
        except Exception:
            pass
        try:
            finalized = await profile_kb.finalize_conversation(
                ctx, old_conv, llm, trigger="switch_identity")
        except Exception as exc:
            finalized = {"updated": False, "reason": f"finalize_error:{type(exc).__name__}"}

    already_finalized = False
    if old_conv and not switched:
        try:
            already_finalized = profile_repo.is_finalized(old_conv)
        except Exception:
            already_finalized = False

    reset_now = bool((not old_conv) or switched or already_finalized)
    if reset_now:
        conv_id = store.create_conversation(target)
    else:
        conv_id = old_conv
    # 增长埋点：新会话/切换身份只记一次 session_start；同身份恢复旧会话保持幂等
    try:
        if reset_now:
            growth_service.ensure_session(body.visitor_id, conv_id, target, body.entry or "console_embed")
        else:
            # 同身份重新打开旧会话：距上次活动≥30分钟才算一次复访进入
            growth_service.mark_return_visit(body.visitor_id, conv_id, target, body.entry or "console_embed")
            growth_service.ensure_session(body.visitor_id, conv_id, target, body.entry or "console_embed")
    except Exception:
        pass

    return {
        "ok": True,
        "conversation_id": conv_id,
        "reset": reset_now,
        "member": _member_payload(member),
        "finalized": _brief_finalized(finalized),
    }


@app.post("/api/session/new")
async def new_session(body: NewSessionIn):
    """为当前身份开启一条全新的空会话；若传了旧会话，先结束它并沉淀画像。"""
    target = body.member_id or None
    member = store.get_member(target) if target else None
    if target and not member:
        return JSONResponse({"ok": False, "message": "会员不存在"}, status_code=404)
    finalized = None
    if body.conversation_id:
        try:
            old_mid = store.conversation_member(body.conversation_id)
        except Exception:
            old_mid = None
        try:
            growth_service.track("session_end", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                                 member_id=old_mid, entry=body.entry or "console_embed",
                                 metadata={"reason": "new_session"})
        except Exception:
            pass
        try:
            finalized = await profile_kb.finalize_conversation(
                ctx, body.conversation_id, llm, trigger="new_session")
        except Exception as exc:
            finalized = {"updated": False, "reason": f"finalize_error:{type(exc).__name__}"}
    conv_id = store.create_conversation(target)
    try:
        growth_service.ensure_session(body.visitor_id, conv_id, target, body.entry or "console_embed")
    except Exception:
        pass
    return {"ok": True, "conversation_id": conv_id, "reset": True,
            "member": _member_payload(member),
            "finalized": _brief_finalized(finalized)}


@app.post("/api/session/end")
async def end_session(body: EndSessionIn):
    """显式「结束本次会话」：先基于整段对话提炼并更新用户画像知识库。

    幂等：同一会话重复结束不会重复累计画像版本。
    默认同时为同一模拟会员开一条新会话，前端清空消息区后下一次提问即使用新画像。
    """
    old_member_id = None
    try:
        old_member_id = store.conversation_member(body.conversation_id)
    except Exception:
        old_member_id = None
    try:
        growth_service.track("session_end", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                             member_id=old_member_id, entry=body.entry or "console_embed",
                             metadata={"reason": "explicit_end"})
    except Exception:
        pass
    finalized = await profile_kb.finalize_conversation(
        ctx, body.conversation_id, llm, trigger="end_session")
    member = store.get_member(old_member_id) if old_member_id else None
    next_id = store.create_conversation(old_member_id) if body.start_new else None
    if next_id:
        try:
            growth_service.ensure_session(body.visitor_id, next_id, old_member_id, body.entry or "console_embed")
        except Exception:
            pass
    return {
        "ok": True,
        "conversation_id": next_id or body.conversation_id,
        "next_conversation_id": next_id,
        "member": _member_payload(member),
        "finalized": _brief_finalized(finalized),
    }


@app.post("/api/member/bind_plate")
def bind_plate(body: BindPlateIn):
    """对话内「绑定车牌」：无车牌用户提交输入框 → 校验 → 绑定 → 前端自动重查停车费。

    · 已登录会员：写入 member.plate_no，长期有效，下次查费自动带出；
    · 游客：只存到当前会话 state.bound_plate，仅本次会话有效（不写会员档案）。
    按要求不对车牌脱敏：接口、回复、卡片、输入框、轨迹都返回/展示完整车牌。
    """
    plate = parking_service.normalize_plate(body.plate)
    if not parking_service.is_valid_plate(plate):
        return JSONResponse(
            {"ok": False, "message": "车牌号格式不正确，请输入如 辽A12345（新能源为 辽A123456）"},
            status_code=400,
        )
    member_id = None
    try:
        member_id = store.conversation_member(body.conversation_id)
    except Exception:
        member_id = None
    if member_id:
        member = store.get_member(member_id)
        if not member:
            return JSONResponse({"ok": False, "message": "会员身份不存在，请重新选择模拟会员"},
                                status_code=404)
        try:
            ok = store.set_member_plate(member_id, plate)
        except Exception:
            ok = False
        if not ok:
            return JSONResponse({"ok": False, "message": "绑定失败，请稍后再试"}, status_code=500)
        member = store.get_member(member_id)
        name = (member or {}).get("nickname") or "你"
        try:
            growth_service.track("bind_plate_success", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                                 member_id=member_id, intent_code="bind_plate", metadata={"scope": "member"})
            growth_service.maybe_activate(body.visitor_id, body.conversation_id)
        except Exception:
            pass
        return {
            "ok": True, "scope": "member", "plate": plate,
            "message": f"已为{name}绑定车牌 {plate}，之后查询停车费会自动使用。",
            "member": _member_payload(member),
        }
    # 游客：本次会话内临时有效
    try:
        st = store.get_state(body.conversation_id) or {}
        st = dict(st)
        st["bound_plate"] = plate
        store.save_state(body.conversation_id, st)
    except Exception:
        return JSONResponse({"ok": False, "message": "绑定失败，请稍后再试"}, status_code=500)
    try:
        growth_service.track("bind_plate_success", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                             intent_code="bind_plate", metadata={"scope": "session"})
        growth_service.maybe_activate(body.visitor_id, body.conversation_id)
    except Exception:
        pass
    return {
        "ok": True, "scope": "session", "plate": plate,
        "message": f"已为本次会话绑定车牌 {plate}；切换登录会员后可长期保存。",
        "member": None,
    }


@app.get("/")
def index():
    """根路径直接进入统一管理后台（左侧完整功能导航，默认右侧打开「C 端对话」）；
    整站免密演示模式（默认 full）下无需口令；仅 C 端公开模式（c_end）下根路径改为公网 C 端体验页。"""
    if settings.public_experience and settings.public_experience_scope == "c_end":
        return FileResponse(WEB_DIR / "index.html")
    return FileResponse(WEB_DIR / "console.html")


@app.get("/cchat")
def cchat_panel():
    """C 端对话面板：只作为管理后台的嵌入式测试面板使用。"""
    return FileResponse(WEB_DIR / "index.html")


@app.get("/admin")
def admin_page():
    return FileResponse(WEB_DIR / "admin.html")


@app.get("/pb")
def pb_page():
    return FileResponse(WEB_DIR / "pb.html")


@app.get("/mall")
def mall_page():
    return FileResponse(WEB_DIR / "mall.html")


@app.get("/kb")
def kb_page():
    return FileResponse(WEB_DIR / "kb.html")


@app.get("/node")
def node_page():
    return FileResponse(WEB_DIR / "node.html")


@app.get("/kb2")
def kb2_page():
    return FileResponse(WEB_DIR / "kb2.html")


@app.get("/config")
def config_page():
    return FileResponse(WEB_DIR / "config.html")


@app.get("/data")
def data_page():
    return FileResponse(WEB_DIR / "data.html")


@app.get("/ops")
def ops_page():
    return FileResponse(WEB_DIR / "ops.html")


DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
DOC_MAP = {
    "architecture": "架构.md",
    "er": "ER.md",
    "dictionary": "数据字典.md",
    "readme": None,          # README 在项目根目录
}


@app.get("/experience-tags")
def experience_tags_dashboard():
    return FileResponse(WEB_DIR / "experience_tags.html")


@app.get("/docs")
def docs_page(doc: str = ""):
    # ER 图与数据字典已合并为可交互的「数据模型与字典」看板；旧链接自动跳转兼容
    if doc in ("er", "dictionary", "model"):
        return RedirectResponse("/datamodel", status_code=307)
    return FileResponse(WEB_DIR / "docs.html")


@app.get("/api/docs/{name}")
def docs_content(name: str):
    if name not in DOC_MAP:
        raise HTTPException(404, f"没有这份文档：{name}")
    path = (Path(__file__).resolve().parent.parent / "README.md"
            if DOC_MAP[name] is None else DOCS_DIR / DOC_MAP[name])
    if not path.exists():
        raise HTTPException(404, f"文件不存在：{path.name}")
    return FileResponse(path, media_type="text/markdown; charset=utf-8")


@app.get("/integrations")
def integrations_page():
    """系统对接配置：导航 / 会员 / 停车 / 缴费 的虚拟化接入看板。"""
    return FileResponse(WEB_DIR / "integrations.html")


@app.get("/console")
def console_page():
    """管理后台外壳：左侧导航 + 右侧各知识库面板。"""
    return FileResponse(WEB_DIR / "console.html")


class ServiceSubmitIn(BaseModel):
    conversation_id: str
    intent: str
    store: str = ""
    values: dict = {}
    visitor_id: str = ""


class FeedbackIn(BaseModel):
    conversation_id: str
    message_id: int | None = None   # 指定助手消息；不传则兼容旧逻辑取最近一条
    feedback: int = 0               # 1 好评 / -1 差评 / 0 清除
    visitor_id: str = ""


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    """C 端回复下方 👍/👎：写到具体助手消息；👎 自动进入 badcase 复盘库。"""
    fb = 1 if body.feedback > 0 else (-1 if body.feedback < 0 else 0)
    mid = store.set_feedback(body.conversation_id, fb, body.message_id)
    if mid is None:
        return JSONResponse({"ok": False, "message": "消息不存在或不属于当前会话"}, status_code=404)
    bc = None
    try:
        bc = badcase_repo.on_user_feedback(body.conversation_id, mid, fb)
    except Exception:
        bc = None
    try:
        if fb == 1:
            growth_service.track("feedback_up", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                                 message_id=mid, metadata={"feedback": 1})
        elif fb == -1:
            growth_service.track("feedback_down", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                                 message_id=mid, metadata={"feedback": -1, "badcase": bool(bc)})
        else:
            growth_service.track("feedback_clear", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                                 message_id=mid, metadata={"feedback": 0})
    except Exception:
        pass
    return {"ok": True, "message_id": mid, "feedback": fb, "badcase": bc}


@app.post("/api/service/submit")
def service_submit(body: ServiceSubmitIn):
    """对话内表单提交 → 落一条服务工单。车位预约额外分配车位并回显。"""
    from app.data import service_repo

    values = dict(body.values or {})

    # 车位预约：提交时用确定性算法分配一个车位，回显给用户
    slot_message = ""
    if body.intent == "parking_reserve":
        from app.services import parking as parking_service

        plate = parking_service.normalize_plate(values.get("plate") or "")
        slot_label = str(values.get("slot_type") or "普通车位")
        slot_type = "vip" if "VIP" in slot_label else "normal"
        if plate and parking_service.is_valid_plate(plate):
            slot = parking_service.query_slot(plate, slot_type)
            values["assigned_slot"] = slot.get("slot_no")
            values["zone"] = slot.get("zone")
            slot_message = (f"已为您分配 {slot.get('slot_label')} {slot.get('slot_no')}"
                            f"（{slot.get('zone')}），到店后按车牌入场。")
        else:
            return {"ok": False, "message": "车牌号格式不正确，请重新填写"}

    rid = service_repo.create_request(
        body.conversation_id, body.intent, "", body.store, values)
    if not rid:
        return {"ok": False, "message": "提交失败，请稍后再试"}
    msg = f"已提交，工单号 #{rid}。{slot_message}" if slot_message else f"已提交，工单号 #{rid}，商家会尽快确认"
    try:
        growth_service.track("form_submit_success", visitor_id=body.visitor_id, conversation_id=body.conversation_id,
                             intent_code=body.intent, metadata={"intent": body.intent, "store": body.store,
                                                                "request_id": rid, "has_slot": bool(values.get("assigned_slot"))})
        growth_service.maybe_activate(body.visitor_id, body.conversation_id)
    except Exception:
        pass
    return {"ok": True, "id": rid, "message": msg, "slot": values.get("assigned_slot")}


@app.post("/chat")
async def chat(body: ChatIn):
    conversation_id = body.conversation_id or str(uuid.uuid4())

    async def gen():
        yield _sse("meta", {"conversation_id": conversation_id})
        done_info = None
        card_names: list[str] = []
        answer_chars = 0
        action_count = 0
        form_count = 0
        assistant_text = ""
        hook_types: list[str] = []
        hook_texts: list[str] = []
        started = time.perf_counter()
        visitor = body.visitor_id or ""
        entry = body.entry or "console_embed"
        member_id = None
        try:
            member_id = store.conversation_member(conversation_id)
        except Exception:
            member_id = None
        # 增长埋点：会话入口、用户提问（只存元数据）；即使在旧会话/直接调用 /chat 也补齐 session_start
        try:
            growth_service.ensure_session(visitor, conversation_id, member_id, entry)
            meaningful = growth_service.is_meaningful_message(body.message)
            try:
                _hist_before = store.load_history(conversation_id, days=30, limit=6) or []
            except Exception:
                _hist_before = []
            _prev_hook = growth_service.last_hook_meta(visitor, conversation_id)
            cont_type = growth_service.classify_continuation(body.message, _hist_before,
                                                              body.trigger_source or "free_text", _prev_hook)
            growth_service.track("user_message", visitor_id=visitor, conversation_id=conversation_id,
                                 member_id=member_id, entry=entry,
                                 metadata={"meaningful": meaningful, "length": len(body.message),
                                           "trigger_source": body.trigger_source or "free_text",
                                           "continuation_type": cont_type,
                                           "starter_id": body.starter_id if body.starter_id in starter_service.STARTER_IDS else ""})
            growth_service.maybe_activate(visitor, conversation_id)
        except Exception:
            pass
        try:
            pver = growth_service.prompt_version()
        except Exception:
            pver = ""
        try:
            async for ev in respond(ctx, body.message, conversation_id, llm, starter_id=body.starter_id):
                kind, data = ev["event"], ev["data"]
                if kind == "done":
                    done_info = data
                elif kind == "delta":
                    _tx = str((data or {}).get("text") or "")
                    answer_chars += len(_tx)
                    assistant_text += _tx
                elif kind == "cards":
                    for pos, c in enumerate(data.get("cards") or [], 1):
                        nm = c.get("name") if isinstance(c, dict) else ""
                        if nm and nm not in card_names:
                            card_names.append(str(nm))
                        if isinstance(c, dict):
                            growth_service.track("card_impression", visitor_id=visitor, conversation_id=conversation_id,
                                                 member_id=member_id, entry=entry,
                                                 metadata={"name": nm, "store_code": c.get("store_code"), "floor": c.get("floor"),
                                                           "category": c.get("category"), "position": pos})
                elif kind == "action" and isinstance(data, dict):
                    action_count += 1
                    hook_types.append("action")
                    if data.get("label"):
                        hook_texts.append(str(data.get("label")))
                    growth_service.track("action_impression", visitor_id=visitor, conversation_id=conversation_id,
                                         member_id=member_id, intent_code=str(data.get("type") or ""), entry=entry,
                                         metadata={"label": data.get("label"), "type": data.get("type")})
                elif kind == "form" and isinstance(data, dict):
                    form_count += 1
                    hook_types.append("form")
                    growth_service.track("form_impression", visitor_id=visitor, conversation_id=conversation_id,
                                         member_id=member_id, intent_code=str(data.get("intent") or ""), entry=entry,
                                         metadata={"intent": data.get("intent"), "store": data.get("store"),
                                                   "field_count": len(data.get("fields") or [])})
                elif kind == "rich" and isinstance(data, dict):
                    if data.get("type") == "timeline_node":
                        st = data.get("store") or {}
                        nm = st.get("name") or ""
                        if nm and nm not in card_names:
                            card_names.append(str(nm))
                        if isinstance(st, dict):
                            growth_service.track("card_impression", visitor_id=visitor, conversation_id=conversation_id,
                                                 member_id=member_id, entry=entry,
                                                 metadata={"name": nm, "store_code": st.get("store_code"), "floor": st.get("floor"),
                                                           "category": st.get("category"), "position": data.get("index")})
                    elif data.get("type") == "followup_chips":
                        hook_types.append("followup_chips")
                        for chip in (data.get("chips") or []):
                            if isinstance(chip, dict):
                                for _hk in (chip.get("label"), chip.get("message")):
                                    if str(_hk or "").strip():
                                        hook_texts.append(str(_hk).strip())
                            elif str(chip).strip():
                                hook_texts.append(str(chip).strip())
                yield _sse(kind, data)
        except Exception as exc:  # 兜底：任何异常都不能让前端卡住
            yield _sse("error", {"message": f"{type(exc).__name__}: {exc}"})
        # 增长埋点：本轮助手回复结果 + 首访激活判定（仅元数据，不影响主流程）
        if done_info is not None:
            try:
                usage = done_info.get("llm") or {}
                answer_text_len = answer_chars
                effective = growth_service.is_effective_reply(done_info, answer_text_len)
                latency = done_info.get("total_ms")
                if latency is None:
                    latency = round((time.perf_counter() - started) * 1000, 1)
                if re.search(r"要不要|需要我|想不想|可以帮您|我可以帮|需要的话|随时告诉我|还可以帮|也可以帮|您看要不要|要我帮|您想|您希望|您更想|可以告诉我", assistant_text):
                    hook_types.append("text_offer")
                hook_types = list(dict.fromkeys(hook_types))
                hook_texts = list(dict.fromkeys([h for h in hook_texts if h]))[:8]
                growth_service.track(
                    "assistant_reply", visitor_id=visitor, conversation_id=conversation_id, member_id=member_id,
                    message_id=done_info.get("message_id"), intent_code=str(done_info.get("intent") or ""),
                    route=str(done_info.get("route") or ""), entry=entry, prompt_version=pver,
                    metadata={"effective": bool(effective), "latency_ms": float(latency or 0),
                              "llm_calls": int(usage.get("calls") or 0),
                              "tokens": int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0),
                              "answer_chars": answer_chars, "cards": len(card_names),
                              "action_count": action_count, "form_count": form_count,
                              "hook_offered": bool(hook_types), "hook_types": hook_types, "hook_texts": hook_texts,
                              "starter_id": str((done_info.get("starter") or {}).get("id") or ""),
                              "starter_template": str((done_info.get("starter") or {}).get("template_version") or ""),
                              "starter_copy_source": str((done_info.get("starter") or {}).get("copy_source") or ""),
                              "chosen_offer": str((done_info.get("starter") or {}).get("chosen_offer") or ""),
                              "source": str(done_info.get("source") or "")})
                act = growth_service.maybe_activate(visitor, conversation_id)
                if act:
                    yield _sse("growth", {"activated": True, "activated_by": act.get("activated_by")})
            except Exception:
                pass
        # 每条回复完成后：后台异步 LLM 质检，不阻塞用户；不通过自动写入 badcase
        if done_info and done_info.get("message_id") is not None:
            try:
                saved = store.latest_assistant_message(conversation_id) or {}
                # 质检带上当前轮之前最近 1-2 轮对话：只看最后一句容易把“承接上文的追问”误判为切题。
                history_text = ""
                try:
                    _hist = store.load_history(conversation_id, days=30, limit=8) or []
                    if _hist and _hist[-1].get("role") == "assistant":
                        _hist = _hist[:-1]          # 本轮助手回复
                    if _hist and _hist[-1].get("role") == "user":
                        _hist = _hist[:-1]          # 本轮用户提问
                    _prev = _hist[-4:]              # 最近 2 轮（user+assistant）
                    history_text = "\n".join(
                        ("用户" if m.get("role") == "user" else "助手") + "：" + str(m.get("content") or "")[:260]
                        for m in _prev if m.get("content"))
                except Exception:
                    history_text = ""
                reply_review.schedule_review(
                    llm, conversation_id=conversation_id,
                    message_id=int(done_info["message_id"]),
                    question=body.message, answer=saved.get("content") or "",
                    route=str(done_info.get("route") or ""),
                    intent_code=str(done_info.get("intent") or ""),
                    cards=card_names, history=history_text)
            except Exception:
                pass
        yield _sse("end", {})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
