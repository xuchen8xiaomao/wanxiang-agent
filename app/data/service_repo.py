# -*- coding: utf-8 -*-
"""门店服务能力 + 服务工单的数据访问。"""

from __future__ import annotations

import psycopg

from app.config import settings


def entry_for(store_code: str, service: str) -> dict | None:
    """查某家店是否支持某类在线服务。"""
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT enabled, channel, note FROM store_service"
                    " WHERE store_code=%s AND service=%s", (store_code, service))
                row = cur.fetchone()
                if not row:
                    return None
                return {"enabled": row[0], "channel": row[1], "note": row[2]}
    except Exception:
        return None


def create_request(conversation_id: str, service: str, store_code: str,
                   store_name: str, payload: dict) -> int | None:
    """表单提交 → 落一条工单。返回工单号。"""
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO service_request"
                    " (conversation_id, service, store_code, store_name, payload)"
                    " VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (str(conversation_id), service, store_code, store_name,
                     psycopg.types.json.Jsonb(payload)),
                )
                return cur.fetchone()[0]
    except Exception:
        return None


def stats(limit: int = 20) -> list[dict]:
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, service, store_name, payload, status, created_at"
                    " FROM service_request ORDER BY id DESC LIMIT %s", (limit,))
                return [{"id": r[0], "service": r[1], "store": r[2],
                         "payload": r[3], "status": r[4], "created_at": r[5]}
                        for r in cur.fetchall()]
    except Exception:
        return []
