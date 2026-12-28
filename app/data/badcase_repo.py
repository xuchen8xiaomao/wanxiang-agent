# -*- coding: utf-8 -*-
"""Badcase 复盘库：用户点踩 + 后台 LLM 自动质检不通过的回复统一沉淀。"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from app.config import settings

_MEM: dict[int, dict] = {}


def _cid(conversation_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _message_context(cur, assistant_message_id: int) -> dict | None:
    cur.execute(
        """SELECT m.conversation_id::text, m.content, m.route, m.intent_code,
                  (SELECT u.content FROM message u
                    WHERE u.conversation_id = m.conversation_id AND u.role = 'user'
                      AND u.id < m.id ORDER BY u.id DESC LIMIT 1) AS question
             FROM message m
            WHERE m.id = %s AND m.role = 'assistant'""",
        [int(assistant_message_id)],
    )
    row = cur.fetchone()
    if not row:
        return None
    return {"conversation_id": row[0], "answer": row[1] or "", "route": (row[2] or "").strip(),
            "intent_code": row[3] or "", "question": row[4] or ""}


def on_user_feedback(conversation_id: str, assistant_message_id: int, feedback: int) -> dict | None:
    """用户 👍/👎：点踩自动进入 badcase；改为赞/取消则移出用户来源。"""
    if settings.mode != "prod":
        return None
    cid = _cid(conversation_id)
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM message WHERE id=%s AND conversation_id=%s AND role='assistant'",
                        [int(assistant_message_id), cid])
            if not cur.fetchone():
                return None
            if feedback == -1:
                ctx = _message_context(cur, assistant_message_id)
                if not ctx:
                    return None
                cur.execute(
                    """INSERT INTO badcase(project_code, conversation_id, assistant_message_id,
                           question, answer, route, intent_code, from_user, user_feedback, attribution, status)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,true,-1,'用户反馈：点踩认为回复未解决用户问题','open')
                       ON CONFLICT (assistant_message_id) DO UPDATE SET
                           from_user=true, user_feedback=-1, status='open', updated_at=now(),
                           question=CASE WHEN EXCLUDED.question<>'' THEN EXCLUDED.question ELSE badcase.question END,
                           answer=CASE WHEN EXCLUDED.answer<>'' THEN EXCLUDED.answer ELSE badcase.answer END,
                           attribution=CASE WHEN badcase.attribution='' THEN EXCLUDED.attribution ELSE badcase.attribution END
                       RETURNING id, status""",
                    [settings.project_code, ctx["conversation_id"], int(assistant_message_id),
                     ctx["question"], ctx["answer"], ctx["route"], ctx["intent_code"]],
                )
                bid, status = cur.fetchone()
                return {"id": int(bid), "status": status}
            # 取消/改为赞：更新 message.feedback 已由 store 完成；这里只处理 badcase 用户来源
            cur.execute(
                "UPDATE badcase SET user_feedback=%s, from_user=false, updated_at=now() "
                "WHERE assistant_message_id=%s", [int(feedback), int(assistant_message_id)],
            )
            cur.execute("DELETE FROM badcase WHERE assistant_message_id=%s AND NOT from_judge",
                        [int(assistant_message_id)])
            return {"id": None, "status": "removed"}


def record_judge(assistant_message_id: int, *, passed: bool, score: int, reason: str,
                 issues: list, suggestion: str, model: str, input_tokens: int,
                 output_tokens: int, cached_input_tokens: int, usage_source: str) -> dict:
    """后台自动质检结果：不通过 → 自动进入 badcase；通过 → 只更新已存在记录（用户点踩）。"""
    if settings.mode != "prod":
        return {"bad": not passed, "id": None}
    issues = list(issues or [])[:8]
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            ctx = _message_context(cur, assistant_message_id)
            if not ctx:
                return {"bad": not passed, "id": None}
            # 全量质检审计：通过/不通过都记录模型和 token，质检调用的成本也可核算
            cur.execute(
                """INSERT INTO reply_review_log(project_code, assistant_message_id, question, answer,
                       route, intent_code, passed, score, reason, issues, suggestion, model,
                       input_tokens, output_tokens, cached_input_tokens, usage_source)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                [settings.project_code, int(assistant_message_id), ctx["question"], ctx["answer"],
                 ctx["route"], ctx["intent_code"], bool(passed), int(score), reason[:1000],
                 Jsonb(issues), suggestion[:1000], model, int(input_tokens), int(output_tokens),
                 int(cached_input_tokens), usage_source],
            )
            review_id = int(cur.fetchone()[0])
            if not passed:
                attribution = infer_attribution(reason, issues)
                cur.execute(
                    """INSERT INTO badcase(project_code, conversation_id, assistant_message_id,
                           question, answer, route, intent_code, from_judge,
                           judge_passed, judge_score, judge_reason, judge_issues, judge_suggestion,
                           judge_model, judge_input_tokens, judge_output_tokens,
                           judge_cached_input_tokens, judge_usage_source, attribution, status)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,true,false,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'open')
                       ON CONFLICT (assistant_message_id) DO UPDATE SET
                           from_judge=true, status='open', updated_at=now(),
                           judge_passed=false, judge_score=EXCLUDED.judge_score,
                           judge_reason=EXCLUDED.judge_reason, judge_issues=EXCLUDED.judge_issues,
                           judge_suggestion=EXCLUDED.judge_suggestion, judge_model=EXCLUDED.judge_model,
                           judge_input_tokens=EXCLUDED.judge_input_tokens,
                           judge_output_tokens=EXCLUDED.judge_output_tokens,
                           judge_cached_input_tokens=EXCLUDED.judge_cached_input_tokens,
                           judge_usage_source=EXCLUDED.judge_usage_source,
                           attribution=CASE WHEN badcase.attribution='' OR badcase.attribution LIKE '自动质检%%' THEN EXCLUDED.attribution ELSE badcase.attribution END
                       RETURNING id""",
                    [settings.project_code, ctx["conversation_id"], int(assistant_message_id),
                     ctx["question"], ctx["answer"], ctx["route"], ctx["intent_code"],
                     int(score), reason[:1000], Jsonb(issues), suggestion[:1000], model,
                     int(input_tokens), int(output_tokens), int(cached_input_tokens), usage_source, attribution],
                )
                bid = cur.fetchone()[0]
                return {"bad": True, "id": int(bid), "review_id": review_id}
            # 质检通过：仅同步已有 badcase 的质检字段（用户点踩的记录保留）
            cur.execute(
                """UPDATE badcase SET judge_passed=true, judge_score=%s, judge_reason=%s,
                          judge_issues=%s, judge_suggestion=%s, judge_model=%s,
                          judge_input_tokens=%s, judge_output_tokens=%s,
                          judge_cached_input_tokens=%s, judge_usage_source=%s, updated_at=now()
                    WHERE assistant_message_id=%s""",
                [int(score), reason[:1000], Jsonb(issues), suggestion[:1000], model,
                 int(input_tokens), int(output_tokens), int(cached_input_tokens), usage_source,
                 int(assistant_message_id)],
            )
            return {"bad": False, "id": None, "review_id": review_id}


