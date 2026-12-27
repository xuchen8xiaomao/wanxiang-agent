# -*- coding: utf-8 -*-
"""数据浏览面板的后端（只读）。

安全设计：
  - 表名走白名单，不接受任意 SQL，避免注入
  - 只读，不提供任何写接口
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException

from app.config import settings

router = APIRouter()

# 允许浏览的表（白名单）
ALLOWED = {
    "store": "店铺主数据",
    "content_block": "运营内容（含三态）",
    "kb_chunk": "检索块（含向量）",
    "intent": "意图定义",
    "intent_sample": "意图例句",
    "conversation": "会话",
    "message": "问答明细",
}

MAX_CELL = 160


def _conn():
    import psycopg

    return psycopg.connect(settings.pg_dsn, autocommit=True)


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, bytes):
        text = value.hex()
    else:
        text = str(value)
    if len(text) > MAX_CELL:
        text = text[:MAX_CELL] + "…"
    return text


@router.get("/api/admin/tables")
def list_tables():
    if settings.mode != "prod":
        return {"mode": settings.mode, "tables": []}
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT relname, n_live_tup FROM pg_stat_user_tables
                    WHERE relname = ANY(%s) ORDER BY relname""",
                [list(ALLOWED)],
            )
            counts = dict(cur.fetchall())
    return {
        "mode": settings.mode,
        "tables": [
            {"name": name, "label": ALLOWED[name], "rows": int(counts.get(name, 0))}
            for name in ALLOWED
            if name in counts
        ],
    }


@router.get("/api/admin/table/{name}")
def table_data(name: str, limit: int = 50, offset: int = 0, q: str = ""):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式（内存数据），没有数据库可浏览")
    if name not in ALLOWED:
        raise HTTPException(400, f"不允许浏览的表：{name}")
    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    with _conn() as conn:
        with conn.cursor() as cur:
            # 表结构
            cur.execute(
                """SELECT column_name, data_type
                     FROM information_schema.columns
                    WHERE table_name = %s ORDER BY ordinal_position""",
                [name],
            )
            columns = [{"name": c, "type": t} for c, t in cur.fetchall()]

            # 总数
            cur.execute(f'SELECT count(*) FROM "{name}"')
            total = cur.fetchone()[0]

            # 数据（表名来自白名单，不是用户输入）
            cur.execute(
                f'SELECT * FROM "{name}" '
                f"ORDER BY 1 LIMIT %s OFFSET %s",
                [limit, offset],
            )
            col_names = [d.name for d in cur.description]
            rows = [
                {c: _cell(v) for c, v in zip(col_names, r)} for r in cur.fetchall()
            ]

    # 关键词过滤（在结果集内做，避免再拼 SQL）
    if q:
        rows = [r for r in rows if any(q.lower() in str(v).lower() for v in r.values())]

    return {
        "name": name,
        "label": ALLOWED[name],
        "columns": columns,
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
