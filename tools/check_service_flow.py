# -*- coding: utf-8 -*-
"""验证预约 / 开票的三条出口：追问、表单、无入口说明。"""

import json

import httpx

QS = ["我想预约", "帮我预约山缓缓", "帮我预约玲婧胡同", "开发票"]


def ask(c, q, cid):
    text, forms = "", []
    with c.stream("POST", "/chat", json={"message": q, "conversation_id": cid}) as r:
        cur = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                cur = line[7:].strip()
            elif line.startswith("data: "):
                o = json.loads(line[6:])
                if cur == "delta":
                    text += o["text"]
                elif cur == "form":
                    forms.append(o)
    return text, forms


def main() -> None:
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=120) as c:
        for i, q in enumerate(QS):
            t, f = ask(c, q, f"sf-{i}")
            print(f"{q:<14} 表单={len(f)} | {t[:60]}")
            if f:
                labels = [x["label"] for x in f[0]["fields"]]
                print(f"   门店={f[0]['store']} 字段={labels}")


if __name__ == "__main__":
    main()
