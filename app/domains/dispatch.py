# -*- coding: utf-8 -*-
"""多意图分发：一句话里问了多件事时，把次要意图也交给对应领域执行。

背景：
    recognize() 已经返回多标签（最多 3 个），但 pipeline 只用 primary，
    导致「3楼有火锅吗，顺便停车怎么收费」只答停车那半句。

原则：
    · 只在主意图可信（未触发升级）时分发，否则说明整句都不确定
    · 次要意图最多 2 个，避免一句话答五件事
    · 每个次要意图独立检索、独立执行，失败不影响主答案
    · 结果合并：卡片去重、文本分段追加
"""

from __future__ import annotations

from .base import DomainRequest


def candidates(decision, limit: int = 2, sem_bar: float = 0.75) -> list:
    """挑出要额外执行的意图。

    这里只负责“召回候选、并行取资料”，不再做最终取舍：
      · 规则命中（高精度，典型复合句「A 顺便 B」）
      · 语义分 ≥ sem_bar 的模糊近邻（例如「我的停车费多少」也可能像停车规则）
    语义候选即使只是“疑似第二意图”也照常检索，但结果不会直接拼接给用户；
    最终由输出环节的 LLM 规划器根据用户原话、主回答和候选资料判断是否采用、
    以及采用什么输出形式（仅主回答 / 文字补充 / 卡片 / 补充+卡片）。
    主意图不可信（需升级）时一律不分发——整句都没判准，拆开更没意义。
    """
    if decision.need_escalate:
        return []

    prim = decision.primary.intent
    out, seen = [], {prim, "mall_info", "X"}
    for p in decision.intents:
        if p.intent in seen:
            continue
        if p.source not in ("rule", "llm", "context", "clause") and p.score < sem_bar:
            continue
        seen.add(p.intent)
        out.append(p)
        if len(out) >= limit:
            break
    return out


def run(ctx, message, slots, vec, decision, say, action, fill, build_cards,
        member: dict | None = None):
    """对候选次要意图分别检索/执行，返回 [(意图, DomainResult)]。异常一律吞掉。"""
    from app.capabilities import REGISTRY, CapabilityEnv
    from app.core import intent as intent_engine
    from app.core.nlu import extract_slots
    from app.services.query_preprocess import split_clauses

    def _clause_for(code: str) -> str:
        """从多需求句里找最像该次要意图的子句，避免把整段无关背景都塞进检索。"""
        try:
            for clause in split_clauses(message):
                d = intent_engine.recognize(clause, ctx.embedder, ctx.cfg.intent_threshold,
                                            tau_accept=getattr(ctx.cfg, "intent_tau_accept", 0.62))
                if code == d.primary.intent or any(x.intent == code and (x.source == "rule" or x.score >= 0.70) for x in d.intents):
                    return clause
        except Exception:
            pass
        return message

    env = CapabilityEnv(say=say, action=action, fill=fill, build_cards=build_cards)
    results = []
    for p in candidates(decision):
        spec = REGISTRY.get(p.intent)
        # 只有已完成迁移、当前可用且被允许自动作为次要任务的 Capability 才执行；
        # 支付/查余额等事务能力不会被多意图自动触发（secondary_dispatchable=False）。
        if not spec or not spec.executable or not spec.available or not spec.secondary_dispatchable:
            continue
        q2 = _clause_for(p.intent)
        # 次意图只使用自己子句的约束；主需求的楼层/品类/预算/口味等不能污染另一件事。
        # 例：主意图找影院时 slots.category=影院，次意图 find_dining 必须回到餐饮检索而不是用影院过滤。
        sub_slots = {}
        try:
            sub_slots.update(extract_slots(q2))
        except Exception:
            pass
        if p.intent == "find_dining" and sub_slots.get("category") not in ("火锅", "川菜", "日料", "粤菜", "西餐", "烧烤", "面食", "轻食", "饮品", "小吃快餐", "餐饮", "美食", "餐厅"):
            sub_slots["category"] = "餐饮"
        elif p.intent == "find_store" and sub_slots.get("category") in ("餐饮", "美食", "餐厅"):
            sub_slots.pop("category", None)
        # 只有次意图子句自身携带的预算/场景约束才生效，不复用主需求的 max_price/amenities
        sub_vec = ctx.embedder.encode([q2])[0]
        req = DomainRequest(
            intent=p.intent, query=q2, original=message,
            slots=sub_slots, vec=sub_vec, route=p.route, member=member,
        )
        try:
            res = REGISTRY.execute(ctx, req, env)
        except Exception:
            continue
        if res.status in ("ok", "capability_missing") and (res.cards or res.reply or res.seed or res.context):
            results.append((p.intent, res))
    return results


def merge(results) -> tuple[list, list, str]:
    """把多个 DomainResult 合并成 (卡片, 动作, 追加文本)。"""
    cards, actions, texts = [], [], []
    seen_names = set()
    for _intent, res in results:
        for c in res.cards or []:
            name = c.get("name") if isinstance(c, dict) else getattr(c, "name", None)
            if name and name in seen_names:
                continue
            if name:
                seen_names.add(name)
            cards.append(c)
        actions.extend(res.actions or [])
        snippet = res.reply or res.seed
        if snippet:
            texts.append(snippet)

    # 动作按文案去重
    uniq_actions, seen_labels = [], set()
    for a in actions:
        label = a.get("label")
        if label in seen_labels:
            continue
        seen_labels.add(label)
        uniq_actions.append(a)

    return cards, uniq_actions, "\n".join(texts)
