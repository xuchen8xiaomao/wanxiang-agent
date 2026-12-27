# -*- coding: utf-8 -*-
"""检查闲聊兜底率：确认模型带思维链时 token 预算是否够用。"""

import asyncio

from app.adapters.llm import build_llm
from app.config import settings
from app.router import chitchat

QS = ["帮我写一首诗", "明天天气如何", "给我讲个笑话", "今天几号",
      "北京到上海多远", "世界首富是谁", "怎么减肥最快", "美国总统是谁"]


async def main() -> None:
    llm = build_llm(settings)
    fb = 0
    for q in QS:
        r = await chitchat.reply(llm, q)
        hit = r == chitchat.FALLBACK
        fb += hit
        flag = "[兜底]" if hit else "      "
        print(f"  {flag} {q:<12} {r[:42]}")
    print(f"\n兜底率 {fb}/{len(QS)}")


if __name__ == "__main__":
    asyncio.run(main())