def infer_attribution(reason: str, issues: list | None = None, source: str = "judge") -> str:
    """基于质检结论做可解释的自动归因（运营可在面板修改）。"""
    text = str(reason or "") + " " + " ".join(str(x) for x in (issues or []))
    if source == "user":
        return "用户反馈：点踩认为回复未解决用户问题"
    rules = [
        (r"漏|只答|未覆盖|没有回应|没提到|遗漏|只回应|不完整|没给.*餐厅|未回答", "多意图/需求遗漏"),
        (r"矛盾|不一致|前后|冲突", "回复前后不一致"),
        (r"编造|虚构|未确认|无依据|证据不足|没写|未明确|无法确认", "证据不足/事实边界"),
        (r"无关|噪声|堆砌|不相关|干扰|跑题|答非所问", "检索相关性/噪声"),
        (r"无关品牌|不匹配|不适合|没有针对|未考虑|未区分|未真正解决|帮助有限", "意图理解/推荐匹配"),
        (r"重复|啰嗦|松散|冗长", "表达冗余/结构"),
    ]
    for pat, label in rules:
        if re.search(pat, text):
            return "自动质检：" + label
    return "自动质检：回复质量未达标"


def _ensure_schema() -> None:
    """badcase 归因所需的列/表（trace_repo 负责幂等建表与加列）。"""
    try:
        from app.data import trace_repo
        trace_repo.ensure_schema()
    except Exception:
        pass


def _attach_conversation(cur, c: dict, limit: int = 12) -> None:
    """取该 badcase 助手消息之前的最近若干条消息（时间正序），供复盘上下文。"""
    try:
        cur.execute(
            """SELECT id, role, content, feedback, route, intent_code, created_at FROM message
                WHERE conversation_id=%s AND id<=%s
                ORDER BY id DESC LIMIT %s""",
            [c.get("conversation_id"), c.get("assistant_message_id"), int(limit)],
        )
        msgs = list(reversed(cur.fetchall()))
        c["conversation"] = [
            {"message_id": int(m[0]), "role": m[1], "content": m[2] or "",
             "feedback": int(m[3] or 0), "route": m[4] or "",
             "intent_code": m[5] or "", "created_at": _iso(m[6])}
            for m in msgs
        ]
    except Exception:
        c["conversation"] = []


