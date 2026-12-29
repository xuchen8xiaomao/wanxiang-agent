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


if __name__ == "__main__":
    unittest.main()
