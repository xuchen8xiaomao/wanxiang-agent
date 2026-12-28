# -*- coding: utf-8 -*-
"""检索层：两路召回 → RRF 融合 → bigram 精排 → 品类过滤。

从 pipeline.py 拆出来的原因：这里是「回答得准不准」的核心，
调参最频繁，应该独立成文件、独立可测。

约定：本模块不产出 SSE 事件，只返回 (结果列表, 过程说明)；
由编排层决定怎么展示过程。这样检索逻辑可以脱离 HTTP 单测。
"""

from __future__ import annotations

import re

from app.core.nlu import (
    KIND_HINT,
    expand_terms,
    rerank_by_title,
    rrf_fuse,
)

# 粗分类：这些是"大类"，不能用来做严格过滤，否则会把同层其他品类全砍掉
COARSE_CATS = {
    "时尚零售", "餐饮美食", "生活服务", "娱乐休闲",
    "超市餐饮", "儿童亲子", "酒店住宿", "其他",
}

# 泛化词：用户说「餐厅/好吃的」时不应该限定到某个具体品种
GENERIC_CATS = {
    "餐饮", "餐厅", "美食", "吃饭", "饮品", "服饰", "零售",
    "儿童", "乐园", "超市", "影院", "健身", "美发", "烧烤",
    "面食", "轻食", "购物",
}

# 关键词与向量的融合权重：精确词（店名/品类）比语义更可信
KW_WEIGHT = 1.5
VEC_WEIGHT = 1.0


def kinds_for(intent: str, route: str) -> list[str]:
    """意图 → 允许检索的内容类型。这是精度最关键的一处。"""
    default = ["basic", "profile", "dish", "activity"] if route == "B" else ["faq"]
    return KIND_HINT.get(intent) or default


def _effective_category(intent: str, slots: dict):
    """本次检索应使用的品类。

    一句话可能同时包含「买羽绒服」和「吃个饭」：category=餐饮 留给餐饮检索，
    找店/购物检索改用独立的 shop_category（如 服饰鞋包）。
    """
    if intent in ("find_store", "store_recommend") and slots.get("shop_category"):
        return slots.get("shop_category")
    return slots.get("category")


def build_terms(message: str, intent: str, slots: dict) -> list[str]:
    """关键词那一路的查询词。"""
    terms = expand_terms(message, intent)
    cat = _effective_category(intent, slots)
    if cat:
        terms = list(dict.fromkeys(terms + [cat]))
    # 交通/到店类问法没有固定的领域词可锚定（「怎么去商场最方面」不含地铁/入口字面），
    # 主动补出入口/地铁/公交/停车场等锚点，召回以 facility/faq 录入的到店信息。
    if intent == "mall_info" and re.search(r"怎么去|怎么来|怎么走|到商场|去商场|来商场|交通|怎么方便|最方便|最方面|路线", message or ""):
        terms = list(dict.fromkeys(terms + ["地铁", "公交", "入口", "出入口", "西门", "东门", "南门", "北门", "停车场"]))
    return terms[:24]


