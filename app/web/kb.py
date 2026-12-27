# -*- coding: utf-8 -*-
"""知识库管理面板 API：总览、质量体检、内容检索与快捷编辑。

设计目标：一屏看清「有什么、缺什么、能不能用」，并能直接改状态。
"""

from __future__ import annotations

import json

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import auth
from app.config import settings

router = APIRouter()


def _operator(request: Request | None) -> str:
    """审计记录里的操作人：取自最外层身份闸门注入的身份。"""
    ident = auth.current_identity(request) or {}
    return ident.get("display_name") or "本机管理员"

KIND_LABEL = {
    "basic": "基础信息",
    "profile": "店铺介绍",
    "dish": "菜品",
    "activity": "门店活动",
    "facility": "公共设施",
    "faq": "通用问答",
}


def _conn():
    return psycopg.connect(settings.pg_dsn)


def _jsonable(rows):
    from datetime import date, datetime

    out = []
    for r in rows:
        if isinstance(r, dict):
            out.append({k: (str(v) if isinstance(v, (date, datetime)) else v)
                        for k, v in r.items()})
    return out


@router.get("/api/kb/overview")
def overview():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    p = settings.project_code
    with _conn() as conn:
        with conn.cursor() as cur:
            # 顶部指标
            cur.execute(
                """SELECT (SELECT count(*) FROM store WHERE project_code=%s) AS stores,
                          (SELECT count(*) FROM store WHERE project_code=%s AND status=1) AS open_stores,
                          (SELECT count(*) FROM content_block WHERE project_code=%s) AS blocks,
                          (SELECT count(*) FROM kb_chunk WHERE project_code=%s) AS chunks,
                          (SELECT count(*) FROM brand_member WHERE project_code=%s) AS brand_rows,
                          (SELECT count(DISTINCT brand_name) FROM brand_member WHERE project_code=%s) AS brands,
                          (SELECT count(*) FROM member WHERE project_code=%s) AS members,
                          (SELECT count(*) FROM conversation WHERE project_code=%s) AS convs,
                          (SELECT count(*) FROM message) AS msgs
                """,
                [p] * 8,
            )
            cols = [d.name for d in cur.description]
            stats = dict(zip(cols, cur.fetchone()))

            # 按类型 × 状态
            cur.execute(
                """SELECT kind,
                          count(*) AS total,
                          count(*) FILTER (WHERE status='online')  AS online,
                          count(*) FILTER (WHERE status='pending') AS pending,
                          count(*) FILTER (WHERE status='offline') AS offline,
                          count(DISTINCT store_code) AS stores,
                          max(updated_at) AS updated
                     FROM content_block WHERE project_code=%s
                    GROUP BY kind ORDER BY kind""",
                [p],
            )
            kcols = [d.name for d in cur.description]
            by_kind = _jsonable([dict(zip(kcols, r)) for r in cur.fetchall()])

            # 质量体检
            cur.execute(
                """SELECT
                     count(*) FILTER (WHERE logo_image IS NULL)      AS no_image,
                     count(*) FILTER (WHERE rating IS NULL)          AS no_rating,
                     count(*) FILTER (WHERE avg_price IS NULL OR avg_price=0) AS no_price,
                     count(*) FILTER (WHERE shop_no IS NULL)         AS no_shop_no,
                     count(*) FILTER (WHERE store_category IS NULL)  AS no_category
                   FROM store WHERE project_code=%s""",
                [p],
            )
            qcols = [d.name for d in cur.description]
            store_quality = dict(zip(qcols, cur.fetchone()))

            cur.execute(
                """SELECT count(*) FROM store s
                    WHERE s.project_code=%s AND s.status=1
                      AND NOT EXISTS (
                        SELECT 1 FROM content_block b
                         WHERE b.store_code=s.store_code AND b.kind='profile'
                           AND b.status='online')""",
                [p],
            )
            store_quality["no_profile"] = cur.fetchone()[0]

            # 向量是否与内容一致
            cur.execute(
                """SELECT count(*) FROM content_block b
                     LEFT JOIN kb_chunk c ON c.block_id=b.id
                    WHERE b.project_code=%s AND (c.id IS NULL
                       OR c.chunk_text <> b.title || '：' || (b.body->>'text'))""",
                [p],
            )
            stale_chunks = cur.fetchone()[0]

            # 最近的修改记录
            cur.execute(
                """SELECT entity, entity_id, action, field, old_value, new_value,
                          operator, created_at
                     FROM audit_log ORDER BY created_at DESC LIMIT 8"""
            )
            acols = [d.name for d in cur.description]
            recent = _jsonable([dict(zip(acols, r)) for r in cur.fetchall()])

    return {
        "stats": stats,
        "by_kind": by_kind,
        "kind_label": KIND_LABEL,
        "store_quality": store_quality,
        "stale_chunks": stale_chunks,
        "recent_audit": recent,
    }


