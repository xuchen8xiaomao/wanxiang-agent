# -*- coding: utf-8 -*-
"""评测脚本：跑评测集，出四个数字。

    python -m tools.eval              # 全量
    python -m tools.eval --show-fail  # 只列失败样本
    python -m tools.eval -v           # 每条都打印

指标口径（对应文档 4.3 验收要求）：
  路由准确率   预测链路是否落在允许集合内（route / route_any）
  意图准确率   预测意图是否一致（intent 为 null 的超纲样本不计入）
  兜底正确率   该拒答的有没有拒答（expect=refuse 的样本）
  内容命中率   回答里是否出现必含关键词（must_contain）
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path

from app.config import settings
from app.adapters.embed import build_embedder
from app.adapters.llm import build_llm
from app.pipeline import Ctx, respond
from app.data.store import build_store

EVAL_FILE = Path(__file__).resolve().parent.parent / "data" / "eval.jsonl"


def load_cases() -> list[dict]:
    lines = EVAL_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def run_case(ctx, llm, case: dict) -> dict:
    route = intent = None
    answer = ""
    has_cards = False
    total_ms = 0.0
    ttft_ms = None                      # 首 token：从发起请求到第一个 delta 文本

    t0 = time.perf_counter()
    async for ev in respond(ctx, case["q"], f"eval-{case['id']}", llm):
        if ev["event"] == "cards":
            has_cards = True
        elif ev["event"] == "delta":
            if ttft_ms is None:
                ttft_ms = (time.perf_counter() - t0) * 1000
            answer += ev["data"]["text"]
        elif ev["event"] == "done":
            route = ev["data"]["route"]
            intent = ev["data"]["intent"]
            total_ms = ev["data"]["total_ms"]

    allowed_routes = case.get("route_any") or ([case["route"]] if case.get("route") else [])
    route_ok = (not allowed_routes) or (route in allowed_routes)

    intent_ok = None
    if case.get("intent"):
        intent_ok = intent == case["intent"]

    expect = case.get("expect")
    if expect == "refuse":
        # 合理拒答 = 没有卡片，且满足以下任一：
        #   · 走了闲聊收尾（chitchat）
        #   · 走了安全提醒（guard_*）
        #   · 回答里是兜底/告知类说法（不是编一个答案）
        refused = (not has_cards) and (
            intent in ("chitchat",)
            or str(intent).startswith("guard_")
            or any(k in answer for k in ("没查到", "没有查到", "抱歉", "不清楚", "闭店", "没有可展示"))
        )
        content_ok = refused
    elif expect == "cards":
        content_ok = has_cards
    elif expect == "bind_plate":
        content_ok = (not has_cards) and "车牌" in answer
    elif expect == "greeting":
        content_ok = "您好" in answer or "你好" in answer
    elif expect == "complaint":
        content_ok = "抱歉" in answer or "服务台" in answer
    else:  # answer
        content_ok = bool(answer.strip())

    must = case.get("must_contain") or []
    if must and content_ok:
        content_ok = any(m in answer for m in must)

    return {
        "id": case["id"], "q": case["q"], "route": route, "intent": intent,
        "route_ok": route_ok, "intent_ok": intent_ok, "content_ok": content_ok,
        "ms": total_ms, "ttft_ms": ttft_ms, "answer": answer,
    }


async def main() -> None:
    show_fail = "--show-fail" in sys.argv
    verbose = "-v" in sys.argv

    cfg = settings
    embedder = build_embedder(cfg)
    store = build_store(cfg, embedder)
    llm = build_llm(cfg)
    ctx = Ctx(cfg=cfg, store=store, embedder=embedder, mall=store.mall_info())

    cases = load_cases()
    print(f"评测集 {len(cases)} 条   配置 {cfg.describe()}\n")

    results = []
    for c in cases:
        r = await run_case(ctx, llm, c)
        results.append(r)
        if verbose:
            mark = "OK " if (r["route_ok"] and r["content_ok"]) else "FAIL"
            print(f"  [{mark}] {c['id']} {c['q'][:22]:<24} route={r['route']} "
                  f"intent={r['intent']}  {r['ms']:.0f}ms")

    # ---- 汇总 --------------------------------------------------------
    route_total = len(results)
    route_hit = sum(r["route_ok"] for r in results)

    intent_rows = [r for r, c in zip(results, cases) if c.get("intent")]
    intent_hit = sum(1 for r in intent_rows if r["intent_ok"])

    refuse_cases = [c for c in cases if c.get("expect") == "refuse"]
    refuse_rows = [r for r, c in zip(results, cases) if c.get("expect") == "refuse"]
    refuse_hit = sum(1 for r in refuse_rows if r["content_ok"])

    content_hit = sum(1 for r in results if r["content_ok"])

    ms = sorted(r["ms"] for r in results)
    ttft = sorted(r["ttft_ms"] for r in results if r["ttft_ms"] is not None)

    def pct(a: int, b: int) -> str:
        return f"{a / b * 100:5.1f}%" if b else "  n/a"

    print("\n" + "=" * 56)
    print(f"路由准确率   {pct(route_hit, route_total):>7}   ({route_hit}/{route_total})")
    print(f"意图准确率   {pct(intent_hit, len(intent_rows)):>7}   ({intent_hit}/{len(intent_rows)})")
    print(f"兜底正确率   {pct(refuse_hit, len(refuse_cases)):>7}   ({refuse_hit}/{len(refuse_cases)})")
    print(f"内容命中率   {pct(content_hit, len(results)):>7}   ({content_hit}/{len(results)})")
    print("-" * 56)
    print(f"总耗时      平均 {sum(ms) / len(ms):.0f}ms   P50 {ms[len(ms) // 2]:.0f}ms   "
          f"P95 {ms[int(len(ms) * 0.95) - 1]:.0f}ms   最大 {ms[-1]:.0f}ms")
    if ttft:
        print(f"首token输出 平均 {sum(ttft) / len(ttft):.0f}ms   P50 {ttft[len(ttft) // 2]:.0f}ms   "
              f"P95 {ttft[int(len(ttft) * 0.95) - 1]:.0f}ms   最大 {ttft[-1]:.0f}ms")
    print("=" * 56)

    route_dist = Counter(r["route"] for r in results)
    print("预测链路分布：" + "  ".join(f"{k}={v}" for k, v in sorted(route_dist.items())))

    fails = [r for r in results if not (r["route_ok"] and r["content_ok"])]
    if fails:
        print(f"\n失败样本 {len(fails)} 条：")
        for r in fails[:20]:
            print(f"  {r['id']} {r['q'][:24]:<26} route={r['route']:<2} "
                  f"intent={str(r['intent']):<14} 回答={r['answer'][:34]}")
        if len(fails) > 20:
            print(f"  …… 还有 {len(fails) - 20} 条")
    elif not show_fail:
        print("\n没有失败样本")


if __name__ == "__main__":
    asyncio.run(main())
