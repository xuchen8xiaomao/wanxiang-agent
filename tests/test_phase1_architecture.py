# -*- coding: utf-8 -*-
"""第一阶段架构收敛的快速单测：python -m unittest discover -s tests -p 'test_phase1*.py'"""
from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core.intent import Decision, Prediction
from app.core.turn_context import DiningAdvice, TurnContext
from app.data.store import Chunk
from app.policies import apply_clause_policy, build_dining_directive, llm_intent_enabled, should_adopt_llm_result
from app.services import dining_advisor
from app.services.query_preprocess import split_clauses


def _decision(primary, intents, need=False):
    return Decision(text="", primary=primary, intents=intents, need_escalate=need, why="test")


class TurnContextIsolationTest(unittest.TestCase):
    def setUp(self):
        self.root = SimpleNamespace(cfg=SimpleNamespace(), store=SimpleNamespace(), embedder=SimpleNamespace(), mall={})

    def test_each_request_gets_independent_mutable_state(self):
        a = TurnContext.from_app_ctx(self.root); b = TurnContext.from_app_ctx(self.root)
        self.assertIsNot(a, b)
        a.dining.prefs = {"taste": ["清淡"]}; a.dining.ranked = {"1417": {"reason": "A的推荐理由"}}
        self.assertEqual(b.dining.ranked, {}); self.assertEqual(b.dining.prefs, {})
        self.assertFalse(hasattr(self.root, "_dining_ranked"))
        self.assertNotEqual(a.request_id, b.request_id)

    def test_concurrent_coroutines_do_not_share_state(self):
        async def work(i):
            tc = TurnContext.from_app_ctx(self.root)
            tc.dining.prefs = {"taste": [f"user-{i}"]}
            await asyncio.sleep(0.001 * (i % 3))
            return tc.request_id, tc.dining.prefs["taste"][0]
        async def run():
            return await asyncio.gather(*[work(i) for i in range(30)])
        out = asyncio.run(run())
        self.assertEqual(len({rid for rid, _ in out}), 30)
        self.assertEqual(sorted(tag for _, tag in out), sorted(f"user-{i}" for i in range(30)))

    def test_plain_shared_ctx_is_never_mutated_by_rerank(self):
        root = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=SimpleNamespace(), embedder=SimpleNamespace())
        fused = [("original", 1.0)]
        out, notes = dining_advisor.rerank_dining(root, "find_dining", "想吃点清淡不油的", {}, fused)
        self.assertEqual(out, fused); self.assertEqual(notes, [])
        self.assertFalse(hasattr(root, "_dining_ranked")); self.assertFalse(hasattr(root, "_dining_prefs"))

    def test_two_requests_ranking_stays_isolated(self):
        chunk_light = Chunk(1, "1417", "profile", "online", "日本料理", 4, "寿司，口味清淡，不油腻")
        chunk_sweet = Chunk(2, "1612", "profile", "online", "甜品", 6, "手工蛋糕、奶油甜品")
        docs = [
            {"code": "1417", "name": "清淡寿司", "store_category": "日本料理", "avg_price": 90, "rating": 4.6, "is_hot": False,
             "texts": [chunk_light.text], "text": chunk_light.text, "chunk": chunk_light},
            {"code": "1612", "name": "轻甜蛋糕", "store_category": "甜品", "avg_price": 51, "rating": 4.7, "is_hot": False,
             "texts": [chunk_sweet.text], "text": chunk_sweet.text, "chunk": chunk_sweet},
        ]
        a = TurnContext.from_app_ctx(self.root); b = TurnContext.from_app_ctx(self.root)
        with patch.object(dining_advisor, "_load_docs", return_value=docs):
            out_a, _ = dining_advisor.rerank_dining(a, "find_dining", "想吃点清淡不油的", {}, [])
            self.assertEqual([c.store_code for c, _ in out_a], ["1417"])
            self.assertEqual(a.dining.prefs, {"taste": ["清淡"]})
            out_b, _ = dining_advisor.rerank_dining(b, "find_dining", "想吃点甜的", {}, [])
            self.assertEqual([c.store_code for c, _ in out_b], ["1612"])
            self.assertEqual(b.dining.prefs, {"taste": ["甜"]})
            # B 的请求不能改写 A 已算出的推荐依据
            self.assertEqual(list(a.dining.ranked), ["1417"])
            self.assertEqual(list(b.dining.ranked), ["1612"])
            directive_a = build_dining_directive(a.dining)
            self.assertIn("清淡", directive_a); self.assertNotIn("想吃点甜的", directive_a)