@router.get("/api/kb/blocks")
def list_blocks(kind: str = "", status: str = "", q: str = "",
                page: int = 1, size: int = 20):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    p = settings.project_code
    where = ["b.project_code=%s"]
    params: list = [p]
    if kind:
        where.append("b.kind=%s")
        params.append(kind)
    if status:
        where.append("b.status=%s")
        params.append(status)
    if q:
        where.append("(b.title ILIKE %s OR b.body->>'text' ILIKE %s OR s.name ILIKE %s)")
        params += [f"%{q}%"] * 3
    clause = " AND ".join(where)
    size = max(1, min(size, 100))
    offset = (max(1, page) - 1) * size

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT count(*) FROM content_block b LEFT JOIN store s "
                f"ON s.store_code=b.store_code WHERE {clause}",
                params,
            )
            total = cur.fetchone()[0]
            cur.execute(
                f"""SELECT b.id, b.store_code, s.name AS store_name, b.kind, b.slot_no,
                           b.title, b.status, b.source, b.updated_at,
                           left(coalesce(b.body->>'text',''), 90) AS preview
                      FROM content_block b
                      LEFT JOIN store s ON s.store_code=b.store_code
                     WHERE {clause}
                     ORDER BY b.updated_at DESC, b.id DESC
                     LIMIT %s OFFSET %s""",
                params + [size, offset],
            )
            cols = [d.name for d in cur.description]
            rows = _jsonable([dict(zip(cols, r)) for r in cur.fetchall()])
    return {"total": total, "page": page, "size": size, "rows": rows,
            "kind_label": KIND_LABEL}


class BlockPatch(BaseModel):
    status: str | None = None
    title: str | None = None
    text: str | None = None


