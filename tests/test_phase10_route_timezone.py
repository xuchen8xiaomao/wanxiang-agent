# -*- coding: utf-8 -*-
"""逛场路线时间口径：云端容器为 UTC 时也必须按北京时间（Asia/Shanghai）判断时段与顺延。"""
from __future__ import annotations

import datetime as dt
import unittest
from zoneinfo import ZoneInfo

from app.services import visit_guide

UTC = ZoneInfo("UTC")


class RouteTimezoneTest(unittest.TestCase):
    def test_utc_evening_is_already_late_night_in_beijing(self):
        # UTC 15:55 = 北京时间 23:55（周二深夜）；不能当成 UTC 本地时间的下午 15:55
        ctx = visit_guide.now_context(dt.datetime(2026, 12, 29, 15, 55, tzinfo=UTC))
        self.assertEqual((ctx["hour"], ctx["minute"]), (23, 55))
        self.assertEqual(ctx["period"], "晚上")
        self.assertEqual(ctx["weekday"], "周二")

    def test_utc_afternoon_crosses_to_next_beijing_day(self):
        # UTC 16:01 = 北京时间次日 00:01（周三凌晨）
        ctx = visit_guide.now_context(dt.datetime(2026, 12, 29, 16, 1, tzinfo=UTC))
        self.assertEqual((ctx["hour"], ctx["minute"]), (0, 1))
        self.assertEqual(ctx["period"], "上午")
        self.assertEqual(ctx["weekday"], "周三")

    def test_route_after_beijing_closing_rolls_to_tomorrow_nominal_period(self):
        now = visit_guide.now_context(dt.datetime(2026, 12, 29, 15, 55, tzinfo=UTC))  # 北京 23:55
        start, offset = visit_guide._plan_start(now, "规划逛场路线", "周一至周日 10:00-22:00", None)
        self.assertEqual(offset, 1)                 # 已闭店 → 明天
        self.assertEqual(start, 18 * 60)            # 明天晚上时段 18:00，而不是今天已过去的 16:10
        self.assertEqual(visit_guide._fmt_time(start), "18:00")

    def test_route_early_beijing_morning_plans_today_opening(self):
        now = visit_guide.now_context(dt.datetime(2026, 12, 29, 16, 1, tzinfo=UTC))  # 北京次日 00:01
        start, offset = visit_guide._plan_start(now, "规划逛场路线", "周一至周日 10:00-22:00", None)
        self.assertEqual(offset, 0)                 # 凌晨规划的是今天上午开门后的行程
        self.assertEqual(start, 10 * 60)


if __name__ == "__main__":
    unittest.main()
