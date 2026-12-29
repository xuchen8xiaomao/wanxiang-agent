# -*- coding: utf-8 -*-
"""系统身份闸门（最外层）。

信任模型：
    1. demo 模式   —— 只读演示，免鉴权（无真实数据、写接口一律拒）。
    2. 本机回环    —— 自动注入「本机管理员」，用于本地开发，无需口令。
    3. 公网演示（WX_PUBLIC_EXPERIENCE 默认 full，整站是 demo 时免密）：
       · full —— 未登录访客获得「公开演示管理员」（role=admin、all_permissions=true），
         可直接访问 C 端、管理后台、运营看板、知识库、测试面板及全部演示接口；
       · c_end —— 收紧为仅 C 端免密：未登录只拿到低权限「公开体验访客」，
         仅能访问 C 端体验页和 C 端必需接口（见 PUBLIC_*_PATHS），后台仍要口令；
       · 0/closed —— 关闭公网免密，恢复全站口令门禁。
    4. 非本机管理员 —— 用访问口令登录（WX_ACCESS_TOKEN），登录后发会话 Cookie（可选，
       免密演示期间仍保留口令登录入口）。以后恢复正式环境时应设 WX_PUBLIC_EXPERIENCE=0。

为什么放在最外层：
    身份只在这里判定一次，并且**默认拒绝**。所有页面、静态内容、对话 SSE、
    图片和 API 都先经过这个中间件。业务模块里不再各自判断身份。

以后要接真实统一登录（SSO / 网关口令等），只需要替换 `resolve_identity()`：
返回值仍是 {id, username, display_name, role, local}，下游无需改动。
"""

from __future__ import annotations

import secrets

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import settings

# 回环地址 / 测试客户端：只在本机运行环境使用
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

LOCAL_ADMIN = {
    "id": "local-admin",
    "username": "local-admin",
    "display_name": "本机管理员",
    "role": "admin",
    "local": True,
    "all_permissions": True,
}

REMOTE_ADMIN = {
    "id": "remote-admin",
    "username": "remote-admin",
    "display_name": "访问管理员",
    "role": "admin",
    "local": False,
    "all_permissions": True,
}

# 整站公开演示（WX_PUBLIC_EXPERIENCE=full，默认）：未登录访客直接以演示管理员身份使用整个 demo。
# 仅用于演示环境，所有数据/密钥/后台均视为可公开；正式环境务必设 WX_PUBLIC_EXPERIENCE=0。
PUBLIC_DEMO_ADMIN = {
    "id": "public-demo-admin",
    "username": "public-demo-admin",
    "display_name": "公开演示访客",
    "role": "admin",
    "local": False,
    "all_permissions": True,
    "public": True,
}

# 仅 C 端免密模式（WX_PUBLIC_EXPERIENCE=c_end）的访客：低权限、不可进入任何管理端。
PUBLIC_GUEST = {
    "id": "public-guest",
    "username": "public-guest",
    "display_name": "公开体验访客",
    "role": "guest",
    "local": False,
    "all_permissions": False,
    "public": True,
}

# 未登录访客白名单：必须与 web/index.html（C 端页面）实际调用的接口一一对应。
# 只放 C 端体验必需接口；任何 admin/ops/kb/badcase/testing/prompt/data/docs 等都不在其中。
PUBLIC_GET_PATHS = frozenset({
    "/",                          # C 端对话体验页（公开入口）
    "/health",                    # 页面右下角连接状态
    "/api/faq/quicks",            # 首页默认问题
    "/api/growth/bootstrap",      # 首次/回访欢迎引导
    "/api/history",               # 恢复自己的会话历史（随机 UUID）
})
PUBLIC_POST_PATHS = frozenset({
    "/chat",                      # 对话 SSE
    "/api/login",                 # 模拟会员/游客身份切换（演示数据）
    "/api/session/new",
    "/api/session/end",
    "/api/member/bind_plate",     # 对话内绑定车牌（演示实现）
    "/api/feedback",
    "/api/service/submit",        # 对话内预约/开票等表单（演示实现）
    "/api/growth/event",          # 前端白名单行为埋点
})


