# -*- coding: utf-8 -*-
"""P0 增长底座：激活口径、场景欢迎、周报生成。"""
from __future__ import annotations

import unittest

from app.services import growth


class GrowthDefinitionsTest(unittest.TestCase):
    def test_meaningful_message_excludes_pure_greetings_thanks_acks(self):
        for x in ("你好", "您好！", "谢谢", "谢谢你呀", "好的", "嗯嗯", "ok", "在吗", "🙏"):
            self.assertFalse(growth.is_meaningful_message(x), x)
        for x in ("3楼有什么适合带娃的餐厅", "停车怎么收费", "规划逛场路线", "周末想带爸妈吃饭"):
            self.assertTrue(growth.is_meaningful_message(x), x)

    def test_effective_reply_excludes_fallback_greeting_complaint_chitchat(self):
        ok = {"route": "B", "intent": "find_dining"}
        self.assertTrue(growth.is_effective_reply(ok, 30))
        self.assertFalse(growth.is_effective_reply(ok, 3))  # 太短空泛
        for intent in ("greeting", "chitchat", "complaint", "fallback", "human_transfer", "out_of_domain"):
            self.assertFalse(growth.is_effective_reply({"route": "X", "intent": intent}, 80), intent)
        self.assertFalse(growth.is_effective_reply({"route": "B", "intent": "find_dining", "source": "fallback"}, 80))
        # X 链路的应急安全指引仍有实质价值，应算有效回答
        self.assertTrue(growth.is_effective_reply({"route": "X", "intent": "emergency_lost_person", "source": "fixed_safety_script"}, 60))

    def test_welcome_is_scene_aware_and_first_session_guided(self):
        d = growth.welcome_payload(visitor_id="", entry="dining")
        self.assertTrue(d["ok"] and d["is_new"] is True)  # demo 无 DB：按首次欢迎内容返回
        self.assertIn("第一次来", d["headline"])
        self.assertEqual(d["prompts"][0]["label"], "找家好吃的店")
        p = growth.welcome_payload(visitor_id="", entry="parking")
        self.assertEqual(p["prompts"][0]["label"], "停车与到达")
        self.assertEqual({x["label"] for x in d["prompts"]}, {"规划逛场路线", "找家好吃的店", "停车与到达", "会员权益"})

    def test_report_markdown_has_business_value_actions_and_improvement(self):
        data = {"days": 7, "generated_at_local": "2026-12-28 22:00",
                "metrics": {"visitors": 12, "sessions": 15, "new_visitors": 8, "user_messages": 22,
                            "effective_replies": 18, "ineffective_replies": 2, "assistant_replies": 20,
                            "effective_answer_rate": 90.0, "activated_visitors": 4, "first_visit_activation_rate": 50.0,
                            "value_action_rate": 33.3, "card_impressions": 40, "card_clicks": 6, "card_ctr": 15.0,
                            "action_clicks": 5, "action_ctr": 10.0, "form_impressions": 3, "form_starts": 2,
                            "form_submit_success": 1, "bind_plate_success": 1, "feedback_up": 7, "feedback_down": 1,
                            "satisfaction_rate": 87.5, "avg_latency_ms": 1800, "total_tokens": 15000,
                            "cost_per_effective_token": 833.3},
                "compare": {"first_visit_activation_rate": {"delta_pp": 12.5}, "visitors": {"delta_pct": 20.0}},
                "funnel": [{"label": "进入会话", "count": 12, "rate_from_prev": 100, "rate_from_top": 100},
                           {"label": "真实提问", "count": 10, "rate_from_prev": 83.3, "rate_from_top": 83.3},
                           {"label": "获得有效回答", "count": 9, "rate_from_prev": 90, "rate_from_top": 75},
                           {"label": "首访激活", "count": 4, "rate_from_prev": 44.4, "rate_from_top": 33.3},
                           {"label": "完成深度行动", "count": 2, "rate_from_prev": 50, "rate_from_top": 16.7}],
                "intents": [{"label": "找餐厅", "intent_code": "find_dining", "replies": 9, "effective": 8, "avg_ms": 1700}]}
        md = growth.build_report(data)
        for key in ("商户价值周报", "12 位用户", "90.0%", "首访激活率 50.0%", "较上期 +12.5 个百分点", "卡片曝光 40 次", "有用 7 / 没用 1", "找餐厅", "无效/兜底", "口径说明"):
            self.assertIn(key, md)
        self.assertIn("| 进入会话 | 12 | 100% | 100% |", md)


