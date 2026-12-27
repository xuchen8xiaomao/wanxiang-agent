# -*- coding: utf-8 -*-
"""清理模拟数据：删除编码以 S 开头的虚拟店铺及其内容块。

真实店铺编码规则：B2=82xx、B1=81xx、L1~L6=11xx~16xx，
所以 `store_code LIKE 'S%'` 只会命中之前生成的模拟数据。

用法：
    python -m tools.clean_demo --dry   # 先看会删多少
    python -m tools.clean_demo         # 真正删除（事务内）
"""

from __future__ import annotations

import sys

import psycopg

from app.config import settings

PATTERN = "S%"


def main() -> None:
    dry = "--dry" in sys.argv
    with psycopg.connect(settings.pg_dsn, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM store WHERE project_code=%s AND store_code LIKE %s",
                [settings.project_code, PATTERN],
            )
            n_store = cur.fetchone()[0]
            cur.execute(
                "SELECT count(*) FROM content_block WHERE project_code=%s AND store_code LIKE %s",
                [settings.project_code, PATTERN],
            )
            n_block = cur.fetchone()[0]
            cur.execute(
                "SELECT count(*) FROM kb_chunk WHERE project_code=%s AND store_code LIKE %s",
                [settings.project_code, PATTERN],
            )
            n_chunk = cur.fetchone()[0]

            print(f"将删除：店铺 {n_store} 家 / 内容块 {n_block} 条 / 检索块 {n_chunk} 条")
            if dry:
                conn.rollback()
                print("（--dry，未提交）")
                return

            cur.execute(
                "DELETE FROM content_block WHERE project_code=%s AND store_code LIKE %s",
                [settings.project_code, PATTERN],
            )
            cur.execute(
                "DELETE FROM store WHERE project_code=%s AND store_code LIKE %s",
                [settings.project_code, PATTERN],
            )
            conn.commit()

            cur.execute("SELECT count(*) FROM store")
            left_store = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM kb_chunk")
            left_chunk = cur.fetchone()[0]
        print(f"完成。剩余店铺 {left_store} 家 / 检索块 {left_chunk} 条")


if __name__ == "__main__":
    main()