def is_public_request(method: str, path: str) -> bool:
    """未登录访客是否可访问该路径（严格方法+路径白名单，不做前缀放行）。"""
    method = (method or "").upper()
    if method in ("GET", "HEAD"):
        return path in PUBLIC_GET_PATHS
    if method == "POST":
        return path in PUBLIC_POST_PATHS
    return False

COOKIE_NAME = "wx_admin_session"

# 内存会话（单进程；重启需重新登录）
_SESSIONS: set[str] = set()


def _client_host(request: Request) -> str:
    client = getattr(request, "client", None)
    host = getattr(client, "host", "") or ""
    return host.strip().lower()


def is_local_request(request: Request) -> bool:
    """判断请求是否来自本机回环地址。"""
    return _client_host(request) in LOCAL_HOSTS


def verify_access_token(token: str) -> bool:
    if not settings.access_token:
        return False
    return secrets.compare_digest(token, settings.access_token)


def create_session() -> str:
    token = secrets.token_urlsafe(32)
    _SESSIONS.add(token)
    return token


def has_session(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME)
    return bool(token and token in _SESSIONS)


def revoke_session(request: Request) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        _SESSIONS.discard(token)


def resolve_identity(request: Request) -> dict | None:
    """解析当前系统身份。唯一身份来源，未来接 SSO 只改这里。"""
    if settings.mode != "prod":
        return dict(REMOTE_ADMIN)          # demo 只读，免鉴权
    if settings.local_admin and is_local_request(request):
        return dict(LOCAL_ADMIN)           # 本机开发
    if has_session(request):
        return dict(REMOTE_ADMIN)          # 非本机口令登录
    return None


def current_identity(request: Request | None) -> dict | None:
    """取中间件已注入的身份（供业务模块记录操作人等只读用途）。"""
    if request is None:
        return None
    ident = getattr(getattr(request, "state", None), "identity", None)
    if ident:
        return ident
    return resolve_identity(request)


async def auth_middleware(request: Request, call_next):
    """全系统最外层闸门：管理员/本机 → 全部；full 公开演示 → 整站演示管理员；
    c_end 仅 C 端模式 → 仅白名单页/接口；closed → 全部需口令登录。"""
    path = request.url.path

    # 登录页与登录/登出接口本身必须放行
    if path in ("/login", "/login/", "/api/admin/login", "/api/admin/logout"):
        return await call_next(request)

    identity = resolve_identity(request)
    if not identity and settings.public_experience:
        scope = getattr(settings, "public_experience_scope", "full")
        if scope == "full":
            # 演示环境整站免密：匿名访客直接获得管理员权限（含所有演示写接口/后台数据）
            identity = dict(PUBLIC_DEMO_ADMIN)
        elif is_public_request(request.method, path):
            # 仅 C 端模式：低权限访客；后台页面与未在白名单内的 API 仍走下方拒绝分支
            identity = dict(PUBLIC_GUEST)
    if not identity:
        # 页面跳登录；API/SSE/图片统一 401
        if request.method == "GET" and not path.startswith("/api/"):
            from urllib.parse import quote

            return RedirectResponse(f"/login?next={quote(path)}", status_code=302)
        return JSONResponse(
            {"ok": False, "message": "未登录或无权访问：请输入访问口令"},
            status_code=401,
            headers={"Cache-Control": "no-store"},
        )

    request.state.identity = identity
    response = await call_next(request)
    # 所有响应都不走浏览器/代理缓存，避免旧页面/旧 iframe 残留
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    if "text/html" in response.headers.get("content-type", ""):
        response.headers["Clear-Site-Data"] = '"cache"'
    return response
