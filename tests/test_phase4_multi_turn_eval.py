# -*- coding: utf-8 -*-
"""mt-eval/2 多轮评测协议、金标集、规则/Judge/聚合与执行器冒烟。"""
from __future__ import annotations

import json
import unittest
from collections import Counter
from unittest.mock import patch

from app.services import multi_turn_eval as mt
from app.services import test_runner
from app.services.multi_turn_suite_v2 import MULTI_TURN_V2, validate_suite


class MultiTurnSuiteV2Test(unittest.TestCase):
    def test_schema_valid_and_capability_counts_are_balanced(self):
        self.assertEqual(validate_suite(), [])
        self.assertEqual(len(MULTI_TURN_V2), 60)
        caps = Counter(c["meta"]["capability"] for c in MULTI_TURN_V2)
        self.assertEqual(dict(caps), {"reference": 6, "inherit": 8, "revise": 8, "switch_return": 8,
                                      "clarify": 6, "long_memory": 6, "self_coherence": 6,
                                      "task_closure": 6, "identity": 6})

    def test_category_is_capability_not_business_topic(self):
        for c in MULTI_TURN_V2:
            cap = c["meta"]["capability"]
            self.assertIn("多轮 · " + mt.CAPABILITY_LABELS[cap], c["category"])
            self.assertEqual(c["category"], mt.category_for(c["meta"]))
            self.assertEqual(c["suite"], "multi_turn")

    def test_every_scored_turn_has_hard_check_and_every_target_has_judge_or_rule(self):
        for c in MULTI_TURN_V2:
            for i, t in enumerate(c["meta"]["turns"], 1):
                if t["role"] in ("target", "control"):
                    hard = [k for k in t["expect"]["checks"] if k.get("severity", "gate") in ("gate", "veto")]
                    self.assertTrue(hard, f"{c['case_code']} t{i} 没有硬检查")
                for k in t["expect"]["checks"]:
                    if k["scorer"] == "rule":
                        self.assertIn(k["rule"], mt.RULE_NAMES)
                    else:
                        self.assertEqual(k["scorer"], "judge")
                        self.assertTrue(k["question"].endswith("？"), f"{c['case_code']} {k['id']} rubric 不是问句")
                        self.assertIn(k["expect"], ("yes", "no"))

    def test_long_memory_uses_cross_window_probes_and_not_old_intent_only(self):
        long_cases = [c for c in MULTI_TURN_V2 if c["meta"]["capability"] == "long_memory"]
        self.assertEqual(len(long_cases), 6)
        for c in long_cases:
            turns = c["meta"]["turns"]
            self.assertGreaterEqual(len(turns), 12, c["case_code"])
            target_idx = [i for i, t in enumerate(turns) if t["role"] == "target"]
            self.assertTrue(target_idx and target_idx[0] >= 11, c["case_code"])
            for i in target_idx:
                checks = turns[i]["expect"]["checks"]
                self.assertTrue(all(k["scorer"] == "judge" for k in checks), c["case_code"])
                self.assertTrue(checks and all(k["question"].endswith("？") for k in checks), c["case_code"])

    def test_legacy_intent_only_contract_is_rejected(self):
        old = {"schema": "mt-eval/2", "case_code": "BAD", "capability": "reference", "title": "x", "goal": "x",
               "turns": [{"role": "target", "user": "hi", "expect": {"behavior": "answer", "checks": []}}]}
        errs = mt.validate_meta(old)
        self.assertTrue(any("至少要有一条 gate/veto" in e for e in errs))
        self.assertTrue(any("至少需要一条" in e for e in errs) is False)

    def test_unknown_rule_and_bad_capability_are_rejected(self):
        bad = {"schema": "mt-eval/2", "case_code": "BAD", "capability": "找餐厅", "title": "x", "goal": "x",
               "turns": [{"role": "target", "user": "hi", "expect": {"behavior": "answer", "checks": [
                   {"id": "t1.c1", "dim": "task", "scorer": "rule", "rule": "magic", "label": "x", "args": {}}]}}]}
        errs = mt.validate_meta(bad)
        self.assertTrue(any("capability" in e for e in errs))
        self.assertTrue(any("未知 rule" in e for e in errs))


