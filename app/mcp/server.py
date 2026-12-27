# -*- coding: utf-8 -*-
"""MCP Server（stdio JSON-RPC 2.0）。

把室内导航 + 停车缴费/支付以 MCP 工具形式暴露，供任意 MCP 客户端调用。

用法（直接运行）：
    python -m app.mcp.server

也常作为子进程被 MCP 客户端拉起（见 app/mcp/client.py）。

传输：stdin/stdout，每行一个 JSON-RPC 消息。
支持方法：initialize / notifications/initialized / ping / tools/list / tools/call。
"""

from __future__ import annotations

import json
import sys

from .toolspec import TOOLS, call_tool

SERVER_INFO = {"name": "wanxiang-external", "version": "0.1.0"}
PROTOCOL_VERSION = "2024-11-05"


def _rpc_error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(message: dict) -> dict | None:
    """处理单条 JSON-RPC 消息，返回要回写给客户端的响应（通知类返回 None）。"""
    method = message.get("method")
    mid = message.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": mid,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            result = call_tool(name, args)
        except ValueError as exc:
            return _tool_result(mid, f"参数不合法：{exc}", is_error=True)
        except Exception as exc:  # 任何内部异常都不让进程崩溃
            return _tool_result(mid, f"工具执行异常：{type(exc).__name__}: {exc}", is_error=True)
        return _tool_result(mid, json.dumps(result, ensure_ascii=False),
                            is_error=not bool(result.get("ok", False)))

    return _rpc_error(mid, -32601, f"方法未实现：{method}")


def _tool_result(mid, text: str, is_error: bool = False) -> dict:
    return {
        "jsonrpc": "2.0", "id": mid,
        "result": {
            "content": [{"type": "text", "text": text}],
            "isError": is_error,
        },
    }


def serve(inp=None, out=None) -> None:
    """stdio 主循环：逐行读 JSON-RPC 请求，逐行写回响应。"""
    inp = inp or sys.stdin
    out = out or sys.stdout
    # Windows 下子进程 stdout/stdin 默认按本地编码（GBK）读写，这里强制 UTF-8，
    # 避免客户端按 UTF-8 解码时出现乱码/超时。
    for _s in (inp, out):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle(msg)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()


if __name__ == "__main__":
    serve()
