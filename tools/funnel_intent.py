# -*- coding: utf-8 -*-
"""意图识别漏斗：每一层进了多少题、每层准确率多少。

三层（当前实现只有前两层，第三层"升级大模型"还没接）：
    ① 规则命中    —— 正则命中，分数恒 1.0
    ② 语义接受    —— bge-m3 相似度 ≥ 阈值
    ③ 低分待升级  —— 低于阈值，目前直接走通用兜底（本应升级大模型）

输出的准确率口径：
    单意图题：主意图 == 期望
    复合题：期望的全部意图都在多标签结果里（覆盖）

用法：
    python -m tools.funnel_intent [xlsx路径]
"""

from __future__ import annotations

import pathlib
import sys
from collections import Counter, defaultdict

from openpyxl import load_workbook

from app.adapters.embed import build_embedder
from app.config import settings
from app.core.intent import CN2CODE, recognize

DEFAULT = pathlib.Path(__file__).resolve().parent.parent / "data" / "意图识别测评集_300_v2.xlsx"


def main() -> None:
    xlsx = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    emb = build_embedder(settings)
    th = settings.intent_threshold

    ws = load_workbook(xlsx)["测评集"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))

    buckets: dict[str, list[dict]] = {"规则命中": [], "语义接受": [], "低分待升级": []}
    for r in rows:
        q, main, allc, multi = r[1], r[4], r[5], (r[6] == "是")
        d = recognize(q, emb, th)
        exp = [CN2CODE[p] for p in str(allc or main).replace(" ", "").split("+")
               if p in CN2CODE]
        if not exp:
            continue
        preds = [p.intent for p in d.intents]

        if d.primary.source == "rule":
            stage = "规则命中"
        elif d.primary.source == "semantic":
            stage = "语义接受"
        else:
            stage = "低分待升级"

        ok = (all(e in preds for e in exp) if multi else d.primary.intent == exp[0])
        buckets[stage].append({"q": q, "exp": exp, "pred": d.primary.intent,
                               "preds": preds, "ok": ok, "multi": multi,
                               "score": d.primary.score,
                               "need_esc": d.need_escalate})

    total = sum(len(v) for v in buckets.values())
    print(f"数据：{xlsx.name}   阈值 = {th}   共 {total} 条\n")
    print("| 阶段 | 条数 | 占比 | 准确率 | 其中单意图 | 其中复合 |")
    print("|---|---|---|---|---|---|")
    for stage in ["规则命中", "语义接受", "低分待升级"]:
        items = buckets[stage]
        if not items:
            continue
        ok = sum(i["ok"] for i in items)
        single = [i for i in items if not i["multi"]]
        multi = [i for i in items if i["multi"]]
        s_ok = f"{sum(i['ok'] for i in single)}/{len(single)}" if single else "—"
        m_ok = f"{sum(i['ok'] for i in multi)}/{len(multi)}" if multi else "—"
        print(f"| {stage} | {len(items)} | {len(items)/total:.0%} | "
              f"**{ok/len(items):.0%}** | {s_ok} | {m_ok} |")

    all_ok = sum(1 for v in buckets.values() for i in v if i["ok"])
    print(f"\n整体：{all_ok}/{total} = {all_ok/total:.1%}")
    print(f"其中需要升级大模型（低分）但当前直接兜底：{len(buckets['低分待升级'])} 条"
          f"（占 {len(buckets['低分待升级'])/total:.0%}）")

    # 低分里最高分的分布，说明"差多少能救回来"
    low = buckets["低分待升级"]
    if low:
        scores = sorted(i["score"] for i in low)
        print(f"低分题分数区间 {scores[0]:.2f}~{scores[-1]:.2f}，"
              f"中位数 {scores[len(scores)//2]:.2f}")

    # 各意图在规则层的覆盖情况
    print("\n各意图（主意图）在规则层的命中率：")
    by_intent = defaultdict(lambda: [0, 0])
    for stage, items in buckets.items():
        for i in items:
            key = i["exp"][0]
            by_intent[key][1] += 1
            if stage == "规则命中":
                by_intent[key][0] += 1
    for k, (hit, n) in sorted(by_intent.items(), key=lambda x: -x[1][1]):
        print(f"  {k:<14} 规则命中 {hit:>2}/{n:<3} {hit/n:>4.0%}")


if __name__ == "__main__":
    main()
