# -*- coding: utf-8 -*-
"""子句级主次策略：首句高置信纠正主意图；后续业务子句补全被整句稀释的次需求。

纯策略，不调用 LLM/不写库；识别器由调用方注入，线上与测试使用同一实现。
"""
from __future__ import annotations

import re
from typing import Callable

from app.core.intent import Decision, Prediction
from app.services.query_preprocess import is_noise_clause, split_clauses


def _pred_with_source(p: Prediction, source: str) -> Prediction:
    return Prediction(p.intent, p.route, p.score, source)


_VAGUE_ACTION_CLAUSE = re.compile(
    r"^(?:请问|帮我|帮忙|你能|可以)?(?:算|看|查|问|了解|咨询)(?:一下|下)?(?:我这边|我的|我|这个|那个|这个吧)?[。.!！?？]*$"
)


def apply_clause_policy(decision: Decision, original: str, recognize_clause: Callable[[str], Decision]) -> dict:
    """原地更新 decision 并返回变化说明：{changed_primary, old_primary, first_clause, added}。"""
    out = {"changed_primary": False, "old_primary": "", "first_clause": "", "added": []}
    if decision is None or decision.need_escalate:
        return out
    clauses = split_clauses(original)
    if len(clauses) <= 1:
        return out

    # 1) 首句高置信 → 纠正整句被更具体/靠后的第二句吸引而排错的主意图
    # 例外：首句只是「帮我算一下我这边」这类没有业务对象的空泛动作子句，
    # 不能凭语义相似度把它硬判成 parking_fee 抢占整句主意图。
    if not is_noise_clause(clauses[0]) and not _VAGUE_ACTION_CLAUSE.match(clauses[0].strip()):
        fd = recognize_clause(clauses[0]); fp = fd.primary
        first_strong = fp.source == "rule" or (fp.source == "semantic" and fp.score >= 0.75)
        if first_strong and fp.intent != "mall_info" and fp.intent != decision.primary.intent:
            old = decision.primary
            newp = Prediction(fp.intent, fp.route, fp.score, fp.source)
            rest = [p for p in decision.intents if p.intent != fp.intent]
            if all(p.intent != old.intent for p in rest):
                rest.insert(0, old)
            decision.primary = newp
            decision.intents = [newp] + rest[:2]
            decision.why = (f"首个业务子句独立判定 {fp.intent}（{fp.source}，{fp.score}）为主需求；"
                            "整句其它候选保留为次意图")
            out.update(changed_primary=True, old_primary=old.intent, first_clause=clauses[0])

    # 2) 后续每个业务子句只补一个最可信的次需求；不把泛化近邻堆进去
    have = {p.intent for p in decision.intents}
    for idx, clause in enumerate(clauses):
        if idx == 0 or is_noise_clause(clause):
            continue
        cd = recognize_clause(clause)
        for cp in cd.intents:
            if cp.intent in ("mall_info", "chitchat"):
                continue
            sem_min = 0.75 if cp.intent in ("find_store", "find_dining") else 0.66
            if not (cp.source == "rule" or (cp.source == "semantic" and cp.score >= sem_min)):
                continue
            src = "clause" if cp.source == "semantic" else cp.source
            if cp.intent in have:
                # 整句已含该标签但只是低分近邻：升级来源，供多意图检索采用
                upgraded = False
                for ex in decision.intents:
                    if ex.intent == cp.intent and ex.source == "semantic":
                        ex.source, ex.score = src, cp.score
                        if cp.intent not in out["added"]:
                            out["added"].append(cp.intent)
                        upgraded = True
                        break
                if upgraded:
                    break
                continue
            if len(decision.intents) >= 3:
                weak = [p for p in decision.intents[1:] if p.source == "semantic" and p.score < cp.score]
                if not weak:
                    continue
                drop = min(weak, key=lambda p: p.score)
                decision.intents.remove(drop); have.discard(drop.intent)
            decision.intents.append(_pred_with_source(cp, src))
            have.add(cp.intent)
            if cp.intent not in out["added"]:
                out["added"].append(cp.intent)
            break

    if out["added"]:
        decision.why += "；子句补全次意图：" + "、".join(out["added"])
    return out
