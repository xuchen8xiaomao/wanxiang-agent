# -*- coding: utf-8 -*-
"""命令行冒烟测试：不启服务，直接跑 pipeline，看完整轨迹。

用法：python -m app.smoke "3楼有什么适合带娃的餐厅"
"""
from __future__ import annotations

import asyncio
import sys

from .config import settings
from app.adapters.embed import build_embedder
from app.adapters.llm import build_llm
from .pipeline import Ctx, respond
from app.data.store import build_store

QUESTIONS = [
    "3楼有什么适合带娃的餐厅",
    "蜀大侠在哪",
    "我的停车费多少",
    "跨天停车怎么计费",
    "母婴室在哪",
    "我要投诉你们服务态度差",
    "你好",
    "有卖法拉利的吗",
]


async def run_one(ctx, llm, q: str) -> None:
    print("\n" + "=" * 68)
    print(f"用户：{q}")
    print("-" * 68)
    text = ""
    async for ev in respond(ctx, q, f"smoke-{abs(hash(q)) % 100000}", llm):
        kind, data = ev["event"], ev["data"]
        if kind == "trace":
            print(f"  [{data['ms']:>7.1f}ms] {data['step']}")
        elif kind == "cards":
            for c in data["cards"]:
                floor = f"{c['floor']}楼" if c.get("floor") else "—"
                print(f"  [卡片] {c['name']} | {floor} | {c['category']} | {' '.join(c['tags'])}")
        elif kind == "action":
            print(f"  🔘 按钮：{data['label']}")
        elif kind == "delta":
            text += data["text"]
        elif kind == "done":
            print(f"  ⏱  总计 {data['total_ms']}ms   链路 {data['route']}   意图 {data['intent']}")
    print(f"  回答：{text}")


async def main() -> None:
    cfg = settings
    from app.adapters.embed_cache import wrap
    embedder = wrap(build_embedder(cfg))
    store = build_store(cfg, embedder)
    llm = build_llm(cfg)
    ctx = Ctx(cfg=cfg, store=store, embedder=embedder, mall=store.mall_info())
    print(f"配置：{cfg.describe()}")
    print(f"数据：{store.stats()}")

    questions = sys.argv[1:] or QUESTIONS
    for q in questions:
        await run_one(ctx, llm, q)


if __name__ == "__main__":
    asyncio.run(main())
