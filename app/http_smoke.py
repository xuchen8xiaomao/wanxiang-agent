# -*- coding: utf-8 -*-
"""HTTP 冒烟测试：验证服务、页面、SSE 流式接口都正常。

用法（先启动服务）：
    python -m app.http_smoke http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


def main() -> None:
    with httpx.Client(base_url=BASE, timeout=30.0) as c:
        r = c.get("/health")
        print(f"GET /health  {r.status_code}  {json.dumps(r.json(), ensure_ascii=False)}")

        r = c.get("/")
        print(f"GET /        {r.status_code}  html {len(r.text)} 字节  "
              f"含'执行轨迹'={'执行轨迹' in r.text}")

        for q in ["3楼有什么适合带娃的餐厅", "有卖法拉利的吗"]:
            print(f"\nPOST /chat  「{q}」")
            events: list[str] = []
            with c.stream("POST", "/chat", json={"message": q}) as resp:
                print(f"  status={resp.status_code} "
                      f"content-type={resp.headers.get('content-type')}")
                for line in resp.iter_lines():
                    if line.startswith("event: "):
                        events.append(line[7:])
            print(f"  事件序列：{' → '.join(dict.fromkeys(events))}")
            print(f"  事件总数：{len(events)}")


if __name__ == "__main__":
    main()