@router.patch("/api/kb/blocks/{block_id}")
def patch_block(block_id: int, body: BlockPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    if body.status and body.status not in ("pending", "online", "offline"):
        raise HTTPException(400, f"状态不合法：{body.status}")
    sets, params = [], []
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, title, body->>'text' FROM content_block WHERE id=%s",
                [block_id],
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(404, f"内容块不存在：{block_id}")
            old_status, old_title, old_text = row

            if body.title is not None:
                sets.append("title=%s")
                params.append(body.title)
            if body.text is not None:
                cur.execute(
                    "UPDATE content_block SET body=jsonb_set(body,'{text}',to_jsonb(%s::text)),"
                    " updated_at=now() WHERE id=%s",
                    [body.text, block_id],
                )
            if body.status is not None:
                sets.append("status=%s")
                params.append(body.status)
            if sets:
                cur.execute(
                    f"UPDATE content_block SET {', '.join(sets)}, updated_by='operator',"
                    " updated_at=now() WHERE id=%s",
                    params + [block_id],
                )

            if body.status and body.status != old_status:
                cur.execute(
                    """INSERT INTO audit_log(project_code, entity, entity_id, action,
                                             field, old_value, new_value, operator)
                       VALUES (%s,'content_block',%s,'update','status',
                               to_jsonb(%s::text), to_jsonb(%s::text), 'operator')""",
                    [settings.project_code, str(block_id), old_status, body.status],
                )
            if body.text is not None and body.text != old_text:
                cur.execute(
                    """INSERT INTO audit_log(project_code, entity, entity_id, action,
                                             field, old_value, new_value, operator)
                       VALUES (%s,'content_block',%s,'update','text',
                               to_jsonb(%s::text), to_jsonb(%s::text), 'operator')""",
                    [settings.project_code, str(block_id),
                     (old_text or "")[:200], body.text[:200]],
                )
    return {"ok": True, "need_reindex": body.text is not None}


@router.post("/api/kb/reindex")
def reindex():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    from tools.reindex import rebuild

    n = rebuild(quiet=True)
    return {"ok": True, "rebuilt": n}


class ReviewIn(BaseModel):
    action: str = "approve"      # approve（上线）/ reject（下线）
@router.post("/api/kb/review/{block_id}")
def review(block_id: int, body: ReviewIn, request: Request):
    """审核发布：pending 内容一键上线/下线，并记审计（含操作人）。"""
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    op = _operator(request)
    new_status = "online" if body.action == "approve" else "offline"
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM content_block WHERE id=%s", [block_id])
            row = cur.fetchone()
            if row is None:
                raise HTTPException(404, f"内容块不存在：{block_id}")
            old = row[0]
            if old == "online" and body.action == "approve":
                raise HTTPException(400, "该内容已在线")
            cur.execute(
                "UPDATE content_block SET status=%s, updated_by=%s, updated_at=now()"
                " WHERE id=%s", [new_status, op, block_id])
            cur.execute(
                """INSERT INTO audit_log(project_code, entity, entity_id, action,
                                         field, old_value, new_value, operator)
                   VALUES (%s,'content_block',%s,'review','status',
                           to_jsonb(%s::text), to_jsonb(%s::text), %s)""",
                [settings.project_code, str(block_id), old, new_status, op])
    return {"ok": True, "status": new_status, "operator": op}


# ------------------------------------------------------------------ 配置类知识库
@router.get("/api/config")
def get_config():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    p = settings.project_code
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, key, title, content, status FROM script "
                "WHERE project_code=%s ORDER BY id", [p])
            cols = [d.name for d in cur.description]
            scripts = [dict(zip(cols, r)) for r in cur.fetchall()]

            cur.execute(
                "SELECT id, intent, key, label, link, sort_no, status FROM action_link "
                "WHERE project_code=%s ORDER BY sort_no, id", [p])
            cols = [d.name for d in cur.description]
            links = [dict(zip(cols, r)) for r in cur.fetchall()]

            cur.execute(
                "SELECT id, position, title, subtitle, icon, link, weight, status "
                "FROM bubble WHERE project_code=%s ORDER BY position, weight DESC", [p])
            cols = [d.name for d in cur.description]
            bubbles = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {"scripts": scripts, "links": links, "bubbles": bubbles}


class ScriptPatch(BaseModel):
    content: str | None = None
    status: str | None = None


@router.patch("/api/config/scripts/{key}")
def patch_script(key: str, body: ScriptPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    if not body.content and not body.status:
        raise HTTPException(400, "没有要修改的字段")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT content, status FROM script WHERE project_code=%s AND key=%s",
                [settings.project_code, key])
            old = cur.fetchone()
            if old is None:
                raise HTTPException(404, f"话术不存在：{key}")
            if body.content is not None:
                cur.execute(
                    "UPDATE script SET content=%s, updated_at=now() "
                    "WHERE project_code=%s AND key=%s",
                    [body.content, settings.project_code, key])
                cur.execute(
                    """INSERT INTO audit_log(project_code,entity,entity_id,action,field,old_value,new_value,operator)
                       VALUES (%s,'script',%s,'update','content',to_jsonb(%s::text),to_jsonb(%s::text),'operator')""",
                    [settings.project_code, key, old[0][:200], body.content[:200]])
            if body.status is not None:
                cur.execute(
                    "UPDATE script SET status=%s, updated_at=now() "
                    "WHERE project_code=%s AND key=%s",
                    [body.status, settings.project_code, key])
    return {"ok": True}


