# -*- coding: utf-8 -*-
"""多轮上下文测试：验证指代补全、槽位继承、滚动摘要压缩。

用法：
    python -m tools.test_multi_turn            # 跑默认脚本（12 轮）
    python -m tools.test_multi_turn --short    # 只跑前 5 轮

每次用新的 conversation_id，避免污染历史。
"""

from __future__ import annotations

import asyncio
import sys
import uuid

from app.config import settings
from app.adapters.embed import build_embedder
from app.adapters.llm import build_llm
from app.pipeline import Ctx, respond
from app.data.store import build_store

DIALOG = [
    "3楼有什么火锅",
    "那它几点关门",          # 指代：它 → 上轮门店
    "有适合带娃的吗",        # 槽位继承：楼层应沿用 3
    "停车怎么收费",
    "会员积分会过期吗",
    "黑金卡有什么权益",
    "那亲情卡怎么绑定",      # 指代 + 新意图
    "有 wifi 吗",
    "商场有几个门",
    "母婴室在哪",
    "有充电宝吗",
    "网约车在哪上车",        # 第 12 轮，应触发压缩
]


async def main() -> None:
    short = "--short" in sys.argv
    cfg = settings
    embedder = build_embedder(cfg)
    store = build_store(cfg, embedder)
    llm = build_llm(cfg)
    ctx = Ctx(cfg=cfg, store=store, embedder=embedder, mall=store.mall_info())

    conv = f"multiturn-{uuid.uuid4().hex[:8]}"
    print(f"会话：{conv}    模型：{cfg.llm_backend}    配置：{cfg.describe()}\n")

    for i, q in enumerate(DIALOG[:5] if short else DIALOG, start=1):
        print(f"── 第 {i} 轮 ─────────────────────────────")
        print(f"用户：{q}")
        text = ""
        notes = []
        async for ev in respond(ctx, q, conv, llm):
            if ev["event"] == "trace":
                step = ev["data"]["step"]
                if any(k in step for k in ("追问补全", "槽位继承", "会话状态", "压缩", "注入历史", "实体直连")):
                    notes.append(step)
            elif ev["event"] == "delta":
                text += ev["data"]["text"]
        for n in notes:
            print(f"  ↳ {n}")
        print(f"回答：{text[:110]}{'…' if len(text) > 110 else ''}\n")

    state = store.get_state(conv)
    print("最终会话状态：")
    for k in ("turn_count", "compressed_turns", "last_intent", "last_floor",
              "last_category", "last_stores"):
        print(f"  {k}: {state.get(k)}")
    summary = state.get("summary") or ""
    print(f"  summary({len(summary)} 字): {summary[:160]}")


if __name__ == "__main__":
    asyncio.run(main())
