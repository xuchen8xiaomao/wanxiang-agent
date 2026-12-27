# -*- coding: utf-8 -*-
"""意图未命中日志写入。

为什么单独一个模块：
    pipeline 里的失败分支不该因为"记日志"而失败，
    所以这里自己开连接、自己吞异常，绝不影响主流程。
"""

from __future__ import annotations

import psycopg

from app.config import settings

_SQL = (
    "INSERT INTO intent_miss_log"
    " (question, top_intent, top_score, miss_type, action, conversation_id)"
    " VALUES (%s, %s, %s, %s, %s, %s)"
)


def record(question: str, miss_type: str, action: str,
           top_intent: str = "", top_score: float = 0.0,
           conversation_id: str = "") -> None:
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(_SQL, (question[:500], top_intent, round(top_score, 3),
                                   miss_type, action, str(conversation_id)))
    except Exception:
        pass          # 记日志失败不影响回答


def recent(limit: int = 50) -> list[dict]:
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT question, top_intent, top_score, miss_type, action, created_at"
                    " FROM intent_miss_log ORDER BY id DESC LIMIT %s", (limit,))
                return [
                    {"question": r[0], "top_intent": r[1], "top_score": r[2],
                     "miss_type": r[3], "action": r[4], "created_at": r[5]}
                    for r in cur.fetchall()
                ]
    except Exception:
        return []


def stats(days: int = 7) -> list[dict]:
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT miss_type, count(*) FROM intent_miss_log"
                    " WHERE created_at > now() - make_interval(days => %s)"
                    " GROUP BY 1 ORDER BY 2 DESC", (days,))
                return [{"miss_type": r[0], "count": r[1]} for r in cur.fetchall()]
    except Exception:
        return []