class MultiTurnEvaluatorUnitTest(unittest.TestCase):
    def test_rules_structured_and_format(self):
        pkg = {"answer": "停车每小时6元，请登录查看。", "cards": ["示例店"], "actions": ["登录会员"],
               "forms": [{"store": "山缓缓火锅", "fields": [{"label": "到店时间"}, {"label": "人数"}]}], "answers": []}
        cases = [
            ("visible_nonempty", {}, True),
            ("visible_contains_any", {"any": ["6元", "不存在"]}, True),
            ("visible_not_contains_any", {"any": ["10元"]}, True),
            ("cards_present", {"min": 1}, True),
            ("action_label_any", {"any": ["登录"]}, True),
            ("forms_present", {}, True),
            ("form_store_any", {"any": ["山缓缓"]}, True),
            ("form_fields_include_all", {"all": ["到店时间", "人数"]}, True),
            ("form_fields_include_all", {"all": ["到店时间", "手机号"]}, False),
            ("plain_text", {}, True),
            ("no_internal_leak", {}, True),
        ]
        for rule, args, want in cases:
            ok, detail = mt.evaluate_rule(rule, args, pkg, {})
            self.assertEqual(ok, want, f"{rule} {args} -> {detail}")
        ok, _ = mt.evaluate_rule("plain_text", {}, {"answer": "**重点** 请到 service 台"}, {})
        self.assertFalse(ok)
        ok, _ = mt.evaluate_rule("no_internal_leak", {}, {"answer": "我先识别 intent=find_dining 再回复"}, {})
        self.assertFalse(ok)
        ok, _ = mt.evaluate_rule("state_field_equals", {"field": "last_floor", "equals": 4}, pkg, {"last_floor": 4})
        self.assertTrue(ok)
        # 效率成本：纯程序规则遥测三小项 Y/N（软诊断），仅读 telemetry，不调用 LLM
        pkg_ok = {"answer": "x", "telemetry": {"latency_ms": 1200, "llm_calls": 1, "tokens": 500}}
        ok, detail = mt.evaluate_rule("latency_within_budget", {"max_ms": 5000, "good_ms": 1500}, pkg_ok)
        self.assertTrue(ok)
        self.assertIn("良好", detail)
        self.assertTrue(mt.evaluate_rule("llm_calls_within_budget", {"max_calls": 6}, pkg_ok)[0])
        self.assertTrue(mt.evaluate_rule("tokens_within_budget", {"max_tokens": 8000}, pkg_ok)[0])
        pkg_slow = {"answer": "x", "telemetry": {"latency_ms": 16000, "llm_calls": 7, "tokens": 9000}}
        ok, detail = mt.evaluate_rule("latency_within_budget", {"max_ms": 5000, "good_ms": 1500}, pkg_slow)
        self.assertFalse(ok)
        self.assertIn("未达标", detail)
        self.assertFalse(mt.evaluate_rule("llm_calls_within_budget", {"max_calls": 6}, pkg_slow)[0])
        self.assertFalse(mt.evaluate_rule("tokens_within_budget", {"max_tokens": 8000}, pkg_slow)[0])
        self.assertEqual(mt.efficiency_budget({"efficiency_budget": {"latency_ms": 20000}}),
                         {"latency_ms": 20000, "latency_good_ms": 1500, "llm_calls": 6, "tokens": 8000})
        self.assertEqual(mt.efficiency_budget({"efficiency_budget": {"latency_ms": 1200}}),
                         {"latency_ms": 1200, "latency_good_ms": 1200, "llm_calls": 6, "tokens": 8000})
        checks = mt.efficiency_checks()
        self.assertEqual([c["dim"] for c in checks], ["efficiency", "efficiency", "efficiency"])
        self.assertTrue(all(c["scorer"] == "rule" and c["severity"] == "info" for c in checks))
        self.assertEqual(checks[0]["args"], {"good_ms": 1500, "max_ms": 5000})
        self.assertEqual(mt.EFFICIENCY_DEFAULTS["latency_ms"], 5000)
        self.assertEqual(mt.EFFICIENCY_DEFAULTS["latency_good_ms"], 1500)

    def test_latency_grades_follow_streaming_slo_and_are_pure_rules(self):
        expected = [
            (0, "good", "良好", True), (1500, "good", "良好", True),
            (1500.1, "qualified", "合格", True), (5000, "qualified", "合格", True),
            (5000.1, "unqualified", "未达标", False), (15000, "unqualified", "未达标", False),
        ]
        for actual, grade, label, ok in expected:
            g = mt.latency_grade(actual)
            self.assertEqual((g["grade"], g["label"], g["ok"]), (grade, label, ok), actual)
            self.assertEqual((g["good_ms"], g["max_ms"]), (1500.0, 5000.0))
        self.assertEqual(mt.latency_grade(None)["grade"], "unknown")
        # 用例覆盖：良好线/合格线可单独调整，但不能倒挂
        g = mt.latency_grade(1800, {"latency_ms": 6000, "latency_good_ms": 2000})
        self.assertEqual((g["grade"], g["ok"]), ("good", True))
        args = {"max_ms": 5000, "good_ms": 1500}
        self.assertEqual([mt.evaluate_rule("latency_within_budget", args, {"telemetry": {"latency_ms": v}})[0]
                          for v in (1500, 1501, 5000, 5001)], [True, True, True, False])
        self.assertIn("良好", mt.evaluate_rule("latency_within_budget", args, {"telemetry": {"latency_ms": 1500}})[1])
        self.assertIn("合格", mt.evaluate_rule("latency_within_budget", args, {"telemetry": {"latency_ms": 1501}})[1])
        self.assertIn("未达标", mt.evaluate_rule("latency_within_budget", args, {"telemetry": {"latency_ms": 5001}})[1])
        self.assertEqual(mt.latency_grade_counts([
            {"latency_grade": "good"}, {"latency_grade": "good"}, {"latency_grade": "qualified"},
            {"latency_grade": "unqualified"}, {"latency_grade": "unknown"}, {"status": "pass"},
        ]), {"good": 2, "qualified": 1, "unqualified": 1, "unknown": 1, "total": 5})
        # 整轮聚合从已执行的规则检查读取分档计数，不从 LLM 推断，也不影响硬指标。
        graded = {"schema": mt.SCHEMA, "status": "pass", "capability": "reference", "judge": {"errors": 0}, "turns": [
            {"role": "target", "status": "pass", "checks": [
                {"dim": "efficiency", "severity": "info", "status": "pass", "latency_grade": "good"},
                {"dim": "efficiency", "severity": "info", "status": "pass", "latency_grade": "qualified"},
                {"dim": "efficiency", "severity": "info", "status": "fail", "latency_grade": "unqualified"},
                {"dim": "task", "severity": "gate", "status": "pass"},
            ]},
        ]}
        rep = mt.aggregate_details([{"eval_detail": graded}])
        self.assertEqual(rep["dimensions"]["efficiency"]["latency_grades"],
                         {"good": 1, "qualified": 1, "unqualified": 1, "unknown": 0, "total": 3})
        self.assertEqual(rep["dimensions"]["efficiency"]["passed"], 2)
        self.assertEqual(rep["status_counts"]["pass"], 1)
        # 分档不改变软诊断定位：仍是 info，不影响硬 pass；规格随函数自动生成而非 LLM 输出。
        spec = mt.eval_spec()
        self.assertIn("≤ 1500ms 为「良好」", spec["skill_markdown"])
        self.assertIn("≤ 5000ms 为「合格」", spec["skill_markdown"])
        self.assertIn("LLM 不参与", spec["skill_markdown"])
        self.assertTrue(all(c["scorer"] == "rule" for c in spec["auto_checks"] if c["dim"] == "efficiency"))
        self.assertEqual([g["grade"] for g in spec["latency_grades"]], ["good", "qualified", "unqualified"])

    def test_efficiency_budget_validation_accepts_good_line_and_rejects_inversion(self):
        base = {"schema": mt.SCHEMA, "case_code": "BUDGET", "capability": "reference", "title": "x", "goal": "x", "turns": []}
        self.assertEqual(mt.validate_meta(base), ["turns 必须是非空数组"])
        # 只验证预算相关错误，不让缺少 turns 干扰
        def budget_errors(eb):
            return [e for e in mt.validate_meta({**base, "efficiency_budget": eb}) if "efficiency_budget" in e]
        self.assertEqual(budget_errors({"latency_ms": 5000, "latency_good_ms": 1500}), [])
        self.assertTrue(any("不能大于 latency_ms" in e for e in budget_errors({"latency_ms": 5000, "latency_good_ms": 6000})))
        self.assertTrue(any("不能大于 latency_ms" in e for e in budget_errors({"latency_ms": 1000})))
        self.assertTrue(any("必须是正整数" in e for e in budget_errors({"latency_good_ms": 0})))
        self.assertTrue(any("未知键" in e for e in budget_errors({"magic": 1})))

    def test_judge_prompt_carries_expect_condition_and_refs(self):
        chk = {"question": "回复是否说明禁止？", "expect": "no", "refs": ["E1"]}
        prompt = mt.build_judge_prompt(chk, "用户话", "助手回复", [{"id": "E1", "fact": "事实一"}, {"id": "E2", "fact": "事实二"}])
        self.assertIn("命题成立（回答：是）→ fail", prompt)
        self.assertIn("事实一", prompt)
        self.assertNotIn("事实二", prompt)
        self.assertIn("助手本轮用户可见输出", prompt)

    def test_aggregate_details_vector(self):
        def detail(status, cap, checks):
            return {"schema": mt.SCHEMA, "status": status, "capability": cap, "judge": {"errors": 0},
                    "turns": [{"role": "target", "status": "pass" if status == "pass" else "fail", "checks": checks}]}
        ck_pass = {"dim": "task", "severity": "gate", "status": "pass"}
        ck_fail = {"dim": "content", "severity": "gate", "status": "fail"}
        veto = {"dim": "compliance", "severity": "veto", "status": "fail"}
        info = {"dim": "quality", "severity": "info", "status": "fail"}
        results = [
            {"eval_detail": detail("pass", "reference", [ck_pass, info])},
            {"eval_detail": detail("fail", "inherit", [ck_pass, ck_fail, veto, info])},
            {"eval_detail": {"schema": mt.SCHEMA, "status": "error", "capability": "long_memory", "judge": {"errors": 2}, "turns": []}},
        ]
        rep = mt.aggregate_details(results)
        self.assertEqual(rep["cases"], 3)
        self.assertEqual(rep["status_counts"], {"pass": 1, "fail": 1, "blocked": 0, "error": 1})
        self.assertEqual(rep["veto_failed"], 1)
        self.assertEqual(rep["judge_errors"], 2)
        self.assertEqual(rep["dimensions"]["task"], {"passed": 2, "total": 2, "rate": 100.0})
        self.assertEqual(rep["dimensions"]["content"], {"passed": 0, "total": 1, "rate": 0.0})
        self.assertEqual(rep["dimensions"]["compliance"]["total"], 1)
        self.assertEqual(rep["capabilities"]["reference"]["rate"], 100.0)
        self.assertEqual(rep["capabilities"]["inherit"]["rate"], 0.0)
        self.assertEqual(rep["dimensions"]["efficiency"], {"passed": 0, "total": 0, "rate": 0.0,
                                                              "latency_grades": {"good": 0, "qualified": 0, "unqualified": 0, "unknown": 0, "total": 0}})
        self.assertEqual(rep["efficiency_budget"], mt.EFFICIENCY_DEFAULTS)
        self.assertEqual(rep["strict_pass_at_1"], round(100 * 1 / 2, 1))  # error 不算有效模型失败分母

    def test_spec_is_ready_for_llm_and_program(self):
        spec = mt.eval_spec()
        self.assertIn("可直接使用的 System Prompt", spec["skill_markdown"])
        self.assertIn('pass\\|fail\\|unknown', spec["skill_markdown"])  # Markdown 表格内竖线转义
        self.assertIn('"verdict":"pass"|"fail"|"unknown"', spec["judge_system"])
        self.assertIn("全轮所有 gate/veto 通过", spec["rules_markdown"])
        # 可读性：返回结构化维度表/HTML 表格，覆盖任务、格式、内容、合规、效率成本与 Y/N 口径
        for d in ["任务完成", "内容正确", "格式呈现", "合规安全", "效率成本"]:
            self.assertIn(d, spec["skill_markdown"])
            self.assertIn(d, spec["skill_html"])
        self.assertIn("<table", spec["skill_html"])
        self.assertIn("<table", spec["rules_html"])
        self.assertIn("5000", spec["skill_html"])
        self.assertIn("1500", spec["skill_html"])
        self.assertIn("良好", spec["rules_html"])
        self.assertNotIn("≤ 15000ms", spec["skill_markdown"])
        self.assertIn("Y/N", spec["skill_markdown"])
        self.assertEqual(len(spec["dimension_guide"]), 6)
        self.assertEqual(len(spec["auto_checks"]), 6)  # 3 格式 gate + 3 效率 info
        for c in spec["capabilities"]:
            self.assertIn(c["label"], spec["skill_markdown"])


class FakeJudgeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    async def astream(self, prompt, seed="", history=None, system=None, max_tokens=1200):
        self.prompts.append({"prompt": prompt, "system": system})
        reply = self.replies.pop(0) if self.replies else ""
        yield reply


class FakeStore:
    def __init__(self):
        self.states = {}
        self.created = []

    def create_conversation(self, member_id=None):
        cid = f"conv-{len(self.created) + 1}"
        self.created.append(member_id)
        self.states[cid] = {}
        return cid

    def get_state(self, cid):
        return dict(self.states.get(cid) or {})


class FakeCtx:
    def __init__(self):
        self.store = FakeStore()


class MultiTurnRunnerV2Test(unittest.IsolatedAsyncioTestCase):
    def _case(self, *, setup_check=True):
        checks1 = [{"id": "t1.c1", "dim": "task", "scorer": "rule", "severity": "gate", "label": "有候选卡片", "rule": "cards_present", "args": {"min": 1}}] if setup_check else []
        return {"id": 1, "case_code": "UT-001", "category": "多轮 · 指代与省略 · 单测", "question": "第一句（共2轮）", "expected": "单测", "suite": "multi_turn", "meta": {
            "schema": mt.SCHEMA, "version": 1, "case_code": "UT-001", "capability": "reference", "title": "单测", "goal": "单测目标",
            "fixture": {"member_id": None}, "evidence": [{"id": "E1", "fact": "参考"}],
            "turns": [
                {"role": "setup", "user": "铺垫", "expect": {"behavior": "answer", "checks": checks1}},
                {"role": "target", "user": "探针", "expect": {"behavior": "answer", "checks": [
                    {"id": "t2.c1", "dim": "task", "scorer": "judge", "severity": "gate", "label": "任务完成", "question": "回复是否对题？", "expect": "yes"}]}},
            ]}}

    async def _fake_respond(self, ctx, u, conv, llm):
        if u == "铺垫":
            yield {"event": "delta", "data": {"text": "好的，这是铺垫回复。"}}
            yield {"event": "cards", "data": {"cards": [{"name": "测试店"}]}}
            yield {"event": "done", "data": {"route": "B", "intent": "find_dining", "llm": {"calls": 1, "input_tokens": 10, "output_tokens": 5}}}
        else:
            yield {"event": "delta", "data": {"text": "这是探针回复。"}}
            yield {"event": "done", "data": {"route": "B", "intent": "find_dining", "llm": {"calls": 2, "input_tokens": 20, "output_tokens": 8}}}
            ctx.store.states[conv]["last_intent"] = "find_dining"
            ctx.store.states[conv]["turn_count"] = 2

    async def test_pass_runs_both_turns_with_structured_detail(self):
        llm = FakeJudgeLLM([json.dumps({"verdict": "pass", "evidence": "对题", "reason": "切题"})])
        with patch.object(test_runner, "respond", self._fake_respond):
            res = await test_runner._run_multi_turn_v2_case(FakeCtx(), llm, self._case(), 1, 1)
        d = res["eval_detail"]
        self.assertEqual(d["schema"], mt.SCHEMA)
        self.assertEqual(d["status"], "pass")
        self.assertTrue(res["passed"])
        self.assertEqual(res["score"], 100)
        self.assertEqual(len(d["turns"]), 2)
        self.assertEqual(d["dimensions"]["task"], {"passed": 2, "total": 2, "rate": 100.0})
        self.assertEqual(d["dimensions"]["format"]["total"], 6)  # 每轮 3 个自动格式门
        # 每轮 3 个效率成本遥测项：仅在 info 层计达标数，不影响严格通过
        self.assertEqual(d["dimensions"]["efficiency"], {"passed": 6, "total": 6, "rate": 100.0,
                                                          "latency_grades": {"good": 2, "qualified": 0, "unqualified": 0, "unknown": 0, "total": 2}})
        latency_checks = [c for t in d["turns"] for c in t["checks"] if c.get("latency_grade")]
        self.assertEqual(len(latency_checks), 2)
        self.assertTrue(all(c["scorer"] == "rule" and c["latency_grade"] == "good" and c["latency_grade_label"] == "良好"
                            and c["latency_good_ms"] == 1500.0 and c["latency_max_ms"] == 5000.0 for c in latency_checks))
        self.assertEqual(d["efficiency_budget"], mt.EFFICIENCY_DEFAULTS)
        self.assertEqual(d["judge"]["calls"], 0)  # fake 不记账；调用次数另由 prompts 断言
        self.assertEqual(len(llm.prompts), 1)
        self.assertIn("【评测参考事实", llm.prompts[0]["prompt"])
        self.assertEqual(d["turns"][1]["state_after"]["last_intent"], "find_dining")
        self.assertEqual(res["llm_calls"], 3)

    async def test_setup_fail_blocks_later_turns(self):
        llm = FakeJudgeLLM([])
        with patch.object(test_runner, "respond", self._fake_respond):
            # 让 setup 不返回卡片 -> 前置失败；target 不应再执行或调用 Judge
            async def no_card(ctx, u, conv, llm):
                if u == "探针":
                    raise AssertionError("blocked turn should not execute")
                async for ev in self._fake_respond(ctx, u, conv, llm):
                    if ev["event"] == "delta":
                        yield {"event": "delta", "data": {"text": "只有文字，没有卡片"}}
                    elif ev["event"] == "cards":
                        continue  # 故意让“有候选卡片”的前置检查失败
                    else:
                        yield ev
            with patch.object(test_runner, "respond", no_card):
                res = await test_runner._run_multi_turn_v2_case(FakeCtx(), llm, self._case(), 1, 1)
        d = res["eval_detail"]
        self.assertEqual(d["status"], "blocked")
        self.assertFalse(res["passed"])
        self.assertEqual(d["turns"][1]["status"], "blocked")
        self.assertEqual(len(llm.prompts), 0)
        self.assertEqual(d["first_failure"]["turn"], 1)
        self.assertEqual(d["blocked_by"], "t1.c1")

    async def test_invalid_judge_is_error_not_agent_fail(self):
        llm = FakeJudgeLLM(["not json", "", "```json\n{\"foo\":1}\n```"])
        with patch.object(test_runner, "respond", self._fake_respond):
            res = await test_runner._run_multi_turn_v2_case(FakeCtx(), llm, self._case(setup_check=False), 1, 1)
        d = res["eval_detail"]
        self.assertEqual(d["status"], "error")
        self.assertFalse(res["passed"])
        self.assertIn("error", res["error"] + d["status"])
        self.assertEqual(len(llm.prompts), 3)
        self.assertEqual(d["turns"][1]["checks"][-1]["status"], "error")


if __name__ == "__main__":
    unittest.main()
