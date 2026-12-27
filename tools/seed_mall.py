# -*- coding: utf-8 -*-
"""灌入商场知识库：商场基础配置 + 商场级活动。

北京时尚购物中心的基础信息按公开常识填写；**客服电话是占位号**，
真实号码需从 MIXC 后台商场配置模块同步，代码里不再硬编码。

用法：
    python -m tools.seed_mall --dry
    python -m tools.seed_mall
"""

from __future__ import annotations

import json
import sys
from datetime import date

import psycopg

from app.config import settings

MALL = {
    "name": "北京时尚购物中心",
    "address": "北京市朝阳区时尚大道 88 号",
    "service_phone": "010-8888-6666",      # ← 占位，需替换成真实客服电话
    "parking_phone": "010-8888-6688",      # ← 占位
    "hours": "周一至周日 10:00-22:00",
    "dining_hours": "餐饮楼层 10:00-22:30",
    "floors": "B2、B1、L1-L6 共 8 个楼层",
    "entrance": "东门（近停车场）、西门（近地铁）、南门、北门",
    "service_desk": "L1 一层 1 号厅主服务台",
    "parking_info": "停车场位于 B1-B3，入口在商场东侧，每小时 6 元，会员可享 2 小时减免",
}

ACTIVITIES = [
    {
        "title": "时尚星会员日",
        "content": "每月 8 日会员消费双倍积分，餐饮消费额外赠送 100 时尚星，"
                   "全场参与品牌详见商场一层服务台公示。",
        "period_start": date(2026, 1, 1),
        "period_end": date(2026, 12, 31),
        "status": "online",
    },
    {
        "title": "冬季焕新季",
        "content": "服饰鞋包品类满 1000 减 150，黄金珠宝满 5000 减 300，"
                   "可与品牌会员权益叠加使用，活动期间停车免费延长 1 小时。",
        "period_start": date(2026, 11, 15),
        "period_end": date(2027, 1, 15),
        "status": "online",
    },
    {
        "title": "亲子周末工坊",
        "content": "每周六 14:00-16:00 在 L5 儿童楼层中庭举办手工工坊，"
                   "会员可通过北京时尚购物中心 App 免费报名，每场限 30 组家庭。",
        "period_start": date(2026, 11, 1),
        "period_end": date(2026, 12, 31),
        "status": "online",
    },
    {
        "title": "圣诞亮灯仪式",
        "content": "12 月 20 日 19:00 于 L1 中庭举行亮灯仪式，现场有合唱与礼物派发。",
        "period_start": date(2026, 12, 20),
        "period_end": date(2026, 12, 25),
        "status": "pending",          # 还没上线，用来验证三态
    },
    {
        "title": "周年庆返场",
        "content": "店庆期间的满额抽奖活动已结束。",
        "period_start": date(2026, 9, 1),
        "period_end": date(2026, 9, 30),
        "status": "offline",          # 已下线，验证三态
    },
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    print(f"商场：{MALL['name']}")
    for k, v in MALL.items():
        if k != "name":
            print(f"  {k}: {v}")
    print(f"\n活动 {len(ACTIVITIES)} 条：")
    for a in ACTIVITIES:
        print(f"  [{a['status']:<7}] {a['title']}  {a['period_start']} ~ {a['period_end']}")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO mall(project_code, name, address, service_phone, parking_phone,
                                    hours, dining_hours, floors, entrance, service_desk,
                                    parking_info, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed')
                   ON CONFLICT (project_code) DO UPDATE SET
                     name=EXCLUDED.name, address=EXCLUDED.address,
                     service_phone=EXCLUDED.service_phone,
                     parking_phone=EXCLUDED.parking_phone,
                     hours=EXCLUDED.hours, dining_hours=EXCLUDED.dining_hours,
                     floors=EXCLUDED.floors, entrance=EXCLUDED.entrance,
                     service_desk=EXCLUDED.service_desk,
                     parking_info=EXCLUDED.parking_info,
                     updated_by='seed', updated_at=now()""",
                [cfg.project_code, MALL["name"], MALL["address"], MALL["service_phone"],
                 MALL["parking_phone"], MALL["hours"], MALL["dining_hours"],
                 MALL["floors"], MALL["entrance"], MALL["service_desk"],
                 MALL["parking_info"]],
            )
            cur.execute("DELETE FROM mall_activity WHERE project_code=%s", [cfg.project_code])
            cur.executemany(
                """INSERT INTO mall_activity(project_code, title, content, period_start,
                                             period_end, status, images, source, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s,'[]'::jsonb,'manual','seed')""",
                [(cfg.project_code, a["title"], a["content"], a["period_start"],
                  a["period_end"], a["status"]) for a in ACTIVITIES],
            )
    print(f"\n已写入商场配置 1 条、活动 {len(ACTIVITIES)} 条")


if __name__ == "__main__":
    main()
