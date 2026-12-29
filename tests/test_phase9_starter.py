# -*- coding: utf-8 -*-
"""首屏 Starter：人设事实边界、个性化、天气/节日、营业状态与追问。"""
from __future__ import annotations

import asyncio
import datetime as dt
import unittest
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.services import starter, route_plan
from app.services import growth as starter_growth

NOW_CLOSED = dt.datetime(2026, 12, 29, 22, 31, tzinfo=ZoneInfo("Asia/Shanghai"))
NOW_DAY = dt.datetime(2026, 12, 30, 15, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
WX = {"fresh": True, "today": {"summary": "晴朗，-6～4℃，体感-6℃", "cold": True},
      "tomorrow": {"summary": "阴天，-6～3℃", "cold": True}}
CAL = {"fresh": True, "today_name": "", "upcoming": {"name": "元旦", "days": 3}}


class _FakeStore:
    def __init__(self):
        self.mall = {"name": "北京时尚购物中心", "hours": "周一至周日 10:00-22:00",
                     "dining_hours": "餐饮楼层 10:00-22:30",
                     "parking_info": "停车场位于 B1-B3，入口在商场东侧，每小时 6 元，会员可享 2 小时减免"}
        self.activities = [
            {"title": "冬季焕新季", "content": "服饰鞋包品类满 1000 减 150，黄金珠宝满 5000 减 300，可与品牌会员权益叠加使用，活动期间停车免费延长 1 小时。",
             "period_start": "2026-11-15", "period_end": "2027-01-15"},
            {"title": "时尚星会员日", "content": "每月 8 日会员消费双倍积分，餐饮消费额外赠送 100 时尚星。", "period_start": "2026-01-01", "period_end": "2026-12-31"},
        ]

    def mall_info(self):
        return dict(self.mall)

    def mall_activities(self):
        return list(self.activities)

    def brand_benefits(self, codes):
        return []

    def store_plan_details(self, codes):
        name = "示例热汤面馆"
        return {c: {"logo_image": "示例.jpg", "profile": f"「{name}」位于3楼，主营热汤面，适合清淡口味。",
                    "activity": "门店活动：权益活动：周一至周五工作日享 8 折（长期有效）。"} for c in codes}


def _fake_docs():
    return [{
        "code": "T001", "name": "示例热汤面馆", "store_category": "面馆", "avg_price": 36, "rating": 4.6, "is_hot": False,
        "texts": ["推荐菜品1：示例热汤面馆的雪菜肉丝面，售价 28 元，现点现做，面馆招牌之一。"],
        "text": "推荐菜品1：示例热汤面馆的雪菜肉丝面，售价 28 元，现点现做，面馆招牌之一。",
        "chunk": SimpleNamespace(floor=3), "experience_tags": [{"dimension": "temperature", "tag": "热食"}, {"dimension": "taste", "tag": "清淡倾向"}],
    }]


class StarterPolicyTest(unittest.TestCase):
    def test_weather_and_calendar_are_explicit_real_facts_not_hardcoded_copy(self):
        d = starter._weather_day(0, -6, 4, -5.5)
        self.assertTrue(d["cold"] and not d["rain"])
        self.assertIn("体感", d["summary"])
        self.assertEqual(starter._calendar_phrase(CAL), "再过3天就是元旦")
        self.assertEqual(starter._calendar_phrase({"fresh": True, "upcoming": {"name": "元旦", "days": 1}}), "明天就是元旦")
        self.assertEqual(starter._calendar_phrase({"fresh": False, "upcoming": {"name": "元旦", "days": 3}}), "")

    def test_offer_applicability_weekdays_and_expiry(self):
        self.assertTrue(starter._activity_applicable("周一至周五工作日享 8 折（长期有效）", NOW_DAY))
        sat = dt.datetime(2026, 12, 26, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.assertFalse(starter._activity_applicable("周一至周五工作日享 8 折（长期有效）", sat))
        self.assertTrue(starter._activity_applicable("满 100 减 20，每周五可用（长期有效）", dt.datetime(2027, 1, 1, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))))
        self.assertFalse(starter._activity_applicable("指定商品 8 折（即日起至 2026-12-31）", dt.datetime(2027, 1, 1, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))))
        self.assertFalse(starter._activity_applicable("店庆活动已结束", NOW_DAY))

    def test_profile_preferences_are_mapped_to_food_not_appearance_or_digital(self):
        p1 = {"id": "t1", "tags": ["亲子", "轻食"], "profile": {"preferences": ["轻食"], "needs": ["带娃用餐", "人均不超过100元", "餐厅需能放婴儿车"]}}
        pref, _tags, user_specific, cold = starter._dining_prefs(p1, WX)
        self.assertTrue(user_specific and cold)
        self.assertEqual(pref.get("taste"), ["清淡"])
        self.assertEqual(pref.get("max_price"), 100)
        self.assertEqual(pref.get("party"), "亲子")
        # 美妆/奢侈品/数码不是餐饮口味，只做生活化关联；冷天只给情境温度，不改画像。
        for tag in ("美妆", "奢侈品", "数码"):
            p = {"id": "t2", "tags": [tag], "profile": {"preferences": [tag]}}
            pref2, tags2, user2, cold2 = starter._dining_prefs(p, WX)
            self.assertEqual(pref2, {}, tag)
            self.assertFalse(user2, tag)
            self.assertTrue(cold2)
            self.assertEqual(tags2, [tag])

    def test_dining_fallback_has_short_hooked_copy_image_offer_and_no_forced_kids(self):
        store = _FakeStore()
        ctx = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=store)
        guest = None
        old = starter.dining_advisor._load_docs
        starter.dining_advisor._load_docs = lambda _ctx: _fake_docs()
        try:
            plan = asyncio.run(starter.build_reply(ctx, "dining", "找家好吃的店", guest, None,
                                                     now=NOW_DAY, weather=WX, calendar=CAL, use_llm=False))
        finally:
            starter.dining_advisor._load_docs = old
        self.assertIsNotNone(plan)
        self.assertEqual(plan["copy_source"], "fallback")
        self.assertEqual(plan["media"][0][1]["cards"][0]["name"], "示例热汤面馆")
        self.assertTrue(plan["media"][0][1]["cards"][0]["image"])
        self.assertIn("8 折", plan["media"][0][1]["cards"][0]["offer"])
        txt = plan["answer"]
        for must in ("晴朗", "元旦", "示例热汤面馆", "雪菜肉丝面", "您想先看看", "？"):
            self.assertIn(must, txt)
        for banned in ("带娃", "宝宝", "亲子", "儿童餐椅", "全城第一", "第一次来", "初次来", "新客"):
            self.assertNotIn(banned, txt)
        self.assertLessEqual(len(plan["answer"].replace("\n", "")), 190)
        self.assertEqual(len(plan["chips"]), 3)
        self.assertTrue(all(c.get("label") and c.get("message") for c in plan["chips"]))

    def test_dining_member_preferences_personalize_without_claiming_family_facilities(self):
        store = _FakeStore()
        ctx = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=store)
        # 即使有亲子/婴儿车需求，所选店没有该证据时只能说口味/预算，不能声称门店有宝宝椅。
        member = {"id": "t1", "nickname": "林女士", "level": "金卡", "tags": ["亲子", "轻食"],
                  "profile": {"preferences": ["轻食"], "needs": ["带娃用餐", "人均不超过100元", "餐厅需能放婴儿车"]}}
        old = starter.dining_advisor._load_docs
        starter.dining_advisor._load_docs = lambda _ctx: _fake_docs()
        try:
            plan = asyncio.run(starter.build_reply(ctx, "dining", "帮我找家好吃的店", member, None,
                                                     now=NOW_DAY, weather=WX, calendar=CAL, use_llm=False))
        finally:
            starter.dining_advisor._load_docs = old
        txt = plan["answer"]
        self.assertIn("林女士", txt)
        self.assertIn("轻食", txt)
        self.assertIn("100", txt)
        for unsupported in ("宝宝椅", "婴儿车可", "亲子友好门店", "有儿童餐"):
            self.assertNotIn(unsupported, txt)

    def test_dining_after_closing_previews_tomorrow_and_checks_tomorrow_weather_and_offer(self):
        store = _FakeStore()
        ctx = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=store)
        old = starter.dining_advisor._load_docs
        starter.dining_advisor._load_docs = lambda _ctx: _fake_docs()
        try:
            plan = asyncio.run(starter.build_reply(ctx, "dining", "找家好吃的店", None, None,
                                                     now=NOW_CLOSED, weather=WX, calendar=CAL, use_llm=False))
        finally:
            starter.dining_advisor._load_docs = old
        txt = plan["answer"]
        self.assertIn("收档", txt)
        self.assertIn("明天", txt)
        self.assertIn("阴天", txt)
        self.assertNotIn("晴朗", txt)
        self.assertIn("元旦", txt)
        self.assertEqual(plan["facts"]["time"]["plan_day"], "明天")
        self.assertIn("8 折", plan["media"][0][1]["cards"][0]["offer"])

    def test_dining_weather_unavailable_is_omitted_not_written_as_sunny(self):
        store = _FakeStore()
        ctx = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=store)
        old = starter.dining_advisor._load_docs
        starter.dining_advisor._load_docs = lambda _ctx: _fake_docs()
        try:
            plan = asyncio.run(starter.build_reply(ctx, "dining", "找家好吃的店", None, None,
                                                     now=NOW_DAY, weather={"fresh": False}, calendar={"fresh": True, "today_name": "", "upcoming": None}, use_llm=False))
        finally:
            starter.dining_advisor._load_docs = old
        self.assertNotIn("晴朗", plan["answer"])
        self.assertNotIn("DEFAULT_WEATHER", plan["answer"])
        self.assertNotIn("元旦", plan["answer"])

    def test_parking_benefits_are_card_specific_honest_and_hook_follows(self):
        store = _FakeStore()
        ctx = SimpleNamespace(cfg=SimpleNamespace(project_code="mh_sy"), store=store)
        gold = {"id": "t", "nickname": "林女士", "level": "金卡", "tags": ["亲子", "轻食"], "profile": {"preferences": ["轻食"]}}
        black = {"id": "t", "nickname": "周先生", "level": "黑金卡", "tags": ["美妆"], "profile": {"preferences": ["美妆"]}}
        points = {"id": "t", "nickname": "赵先生", "level": "积分卡", "tags": ["数码"], "profile": {"preferences": ["数码"]}}
        pg = asyncio.run(starter.build_reply(ctx, "parking", "停车与到达", gold, None, now=NOW_CLOSED, weather=WX, calendar=CAL, use_llm=False))
        self.assertIn("金卡", pg["answer"])
        self.assertIn("8 小时免费停车", pg["answer"])
        self.assertIn("延长 1 小时", pg["answer"])
        self.assertIn("东侧", pg["answer"])
        self.assertIn("晴朗", pg["answer"])
        self.assertIn("元旦", pg["answer"])
        self.assertEqual(pg["chips"][1]["message"], "查本次停车费")
        self.assertNotIn("绑定车牌", pg["answer"])  # 首屏先给信息，不直接弹表单
        self.assertEqual((pg["media"][0][0], pg["media"][0][1]["type"]), ("rich", "info_card"))
        self.assertEqual(len(pg["media"][0][1]["items"]), 3)
        pb = asyncio.run(starter.build_reply(ctx, "parking", "停车与到达", black, None, now=NOW_CLOSED, weather=WX, calendar=CAL, use_llm=False))
        self.assertIn("全年不限次", pb["answer"])
        self.assertNotIn("延长", pb["answer"])  # 已不限次，不再重复延长免费时长
        pp = asyncio.run(starter.build_reply(ctx, "parking", "停车与到达", points, None, now=NOW_CLOSED, weather=WX, calendar=CAL, use_llm=False))
        self.assertIn("暂无免费停车时长", pp["answer"])
        self.assertIn("兑换停车券", pp["answer"])
        self.assertNotIn("延长", pp["answer"])
        guest = asyncio.run(starter.build_reply(ctx, "parking", "停车与到达", None, None, now=NOW_DAY, weather=WX, calendar=CAL, use_llm=False))
        self.assertIn("B1-B3", guest["answer"])
        self.assertIn("每小时 6 元", guest["answer"])
        self.assertIn("登录或注册会员", guest["answer"])
        self.assertNotIn("第一次来", guest["answer"])

    def test_bootstrap_queries_are_exact_entry_labels_not_first_visit_assumptions(self):
        for entry in ("dining", "parking", "route", "member", "service_desk", ""):
            d = starter_growth.welcome_payload(visitor_id="", entry=entry)
            for p in d["prompts"]:
                if p.get("starter_id") in starter.STARTER_IDS:
                    self.assertEqual(p["query"], p["label"])
                    self.assertEqual(p["starter_id"], {"规划逛场路线": "route", "找家好吃的店": "dining", "停车与到达": "parking"}[p["label"]])
                    self.assertNotIn("第一次来", p["query"])
                    self.assertNotIn("我第一次来", p["query"])

    def test_copy_validator_enforces_weather_festival_personalization_and_store_truth(self):
        plan = {"starter_id": "dining", "facts": {"weather": {"summary": WX["today"]["summary"]}, "calendar": "再过3天就是元旦",
                "person": {"preferences": ["轻食"], "level": "金卡", "nickname": "林女士"}, "selected_store": {"name": "示例店", "evidence_reasons": ["口味偏清淡，和您平时的轻食偏好很合拍"]}}, "copy": {}}
        good = {"opening": "林女士晚上好🌙，今天晴朗-6～4℃，再过3天就是元旦。", "pitch": "您喜欢清淡轻食，明天给您挑了示例店，可以试试热汤面🍜。", "question": "您想先看招牌菜吗？"}
        self.assertTrue(starter._valid_copy(good, plan))
        self.assertFalse(starter._valid_copy(dict(good, opening="林女士晚上好，今天晴朗-6～4℃，再过3天就是元旦。", pitch="您喜欢清淡轻食，明天给您挑了示例店，可以试试热汤面。"), plan))
        self.assertFalse(starter._valid_copy(dict(good, pitch=good["pitch"] + "🌙☀️🍰🎉"), plan))
        bad_weather = dict(good, opening="林女士晚上好🌙，再过3天就是元旦。")
        self.assertFalse(starter._valid_copy(bad_weather, plan))
        bad_calendar = dict(good, opening="林女士晚上好🌙，今天晴朗-6～4℃。")
        self.assertFalse(starter._valid_copy(bad_calendar, plan))
        bad_person = dict(good, pitch="明天给您挑了示例店，可以试试热汤面。")
        self.assertFalse(starter._valid_copy(bad_person, plan))
        bad_store = dict(good, pitch="您喜欢清淡轻食，明天给您挑了另一家店，可以试试热汤面。")
        self.assertFalse(starter._valid_copy(bad_store, plan))
        bad_number = dict(good, pitch=good["pitch"] + "立减50元。")
        self.assertFalse(starter._valid_copy(bad_number, plan))
        bad_claim = dict(good, pitch=good["pitch"] + "店里有宝宝椅。")
        self.assertFalse(starter._valid_copy(bad_claim, plan))
        bad_first_time = dict(good, opening=good["opening"] + "您第一次来不用做功课。")
        self.assertFalse(starter._valid_copy(bad_first_time, plan))

    def test_route_visit_minutes_are_category_specific_not_equal_blocks(self):
        self.assertEqual(route_plan.visit_minutes("服装"), 15)
        self.assertEqual(route_plan.visit_minutes("箱包", "", False, 4.9), 15)
        self.assertEqual(route_plan.visit_minutes("便利店"), 5)
        self.assertEqual(route_plan.visit_minutes("咖啡"), 30)
        self.assertEqual(route_plan.visit_minutes("甜品"), 30)
        self.assertEqual(route_plan.visit_minutes("面馆", "", False, 4.2), 45)
        self.assertEqual(route_plan.visit_minutes("日本料理", "", False, 4.9), 60)
        self.assertEqual(route_plan.visit_minutes("东北菜", "", True, 4.1), 60)
        self.assertEqual(route_plan.visit_minutes("美甲"), 45)  # 目的性服务不是普通零售
        self.assertEqual(route_plan.visit_minutes("影院"), 90)  # 电影/滑冰等体验不是普通逛店15分钟
        self.assertEqual(route_plan.visit_minutes("滑冰场"), 60)
        self.assertEqual(route_plan.visit_minutes("KTV"), 60)
        # 每个普通零售都落在 5–15，每个餐饮都在 30–60（分钟）
        for cat in ("服装", "鞋包", "珠宝", "数码", "玩具", "化妆品"):
            m = route_plan.visit_minutes(cat, "", True, 5.0)
            self.assertGreaterEqual(m, 5); self.assertLessEqual(m, 15)
        for cat in ("咖啡", "面馆", "火锅", "牛排", "东北菜", "日本料理", "川菜馆"):
            m = route_plan.visit_minutes(cat, "", True, 4.9)
            self.assertGreaterEqual(m, 30); self.assertLessEqual(m, 60)

    def test_only_popular_full_service_dining_at_peak_gets_queue_reminder(self):
        hot = route_plan.Stop("x", "示例火锅", 4, "四川火锅", 4.9, False, 60, "高分")
        self.assertIn("晚餐高峰", route_plan.meal_queue_tip(hot, "18:20"))
        self.assertIn("提前取号", route_plan.meal_queue_tip(hot, "12:00"))
        self.assertEqual(route_plan.meal_queue_tip(hot, "15:00"), "")  # 非用餐高峰不打扰
        self.assertEqual(route_plan.meal_queue_tip(hot, "21:20"), "")
        not_top = route_plan.Stop("y", "普通餐厅", 4, "东北菜", 4.3, False, 45, "")
        self.assertEqual(route_plan.meal_queue_tip(not_top, "18:20"), "")
        coffee = route_plan.Stop("z", "咖啡店", 3, "咖啡", 4.9, False, 30, "")
        self.assertEqual(route_plan.meal_queue_tip(coffee, "18:20"), "")
        retail = route_plan.Stop("r", "服装店", 2, "服装", 5.0, True, 15, "")
        self.assertEqual(route_plan.meal_queue_tip(retail, "18:20"), "")
        flagged = route_plan.Stop("f", "人气餐厅", 3, "面馆", 4.0, True, 60, "")
        self.assertIn("午餐高峰", route_plan.meal_queue_tip(flagged, "12:10"))

    def test_route_followup_chips_span_pace_dining_companions_and_shopping(self):
        plan = [object(), object(), object()]
        chips = starter._route_followup_chips(2.2, plan, ["美食", "服饰", "美妆"], "default", "规划逛场路线")
        labels = [c["label"] for c in chips]
        self.assertEqual(len(chips), 7)
        self.assertEqual(len(labels), len(set(labels)))
        for key in ("时间紧凑一点", "美食多留一会儿", "安排半天慢慢逛", "带孩子一起逛", "情侣约会", "想买衣服"):
            self.assertIn(key, labels)
        self.assertIn("朋友小聚", labels)
        self.assertNotIn("看看美妆新品", labels)  # 首屏最多7个、桌面一行；更多维度可在下一次选择后出现
        self.assertNotIn("看数码新品", labels)
        for c in chips:
            self.assertTrue(c["label"] and c["message"])

    def test_route_followup_chips_do_not_repeat_known_profile_preferences(self):
        plan = [object(), object(), object()]
        chips = starter._route_followup_chips(2.2, plan, ["亲子", "美食", "美妆"], "profile", "规划逛场路线")
        labels = [c["label"] for c in chips]
        self.assertNotIn("带孩子一起逛", labels)  # 已知亲子，不再问一遍
        self.assertNotIn("看看美妆新品", labels)
        self.assertIn("美食多留一会儿", labels)  # 已知爱吃，仍可表达这次想多留时间
        self.assertIn("情侣约会", labels)
        self.assertIn("想买衣服", labels)
        self.assertIn("看数码新品", labels)
        self.assertNotIn("看看美妆新品", labels)
        self.assertNotIn("逛运动户外", labels)  # 第8项不挤进首屏；仍可自然语言提出
        self.assertLessEqual(len(chips), 7)

    def test_route_followup_chips_fit_short_trip_and_already_requested_half_day(self):
        short = starter._route_followup_chips(1.0, [object()], ["亲子"], "message", "时间紧凑一点，按1小时重新规划逛场路线")
        labels = [c["label"] for c in short]
        self.assertNotIn("时间紧凑一点", labels)  # 已经一小时一站，不再无意义地“再紧凑”
        self.assertIn("安排半天慢慢逛", labels)
        self.assertNotIn("带孩子一起逛", labels)
        half = starter._route_followup_chips(1.5, [object(), object()], ["亲子"], "message", "帮我重新规划半天的逛场路线")
        self.assertNotIn("安排半天慢慢逛", [c["label"] for c in half])

    def test_natural_language_synonyms_map_to_route_preferences_and_candidates(self):
        self.assertEqual(route_plan.detect_prefs("想带孩子一起逛"), ["亲子"])
        self.assertEqual(route_plan.detect_prefs("情侣约会"), ["约会"])
        self.assertEqual(route_plan.detect_prefs("想买衣服"), ["服饰"])
        self.assertEqual(route_plan.detect_prefs("朋友小聚"), ["聚会"])
        self.assertEqual(route_plan.detect_prefs("想看看数码新品"), ["数码"])
        cands = [
            {"store_code": "1", "name": "西餐厅", "floor": 4, "biz_category": "餐饮美食", "store_category": "西餐", "rating": 4.8, "is_hot": False},
            {"store_code": "2", "name": "影院", "floor": 5, "biz_category": "娱乐休闲", "store_category": "影院", "rating": 4.7, "is_hot": False},
            {"store_code": "3", "name": "服装店", "floor": 2, "biz_category": "时尚零售", "store_category": "服装", "rating": 4.6, "is_hot": False},
            {"store_code": "4", "name": "火锅店", "floor": 4, "biz_category": "餐饮美食", "store_category": "四川火锅", "rating": 4.8, "is_hot": False},
            {"store_code": "5", "name": "童装店", "floor": 5, "biz_category": "儿童亲子", "store_category": "儿童服饰", "rating": 4.7, "is_hot": False},
        ]
        date_plan = route_plan.build_plan(cands, 1.5, ["约会"], max_stops=3)
        self.assertTrue(date_plan)
        self.assertTrue(all(s.name in ("西餐厅", "影院") for s in date_plan))
        friends_plan = route_plan.build_plan(cands, 1.5, ["聚会"], max_stops=3)
        self.assertTrue(friends_plan and all(s.name in ("火锅店", "西餐厅") for s in friends_plan))
        kids_plan = route_plan.build_plan(cands, 1.5, ["亲子"], max_stops=3)
        self.assertTrue(kids_plan and all(s.name == "童装店" for s in kids_plan))
        clothes_plan = route_plan.build_plan(cands, 1.5, ["服饰"], max_stops=3)
        self.assertTrue(clothes_plan and all(s.name in ("服装店", "童装店") for s in clothes_plan))

    def test_llm_copy_must_include_queue_warning_when_route_requires_it(self):
        base_facts = {"weather": {"summary": WX["today"]["summary"]}, "calendar": "再过3天就是元旦",
                      "person": {"preferences": ["轻食"], "level": "金卡"}, "route": {"stops": [{"name": "示例热汤面馆"}],
                      "queue_reminders": [{"store": "示例热汤面馆", "tip": "晚餐高峰时段人气较旺，可能要等位，建议提前取号"}]}}
        good = {"opening": "林女士晚上好🌙，今天晴朗-6～4℃，再过3天就是元旦。", "pitch": "您喜欢清淡轻食，明天去示例热汤面馆🍜，晚餐高峰可能要等位，建议提前取号。", "question": "您想先看招牌菜吗？"}
        self.assertTrue(starter._valid_copy(good, {"starter_id": "route", "facts": base_facts}))
        missing = dict(good, pitch="您喜欢清淡轻食，明天去示例热汤面馆🍜，评分很高。")
        self.assertFalse(starter._valid_copy(missing, {"starter_id": "route", "facts": base_facts}))
        invented_wait = dict(good, pitch=good["pitch"] + "大概等位30分钟。")
        self.assertFalse(starter._valid_copy(invented_wait, {"starter_id": "route", "facts": base_facts}))

    def test_starter_followups_only_for_matching_state_and_explicit_starter_ids(self):
        self.assertEqual(starter.followup_starter("这家店有什么招牌菜？", {"starter_last": "dining", "last_intent": "find_dining", "last_stores": ["示例店"]}), "dining_menu")
        self.assertEqual(starter.followup_starter("这家店有什么招牌菜？", {"last_intent": "find_dining", "last_stores": ["示例店"]}), "")
        self.assertEqual(starter.followup_starter("时间紧凑一点，重新规划路线", {"starter_last": "route", "last_intent": "visit_plan"}), "route")
        self.assertEqual(starter.followup_starter("想查我的停车费", {"starter_last": "parking", "last_intent": "parking_rule"}), "")
        self.assertNotIn("dining_menu", starter.STARTER_IDS)


if __name__ == "__main__":
    unittest.main()