def search(ctx, message, intent, route, slots, vec, limit):
    """执行检索。

    返回 (融合结果, 过程说明, 关键词命中, 最高向量相似度)。
    后两项供编排层做「实体/名称类判断」与「相关性闸门」。
    """
    notes: list[str] = []
    kinds = kinds_for(intent, route)
    floor = slots.get("floor") if route == "B" else None
    terms = build_terms(message, intent, slots)
    statuses = ["online"]

    def recall(use_floor):
        kw_ = ctx.store.keyword_search(
            ctx.cfg.project_code, terms, use_floor, kinds, statuses, limit)
        vc_ = ctx.store.vector_search(
            ctx.cfg.project_code, vec, use_floor, kinds, statuses, limit)
        fused_ = rrf_fuse([(kw_, KW_WEIGHT), (vc_, VEC_WEIGHT)])
        return rerank_by_title(fused_, message), kw_, vc_

    fused, kw, vc = recall(floor)
    notes.append(f"关键词召回 {len(kw)} 条")
    notes.append(f"向量召回 {len(vc)} 条")
    notes.append(f"结果合并 → {len(fused)} 条")

    # 品类过滤（三种情况见 docs/业务域架构.md）
    cat = _effective_category(intent, slots)
    if cat and route == "B":
        try:
            tree = ctx.store.category_tree()       # 细分 → 概括
        except Exception:
            tree = {}

        def coarse(c) -> str:
            return tree.get(c.biz_category or "", "") or ""

        if cat not in COARSE_CATS and cat not in GENERIC_CATS:
            key = cat.rstrip("餐厅店馆")
            key = key if len(key) >= 2 else cat

            def keep_cat(rows):
                return [
                    (c, s) for c, s in rows
                    if cat in (c.biz_category or "")
                    or cat in (c.text or "")
                    or key in (c.biz_category or "")
                ]

            kept = keep_cat(fused)
            if kept and len(kept) < len(fused):
                notes.append(f"按品类「{cat}」过滤：保留 {len(kept)}，剔除 {len(fused) - len(kept)}")
                fused = kept
            elif not kept:
                # 该楼层没有这个品类：去掉楼层限制重搜一次。
                # 用户问「3楼有火锅吗」，能回答「3楼没有，4楼有两家」，
                # 比直接说「查不到」有用得多。
                if floor is not None:
                    fused2, kw2, vc2 = recall(None)
                    kept2 = keep_cat(fused2)
                    if kept2:
                        notes.append(
                            f"「{cat}」在 {floor} 楼无结果，去掉楼层限制后找到 {len(kept2)} 条")
                        return kept2, notes, kw2, vc2[0][1] if vc2 else 0.0
                notes.append(f"按品类「{cat}」过滤后无结果")
                fused = []
        elif cat in GENERIC_CATS or intent == "find_dining":
            kept = [
                (c, s) for c, s in fused
                if coarse(c) == "餐饮美食" or "餐饮美食" in (c.text or "")
            ]
            if kept and len(kept) < len(fused):
                notes.append(f"按大类「餐饮美食」收敛：保留 {len(kept)}，剔除 {len(fused) - len(kept)}")
                fused = kept

    # 人均预算（硬约束）：只保留有明确人均价格且不超过上限的门店；
    # avg_price=0 表示库里缺价格，不能当作免费或满足预算。
    max_price = slots.get("max_price")
    if max_price is not None and route == "B" and intent in ("find_dining", "find_store", "store_recommend"):
        codes = list({c.store_code for c, _ in fused if getattr(c, "store_code", None)})
        infos = ctx.store.stores_by_code(codes) if codes else {}
        def _within(pair):
            info = infos.get(getattr(pair[0], "store_code", None))
            price = int(getattr(info, "avg_price", 0) or 0) if info else 0
            return 0 < price <= int(max_price)
        kept_price = [p for p in fused if _within(p)]
        notes.append(f"按人均预算≤{int(max_price)}元过滤：保留 {len(kept_price)}，剔除 {len(fused) - len(kept_price)}")
        fused = kept_price

    best_vec = vc[0][1] if vc else 0.0

    # 餐饮体验约束重排：清淡不油/热乎/一人食/久坐聊天/预算不多等口语需求。
    # 在完整在营餐饮目录上按门店原文证据排序，弥补向量召回对“口味/场景”不敏感的问题。
    try:
        from app.services.dining_advisor import rerank_dining
        before_codes = [getattr(c, "store_code", None) for c, _ in fused[:5]]
        reranked, rnotes = rerank_dining(ctx, intent, message, slots, fused)
        if rnotes:
            notes.extend(rnotes)
            if reranked:
                fused = reranked
                after_codes = [getattr(c, "store_code", None) for c, _ in fused[:5]]
                if after_codes != before_codes or not kw or best_vec < 0.6:
                    # 目录结构化重排已有真实资料可依据，不受原句向量低分影响被闸门清空
                    best_vec = max(best_vec, 0.72)
    except Exception as exc:
        notes.append(f"餐饮体验重排跳过：{type(exc).__name__}")

    return fused, notes, kw, best_vec
