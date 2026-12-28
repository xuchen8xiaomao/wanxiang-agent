# -*- coding: utf-8 -*-
"""第二阶段：统一 Capability Registry 契约与 dispatch 迁移的快速单测。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app.capabilities import CapabilityEnv, CapabilityRegistry, CapabilitySpec, REGISTRY
from app.core.intent import ROUTE_OF, Decision, Prediction
from app.core.turn_context import TurnContext
from app.domains import dispatch
from app.domains.base import DomainRequest, DomainResult


class CapabilityCatalogTest(unittest.TestCase):
    def test_every_routable_intent_is_registered_once(self):
        intents = [s.intent for s in REGISTRY.all()]
        self.assertEqual(len(intents), len(set(intents)))
        self.assertEqual(set(intents), set(ROUTE_OF))
        summary = REGISTRY.summary()
        # 12/26 已新增 parking_reserve（停车位预约）能力，目录以 ROUTE_OF 实际集合为准
        self.assertEqual(summary["total"], 15)
        self.assertEqual(summary["executable"], 15)
        self.assertEqual(summary["secondary_dispatchable"], 8)
        for s in REGISTRY.all():
            self.assertEqual(s.executable, s.executor is not None)

    def test_write_capabilities_are_explicit_and_never_secondary(self):
        pay = REGISTRY.get("payment_pay"); bal = REGISTRY.get("member_balance")
        self.assertFalse(pay.readonly); self.assertFalse(pay.secondary_dispatchable)
        self.assertFalse(bal.secondary_dispatchable)  # 个人账户查询不自动作为次要任务
        self.assertTrue(pay.executable and bal.executable)
        # 所有允许多意图自动执行的能力都是只读的
        for s in REGISTRY.all():
            if s.secondary_dispatchable:
                self.assertTrue(s.readonly, s.intent)

    def test_unknown_and_not_migrated_are_normalized_results(self):
        unknown = REGISTRY.execute(SimpleNamespace(), DomainRequest(intent="no_such_intent", query="x"))
        self.assertEqual(unknown.status, "unsupported")
        # 未迁移是 Registry 的合法中间态：用独立测试注册表验证，不影响已全部迁移的默认能力
        reg = CapabilityRegistry(); reg.register(CapabilitySpec("pending", "待迁移", "d", "form", "x", executable=False, available=False))
        pending = reg.execute(SimpleNamespace(), DomainRequest(intent="pending", query="x"))
        self.assertEqual(pending.status, "not_migrated")

    def test_real_member_balance_executor_returns_deterministic_login_guidance(self):
        req = DomainRequest(intent="member_balance", query="查积分", member=None)
        env = CapabilityEnv(action=lambda key, label, intent=None: {"label": label, "type": key})
        res = REGISTRY.execute(SimpleNamespace(), req, env)
        self.assertEqual(res.status, "no_result")
        self.assertIn("登录", res.reply)
        self.assertEqual(res.actions[0]["label"], "登录会员")

    def test_real_after_sale_executor_returns_form_not_false_success(self):
        req = DomainRequest(intent="after_sale_return", query="想退货")
        res = REGISTRY.execute(SimpleNamespace(), req, CapabilityEnv(action=lambda *a, **k: {"label": "联系服务台"}))
        self.assertEqual(res.status, "ok")
        self.assertIn("退换", res.reply)
        self.assertEqual(res.form["intent"], "after_sale_return")
        self.assertGreaterEqual(len(res.form["fields"]), 2)
        self.assertEqual(res.llm_prompt, None)

    def test_invoice_and_coupon_forms_execute_without_missing_intro_error(self):
        for intent, expected_field in (("service_invoice", "title"), ("activity_coupon", "phone")):
            res = REGISTRY.execute(SimpleNamespace(), DomainRequest(intent=intent, query="测试"), CapabilityEnv())
            self.assertEqual(res.status, "ok", intent)
            self.assertEqual(res.form["intent"], intent)
            self.assertIn(expected_field, [f["name"] for f in res.form["fields"]])

    def test_all_five_form_capabilities_are_executable_but_never_auto_secondary(self):
        for intent in ("service_reserve", "service_invoice", "activity_coupon", "after_sale_return", "service_navigate"):
            spec = REGISTRY.get(intent)
            self.assertIsNotNone(spec.executor, intent)
            self.assertTrue(spec.executable and spec.available, intent)
            if intent != "after_sale_return":
                self.assertFalse(spec.secondary_dispatchable, intent)


class PrimaryExecutorAdapterTest(unittest.TestCase):
    def test_precomputed_evidence_is_reused_without_second_recall(self):
        ctx = TurnContext(cfg=SimpleNamespace(recall_k=20, project_code="mh_sy"), store=SimpleNamespace(), embedder=SimpleNamespace())
        fused = [("已检索证据", 0.9)]
        req = DomainRequest(intent="parking_rule", query="跨天怎么收费", route="C", precomputed_fused=fused)
        captured = {}
        def fake_rule(req_, fused_, fill_):
            captured["fused"] = fused_; return DomainResult(status="ok", context="规则资料", seed="跨天封顶60元", trace=["adapter ok"])
        with patch("app.capabilities.builtins.retrieval.search", side_effect=AssertionError("should not recall twice")):
            with patch("app.capabilities.builtins.parking.handle_rule", side_effect=fake_rule):
                res = REGISTRY.execute(ctx, req, CapabilityEnv(fill=lambda x, **k: x))
        self.assertIs(captured["fused"], fused)
        self.assertEqual(res.status, "ok"); self.assertIn("60", res.seed)

    def test_dining_executor_can_use_precomputed_evidence_and_request_advice(self):
        from app.core.turn_context import DiningAdvice
        ctx = TurnContext(cfg=SimpleNamespace(recall_k=20, project_code="mh_sy"), store=SimpleNamespace(), embedder=SimpleNamespace())
        ctx.dining.prefs = {"taste": ["清淡"]}; ctx.dining.ranked = {"1417": {"reason": "清淡证据"}}
        fused = [("已重排候选", 0.9)]
        req = DomainRequest(intent="find_dining", query="想吃清淡的", route="B", slots={"taste": ["清淡"]}, precomputed_fused=fused)
        captured = {}; expected = DomainResult(status="ok", cards=[], context="推荐依据", seed="推荐")
        def fake_handle(ctx_, req_, fused_, fill_, build_):
            captured["ctx"] = ctx_; captured["fused"] = fused_; return expected
        with patch("app.capabilities.builtins.retrieval.search", side_effect=AssertionError("should not recall twice")):
            with patch("app.capabilities.builtins.store.handle", side_effect=fake_handle):
                res = REGISTRY.execute(ctx, req, CapabilityEnv(fill=lambda x, **k: x, build_cards=lambda *a: []))
        self.assertIs(res, expected); self.assertIs(captured["ctx"], ctx); self.assertIs(captured["fused"], fused)
        self.assertEqual(captured["ctx"].dining.ranked["1417"]["reason"], "清淡证据")


class ReActProjectionTest(unittest.IsolatedAsyncioTestCase):
    def test_tool_whitelist_is_projected_from_readonly_capabilities(self):
        from app.agent.tools import public_tool_specs
        allowed = REGISTRY.react_tool_names()
        self.assertEqual(allowed, {"search_stores", "search_dining", "get_store_detail"})
        self.assertEqual({s["name"] for s in public_tool_specs()}, allowed)
        # 每个暴露给 ReAct 的能力必须 executable+available+readonly
        for spec in REGISTRY.all():
            if spec.react_tools:
                self.assertTrue(spec.executable and spec.available and spec.readonly, spec.intent)
        self.assertEqual(REGISTRY.get("find_dining").react_tools, ("search_dining", "get_store_detail"))
        self.assertEqual(REGISTRY.get("find_store").react_tools, ("search_stores", "get_store_detail"))

    async def test_toolbox_rejects_tool_not_authorized_by_registry(self):
        from app.agent.tools import ReActToolbox
        box = ReActToolbox(SimpleNamespace(), "测试")
        with patch.object(REGISTRY, "react_tool_names", return_value=set()):
            res = await box.execute("search_dining", {"keywords": ["火锅"]})
        self.assertFalse(res["ok"]); self.assertIn("未被 Capability Registry 授权", res["error"])

    async def test_toolbox_can_execute_registry_authorized_tool(self):
        from app.agent.tools import ReActToolbox
        # 授权检查通过后进入实际工具方法；mock 方法本身避免依赖外部库/网络
        box = ReActToolbox(SimpleNamespace(), "测试")
        with patch.object(box, "search_dining", return_value={"ok": True, "tool": "search_dining", "count": 0}) as m:
            res = await box.execute("search_dining", {"keywords": ["清淡"]})
        self.assertTrue(res["ok"]); m.assert_called_once()


class RegistryExtensionTest(unittest.TestCase):
    def test_duplicate_registration_is_rejected(self):
        reg = CapabilityRegistry(); spec = CapabilitySpec("x", "X", "d", "guidance", "x", executor=lambda *a: DomainResult())
        reg.register(spec)
        with self.assertRaises(ValueError): reg.register(spec)


class DispatchUsesRegistryTest(unittest.TestCase):
    def setUp(self):
        self.ctx = TurnContext(cfg=SimpleNamespace(intent_threshold=0.72, intent_tau_accept=0.62, recall_k=20),
                               store=SimpleNamespace(), embedder=SimpleNamespace(encode=lambda xs: [np.zeros(2, dtype=float)]))
        self.primary = Prediction("find_facility", "B", 1.0, "rule")
        self.second = Prediction("after_sale_return", "X", 0.9, "llm")

    def _decision(self, extra):
        return Decision(text="", primary=self.primary, intents=[self.primary, extra], need_escalate=False, why="")

    def test_secondary_goes_through_registry_execute_and_is_merged(self):
        decision = self._decision(self.second)
        seen = []
        def fake_execute(ctx, req, env):
            seen.append(req.intent); return DomainResult(status="ok", reply="退货请到对应门店办理")
        with patch.object(dispatch.intent_engine if hasattr(dispatch, "intent_engine") else __import__("app.core.intent", fromlist=["recognize"]), "recognize", side_effect=RuntimeError("skip clause detect")):
            with patch("app.capabilities.REGISTRY.execute", side_effect=fake_execute):
                out = dispatch.run(self.ctx, "想找休息区，顺便退货", {}, np.zeros(2), decision,
                                   lambda *a, **k: "", lambda *a, **k: {}, lambda x, **k: x, None)
        self.assertEqual(seen, ["after_sale_return"])
        self.assertEqual(out[0][0], "after_sale_return"); self.assertIn("退货", out[0][1].reply)

    def test_cinema_primary_slots_do_not_leak_into_secondary_dining(self):
        decision = self._decision(Prediction("find_dining", "B", 0.9, "llm"))
        decision.primary = Prediction("find_store", "B", 1.0, "rule")
        decision.intents = [decision.primary, self.second]  # second=after_sale_return 占位，替换为 dining
        decision.intents = [decision.primary, Prediction("find_dining", "B", 0.85, "llm")]
        seen = {}
        def fake_execute(ctx, req, env):
            seen[req.intent] = req.slots
            return DomainResult(status="ok", reply="testing")
        with patch("app.core.intent.recognize", side_effect=RuntimeError("skip clause detect")):
            with patch("app.capabilities.REGISTRY.execute", side_effect=fake_execute):
                out = dispatch.run(self.ctx, "吃完饭有电影看吗", {"category": "影院"}, np.zeros(2), decision,
                                   lambda *a, **k: "", lambda *a, **k: {}, lambda x, **k: x, None)
        self.assertEqual([x[0] for x in out], ["find_dining"])
        self.assertEqual(seen["find_dining"].get("category"), "餐饮")
        self.assertNotIn("影院", seen["find_dining"].get("category", ""))

    def test_transaction_or_balance_not_auto_executed_as_secondary(self):
        # 即使上游误把支付/查余额当次意图候选，Registry 权限门禁也拒绝自动执行
        for code in ("payment_pay", "member_balance"):
            decision = self._decision(Prediction(code, "A", 1.0, "rule"))
            with patch("app.capabilities.REGISTRY.execute") as ex:
                out = dispatch.run(self.ctx, "顺便缴费", {}, np.zeros(2), decision,
                                   lambda *a, **k: "", lambda *a, **k: {}, lambda x, **k: x, None)
            ex.assert_not_called(); self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()
