# -*- coding: utf-8 -*-
"""给几家门店配置「在线预约」能力，用于演示表单型技能。

现实中这张表应由招商/运营系统同步，这里先手工种几条：
    山缓缓火锅 / 大渔臻选棠膳  → 支持在线预约
    玲婧胡同餐厅               → 不支持（走电话）
"""

import psycopg

from app.config import settings

ROWS = [
    ("1420", "reserve", True, "app", "支持在线订位，可订 30 天内"),
    ("1501", "reserve", True, "app", "自助餐需提前 1 天"),
    ("1640", "reserve", False, "phone", "仅接受电话订位"),
]


def main() -> None:
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            for code, service, enabled, channel, note in ROWS:
                cur.execute(
                    "INSERT INTO store_service (store_code, service, enabled, channel, note)"
                    " VALUES (%s,%s,%s,%s,%s)"
                    " ON CONFLICT (store_code, service) DO UPDATE"
                    " SET enabled=EXCLUDED.enabled, channel=EXCLUDED.channel,"
                    "     note=EXCLUDED.note, updated_at=now()",
                    (code, service, enabled, channel, note),
                )
            cur.execute("SELECT store_code, service, enabled FROM store_service ORDER BY store_code")
            print("store_service：")
            for r in cur.fetchall():
                print(f"  {r[0]} {r[1]} enabled={r[2]}")


if __name__ == "__main__":
    main()
