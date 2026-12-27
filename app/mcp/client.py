# -*- coding: utf-8 -*-
"""MCP Client（stdio JSON-RPC 2.0）。

让万象智能体作为**客户端**去调用外部 MCP 服务：

    from app.mcp.client import McpClient
    c = McpClient.spawn(["python", "-m", "app.mcp.server"])
    for t in c.list_tools():
        print(t["name"])
    r = c.call_tool("navigation_route", {"target_code": "S001", "target_floor": -1})
    c.close()

传输：stdin/stdout，每行一个 JSON-RPC 消息；自动完成 initialize 握手。
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from queue import Empty, Queue

PROTOCOL_VERSION = "2024-11-05"


class McpClient:
    """一个 stdio MCP 服务的客户端连接。"""

    def __init__(self, proc, timeout: float = 30.0):
        self.proc = proc
        self.timeout = timeout
        self._id = 0
        self._pending: dict[int, Queue] = {}
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    @classmethod
    def spawn(cls, command: list[str], cwd=None, timeout: float = 30.0) -> "McpClient":
        """以子进程方式启动一个 MCP 服务并完成 initialize。command 如 ["python","-m","app.mcp.server"]。"""
        proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            bufsize=1, cwd=cwd,
        )
        client = cls(proc, timeout=timeout)
        client.initialize()
        return client

    def _read_loop(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            mid = msg.get("id")
            if mid is not None:
                with self._lock:
                    q = self._pending.get(mid)
                if q is not None:
                    q.put(msg)

    def _request(self, method: str, params: dict | None = None):
        with self._lock:
            self._id += 1
            mid = self._id
            q: Queue = Queue()
            self._pending[mid] = q
        payload = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except Exception as exc:
            self._pending.pop(mid, None)
            raise RuntimeError(f"MCP 写入失败：{exc}")
        try:
            msg = q.get(timeout=self.timeout)
        except Empty:
            self._pending.pop(mid, None)
            raise TimeoutError(f"MCP 请求超时：{method}")
        with self._lock:
            self._pending.pop(mid, None)
        if "error" in msg:
            raise RuntimeError(f"MCP 错误：{msg['error']}")
        return msg.get("result")

    def initialize(self) -> dict:
        return self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "wanxiang-agent", "version": "0.1.0"},
        })

    def list_tools(self) -> list[dict]:
        res = self._request("tools/list") or {}
        return list(res.get("tools") or [])

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        res = self._request("tools/call", {"name": name, "arguments": arguments or {}}) or {}
        text = "".join(
            item.get("text", "") for item in res.get("content", [])
            if isinstance(item, dict) and item.get("type") == "text"
        )
        return {"ok": not bool(res.get("isError", False)), "text": text, "raw": res}

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
        except Exception:
            pass


def _main(argv: list[str]) -> int:
    """CLI：python -m app.mcp.client <server_cmd...> list | call <tool> [json_args]"""
    if len(argv) < 3:
        print("用法：python -m app.mcp.client <server_cmd...> list")
        print("      python -m app.mcp.client <server_cmd...> call <tool> [json_args]")
        return 2
    sep = argv.index("list") if "list" in argv else (argv.index("call") if "call" in argv else -1)
    if sep < 0:
        print("第二个动作必须是 list 或 call")
        return 2
    command = argv[:sep]
    action = argv[sep]
    client = McpClient.spawn(command)
    try:
        if action == "list":
            for t in client.list_tools():
                print(f"- {t.get('name')}: {t.get('description', '')[:80]}")
        else:
            tool = argv[sep + 1]
            args = json.loads(argv[sep + 2]) if len(argv) > sep + 2 else {}
            result = client.call_tool(tool, args)
            print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
