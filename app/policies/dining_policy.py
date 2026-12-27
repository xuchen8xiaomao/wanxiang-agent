# -*- coding: utf-8 -*-
"""餐饮推荐的生成策略：只读请求级 DiningAdvice，构造给主回答模型的约束说明。"""
from __future__ import annotations


def constraint_bits(prefs: dict) -> list[str]:
    bits: list[str] = []
    p = prefs or {}
    if p.get("taste"):
        bits.append("口味：" + "、".join(p["taste"]))
    if p.get("temperature"):
        bits.append(str(p["temperature"]))
    if p.get("scene"):
        bits.append("场景：" + "、".join(p["scene"]))
    if p.get("price_sensitive"):
        bits.append("预算有限，优先实惠")
    if p.get("max_price") is not None:
        bits.append(f"人均不超过{p['max_price']}元")
    return bits


def build_dining_directive(advice, base_system: str | None = "") -> str:
    """有本轮餐饮重排结果时拼接硬性要求；否则原样返回 base_system。"""
    ranked = getattr(advice, "ranked", None) or {}
    if not ranked:
        return base_system or ""
    prefs = getattr(advice, "prefs", None) or {}
    return ((base_system or "") +
        "\n【本轮餐饮推荐硬性要求】用户约束：" + ("；".join(constraint_bits(prefs)) or "按资料推荐") +
        "。资料中的候选已按门店原文证据重排，请优先推荐最匹配的前几家，并明确说出匹配理由（如品类/菜品/场景原文）；"
        "不要推荐与核心约束相反的门店（如清淡不油却推麻辣/炸物/奶油甜品，想久坐却推明显赶时间的快餐）。"
        "资料标注“需注意/不可声称满足”的属性必须如实说明未查到或需向门店确认，不得编造宝宝椅、婴儿车、不辣、座位、库存等证据。"
        "回复要直接回应用户的限定：预算有限时说明价格取向，一人食时说明单人友好依据，口味需求要逐项对照。")
