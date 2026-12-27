# -*- coding: utf-8 -*-
"""用户画像知识库的数据访问。

表：
  member_profile         每位会员当前生效的长期画像（供下一次对话注入）
  member_profile_update  每次会话结束的更新日志（conversation_id 唯一，重复结束幂等）

prod 模式写 PostgreSQL；demo 模式用进程内字典，接口保持一致。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

import psycopg
from psycopg.types.json import Jsonb

from app.config import settings

_MEM_PROFILES: dict[str, dict] = {}
_MEM_UPDATES: dict[str, dict] = {}

_FIELDS = ["summary", "preferences", "interests", "preferred_brands",
           "needs", "service_hints", "source_conversations",
           "last_conversation_id", "model", "version", "created_at", "updated_at"]


def _cid(conversation_id) -> str:
    """外部 conversation_id → conversation.id 的内部 uuid（与 store 映射一致）。"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))


def _iso(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _normalize(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    for k in ("preferences", "interests", "preferred_brands", "needs", "service_hints"):
        val = out.get(k)
        if val is None:
            out[k] = []
        elif isinstance(val, str):
            out[k] = [val]
    out["updated_at"] = _iso(out.get("updated_at"))
    out["created_at"] = _iso(out.get("created_at"))
    out["version"] = int(out.get("version") or 1)
    out["source_conversations"] = int(out.get("source_conversations") or 0)
    return out


def get_profile(member_id: str | None) -> dict | None:
    if not member_id:
        return None
    if settings.mode != "prod":
        p = _MEM_PROFILES.get(member_id)
        return _normalize(dict(p)) if p else None
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT member_id, summary, preferences, interests, preferred_brands,
                          needs, service_hints, source_conversations,
                          last_conversation_id::text, model, version, created_at, updated_at
                     FROM member_profile WHERE project_code=%s AND member_id=%s""",
                [settings.project_code, member_id],
            )
            row = cur.fetchone()
            if not row:
                return None
            cols = [d.name for d in cur.description]
    return _normalize(dict(zip(cols, row)))


def is_finalized(conversation_id: str | None) -> bool:
    if not conversation_id:
        return False
    if settings.mode != "prod":
        return str(conversation_id) in _MEM_UPDATES
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM member_profile_update WHERE project_code=%s AND conversation_id=%s",
                [settings.project_code, _cid(conversation_id)],
            )
            return cur.fetchone() is not None


def save_profile_update(member_id: str, conversation_id: str, *, profile: dict,
                        session_summary: str, turns: int, model: str) -> dict:
    """把合并后的画像写入知识库，并追加一条会话更新日志。

    同一会话重复调用幂等返回 already=True，不会重复计数/重复叠加画像。
    """
    now = _iso(datetime.now().astimezone())
    internal_cid = _cid(conversation_id)
    if settings.mode != "prod":
        if str(conversation_id) in _MEM_UPDATES:
            return {"saved": False, "already": True, "profile": get_profile(member_id)}
        old = _MEM_PROFILES.get(member_id) or {}
        version = int(old.get("version") or 0) + 1
        stored = {**_normalize({k: profile.get(k) for k in _FIELDS if k in profile}),
                  "member_id": member_id, "summary": profile.get("summary", ""),
                  "preferences": profile.get("preferences", []),
                  "interests": profile.get("interests", []),
                  "preferred_brands": profile.get("preferred_brands", []),
                  "needs": profile.get("needs", []),
                  "service_hints": profile.get("service_hints", []),
                  "source_conversations": int(old.get("source_conversations") or 0) + 1,
                  "last_conversation_id": internal_cid, "model": model,
                  "version": version, "created_at": old.get("created_at") or now,
                  "updated_at": now}
        _MEM_PROFILES[member_id] = stored
        _MEM_UPDATES[str(conversation_id)] = {
            "member_id": member_id, "conversation_id": internal_cid,
            "session_summary": session_summary, "turns": turns, "model": model,
            "profile_snapshot": dict(stored), "created_at": now,
        }
        return {"saved": True, "already": False, "profile": _normalize(stored)}

    old = get_profile(member_id)
    saved = False
    version = int((old or {}).get("version") or 0)
    updated_at = now
    with psycopg.connect(settings.pg_dsn) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM member_profile_update WHERE project_code=%s AND conversation_id=%s",
                    [settings.project_code, internal_cid],
                )
                if cur.fetchone() is not None:
                    return {"saved": False, "already": True, "profile": get_profile(member_id)}
                cur.execute(
                    """INSERT INTO member_profile(
                           project_code, member_id, summary, preferences, interests,
                           preferred_brands, needs, service_hints, source_conversations,
                           last_conversation_id, model, version, created_at, updated_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,1,now(),now())
                       ON CONFLICT (project_code, member_id) DO UPDATE SET
                           summary=EXCLUDED.summary,
                           preferences=EXCLUDED.preferences,
                           interests=EXCLUDED.interests,
                           preferred_brands=EXCLUDED.preferred_brands,
                           needs=EXCLUDED.needs,
                           service_hints=EXCLUDED.service_hints,
                           source_conversations=member_profile.source_conversations + 1,
                           last_conversation_id=EXCLUDED.last_conversation_id,
                           model=EXCLUDED.model,
                           version=member_profile.version + 1,
                           updated_at=now()
                       RETURNING version, updated_at""",
                    [settings.project_code, member_id, profile.get("summary", ""),
                     Jsonb(profile.get("preferences") or []),
                     Jsonb(profile.get("interests") or []),
                     Jsonb(profile.get("preferred_brands") or []),
                     Jsonb(profile.get("needs") or []),
                     Jsonb(profile.get("service_hints") or []),
                     internal_cid, model],
                )
                version, updated_at = cur.fetchone()
                # 注意：事务内不能再开连接查（看不到未提交数据），用合并结果构造快照
                final_profile = {
                    "member_id": member_id,
                    "summary": profile.get("summary", ""),
                    "preferences": profile.get("preferences") or [],
                    "interests": profile.get("interests") or [],
                    "preferred_brands": profile.get("preferred_brands") or [],
                    "needs": profile.get("needs") or [],
                    "service_hints": profile.get("service_hints") or [],
                    "source_conversations": int((old or {}).get("source_conversations") or 0) + 1,
                    "last_conversation_id": internal_cid,
                    "model": model,
                    "version": int(version),
                    "created_at": _iso((old or {}).get("created_at") or updated_at),
                    "updated_at": _iso(updated_at),
                }
                cur.execute(
                    """INSERT INTO member_profile_update(
                           project_code, member_id, conversation_id, session_summary,
                           turns, profile_snapshot, model)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    [settings.project_code, member_id, internal_cid,
                     session_summary[:1000], int(turns), Jsonb(final_profile), model],
                )
                saved = True
    return {"saved": saved, "already": False, "profile": get_profile(member_id)}


def list_profiles() -> list[dict]:
    """看板用：所有会员 + 其当前画像（还没画像的会员也返回，字段为空）。"""
    if settings.mode != "prod":
        return [dict(v, id=k, nickname="", level="", points=0, plate_no="", tags=[])
                for k, v in _MEM_PROFILES.items()]
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT m.id, m.nickname, m.level, m.points, m.plate_no, m.tags, m.tag_evidence,
                          m.last_seen_at,
                          p.member_id IS NOT NULL AS has_profile,
                          p.summary, p.preferences, p.interests, p.preferred_brands,
                          p.needs, p.service_hints, p.source_conversations,
                          p.last_conversation_id::text, p.model, p.version,
                          p.created_at, p.updated_at
                     FROM member m
                     LEFT JOIN member_profile p
                       ON p.project_code = m.project_code AND p.member_id = m.id
                    WHERE m.project_code = %s
                    ORDER BY (p.updated_at IS NULL), p.updated_at DESC, m.id""",
                [settings.project_code],
            )
            cols = [d.name for d in cur.description]
            rows = cur.fetchall()
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        d["id"] = d.get("id")
        d["nickname"] = d.get("nickname") or ""
        # 已绑车牌来自会员账号（member.plate_no），仅用于画像看板展示，不写入画像/提示词
        d["plate_no"] = (d.get("plate_no") or "").strip()
        d["tags"] = d.get("tags") or []
        d["tag_evidence"] = d.get("tag_evidence") or {}
        d["last_seen_at"] = _iso(d.get("last_seen_at"))
        for k in ("preferences", "interests", "preferred_brands", "needs", "service_hints"):
            d[k] = d.get(k) or []
        d["version"] = int(d.get("version") or 0)
        d["source_conversations"] = int(d.get("source_conversations") or 0)
        d["created_at"] = _iso(d.get("created_at"))
        d["updated_at"] = _iso(d.get("updated_at"))
        out.append(d)
    return out


def list_updates(member_id: str | None = None, limit: int = 100) -> list[dict]:
    if settings.mode != "prod":
        rows = [v for v in _MEM_UPDATES.values()
                if not member_id or v.get("member_id") == member_id]
        return sorted(rows, key=lambda x: x.get("created_at") or "", reverse=True)[:limit]
    sql = """SELECT id, member_id, conversation_id::text, session_summary, turns,
                    model, created_at, profile_snapshot
               FROM member_profile_update WHERE project_code=%s"""
    params: list = [settings.project_code]
    if member_id:
        sql += " AND member_id=%s"
        params.append(member_id)
    sql += " ORDER BY created_at DESC, id DESC LIMIT %s"
    params.append(int(limit))
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [d.name for d in cur.description]
            rows = cur.fetchall()
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        d["created_at"] = _iso(d.get("created_at"))
        out.append(d)
    return out


def stats() -> dict:
    if settings.mode != "prod":
        return {"profiles": len(_MEM_PROFILES), "updates": len(_MEM_UPDATES)}
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM member_profile WHERE project_code=%s AND summary <> ''",
                [settings.project_code],
            )
            profiles = cur.fetchone()[0]
            cur.execute(
                "SELECT count(*) FROM member_profile_update WHERE project_code=%s",
                [settings.project_code],
            )
            updates = cur.fetchone()[0]
    return {"profiles": int(profiles), "updates": int(updates)}


def upsert_seed_profile(member_id: str, data: dict) -> None:
    """写入初始画像（只更新不存在或由 seed 生成的记录，不覆盖真实会话沉淀）。"""
    if settings.mode != "prod":
        _MEM_PROFILES[member_id] = {"member_id": member_id, **data, "version": 1,
                                    "source_conversations": 0, "model": "seed"}
        return
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO member_profile(
                       project_code, member_id, summary, preferences, interests,
                       preferred_brands, needs, service_hints, source_conversations,
                       model, version)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,'seed',1)
                   ON CONFLICT (project_code, member_id) DO UPDATE SET
                       summary=EXCLUDED.summary,
                       preferences=EXCLUDED.preferences,
                       interests=EXCLUDED.interests,
                       preferred_brands=EXCLUDED.preferred_brands,
                       needs=EXCLUDED.needs,
                       service_hints=EXCLUDED.service_hints,
                       updated_at=now()
                   WHERE member_profile.model='seed'""",
                [settings.project_code, member_id, data.get("summary", ""),
                 Jsonb(data.get("preferences") or []), Jsonb(data.get("interests") or []),
                 Jsonb(data.get("preferred_brands") or []), Jsonb(data.get("needs") or []),
                 Jsonb(data.get("service_hints") or [])],
            )
