# -*- coding: utf-8 -*-
"""每轮对话的执行轨迹落库（turn_trace_log）。

前端 SSE 推送的 trace / flow / 会话状态快照此前没有持久化，导致 badcase
复盘只能看到「问题 + 回复 + 质检」，无法定位是哪一步出错。这里把一次回复的
关键过程记录到 turn_trace_log（按 assistant_message_id 唯一），供
services/badcase_diagnosis.py 做细粒度归因分析：

    trace        执行轨迹步骤（意图判断、追问补全、检索、生成、能力检查…）
    flow         流程事件（模块函数、入参摘要、返回值摘要）
    state_before 本轮开始前的 conversation.state（多轮记忆状态）
    state_after  本轮结束后的 conversation.state
    done         done 事件（route / intent / source / multi_intent / llm 用量…）

同时负责对 badcase 表做幂等迁移：新增 diagnosis jsonb、diagnosed_at。
所有写入失败都不影响主流程。
"""

from __future__ import annotations

import psycopg
from psycopg.types.json import Jsonb

from app.config import settings

_DDL = """
CREATE TABLE IF NOT EXISTS turn_trace_log (
    id                   bigserial PRIMARY KEY,
    project_code         text NOT NULL,
    conversation_id      uuid,
    assistant_message_id bigint NOT NULL UNIQUE,
    question             text,
    route                text,
    intent_code          text,
    trace                jsonb NOT NULL DEFAULT '[]'::jsonb,
    flow                 jsonb NOT NULL DEFAULT '[]'::jsonb,
    state_before         jsonb,
    state_after          jsonb,
    done                 jsonb,
    created_at           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_turn_trace_conv
    ON turn_trace_log (conversation_id, created_at DESC);
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS diagnosis jsonb;
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS diagnosed_at timestamptz;
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS debug_exported_at timestamptz;
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS last_rerun_run_id bigint;
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS last_rerun_at timestamptz;
"""

_ENSURED = False


def ensure_schema() -> bool:
    """幂等建表/加列（每进程一次）。非 prod 模式直接返回 False。"""
    global _ENSURED
    if _ENSURED:
        return True
    if settings.mode != "prod":
        return False
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(_DDL)
        _ENSURED = True
        return True
    except Exception:
        return False


def _jsonable(v):
    try:
        return Jsonb(v)
    except Exception:
        return Jsonb({})


def save_turn_trace(*, conversation_id: str, assistant_message_id: int,
                    question: str, route: str = "", intent_code: str = "",
                    trace: list | None = None, flow: list | None = None,
                    state_before: dict | None = None, state_after: dict | None = None,
                    done: dict | None = None) -> bool:
    """保存（或覆盖）某个助手消息对应的执行轨迹。失败静默返回 False。"""
    try:
        if not assistant_message_id or not ensure_schema():
            return False
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO turn_trace_log(project_code, conversation_id, assistant_message_id,
                           question, route, intent_code, trace, flow, state_before, state_after, done)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (assistant_message_id) DO UPDATE SET
                           question=EXCLUDED.question, route=EXCLUDED.route,
                           intent_code=EXCLUDED.intent_code, trace=EXCLUDED.trace,
                           flow=EXCLUDED.flow, state_before=EXCLUDED.state_before,
                           state_after=EXCLUDED.state_after, done=EXCLUDED.done""",
                    [settings.project_code, str(conversation_id), int(assistant_message_id),
                     (question or "")[:1000], route or "", intent_code or "",
                     Jsonb(list(trace or [])[:80]), Jsonb(list(flow or [])[:60]),
                     Jsonb(state_before or {}), Jsonb(state_after or {}), Jsonb(done or {})],
                )
        return True
    except Exception:
        return False


def get_turn_trace(assistant_message_id: int) -> dict | None:
    """读取某个助手消息的执行轨迹；无记录（旧数据）返回 None。"""
    try:
        if not assistant_message_id or not ensure_schema():
            return None
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT question, route, intent_code, trace, flow,
                              state_before, state_after, done, created_at
                         FROM turn_trace_log WHERE assistant_message_id=%s""",
                    [int(assistant_message_id)],
                )
                row = cur.fetchone()
                if not row:
                    return None
                cols = ["question", "route", "intent_code", "trace", "flow",
                        "state_before", "state_after", "done", "created_at"]
                d = dict(zip(cols, row))
                if d.get("created_at") is not None:
                    d["created_at"] = d["created_at"].isoformat()
                return d
    except Exception:
        return None


def get_turn_trace_for_conversation(conversation_id: str) -> list[dict]:
    """某会话的全部轨迹记录（按消息 id 升序），用于批量归因或排查。"""
    try:
        if not ensure_schema():
            return []
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT assistant_message_id, question, route, intent_code,
                              trace, flow, state_before, state_after, done, created_at
                         FROM turn_trace_log WHERE conversation_id=%s
                         ORDER BY assistant_message_id""",
                    [str(conversation_id)],
                )
                rows = []
                for r in cur.fetchall():
                    rows.append({
                        "assistant_message_id": int(r[0]), "question": r[1],
                        "route": r[2] or "", "intent_code": r[3] or "",
                        "trace": r[4] or [], "flow": r[5] or [],
                        "state_before": r[6] or {}, "state_after": r[7] or {},
                        "done": r[8] or {},
                        "created_at": r[9].isoformat() if r[9] else None,
                    })
                return rows
    except Exception:
        return []
