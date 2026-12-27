# -*- coding: utf-8 -*-
"""直接查数据库（不用记 docker/psql 命令）。

用法：
    python -m tools.dbq                       # 概览：表、行数、关键分布
    python -m tools.dbq "select * from store limit 5"
    python -m tools.dbq "update store set floor=5 where store_code='S001'"   # 也可执行写操作

连接串取自环境变量 WX_PG_DSN。
"""

from __future__ import annotations

import os
import sys

DEFAULT_DSN = os.getenv(
    "WX_PG_DSN", "postgresql://postgres:dev@127.0.0.1:15432/wanxiang"
)

OVERVIEW = """
select '库里的表' as 项目, relname || '  (' || n_live_tup || ' 行)' as 内容
  from pg_stat_user_tables order by relname
"""

EXTRA = [
    ("店铺按楼层", "select floor::text as k, count(*)::text as v from store group by floor order by floor"),
    ("内容按状态", "select status as k, count(*)::text as v from content_block group by status order by status"),
    ("意图", "select code as k, route || ' / ' || name_cn as v from intent order by code"),
]


def _w(text: str) -> int:
    """终端显示宽度：中文按 2 个字符算。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _w(text))


def run(cur, sql: str) -> tuple[list[str], list[list[str]]]:
    cur.execute(sql)
    if cur.description is None:
        return ["影响行数"], [[str(cur.rowcount)]]
    cols = [d.name for d in cur.description]
    rows = [[("" if v is None else str(v)) for v in r] for r in cur.fetchall()]
    return cols, rows


def show(cols: list[str], rows: list[list[str]], indent: str = "") -> None:
    if not rows:
        print(indent + "（无数据）")
        return
    widths = [max(_w(c), *(_w(r[i]) for r in rows)) for i, c in enumerate(cols)]
    print(indent + "  ".join(_pad(c, w) for c, w in zip(cols, widths)))
    print(indent + "  ".join("-" * w for w in widths))
    for r in rows:
        print(indent + "  ".join(_pad(v, w) for v, w in zip(r, widths)))


def main() -> None:
    import psycopg

    sql = " ".join(sys.argv[1:]).strip()
    try:
        with psycopg.connect(DEFAULT_DSN, autocommit=True) as conn:
            with conn.cursor() as cur:
                if sql:
                    show(*run(cur, sql))
                    return

                print(f"连接：{DEFAULT_DSN}\n")
                cols, rows = run(cur, OVERVIEW)
                show(cols, rows)
                for title, q in EXTRA:
                    print(f"\n【{title}】")
                    show(*run(cur, q))
    except Exception as exc:  # 连不上或 SQL 错误，直接给人话
        print(f"出错了：{type(exc).__name__}: {exc}")
        print(f"当前连接串：{DEFAULT_DSN}")
        sys.exit(1)


if __name__ == "__main__":
    main()
