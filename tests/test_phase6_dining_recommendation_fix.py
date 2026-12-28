# -*- coding: utf-8 -*-
"""“打完球吃点东西”Badcase 回归：正餐优先、同店证据、不把局部检索说成全库。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core.nlu import Card, _cards_from_chunks
from app.core.turn_context import DiningAdvice
from app.data.store import Chunk, StoreInfo
from app.domains.base import DomainRequest
from app.domains import store as store_domain
from app.services import dining_advisor as da
from app.adapters.llm import SYSTEM_PROMPT


def _doc(code, name, cat, rating, price=100, floor=6, hot=False, text=None):
    txt = text or f"{name}：{cat}，{floor}楼，人均{price}元，评分{rating}"
    chunk = Chunk(block_id=int(code), store_code=code, kind="profile", status="online",
                  biz_category="餐饮美食", floor=floor, text=txt)
    return {"code": code, "name": name, "store_category": cat, "avg_price": price, "rating": rating,
            "is_hot": hot, "texts": [txt], "text": txt, "chunk": chunk}


class GenericDiningRankingTest(unittest.TestCase):
    def _docs(self):
        return [
            _doc("601", "乾门涮肉·老北京新火锅", "餐饮", 0, 96, text="主营文创礼品"),  # 旧脏记录：正常已在库中下线，这里验证逻辑也不把它抬上来
            _doc("1660", "乾门涮肉·老北京新火锅", "老北京火锅", 4.4, 96, text="老北京火锅，铜锅清汤，适合家庭聚餐"),
            _doc("1442", "Jooce Market", "茶饮果汁", 4.4, 31, 4, text="鲜果茶，茶饮果汁招牌"),
            _doc("1502", "哈根达斯", "冰淇淋", 4.6, 49, 5, text="单球冰淇淋"),
            _doc("1513", "The Perfect Pop", "零食", 3.4, 94, 5, text="肉脯、坚果"),
            _doc("1610", "树夏", "茶饮果汁", 4.3, 20, 6, text="鲜果茶、纯茶"),
            _doc("1423", "力道山日式烧肉·蒲烧活鳗", "日本料理", 4.9, 153, 4, text="日式烧肉、蒲烧活鳗"),
            _doc("1504", "喜鼎海胆水饺", "海鲜", 4.9, 168, 5, text="海胆水饺、清蒸海鱼"),
            _doc("1640", "玲婧胡同餐厅", "西餐", 4.8, 94, 6, text="牛排、西餐"),
        ]

    def test_open_recommendation_prefers_meals_by_reputation_and_excludes_drinks_snacks(self):
        ctx = SimpleNamespace(dining=DiningAdvice())
        query = "我周六要去附近打球，打完球去商场吃点东西有什么推荐"
        with patch.object(da, "_load_docs", return_value=self._docs()):
            out, notes = da.rerank_dining(ctx, "find_dining", query, {"category": "餐饮"}, [])
        codes = [c.store_code for c, _ in out[:5]]
        # 正餐优先：茶饮/冰淇淋/零食不占主推荐位；旧脏记录无评分不排前面
        self.assertEqual(codes[:3], ["1423", "1504", "1640"])
        for bad in ("1442", "1502", "1513", "1610"):
            self.assertNotIn(bad, codes)
        self.assertNotEqual(codes[0], "601")
        self.assertTrue(ctx.dining.generic)
        self.assertIn("正餐优先", notes[0])
        self.assertIn("已过滤茶饮/甜品/零食", notes[0])
        # 推荐依据来自评分/热门，不编造“热乎”“高蛋白”等用户没提/资料未证的口味场景
        self.assertIn("口碑评分较高", ctx.dining.ranked["1423"]["matched"][0])
        self.assertEqual(ctx.dining.ranked["1423"]["unknown"], [])

    def test_explicit_sweet_craving_still_uses_original_taste_preferences(self):
        ctx = SimpleNamespace(dining=DiningAdvice())
        with patch.object(da, "_load_docs", return_value=self._docs()):
            out, notes = da.rerank_dining(ctx, "find_dining", "想吃点甜的让自己开心一下", {"category": "餐饮"}, [])
        codes = [c.store_code for c, _ in out[:3]]
        self.assertFalse(ctx.dining.generic)
        self.assertIn("1502", codes)  # 明确要甜时，冰淇淋/甜食回到候选
        self.assertIn("餐饮体验重排", notes[0])


class EvidenceAttributionTest(unittest.TestCase):
    def test_card_snippet_prefers_profile_over_random_dish(self):
        profile = "店铺介绍：Jooce Market（茶饮果汁，4楼）主打鲜果茶，适合下午慢慢喝。"
        chunks = [
            (Chunk(1, "1442", "dish", "online", "茶饮果汁", 4, "推荐菜品1：Jooce Market的鲜果茶，售价21元。"), 1.0),
            (Chunk(2, "1442", "profile", "online", "茶饮果汁", 4, profile), 0.9),
        ]
        info = StoreInfo("1442", "Jooce Market", "茶饮果汁", 4, 31, 4.4, False)
        ctx = SimpleNamespace(store=SimpleNamespace(stores_by_code=lambda codes: {"1442": info}))
        cards = _cards_from_chunks(ctx, chunks, limit=1)
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0].snippet.startswith("店铺介绍"), cards[0].snippet)
        self.assertNotIn("推荐菜品", cards[0].snippet)

    def test_store_context_labels_every_store_and_keeps_dish_within_its_own_line(self):
        cards = [
            Card("1660", "乾门涮肉·老北京新火锅", 6, "老北京火锅", 96, 4.4, snippet="老北京火锅，铜锅清汤，适合家庭聚餐。"),
            Card("1442", "Jooce Market", 4, "茶饮果汁", 31, 4.4, snippet="Jooce Market的鲜果茶，售价21元。"),
        ]
        advice = DiningAdvice(generic=True, ranked={
            "1660": {"matched": ["口碑评分较高（4.4分）"], "unknown": []},
            "1442": {"matched": ["甜食"], "unknown": []},
        })
        ctx = SimpleNamespace(dining=advice)
        req = DomainRequest(intent="find_dining", query="吃点东西推荐", slots={"category": "餐饮"})
        res = store_domain.handle(ctx, req, [(cards[0].__dict__, 1.0)], fill=lambda x: x,
                                  build_cards=lambda ctx, fused, limit=5: cards[:limit])
        lines = [x for x in res.context.splitlines() if x.startswith("【门店：")]
        self.assertEqual(len(lines), 2)
        self.assertIn("【门店：乾门涮肉·老北京新火锅", lines[0])
        self.assertNotIn("Jooce", lines[0])
        self.assertIn("【门店：Jooce Market", lines[1])
        self.assertIn("Jooce Market的鲜果茶", lines[1])
        self.assertIn("不要把一家店的菜品/活动归到另一家店", res.context)

    def test_prompt_forbids_false_scarcity_and_exposing_internal_conflicts(self):
        for key in ("不等于全商场只有这些", "只收录一家", "这次为您筛到", "绝不能把A店的菜", "不要向用户复述内部冲突明细",
                    "具体菜品/供应以门店当天为准", "有没有把内部资料问题说给用户"):
            self.assertIn(key, SYSTEM_PROMPT, key)
        self.assertIn("只依据【资料】", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