class LinkPatch(BaseModel):
    label: str | None = None
    link: str | None = None
    status: str | None = None


@router.patch("/api/config/links/{link_id}")
def patch_link(link_id: int, body: LinkPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    sets = ", ".join(f"{k}=%s" for k in fields)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE action_link SET {sets}, updated_at=now() WHERE id=%s",
                list(fields.values()) + [link_id])
    return {"ok": True}


class BubblePatch(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    status: str | None = None


@router.patch("/api/config/bubbles/{bubble_id}")
def patch_bubble(bubble_id: int, body: BubblePatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    sets = ", ".join(f"{k}=%s" for k in fields)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE bubble SET {sets}, updated_at=now() WHERE id=%s",
                list(fields.values()) + [bubble_id])
    return {"ok": True}


@router.get("/api/bubbles")
def public_bubbles(position: str = "home"):
    """C 端首页气泡（公开接口）。"""
    if settings.mode != "prod":
        return {"bubbles": []}
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT title, subtitle, icon, link FROM bubble "
                "WHERE project_code=%s AND position=%s AND status='online' "
                "ORDER BY weight DESC, id",
                [settings.project_code, position])
            cols = ["title", "subtitle", "icon", "link"]
            return {"bubbles": [dict(zip(cols, r)) for r in cur.fetchall()]}


# ------------------------------------------------------------------ 数据管理
@router.get("/api/data/members")
def list_members():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT id, nickname, level, points, plate_no, phone, tags, tag_evidence
                     FROM member WHERE project_code=%s ORDER BY id""",
                [settings.project_code])
            cols = [d.name for d in cur.description]
            return {"rows": [dict(zip(cols, r)) for r in cur.fetchall()]}


class MemberPatch(BaseModel):
    nickname: str | None = None
    level: str | None = None
    points: int | None = None
    plate_no: str | None = None
    tags: list[str] | None = None


@router.patch("/api/data/members/{member_id}")
def patch_member(member_id: str, body: MemberPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    sets, params = [], []
    for k, v in fields.items():
        if k == "tags":
            sets.append("tags=%s::jsonb")
            params.append(json.dumps(v, ensure_ascii=False))
        else:
            sets.append(f"{k}=%s")
            params.append(v)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE member SET {', '.join(sets)}, updated_at=now() WHERE id=%s",
                params + [member_id])
            for k, v in fields.items():
                cur.execute(
                    """INSERT INTO audit_log(project_code,entity,entity_id,action,field,new_value,operator)
                       VALUES (%s,'member',%s,'update',%s,to_jsonb(%s::text),'operator')""",
                    [settings.project_code, member_id, k, str(v)[:200]])
    return {"ok": True}


@router.get("/api/data/brands")
def list_brands(q: str = ""):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    where, params = "project_code=%s", [settings.project_code]
    if q:
        where += " AND (brand_name ILIKE %s OR benefit_type ILIKE %s)"
        params += [f"%{q}%", f"%{q}%"]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id, store_code, brand_name, tier, benefit_type, value_text,
                           note, status FROM brand_member WHERE {where}
                     ORDER BY brand_name, benefit_type""", params)
            cols = [d.name for d in cur.description]
            return {"rows": [dict(zip(cols, r)) for r in cur.fetchall()]}


class BrandPatch(BaseModel):
    tier: str | None = None
    benefit_type: str | None = None
    value_text: str | None = None
    note: str | None = None
    status: str | None = None


@router.patch("/api/data/brands/{row_id}")
def patch_brand(row_id: int, body: BrandPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    sets = ", ".join(f"{k}=%s" for k in fields)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE brand_member SET {sets}, updated_at=now() WHERE id=%s",
                        list(fields.values()) + [row_id])
    return {"ok": True}


