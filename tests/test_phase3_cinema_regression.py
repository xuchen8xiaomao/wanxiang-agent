# -*- coding: utf-8 -*-
"""真实对话缺陷回归：吃完饭有电影看吗 → 不能只判餐饮/否认有影院。"""
from __future__ import annotations
import re
import unittest
from app.core import intent
from app.core.nlu import extract_slots
from app.services.query_preprocess import strip_temporal_background


class CinemaRegressionTest(unittest.TestCase):
    def test_movie_question_with_completed_meal_background_is_only_find_store(self):
        text = "吃完饭有电影看吗"
        # “吃完饭”是已完成的时间背景，不是请助手推荐吃饭地点
        cleaned = strip_temporal_background(text)
        self.assertEqual(cleaned, "有电影看吗")
        hits = [code for pattern, code in intent.RULES if re.search(pattern, cleaned)]
        self.assertIn("find_store", hits)
        self.assertNotIn("find_dining", hits)
        self.assertEqual(extract_slots(text).get("category"), "影院")

    def test_completed_meal_background_variants_are_not_dining_intent(self):
        for text, expected_clean in [("吃过饭了想去看电影", "想去看电影"), ("饭后有什么电影推荐", "有什么电影推荐"),
                                      ("用餐后想逛街", "想逛街"), ("吃完了想看个电影", "想看个电影")]:
            cleaned = strip_temporal_background(text)
            self.assertEqual(cleaned, expected_clean)
            hits = [code for pattern, code in intent.RULES if re.search(pattern, cleaned)]
            self.assertNotIn("find_dining", hits, text)

    def test_real_dining_request_is_preserved_with_background(self):
        cleaned = strip_temporal_background("想吃火锅，吃完饭想看电影")
        self.assertIn("想吃火锅", cleaned)
        hits = [code for pattern, code in intent.RULES if re.search(pattern, cleaned)]
        self.assertIn("find_dining", hits); self.assertIn("find_store", hits)

    def test_direct_cinema_wording_and_entertainment_category(self):
        self.assertEqual(extract_slots("商场里有电影院吗").get("category"), "影院")
        self.assertEqual(extract_slots("哪里可以看电影").get("category"), "影院")
        self.assertEqual(extract_slots("想去看电影").get("category"), "影院")


if __name__ == "__main__":
    unittest.main()