DINING_HISTORY = [
    {"role": "user", "content": "3楼有什么适合带娃的餐厅"},
    {"role": "assistant", "content": "推荐云望精致中式料理和稻香小馆，都在3楼，有宝宝椅，营业到22:00。"},
]
DINING_HOOK = {"hook_types": ["action", "followup_chips"], "hook_texts": ["看看清淡的餐厅", "帮我规划逛场路线"]}


class GrowthV2DefinitionsTest(unittest.TestCase):
    def test_continuation_requires_prior_assistant_and_meaningful_message(self):
        self.assertEqual(growth.classify_continuation("那家几点关门？", [], "free_text"), "")
        self.assertEqual(growth.classify_continuation("你好", DINING_HISTORY, "free_text"), "")
        # 历史必须以助手回复结尾，避免把中断/异常后的新消息误当续聊
        self.assertEqual(growth.classify_continuation("那家几点关门？", DINING_HISTORY[:1], "free_text"), "")

    def test_hook_followup_explicit_chip_or_accepting_offer(self):
        self.assertEqual(growth.classify_continuation("看看清淡的餐厅", DINING_HISTORY, "hook"), "hook_followup")
        self.assertEqual(growth.classify_continuation("看看清淡的餐厅", DINING_HISTORY, "free_text", DINING_HOOK), "hook_followup")
        self.assertEqual(growth.classify_continuation("好的，帮我规划逛场路线", DINING_HISTORY, "free_text", DINING_HOOK), "hook_followup")
        self.assertEqual(growth.classify_continuation("要，麻烦了", DINING_HISTORY, "free_text", DINING_HOOK), "hook_followup")
        # 助手主动邀请，但用户并未接受 → 不误判为钩子
        self.assertNotEqual(growth.classify_continuation("算了，换一家吧", DINING_HISTORY, "free_text", DINING_HOOK), "hook_followup")

    def test_supply_followup_reference_revision_or_short_ellipsis(self):
        for text in ("那家几点关门？", "这家有宝宝椅吗？", "算了，还是换一家吧", "人均改成100以内", "几点关门？", "有包间吗？"):
            self.assertEqual(growth.classify_continuation(text, DINING_HISTORY, "free_text", DINING_HOOK), "supply_followup", text)

    def test_independent_new_topic_is_not_counted_as_supply_or_hook(self):
        for text in ("停车怎么收费", "商场营业时间是几点", "会员积分怎么用", "帮我开发票", "附近有停车场吗"):
            self.assertEqual(growth.classify_continuation(text, DINING_HISTORY, "free_text"), "new_topic", text)

    def test_funnel_object_professional_names_layers_rates_and_baseline(self):
        raw = [("reach_users", "入口触达用户数", "Reach Users", 200), ("entry_users", "首访进站用户数", "Entry Users", 100),
               ("first_question_users", "首问用户数", "First-Asked Users", 60), ("effective_answer_users", "首答有效用户数", "Effectively-Answered Users", 54),
               ("activated_users", "首访激活用户数", "Activated Users", 30)]
        rates = [("entry_conversion_rate", "入口引流率", "首访进站用户数 ÷ 入口触达用户数", 50.0),
                 ("first_question_rate", "首问转化率", "首问用户数 ÷ 首访进站用户数", 60.0),
                 ("first_answer_effectiveness_rate", "首答有效率", "首答有效用户数 ÷ 首问用户数", 90.0),
                 ("activation_conversion_rate", "激活转化率", "首访激活用户数 ÷ 首答有效用户数", 55.6)]
        f = growth._funnel_obj("新客首访激活漏斗", "NVAF", "desc", raw, rates,
                               [("first_visit_activation_rate", "首访激活率", 30.0)])
        self.assertEqual([x["label"] for x in f["layers"]], [x[1] for x in raw])
        self.assertIsNone(f["layers"][0]["rate_from_prev"])
        self.assertEqual(f["layers"][1]["rate_from_prev"], 50.0)
        self.assertEqual(f["layers"][1]["code"], "nvaf_entry_users")
        self.assertEqual([x["label"] for x in f["rates"]], ["入口引流率", "首问转化率", "首答有效率", "激活转化率"])
        self.assertEqual(f["rates"][1]["formula"], "首问用户数 ÷ 首访进站用户数")
        self.assertEqual(f["overall"][0]["label"], "首访激活率")

    def test_report_uses_new_dual_funnel_names_and_professional_rates(self):
        def f(name, code, raw, rates, overall):
            return growth._funnel_obj(name, code, "desc", raw, rates, overall)
        acq = f("新客首访激活漏斗", "NVAF", [("reach_users", "入口触达用户数", "Reach Users", 200), ("entry_users", "首访进站用户数", "Entry Users", 100),
                  ("first_question_users", "首问用户数", "First-Asked Users", 60), ("effective_answer_users", "首答有效用户数", "Effectively-Answered Users", 54),
                  ("activated_users", "首访激活用户数", "Activated Users", 30)],
                [("entry_conversion_rate", "入口引流率", "x", 50.0), ("first_question_rate", "首问转化率", "x", 60.0),
                 ("first_answer_effectiveness_rate", "首答有效率", "x", 90.0), ("activation_conversion_rate", "激活转化率", "x", 55.6)],
                [("first_visit_activation_rate", "首访激活率", 30.0), ("reach_to_activation_rate", "新客触达激活率", 15.0)])
        ret = f("存量用户复访价值漏斗", "RUVF", [("opening_cohort_users", "期初存量用户数", "Opening Cohort Users", 80), ("returned_users", "复访回流用户数", "Returned Users", 24),
                  ("returning_question_users", "复访提问用户数", "Returning Question Users", 16), ("returning_served_users", "复访有效应答用户数", "Returning Served Users", 14),
                  ("returning_value_users", "复访价值用户数", "Returning Value Users", 6)],
                [("return_rate", "复访回流率", "x", 30.0), ("returning_question_rate", "复访提问率", "x", 66.7),
                 ("returning_effectiveness_rate", "复访应答有效率", "x", 87.5), ("returning_value_conversion_rate", "复访价值转化率", "x", 42.9)],
                [("cohort_value_reactivation_rate", "存量价值唤醒率", 7.5)])
        md = growth.build_report({"days": 7, "metrics": {}, "funnels": {"acquisition": acq, "returning": ret}})
        for key in ("新客首访激活漏斗（NVAF）", "存量用户复访价值漏斗（RUVF）", "入口触达用户数", "首答有效用户数", "首访激活用户数",
                    "入口引流率 50.0%", "首问转化率 60.0%", "首答有效率 90.0%", "激活转化率 55.6%", "新客触达激活率 15.0%",
                    "复访回流率 30.0%", "复访提问率 66.7%", "复访应答有效率 87.5%", "复访价值转化率 42.9%", "存量价值唤醒率 7.5%",
                    "| 入口触达用户数 | 200 | — | 100.0% |", "| 首访进站用户数 | 100 | 50.0% | 50.0% |"):
            self.assertIn(key, md)

    def test_new_events_are_whitelisted_and_labelled(self):
        for ev in ("entry_exposure", "game_start", "game_complete", "game_to_chat_click"):
            self.assertIn(ev, growth.CLIENT_EVENTS)
            self.assertIn(ev, growth.EVENT_LABELS)
        for ev in ("revisit", "session_end", "feedback_clear"):
            self.assertNotIn(ev, growth.CLIENT_EVENTS)  # 会话/反馈由后端权威写入
            self.assertIn(ev, growth.EVENT_LABELS)


if __name__ == "__main__":
    unittest.main()