@router.get("/api/data/intents")
def list_intents():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT i.id, i.code, i.name_cn AS name, i.route,
                          count(s.id) AS samples
                     FROM intent i
                     LEFT JOIN intent_sample s ON s.intent_id = i.id
                    GROUP BY i.id, i.code, i.name_cn, i.route
                    ORDER BY i.route, i.code""")
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            cur.execute(
                "SELECT s.id, s.intent_id, s.text FROM intent_sample s ORDER BY s.intent_id, s.id")
            scols = [d.name for d in cur.description]
            samples = [dict(zip(scols, r)) for r in cur.fetchall()]
    return {"rows": rows, "samples": samples}


@router.get("/api/data/audit")
def list_audit(entity: str = "", limit: int = 100):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    where, params = ["project_code=%s"], [settings.project_code]
    if entity:
        where.append("entity=%s")
        params.append(entity)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id, entity, entity_id, action, field, old_value, new_value,
                           operator, created_at
                      FROM audit_log WHERE {' AND '.join(where)}
                     ORDER BY created_at DESC LIMIT %s""",
                params + [max(1, min(limit, 500))])
            cols = [d.name for d in cur.description]
            return {"rows": [dict(zip(cols, r)) for r in cur.fetchall()]}


@router.get("/api/ops/dashboard")
def ops_dashboard(days: int = 7):
    """运营看板：未命中分布 / 用户反馈 / 最近修改 / 知识库概览。"""
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    out: dict = {}
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT miss_type, count(*) AS n FROM intent_miss_log
                    WHERE created_at > now() - make_interval(days => %s)
                    GROUP BY 1 ORDER BY 2 DESC""", [days])
            out["miss"] = [{"type": r[0], "count": r[1]} for r in cur.fetchall()]

            cur.execute(
                """SELECT feedback, count(*) AS n FROM message
                    WHERE feedback IS NOT NULL GROUP BY 1 ORDER BY 1""")
            out["feedback"] = [{"value": r[0], "count": r[1]} for r in cur.fetchall()]

            cur.execute(
                """SELECT entity, entity_id, action, field, operator, created_at
                     FROM audit_log WHERE project_code=%s
                    ORDER BY created_at DESC LIMIT 10""", [settings.project_code])
            cols = [d.name for d in cur.description]
            out["recent"] = [dict(zip(cols, r)) for r in cur.fetchall()]

            cur.execute(
                """SELECT (SELECT count(*) FROM content_block) AS blocks,
                          (SELECT count(*) FROM kb_chunk) AS chunks,
                          (SELECT count(*) FROM store WHERE status=1) AS stores,
                          (SELECT count(*) FROM member) AS members,
                          (SELECT count(*) FROM mall_activity) AS activities""")
            c = [d.name for d in cur.description]
            out["kb"] = dict(zip(c, cur.fetchone()))

            # ---- 系统使用情况（调用量、调用次数、日期/小时分布、轮次、ReAct/质检成本）----
            pc = settings.project_code
            cur.execute("SELECT count(*) FROM conversation WHERE project_code=%s", [pc])
            conv_total = int(cur.fetchone()[0] or 0)
            cur.execute("""SELECT count(*) FILTER (WHERE m.role='user'), count(*) FILTER (WHERE m.role='assistant'),
                                  count(DISTINCT m.conversation_id)
                             FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.created_at > now() - make_interval(days => %s)""", [pc, days])
            u_cnt, a_cnt, active_convs = [int(x or 0) for x in cur.fetchone()]
            cur.execute("""SELECT count(*) FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.role='user'""", [pc])
            user_all = int(cur.fetchone()[0] or 0)
            cur.execute("""SELECT count(DISTINCT m.conversation_id) FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.role='user'""", [pc])
            conv_with_msg = int(cur.fetchone()[0] or 0)
            cur.execute("""SELECT d::date::text AS day,
                                  count(m.id) FILTER (WHERE m.role='user') AS calls,
                                  count(m.id) FILTER (WHERE m.role='assistant') AS replies,
                                  count(DISTINCT m.conversation_id) AS conversations
                             FROM generate_series(current_date - (%s - 1), current_date, interval '1 day') d
                             LEFT JOIN message m ON (m.created_at AT TIME ZONE 'Asia/Shanghai')::date = d::date
                                               AND m.conversation_id IN (SELECT id FROM conversation WHERE project_code=%s)
                            GROUP BY d ORDER BY d""", [days, pc])
            daily = [{"day": r[0], "calls": int(r[1]), "replies": int(r[2]), "conversations": int(r[3])} for r in cur.fetchall()]
            cur.execute("""SELECT extract(hour FROM m.created_at AT TIME ZONE 'Asia/Shanghai')::int AS hour, count(*)
                             FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.role='user' AND m.created_at > now() - make_interval(days => %s)
                            GROUP BY 1 ORDER BY 1""", [pc, days])
            hourly = [{"hour": int(r[0] or 0), "calls": int(r[1])} for r in cur.fetchall()]
            cur.execute("""SELECT coalesce(m.route,'?') AS route, m.intent_code, count(*)
                             FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.role='assistant' AND m.created_at > now() - make_interval(days => %s)
                            GROUP BY 1,2 ORDER BY 3 DESC LIMIT 20""", [pc, days])
            routes = [{"route": (r[0] or '?').strip(), "intent": r[1] or '', "count": int(r[2])} for r in cur.fetchall()]
            cur.execute("""SELECT count(*), count(*) FILTER (WHERE status='finished'), count(*) FILTER (WHERE status='fallback'),
                                  coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0), coalesce(avg(latency_ms),0)
                             FROM react_run WHERE project_code=%s AND created_at > now() - make_interval(days => %s)""", [pc, days])
            rr = cur.fetchone()
            cur.execute("""SELECT count(*), count(*) FILTER (WHERE passed), coalesce(avg(score),0),
                                  coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0)
                             FROM reply_review_log WHERE project_code=%s AND created_at > now() - make_interval(days => %s)""", [pc, days])
            jr = cur.fetchone()
            cur.execute("""SELECT m.id, m.conversation_id::text, coalesce(c.member_id,'游客') AS who, m.content, m.created_at,
                                  (SELECT a.route || ' / ' || coalesce(a.intent_code,'') FROM message a WHERE a.conversation_id=m.conversation_id AND a.role='assistant' AND a.id>m.id ORDER BY a.id LIMIT 1) AS reply_meta
                             FROM message m JOIN conversation c ON c.id=m.conversation_id
                            WHERE c.project_code=%s AND m.role='user'
                            ORDER BY m.id DESC LIMIT 12""", [pc])
            cols = ["message_id", "conversation_id", "who", "content", "created_at", "reply_meta"]
            recent_calls = []
            for row in cur.fetchall():
                d = dict(zip(cols, row)); d["created_at"] = d["created_at"].isoformat() if d.get("created_at") else ""; d["content"] = (d.get("content") or "")[:160]; d["reply_meta"] = d.get("reply_meta") or "—"; recent_calls.append(d)
            out["usage"] = {
                "window_days": days, "conversations_total": conv_total, "conversations_with_messages": conv_with_msg,
                "user_messages_all": user_all, "avg_turns": round(user_all / conv_with_msg, 2) if conv_with_msg else 0,
                "period_calls": u_cnt, "period_replies": a_cnt, "period_conversations": active_convs,
                "daily": daily, "hourly": hourly, "routes": routes, "recent_calls": recent_calls,
                "react": {"runs": int(rr[0] or 0), "finished": int(rr[1] or 0), "fallback": int(rr[2] or 0),
                          "input_tokens": int(rr[3] or 0), "output_tokens": int(rr[4] or 0), "avg_latency_ms": round(float(rr[5] or 0), 1)},
                "judge": {"reviews": int(jr[0] or 0), "passed": int(jr[1] or 0), "avg_score": round(float(jr[2] or 0), 1),
                          "pass_rate": round(100.0 * int(jr[1] or 0) / int(jr[0]), 1) if int(jr[0] or 0) else 0,
                          "input_tokens": int(jr[3] or 0), "output_tokens": int(jr[4] or 0)},
            }
    return out
