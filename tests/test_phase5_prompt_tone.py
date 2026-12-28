# -*- coding: utf-8 -*-
"""主回答生成 prompt：情绪/场景回应、原话与检索串分离、自动质检不误伤温度。"""
from __future__ import annotations

import unittest

from app.adapters.llm import SYSTEM_PROMPT
from app.core.generation import build_prompt
from app.services import output_planner, reply_review
from tools.seed_config import SCRIPTS


class MainAnswerPromptToneTest(unittest.TestCase):
    def test_prompt_requires_emotion_and_scene_aware_openings(self):
        for key in ("用户本轮原话", "共情", "疲惫、烦躁", "开心、期待", "带娃", "陪爸妈",
                    "普通事实问题", "不要重复问候", "不油腻", "不编造", "口语化", "纯文本"):
            self.assertIn(key, SYSTEM_PROMPT, key)
        # 温度不能冲淡事实、多轮与隐私的旧边界
        for key in ("只依据【资料】", "价格", "评分", "库存", "多轮", "并列需求", "会员隐私"):
            self.assertIn(key, SYSTEM_PROMPT, key)

    def test_prompt_gives_concrete_contrast_not_only_abstract_adjectives(self):
        self.assertIn("以下是4楼餐厅推荐", SYSTEM_PROMPT)  # 反例：报告腔
        self.assertIn("逛累了想坐下来好好吃一顿", SYSTEM_PROMPT)  # 正例：自然开场
        self.assertIn("心里烦的时候想吃点甜的", SYSTEM_PROMPT)

    def test_two_arg_build_prompt_backward_compatible(self):
        out = build_prompt("4楼有什么好吃的", "资料A")
        self.assertEqual(out, "【资料】\n资料A\n\n【用户问题】\n4楼有什么好吃的\n")

    def test_original_tone_survives_when_retrieval_strips_courtesy(self):
        out = build_prompt("逛了一上午有点累了 4楼有什么好吃的推荐吗", "资料A",
                           user_original="谢谢您！逛了一上午有点累了，4楼有什么好吃的推荐吗？")
        self.assertIn("【用户本轮原话】\n谢谢您！逛了一上午有点累了", out)
        self.assertIn("【检索用问题", out)
        self.assertIn("开场、称呼、情绪回应以用户原话为准", out)

    def test_resolved_pronoun_question_is_kept_for_facts_original_kept_for_tone(self):
        out = build_prompt("辽河渡口·非遗东北菜几点关门", "资料A",
                           user_original="那家好累啊，它几点关门呀？")
        self.assertIn("那家好累啊，它几点关门呀？", out)
        self.assertIn("【检索用问题", out)
        self.assertIn("辽河渡口·非遗东北菜几点关门", out)

    def test_punctuation_only_difference_does_not_duplicate_prompt(self):
        out = build_prompt("4楼有什么好吃的", "资料A", user_original="4楼有什么好吃的？")
        self.assertIn("4楼有什么好吃的？", out)
        self.assertNotIn("【检索用问题", out)

    def test_composer_preserves_warmth_and_review_does_not_penalize_it(self):
        self.assertIn("保留主回答草稿里已经自然接住用户情绪/场景的开场和温度", output_planner.BLOCK_SYSTEM)
        self.assertIn("贴合用户场景", output_planner.SYSTEM)
        self.assertIn("不算无关噪声", reply_review.SYSTEM)

    def test_pure_greeting_script_is_warm_invitation_not_brochure(self):
        greeting = dict((k, c) for k, _t, c in SCRIPTS)["greeting"]
        self.assertIn("很高兴陪您逛", greeting)
        self.assertIn("说说今天想怎么逛", greeting)
        self.assertNotIn("智能助手", greeting)


if __name__ == "__main__":
    unittest.main()
