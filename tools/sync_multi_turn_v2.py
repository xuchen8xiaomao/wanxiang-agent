# -*- coding: utf-8 -*-
"""同步 mt-eval/2 核心金标到 test_case（可按版本重复执行，不触碰其它测试集/归档 v1）。

首次安装：迁移后运行 app（ensure_cases 会自动播种）；或直接执行本脚本。
修改了 app/services/multi_turn_suite_v2.py 的种子后：
    python -m tools.sync_multi_turn_v2 --dry
    python -m tools.sync_multi_turn_v2
"""
from __future__ import annotations

import json
import sys

import psycopg

from app.config import settings
from app.services.multi_turn_suite_v2 import DATASET_CODE, MULTI_TURN_V2, validate_suite


def main() -> None:
    errs = validate_suite()
    if errs:
        raise SystemExit("金标集校验失败：\n" + "\n".join(errs[:30]))
    dry = "--dry" in sys.argv
    cfg = settings
    print(f"数据集：{DATASET_CODE} · {len(MULTI_TURN_V2)} 段 / {sum(len(c['meta']['turns']) for c in MULTI_TURN_V2)} 轮 · project={cfg.project_code} mode={cfg.mode}")
    if cfg.mode != "prod":
        if dry:
            return
        raise SystemExit("只有 prod 模式才写 PostgreSQL；请设置 WX_MODE=prod 与 WX_PG_DSN")
    inserted = updated = 0
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            for seed in MULTI_TURN_V2:
                code = seed["case_code"]
                meta = dict(seed["meta"])
                meta["dataset"] = DATASET_CODE
                cur.execute("SELECT id,meta FROM test_case WHERE project_code=%s AND suite='multi_turn' AND case_code=%s", [cfg.project_code, code])
                row = cur.fetchone()
                if row and (row[1] or {}).get("dataset") not in (None, "", DATASET_CODE) and "--force" not in sys.argv:
                    print(f"  跳过非 {DATASET_CODE} 的人工定制用例：{code}")
                    continue
                if dry:
                    print(("  更新 " if row else "  新增 ") + code + " · " + seed["category"])
                    continue
                if row:
                    cur.execute(
                        """UPDATE test_case SET category=%s,question=%s,expected=%s,must_include='[]'::jsonb,
                           must_not_include='[]'::jsonb,meta=%s::jsonb,enabled=true WHERE id=%s""",
                        [seed["category"], seed["question"], seed["expected"], json.dumps(meta, ensure_ascii=False), row[0]],
                    )
                    updated += 1
                else:
                    cur.execute(
                        """INSERT INTO test_case(project_code,category,question,expected,must_include,must_not_include,suite,case_code,meta)
                           VALUES (%s,%s,%s,%s,'[]'::jsonb,'[]'::jsonb,'multi_turn',%s,%s::jsonb)""",
                        [cfg.project_code, seed["category"], seed["question"], seed["expected"], code, json.dumps(meta, ensure_ascii=False)],
                    )
                    inserted += 1
            if not dry and (inserted or updated):
                cur.execute(
                    "INSERT INTO test_seed_state(suite,seed_count) VALUES ('multi_turn',%s) "
                    "ON CONFLICT (suite) DO UPDATE SET seeded_at=now(),seed_count=EXCLUDED.seed_count",
                    [len(MULTI_TURN_V2)],
                )
    if not dry:
        print(f"同步完成：新增 {inserted}，更新 {updated}；数据集 {DATASET_CODE}")


if __name__ == "__main__":
    main()
