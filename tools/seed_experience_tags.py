# -*- coding: utf-8 -*-
"""从现有在营餐饮门店资料抽取结构化体验标签候选（幂等，不覆盖人工审核）。

用法：python -m tools.seed_experience_tags
自动候选 review_status=auto，带原文/品类证据；运营可经 API 审核 approved/rejected 或人工新增 manual。
"""
from __future__ import annotations

from app.config import settings
from app.adapters.embed import build_embedder
from app.adapters.embed_cache import wrap
from app.core.turn_context import TurnContext
from app.data.store import PgStore
from app.services import dining_advisor, experience_tags


def main():
    emb = wrap(build_embedder(settings)); store = PgStore(settings.pg_dsn, emb, settings.project_code)
    ctx = TurnContext(cfg=settings, store=store, embedder=emb, mall={})
    docs = dining_advisor._load_docs(ctx)
    candidates = []
    for d in docs:
        candidates.extend(experience_tags.extract_candidates(d))
    res = experience_tags.upsert_auto_candidates(candidates, settings.project_code)
    # 抽取规则升级后清理不再成立的旧自动候选；人工通过/驳回/手工标签都不动
    valid = {(c["store_code"], c["dimension"], c["tag"]) for c in candidates}
    pruned = experience_tags.prune_stale_auto_candidates(valid, settings.project_code)
    res["pruned_stale"] = pruned
    by_dim = {}
    for c in candidates:
        by_dim[c["dimension"]] = by_dim.get(c["dimension"], 0) + 1
    print(f"餐饮门店={len(docs)} 候选标签={len(candidates)} 按维度={by_dim} 入库结果={res}")


if __name__ == "__main__":
    main()
