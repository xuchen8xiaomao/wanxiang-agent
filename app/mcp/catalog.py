# -*- coding: utf-8 -*-
"""把配置的外部 MCP 服务接入万象智能体（MCP Client 集成）。

配置（环境变量 WX_MCP_SERVERS，JSON 数组，每个元素含 command）：
    [{"name": "本地导航缴费", "command": ["python", "-m", "app.mcp.server"]}]

未配置时返回空，不影响启动。工具清单带缓存；call 时按需拉起子进程调用。
"""

from __future__ import annotations

import json
import os
import time

from .client import McpClient

_CACHE: dict = {"ts": 0.0, "tools": []}
_CACHE_TTL = 30.0


def configured_servers() -> list[dict]:
    raw = os.getenv("WX_MCP_SERVERS", "")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    return [s for s in data if isinstance(s, dict) and s.get("command")]


def load_external_tools(force: bool = False) -> list[dict]:
    """列出所有已配置 MCP 服务提供的工具（带缓存，失败的服务静默跳过）。"""
    now = time.time()
    if not force and _CACHE["tools"] and now - _CACHE["ts"] < _CACHE_TTL:
        return list(_CACHE["tools"])
    tools: list[dict] = []
    for srv in configured_servers():
        try:
            client = McpClient.spawn(srv["command"])
            try:
                for t in client.list_tools():
                    d = dict(t)
                    d["_server"] = srv.get("name") or " ".join(srv["command"])
                    tools.append(d)
            finally:
                client.close()
        except Exception:
            continue
    _CACHE.update(ts=now, tools=tools)
    return list(tools)


def call_external_tool(name: str, arguments: dict | None = None) -> dict:
    """在已配置的 MCP 服务里查找并调用名为 name 的工具。"""
    for srv in configured_servers():
        try:
            client = McpClient.spawn(srv["command"])
            try:
                names = {t.get("name") for t in client.list_tools()}
                if name in names:
                    return client.call_tool(name, arguments)
            finally:
                client.close()
        except Exception:
            continue
    return {"ok": False, "error": f"未在任何已配置 MCP 服务中找到工具 {name}"}
