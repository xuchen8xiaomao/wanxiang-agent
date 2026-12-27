# -*- coding: utf-8 -*-
"""极简迁移工具：按版本号顺序执行 migrations/*.sql，记录已执行版本。

不引入 Flyway/Liquibase 的原因：只需要 20 行，且要能读中文注释。

用法：
    python -m tools.migrate --status     # 看哪些没执行
    python -m tools.migrate              # 执行未执行的
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg

from app.config import settings

MIG_DIR = Path(__file__).resolve().parent.parent / "migrations"

BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
"""


def sql_files() -> list[Path]:
    return sorted(MIG_DIR.glob("V*.sql"))


def main() -> None:
    cfg = settings
    show_only = "--status" in sys.argv

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(BOOTSTRAP)
            cur.execute("SELECT version FROM schema_migrations")
            done = {r[0] for r in cur.fetchall()}

        files = sql_files()
        pending = [f for f in files if f.stem.split("__")[0] not in done]

        print(f"迁移目录：{MIG_DIR}")
        print(f"共 {len(files)} 个迁移文件，已执行 {len(done)}，待执行 {len(pending)}\n")
        for f in files:
            ver = f.stem.split("__")[0]
            mark = "✓" if ver in done else "·"
            print(f"  {mark} {f.name}")

        if show_only or not pending:
            return

        print()
        for f in pending:
            ver = f.stem.split("__")[0]
            sql = f.read_text(encoding="utf-8")
            with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    cur.execute(
                        "INSERT INTO schema_migrations(version) VALUES (%s) "
                        "ON CONFLICT DO NOTHING", [ver])
            print(f"  已执行 {f.name}")
        print(f"\n完成：执行了 {len(pending)} 个迁移")


if __name__ == "__main__":
    main()
