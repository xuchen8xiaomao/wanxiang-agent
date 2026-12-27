# -*- coding: utf-8 -*-
"""系统身份闸门（最外层）。

三层信任模型：
    1. demo 模式   —— 只读演示，免鉴权（无真实数据、写接口一律拒）。
    2. 本机回环    —— 自动注入「本机管理员」，用于本地开发，无需口令。
    3. 非本机      —— 用访问口令登录（WX_ACCESS_TOKEN），登录后发会话 Cookie。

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
    """全系统最外层闸门：未认证 → 401/跳登录；已认证 → 所有功能可用。"""
    path = request.url.path

    # 登录页与登录/登出接口本身必须放行
    if path in ("/login", "/login/", "/api/admin/login", "/api/admin/logout"):
        return await call_next(request)

    identity = resolve_identity(request)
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