def _attach_review_log(cur, c: dict) -> None:
    """用户点踩建的 badcase 可能没有 judge 字段（质检先通过后不会建 badcase）。
    这里按消息 id 直接查 reply_review_log 最新一条，展示时合并，不复制存第二份。"""
    c["review_log"] = None
    if c.get("judge_passed") is not None:
        return
    try:
        cur.execute(
            """SELECT id, passed, score, reason, issues, suggestion, model, created_at
                 FROM reply_review_log WHERE assistant_message_id=%s
                ORDER BY id DESC LIMIT 1""",
            [int(c.get("assistant_message_id") or 0)],
        )
        r = cur.fetchone()
        if r:
            c["review_log"] = {
                "id": int(r[0]), "passed": bool(r[1]), "score": int(r[2] or 0),
                "reason": r[3] or "", "issues": r[4] or [], "suggestion": r[5] or "",
                "model": r[6] or "", "created_at": _iso(r[7]),
            }
    except Exception:
        pass


def _row_to_case(row, cols) -> dict:
    d = dict(zip(cols, row))
    d["created_at"] = _iso(d.get("created_at"))
    d["updated_at"] = _iso(d.get("updated_at"))
    d["diagnosed_at"] = _iso(d.get("diagnosed_at"))
    d["debug_exported_at"] = _iso(d.get("debug_exported_at"))
    d["last_rerun_at"] = _iso(d.get("last_rerun_at"))
    d["judge_issues"] = d.get("judge_issues") or []
    if not isinstance(d.get("diagnosis"), dict):
        d["diagnosis"] = None
    sources = []
    if d.get("from_user"):
        sources.append("user")
    if d.get("from_judge"):
        sources.append("judge")
    d["sources"] = sources
    if not (d.get("attribution") or "").strip():
        d["attribution"] = infer_attribution(d.get("judge_reason") or "", d["judge_issues"],
                                              "user" if d.get("from_user") and not d.get("from_judge") else "judge")
    return d


def get_case(case_id: int) -> dict | None:
    """按编号取单条 badcase（含对话上下文与已有诊断）。"""
    if settings.mode != "prod":
        return None
    _ensure_schema()
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM badcase WHERE project_code=%s AND id=%s",
                            [settings.project_code, int(case_id)])
                row = cur.fetchone()
                if not row:
                    return None
                cols = [d.name for d in cur.description]
                case = _row_to_case(row, cols)
                _attach_conversation(cur, case)
                _attach_review_log(cur, case)
                return case
    except Exception:
        return None


def save_diagnosis(case_id: int, diagnosis: dict, attribution: str | None = None) -> bool:
    """保存日志归因诊断结果；attribution 非空时同步更新归因字段。"""
    if settings.mode != "prod":
        return False
    _ensure_schema()
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE badcase SET diagnosis=%s, diagnosed_at=now(), updated_at=now(),
                              attribution=COALESCE(NULLIF(%s,''), attribution)
                        WHERE id=%s AND project_code=%s""",
                    [Jsonb(diagnosis or {}), str(attribution or "")[:240], int(case_id), settings.project_code],
                )
                return cur.rowcount > 0
    except Exception:
        return False


def list_cases(status: str = "", source: str = "", limit: int = 200) -> list[dict]:
    if settings.mode != "prod":
        return []
    _ensure_schema()
    sql = "SELECT * FROM badcase WHERE project_code=%s"
    params: list = [settings.project_code]
    if status:
        sql += " AND status=%s"
        params.append(status)
    if source == "user":
        sql += " AND from_user=true"
    elif source == "judge":
        sql += " AND from_judge=true"
    sql += " ORDER BY created_at DESC, id DESC LIMIT %s"
    params.append(int(limit))
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [d.name for d in cur.description]
            cases = [_row_to_case(r, cols) for r in cur.fetchall()]
            # 对话记录：取该 badcase 助手消息之前的最近若干条，按时间正序展示，便于复盘上下文
            for c in cases:
                _attach_conversation(cur, c)
                _attach_review_log(cur, c)
            return cases


def set_attribution(case_id: int, attribution: str) -> bool:
    if settings.mode != "prod":
        return False
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE badcase SET attribution=%s, updated_at=now() WHERE id=%s AND project_code=%s",
                        [str(attribution or "").strip()[:240], int(case_id), settings.project_code])
            return cur.rowcount > 0


def stats() -> dict:
    if settings.mode != "prod":
        return {"total": 0, "open": 0, "closed": 0, "from_user": 0, "from_judge": 0, "both": 0}
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT count(*),
                          count(*) FILTER (WHERE status='open'),
                          count(*) FILTER (WHERE status='closed'),
                          count(*) FILTER (WHERE from_user),
                          count(*) FILTER (WHERE from_judge),
                          count(*) FILTER (WHERE from_user AND from_judge)
                     FROM badcase WHERE project_code=%s""",
                [settings.project_code],
            )
            r = cur.fetchone()
    keys = ["total", "open", "closed", "from_user", "from_judge", "both"]
    return {k: int(v or 0) for k, v in zip(keys, r)}


def set_status(case_id: int, status: str) -> bool:
    if status not in ("open", "closed") or settings.mode != "prod":
        return False
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE badcase SET status=%s, updated_at=now() WHERE id=%s AND project_code=%s",
                [status, int(case_id), settings.project_code],
            )
            return cur.rowcount > 0
