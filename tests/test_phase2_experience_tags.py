# -*- coding: utf-8 -*-
"""结构化门店体验标签：证据抽取与餐饮重排消费优先级。"""
from __future__ import annotations

import unittest

from app.services import dining_advisor
from app.services.experience_tags import extract_candidates


def _doc(text, cat="日本料理", name="测试店"):
    return {"code": "T1", "name": name, "store_category": cat, "avg_price": 80, "rating": 4.6, "is_hot": False,
            "texts": [text], "text": text, "chunk": None}


class TagExtractionTest(unittest.TestCase):
    def test_explicit_text_produces_evidence_backed_tags(self):
        text = "本店口味清淡不油腻，适合一人食，出餐节奏快，店内设宝宝椅，也有素食可选。"
        tags = {(t["dimension"], t["tag"]): t for t in extract_candidates(_doc(text))}
        for key in [("taste", "清淡倾向"), ("scene", "一人食"), ("scene", "快出餐"), ("facility", "宝宝椅"), ("dietary", "素食可选")]:
            self.assertIn(key, tags)
            self.assertTrue(tags[key]["evidence"], key)
            self.assertGreaterEqual(tags[key]["confidence"], 0.85, key)
            self.assertEqual(tags[key]["review_status"], "auto")
            self.assertEqual(tags[key]["source"], "extracted_from_profile")

    def test_category_rule_is_lower_confidence_and_still_has_evidence(self):
        tags = extract_candidates(_doc("普通介绍文本，无口味关键词", cat="寿司", name="某寿司"))
        light = next(t for t in tags if t["dimension"] == "taste" and t["tag"] == "清淡倾向")
        self.assertIn("品类=寿司", light["evidence"]); self.assertLess(light["confidence"], 0.85)

    def test_family_dinner_is_not_child_friendly_evidence(self):
        tags = extract_candidates(_doc("环境明亮，适合家庭聚餐、朋友聚餐。", cat="咖啡", name="某咖啡"))
        self.assertFalse(any(t["tag"] == "亲子友好" for t in tags))
        tags2 = extract_candidates(_doc("店内提供宝宝椅和儿童餐，适合带孩子。", cat="其他中餐", name="某餐厅"))
        self.assertTrue(any(t["tag"] == "亲子友好" for t in tags2))

    def test_review_hints_expose_evidence_risks(self):
        from app.services.experience_tags import review_hints
        h = review_hints({"review_status": "auto", "tag": "清淡倾向", "confidence": 0.92, "evidence": "推荐菜品1：某店的大拌菜，售价34元"})
        self.assertTrue(any("单个菜品" in x for x in h), h)
        h2 = review_hints({"review_status": "auto", "tag": "久坐聊天", "confidence": 0.72, "evidence": "品类=咖啡（慢食规则）"})
        self.assertTrue(any("低置信" in x for x in h2) and any("不限时" in x for x in h2), h2)
        self.assertEqual(review_hints({"review_status": "approved", "tag": "清淡倾向", "confidence": 0.7}), [])

    def test_no_evidence_no_tag_no_fabrication(self):
        tags = extract_candidates(_doc("环境明亮整洁。", cat="其他中餐", name="普通店"))
        self.assertEqual([t for t in tags if t["tag"] in ("宝宝椅", "婴儿车可入", "素食可选", "清淡倾向")], [])


class AdvisorStructuredConsumptionTest(unittest.TestCase):
    def test_missing_or_rejected_structured_tag_suppresses_positive_regex(self):
        doc = _doc("寿司，口味清淡不油，适合一人食")
        prefs = {"taste": ["清淡"], "scene": ["一人食"]}
        # 旧文档没有 _tags_loaded：兼容原文规则
        score_legacy, matched_legacy, _ = dining_advisor._score(doc, prefs)
        self.assertGreaterEqual(score_legacy, 8.0); self.assertTrue(matched_legacy)
        # 新文档已加载结构化标签，但没有任何有效标签（例如都被驳回）：不能用原文正则复活正向断言
        doc2 = dict(doc, _tags_loaded=True, experience_tags=[])
        score_empty, matched_empty, unknown_empty = dining_advisor._score(doc2, prefs)
        self.assertFalse(any("结构化标签" in m for m in matched_empty)); self.assertLess(score_empty, score_legacy)
        self.assertTrue(any("未查到明确" in x for x in unknown_empty))

    def test_approved_structured_tags_drive_positive_scores(self):
        doc = _doc("原文即使不含关键词，也以审核标签为准", cat="其他中餐")
        doc["_tags_loaded"] = True
        doc["experience_tags"] = [
            {"dimension": "taste", "tag": "清淡倾向", "evidence": "运营核实：清蒸/白灼为主", "review_status": "approved"},
            {"dimension": "scene", "tag": "一人食", "evidence": "运营核实：设吧台单人位", "review_status": "approved"},
        ]
        score, matched, _ = dining_advisor._score(doc, {"taste": ["清淡"], "scene": ["一人食"]})
        joined = "；".join(matched)
        self.assertIn("结构化标签：清淡倾向", joined); self.assertIn("结构化标签：一人食", joined)
        self.assertGreaterEqual(score, 8.0)

    def test_structured_tag_negative_rules_still_apply(self):
        doc = {"code": "T2", "name": "重辣川菜", "store_category": "川菜馆", "avg_price": 80, "rating": 4.5, "is_hot": False,
               "texts": [], "text": "川菜，麻辣重油回锅肉", "_tags_loaded": True,
               "experience_tags": [{"dimension": "taste", "tag": "清淡倾向", "evidence": "错误标签测试", "review_status": "approved"}]}
        score, _, unknown = dining_advisor._score(doc, {"taste": ["清淡"]})
        self.assertTrue(any("不符" in x for x in unknown)); self.assertLess(score, 0)


if __name__ == "__main__":
    unittest.main()
