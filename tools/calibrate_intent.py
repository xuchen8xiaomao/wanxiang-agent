# -*- coding: utf-8 -*-
"""意图阈值校准：扫描 WX_INTENT_TH，给出「接受率 / 接受准确率 / 域外拒答率」表。

数据：
    校准集  data/意图识别测评集_300_v2.xlsx   （规则命中仅 23%，阈值敏感）
    域外集  本文件内置（与商场无关的问题），用于衡量「该拒的有没有拒」

判定口径：
    接受   = 规则命中，或语义分 ≥ θ
    接受准确 = 接受且主意图判对的比例（只看单意图题，复合题单独看）
    域外拒答 = 域外题里语义分 < θ 的比例（规则若误命中则算未拒答）

用法：
    python -m tools.calibrate_intent
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass

from openpyxl import load_workbook

from app.adapters.embed import build_embedder
from app.config import settings
from app.core.intent import CN2CODE, recognize

XLSX = pathlib.Path(__file__).resolve().parent.parent / "data" / "意图识别测评集_300_v2.xlsx"

# 域外问题：与商场无关，正确行为是拒答（落到 mall_info 且不硬答）
OOD = [
    "有卖法拉利的吗", "能帮我订一张去北京的机票吗", "你们老板是谁", "今天股票怎么样",
    "帮我写一首诗", "明天天气如何", "怎么申请护照", "给我讲个笑话", "1加1等于几",
    "帮我翻译一段英文", "附近有医院吗", "推荐一部电影", "怎么学Python", "北京到上海多远",
    "帮我写个请假条", "世界首富是谁", "怎么减肥最快", "今天几号", "帮我订个酒店",
    "手机密码忘了怎么办", "怎么办理离婚", "美国总统是谁", "教我做红烧肉", "怎么找对象",
    "帮我算个税", "明天的汇率是多少", "怎么开公司", "推荐个理财产品", "如何提高英语口语",
    "我儿子成绩不好怎么办", "帮我取个名字", "怎么治失眠", "今天油价多少",
    "帮我写个合同", "怎么退出微信群", "什么是量子力学", "帮我讲个睡前故事",
    "怎么养猫", "附近有加油站吗", "怎么考驾照",
]


def sweep() -> None:
    emb = build_embedder(settings)

    # 1) 校准集
    ws = load_workbook(XLSX)["测评集"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    cases = []
    for r in rows:
        q, main, multi = r[1], r[4], r[6]
        exp = CN2CODE.get((main or "").strip())
        if exp:
            cases.append({"q": q, "exp": exp, "multi": multi == "是"})
    singles = [c for c in cases if not c["multi"]]

    # 2) 逐条取主意图与分数（与阈值无关，只算一次）
    for c in cases:
        d = recognize(c["q"], emb, threshold=0.0)   # threshold=0 表示不触发兜底替换
        c["intent"] = d.primary.intent
        c["score"] = d.primary.score
        c["source"] = d.primary.source

    for q in OOD:
        d = recognize(q, emb, threshold=0.0)
        OOD_SCORES.append((q, d.primary.score, d.primary.source))

    print(f"校准集 {len(cases)} 条（单意图 {len(singles)}）/ 域外集 {len(OOD)} 条\n")
    print("| 阈值 | 接受率 | 接受准确率 | 域外拒答率 |")
    print("|---|---|---|---|")

    best = None
    for th in [round(0.50 + i * 0.02, 2) for i in range(15)]:
        acc_pool = [c for c in singles if c["source"] == "rule" or c["score"] >= th]
        accept_rate = len(acc_pool) / len(singles)
        acc = (sum(1 for c in acc_pool if c["intent"] == c["exp"]) / len(acc_pool)
               if acc_pool else 0.0)

        refused = sum(1 for _q, s, src in OOD_SCORES if src != "rule" and s < th)
        refuse_rate = refused / len(OOD_SCORES)

        flag = ""
        if refuse_rate >= 0.95 and acc >= 0.90:
            flag = " ← 满足约束"
            if best is None or accept_rate > best[1]:
                best = (th, accept_rate, acc, refuse_rate)
        print(f"| {th:.2f} | {accept_rate:.0%} | {acc:.0%} | {refuse_rate:.0%} |{flag}")

    print()
    if best:
        print(f"推荐阈值 {best[0]:.2f}：接受率 {best[1]:.0%}，"
              f"接受准确率 {best[2]:.0%}，域外拒答率 {best[3]:.0%}")
    else:
        print("没有阈值同时满足「域外拒答≥95% 且 接受准确率≥90%」——"
              "说明例句覆盖不足，应先补例句再校准。")


OOD_SCORES: list[tuple[str, float, str]] = []


if __name__ == "__main__":
    sweep()