class ClausePolicyTest(unittest.TestCase):
    def test_secondary_member_info_replaces_weak_semantic_and_marks_clause_source(self):
        q = "想吃点热乎的，顺便攒的那些会不会清掉"
        clauses = split_clauses(q)
        whole = _decision(Prediction("find_dining", "B", 1.0, "rule"),
                          [Prediction("find_dining", "B", 1.0, "rule"), Prediction("find_facility", "B", 0.652, "semantic"), Prediction("find_store", "B", 0.642, "semantic")])
        def rec(c):
            if c == clauses[0]: return _decision(Prediction("find_dining", "B", 1.0, "rule"), [Prediction("find_dining", "B", 1.0, "rule")])
            return _decision(Prediction("mall_info", "C", 0.685, "low"),
                             [Prediction("member_info", "C", 0.685, "semantic"), Prediction("find_facility", "B", 0.683, "semantic")])
        info = apply_clause_policy(whole, q, rec)
        self.assertEqual(info["added"], ["member_info"]); self.assertFalse(info["changed_primary"])
        self.assertEqual(whole.primary.intent, "find_dining")
        m = next(p for p in whole.intents if p.intent == "member_info")
        self.assertEqual(m.source, "clause"); self.assertEqual(len(whole.intents), 3)

    def test_first_clause_high_confidence_corrects_primary_but_keeps_old_as_secondary(self):
        q = "帮我算一下停车费，顺便我的等级怎么才能往上走"
        clauses = split_clauses(q)
        whole = _decision(Prediction("member_info", "C", 0.81, "semantic"),
                          [Prediction("member_info", "C", 0.81, "semantic"), Prediction("mall_info", "C", 0.65, "semantic")])
        def rec(c):
            if c == clauses[0]: return _decision(Prediction("parking_fee", "A", 0.776, "semantic"), [Prediction("parking_fee", "A", 0.776, "semantic")])
            return _decision(Prediction("member_info", "C", 0.808, "semantic"), [Prediction("member_info", "C", 0.808, "semantic")])
        info = apply_clause_policy(whole, q, rec)
        self.assertTrue(info["changed_primary"]); self.assertEqual(info["old_primary"], "member_info")
        self.assertEqual(whole.primary.intent, "parking_fee")
        self.assertIn("member_info", [p.intent for p in whole.intents])

    def test_vague_action_first_clause_does_not_hijack_primary(self):
        # 「帮我算一下我这边」没有点明算什么，不能凭语义近邻 parking_fee 抢占主意图；
        # 主意图应保留整句更可信的 member_info，交给会员个性化分支处理（BC021）。
        q = "帮我算一下我这边，顺便我的等级怎么才能往上走"
        clauses = split_clauses(q)
        whole = _decision(Prediction("member_info", "C", 0.81, "semantic"),
                          [Prediction("member_info", "C", 0.81, "semantic"), Prediction("mall_info", "C", 0.65, "semantic")])
        def rec(c):
            if c == clauses[0]: return _decision(Prediction("parking_fee", "A", 0.776, "semantic"), [Prediction("parking_fee", "A", 0.776, "semantic")])
            return _decision(Prediction("member_info", "C", 0.808, "semantic"), [Prediction("member_info", "C", 0.808, "semantic")])
        info = apply_clause_policy(whole, q, rec)
        self.assertFalse(info["changed_primary"]); self.assertEqual(info["old_primary"], "")
        self.assertEqual(whole.primary.intent, "member_info")
        self.assertNotIn("parking_fee", [p.intent for p in whole.intents])
        self.assertEqual(info["added"], ["member_info"])

    def test_escalated_or_single_clause_not_modified(self):
        p = Prediction("mall_info", "C", 0.6, "low"); d = _decision(p, [p], need=True)
        called = []
        info = apply_clause_policy(d, "想吃点热乎的，顺便积分会清零吗", lambda c: called.append(c))
        self.assertFalse(info["changed_primary"]); self.assertEqual(called, [])


class IntentGateTest(unittest.TestCase):
    def test_gate_requires_low_confidence_enabled_backend_and_llm(self):
        d = _decision(Prediction("mall_info", "C", 0.6, "low"), [], need=True)
        cfg = SimpleNamespace(llm_intent_fallback=True, llm_backend="deepseek")
        self.assertTrue(llm_intent_enabled(d, cfg, object()))
        self.assertFalse(llm_intent_enabled(d, SimpleNamespace(llm_intent_fallback=False, llm_backend="deepseek"), object()))
        self.assertFalse(llm_intent_enabled(d, cfg, None))
        d.need_escalate = False; self.assertFalse(llm_intent_enabled(d, cfg, object()))

    def test_only_valid_in_domain_or_explicit_clarify_adopted(self):
        self.assertFalse(should_adopt_llm_result({"ok": False, "in_domain": True, "decision": object()}))
        self.assertFalse(should_adopt_llm_result({"ok": True, "in_domain": False, "decision": None}))
        self.assertTrue(should_adopt_llm_result({"ok": True, "in_domain": True, "decision": object()}))
        self.assertTrue(should_adopt_llm_result({"ok": True, "in_domain": True, "decision": None, "need_clarify": True, "clarification": "您想查哪一项？"}))
        self.assertFalse(should_adopt_llm_result({"ok": True, "in_domain": True, "decision": None, "need_clarify": True, "clarification": ""}))


if __name__ == "__main__":
    unittest.main()
