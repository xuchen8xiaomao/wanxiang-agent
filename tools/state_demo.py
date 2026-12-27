# -*- coding: utf-8 -*-
"""造一批「三态 + 闭店」样本，让过滤逻辑真正被验证。

目前库里 359 家店全部营业、1260 条内容全部「已上线」，
三态过滤和闭店过滤虽然写了代码，但从没被真实数据考过。

这个脚本做三件事：
  1. 选几家店设为「闭店」，其全部内容自动转「已下线」
  2. 在其余内容里按比例抽一部分设为「待上线」「已下线」
  3. 重建检索块

评测集引用的店名会跳过，避免把评测集打坏。

用法：
    python -m tools.state_demo --dry
    python -m tools.state_demo
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import psycopg

from app.config import settings

EVAL = Path(__file__).resolve().parent.parent / "data" / "eval.jsonl"
N_CLOSED = 4          # 设几家闭店
PCT_PENDING = 0.06    # 6% 内容设为待上线
PCT_OFFLINE = 0.04    # 4% 内容设为已下线


def protected_names() -> set[str]:
    """评测集里点名提到的店铺，不能动。"""
    names: set[str] = set()
    if not EVAL.exists():
        return names
    for line in EVAL.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        for n in case.get("must_contain") or []:
            names.add(n)
    return names


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings
    rng = random.Random(2026)
    keep = protected_names()

    with psycopg.connect(cfg.pg_dsn, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT store_code, name FROM store WHERE project_code=%s AND status=1 "
                "ORDER BY store_code",
                [cfg.project_code],
            )
            candidates = [(c, n) for c, n in cur.fetchall() if n not in keep]
            closed = rng.sample(candidates, min(N_CLOSED, len(candidates)))

            cur.execute(
                "SELECT count(*) FROM content_block WHERE project_code=%s AND status='online'",
                [cfg.project_code],
            )
            online = cur.fetchone()[0]
            n_pending = int(online * PCT_PENDING)
            n_offline = int(online * PCT_OFFLINE)

            print(f"将设 {len(closed)} 家闭店：")
            for c, n in closed:
                print(f"  {c} {n}")
            print(f"待上线 ≈ {n_pending} 条，已下线 ≈ {n_offline} 条（基于 {online} 条在线内容）")

            if dry:
                conn.rollback()
                print("（--dry，未提交）")
                return

            # ① 闭店 + 其内容全部下线
            codes = [c for c, _n in closed]
            cur.execute(
                "UPDATE store SET status=0, updated_at=now() "
                "WHERE project_code=%s AND store_code = ANY(%s)",
                [cfg.project_code, codes],
            )
            cur.execute(
                "UPDATE content_block SET status='offline', updated_at=now() "
                "WHERE project_code=%s AND store_code = ANY(%s)",
                [cfg.project_code, codes],
            )
            print(f"闭店处理：{cur.rowcount} 条内容转为已下线")

            # ② 其余内容里抽一部分改状态（按 md5 排序保证可复现）
            cur.execute(
                """UPDATE content_block SET status='pending', updated_at=now()
                    WHERE id IN (
                      SELECT id FROM content_block
                       WHERE project_code=%s AND status='online'
                         AND store_code <> ALL(%s)
                       ORDER BY md5(id::text) LIMIT %s)""",
                [cfg.project_code, codes, n_pending],
            )
            print(f"待上线：{cur.rowcount} 条")

            cur.execute(
                """UPDATE content_block SET status='offline', updated_at=now()
                    WHERE id IN (
                      SELECT id FROM content_block
                       WHERE project_code=%s AND status='online'
                         AND store_code <> ALL(%s)
                       ORDER BY md5(id::text) LIMIT %s)""",
                [cfg.project_code, codes, n_offline],
            )
            print(f"已下线：{cur.rowcount} 条")

            conn.commit()

            cur.execute(
                "SELECT status, count(*) FROM content_block GROUP BY status ORDER BY status"
            )
            print("\n内容状态分布：")
            for st, n in cur.fetchall():
                print(f"  {st:<9}{n}")
            cur.execute("SELECT status, count(*) FROM store GROUP BY status ORDER BY status")
            print("店铺状态分布：")
            for st, n in cur.fetchall():
                print(f"  {'营业' if st == 1 else '闭店':<9}{n}")

    from tools.reindex import rebuild

    print("\n重建检索块…")
    n = rebuild(quiet=True)
    print(f"完成：重建 {n} 条")


if __name__ == "__main__":
    main()
