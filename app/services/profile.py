# -*- coding: utf-8 -*-
"""会员偏好画像：从对话里抽取标签并累积证据。

为什么用规则而不是让模型抽：
  1. 每轮都多调一次模型，成本和延时都翻倍
  2. 规则可解释：能看到"哪句话触发哪个标签"
  3. 商场场景的偏好词很集中，规则覆盖率足够

防跑偏：
  - 同一轮里同一个标签只记一次
  - 累计满 PROMOTE_AT 次才写进正式画像（tags），否则只留在证据里
  - 只对登录会员生效
"""

from __future__ import annotations

from datetime import date

PROMOTE_AT = 3          # 累计几次后晋升为正式偏好标签

# 标签 → 触发词（与 route_plan.PREF_MAP 的键保持一致，方便路线规划直接用）
TAG_RULES: dict[str, list[str]] = {
    "亲子": ["带娃", "亲子", "儿童", "宝宝", "小朋友", "孩子", "溜冰", "滑冰",
             "乐高", "玩具", "游乐", "母婴"],
    "轻食": ["轻食", "沙拉", "健康餐", "低卡", "减脂", "素食"],
    "美食": ["火锅", "川菜", "粤菜", "烤肉", "日本料理", "寿司", "西餐", "牛排",
             "吃什么", "好吃", "餐厅", "吃饭", "聚餐", "甜品"],
    "美妆": ["美妆", "化妆品", "护肤", "香水", "口红", "精华", "面膜"],
    "奢侈品": ["奢侈品", "大牌", "腕表", "珠宝", "首饰", "手袋", "包袋"],
    "运动": ["运动", "跑步", "球鞋", "户外", "健身", "冲锋衣", "瑜伽"],
    "数码": ["手机", "电脑", "耳机", "数码", "平板", "相机"],
    "服饰": ["衣服", "服装", "衬衫", "外套", "裙", "裤", "鞋", "大衣"],
}


def extract_tags(text: str) -> list[str]:
    """从一句话里抽偏好标签（一轮最多每个标签一次）。"""
    hits = []
    for tag, words in TAG_RULES.items():
        if any(w in text for w in words):
            hits.append(tag)
    return hits


def accumulate(evidence: dict, tags: list[str], current: list[str]) -> tuple[dict, list[str]]:
    """把本轮标签累加进证据，并在达到阈值时晋升为正式标签。

    返回 (新证据, 新正式标签列表)
    """
    ev = dict(evidence or {})
    today = date.today().isoformat()
    for t in tags:
        item = dict(ev.get(t) or {})
        item["次数"] = int(item.get("次数") or 0) + 1
        item["来源"] = "对话"
        item["最近"] = today
        ev[t] = item

    promoted = list(current or [])
    for t, item in ev.items():
        if item.get("次数", 0) >= PROMOTE_AT and t not in promoted:
            promoted.append(t)
    return ev, promoted


def describe(evidence: dict, tags: list[str]) -> str:
    """给 trace 用的一句话摘要。"""
    if not tags:
        return "暂无偏好"
    parts = [f"{t}×{evidence.get(t, {}).get('次数', 0)}" for t in tags]
    return "、".join(parts)
