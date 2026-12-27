# -*- coding: utf-8 -*-
"""P 端后台 API（店铺知识库维护）。

对应文档 2.1.1「店铺列表管理 / 店铺基础信息展示 / 店铺面客信息维护 / 餐饮菜品管理 /
门店活动关联管理 / 爬虫知识库数据管控」：

  - 列表：按分类、状态、楼层、ERP 商铺号、名称关键词筛选 + 分页
  - 详情：基础信息只读 + 各模块可编辑 + 单模块上下线
  - 修改：每次改动写 audit_log（修改人、时间、字段、前后值）
  - 保存后增量重建 kb_chunk（向量）
"""

from __future__ import annotations

import io
import json
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import settings

router = APIRouter()

KIND_LABEL = {
    "basic": "基础信息",
    "profile": "店铺介绍",
    "dish": "菜品",
    "activity": "门店活动",
    "vr": "VR",
}


def _conn():
    import psycopg

    return psycopg.connect(settings.pg_dsn, autocommit=True)


def _jsonable(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return v


def _audit(cur, entity: str, entity_id: str, action: str, field: str | None,
           old, new) -> None:
    cur.execute(
        """INSERT INTO audit_log(project_code, entity, entity_id, action, field,
                                 old_value, new_value, operator)
           VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)""",
        [settings.project_code, entity, str(entity_id), action, field,
         json.dumps(_jsonable(old), ensure_ascii=False) if old is not None else None,
         json.dumps(_jsonable(new), ensure_ascii=False) if new is not None else None,
         "operator"],
    )


# ------------------------------------------------------------------ 列表
@router.get("/api/pb/stores")
def list_stores(
    q: str = "",
    category: str = "",
    floor: str = "",
    status: str = "",
    shop_no: str = "",
    page: int = 1,
    size: int = Query(20, ge=1, le=200),
):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式，后台需要 prod 模式")

    where = ["s.project_code = %s"]
    params: list = [settings.project_code]
    if q:
        where.append("(s.name ILIKE %s OR s.store_code ILIKE %s OR EXISTS ("
                     "SELECT 1 FROM unnest(coalesce(s.alias,ARRAY[]::text[])) a "
                     "WHERE a ILIKE %s))")
        like = f"%{q}%"
        params += [like, like, like]
    if category:
        where.append("s.biz_category = %s")
        params.append(category)
    if floor not in ("", None):
        where.append("s.floor = %s")
        params.append(int(floor))
    if status in ("0", "1"):
        where.append("s.status = %s")
        params.append(int(status))
    if shop_no:
        where.append("s.shop_no ILIKE %s")
        params.append(f"%{shop_no}%")

    sql_where = " AND ".join(where)
    offset = (page - 1) * size

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM store s WHERE {sql_where}", params)
            total = cur.fetchone()[0]
            cur.execute(
                f"""SELECT s.store_code, s.name, s.alias, s.biz_category, s.store_category,
                           s.floor, s.shop_no, s.status, s.avg_price, s.rating, s.is_hot,
                           s.logo_image,
                           (SELECT count(*) FROM content_block b
                             WHERE b.project_code=s.project_code AND b.store_code=s.store_code
                               AND b.status='online') AS online_modules,
                           (SELECT count(*) FROM content_block b
                             WHERE b.project_code=s.project_code AND b.store_code=s.store_code
                               AND b.status='pending') AS pending_modules
                      FROM store s WHERE {sql_where}
                     ORDER BY s.store_code
                     LIMIT %s OFFSET %s""",
                params + [size, offset],
            )
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            cur.execute(
                """SELECT DISTINCT biz_category FROM store
                    WHERE project_code=%s ORDER BY biz_category""",
                [settings.project_code],
            )
            categories = [r[0] for r in cur.fetchall()]

    for r in rows:
        r["alias"] = r.get("alias") or []
        r["rating"] = float(r["rating"]) if r["rating"] is not None else None
    return {
        "total": total, "page": page, "size": size,
        "rows": _jsonable(rows), "categories": categories,
    }


# ------------------------------------------------------------------ 详情
@router.get("/api/pb/stores/{code}")
def store_detail(code: str):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式，后台需要 prod 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT store_code, name, alias, pinyin, biz_category, store_category,
                          floor, shop_no, status, avg_price, rating, is_hot, open_time,
                          main_products, logo_image
                     FROM store WHERE project_code=%s AND store_code=%s""",
                [settings.project_code, code],
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, f"店铺不存在：{code}")
            cols = [d.name for d in cur.description]
            store = dict(zip(cols, row))

            cur.execute(
                """SELECT id, kind, slot_no, title, body, status, source,
                          updated_by, updated_at
                     FROM content_block
                    WHERE project_code=%s AND store_code=%s
                    ORDER BY kind, slot_no""",
                [settings.project_code, code],
            )
            bcols = [d.name for d in cur.description]
            blocks = [dict(zip(bcols, r)) for r in cur.fetchall()]

    store["alias"] = store.get("alias") or []
    store["rating"] = float(store["rating"]) if store["rating"] is not None else None
    for b in blocks:
        b["kind_label"] = KIND_LABEL.get(b["kind"], b["kind"])
    return {"store": _jsonable(store), "blocks": _jsonable(blocks)}


# ------------------------------------------------------------------ 新增店铺
class StoreIn(BaseModel):
    store_code: str
    name: str
    biz_category: str
    floor: int
    store_category: str = ""
    shop_no: str = ""
    alias: list[str] = []
    avg_price: int = 0
    rating: float | None = None
    is_hot: bool = False
    main_products: str = ""


@router.post("/api/pb/stores")
def create_store(body: StoreIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM store WHERE project_code=%s AND store_code=%s",
                [settings.project_code, body.store_code],
            )
            if cur.fetchone():
                raise HTTPException(400, f"商家编码已存在：{body.store_code}")
            cur.execute(
                """INSERT INTO store(project_code, store_code, name, alias, biz_category,
                                     store_category, floor, shop_no, status, avg_price,
                                     rating, is_hot, main_products)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s,%s)""",
                [settings.project_code, body.store_code, body.name, body.alias,
                 body.biz_category, body.store_category or None, body.floor,
                 body.shop_no or None, body.avg_price, body.rating, body.is_hot,
                 body.main_products or None],
            )
            _audit(cur, "store", body.store_code, "create", None, None, body.model_dump())
    return {"ok": True, "store_code": body.store_code}


# ------------------------------------------------------------------ 改店铺
class StorePatch(BaseModel):
    main_products: str | None = None
    alias: list[str] | None = None
    store_category: str | None = None
    status: int | None = None


@router.patch("/api/pb/stores/{code}")
def patch_store(code: str, body: StorePatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    sets = ", ".join(f"{k} = %s" for k in fields)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {', '.join(fields)} FROM store WHERE project_code=%s AND store_code=%s",
                [settings.project_code, code],
            )
            old = cur.fetchone()
            if old is None:
                raise HTTPException(404, f"店铺不存在：{code}")
            old_map = dict(zip(fields, old))
            cur.execute(
                f"UPDATE store SET {sets}, updated_at = now() "
                "WHERE project_code=%s AND store_code=%s",
                list(fields.values()) + [settings.project_code, code],
            )
            for k, v in fields.items():
                if old_map.get(k) != v:
                    _audit(cur, "store", code, "update", k, old_map.get(k), v)
    return {"ok": True}


# ------------------------------------------------------------------ 写模块
class BlockIn(BaseModel):
    kind: str
    slot_no: int = 0
    title: str = ""
    body: dict
    status: str = "pending"


@router.post("/api/pb/stores/{code}/blocks")
def upsert_block(code: str, body: BlockIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    if body.status not in ("pending", "online", "offline"):
        raise HTTPException(400, f"状态不合法：{body.status}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                             title, body, status, source, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,'manual','operator')
                   ON CONFLICT (project_code, store_code, kind, slot_no) DO UPDATE SET
                     title=EXCLUDED.title, body=EXCLUDED.body, status=EXCLUDED.status,
                     source='manual', updated_by='operator', updated_at=now()
                   RETURNING id""",
                [settings.project_code, code, body.kind, body.slot_no,
                 body.title or KIND_LABEL.get(body.kind, body.kind),
                 json.dumps(body.body, ensure_ascii=False), body.status],
            )
            block_id = cur.fetchone()[0]
            _audit(cur, "content_block", block_id, "update", None, None, body.model_dump())

    from tools.reindex import rebuild

    rebuilt = rebuild(quiet=True)
    return {"ok": True, "block_id": block_id, "rebuilt": rebuilt}


class BlockPatch(BaseModel):
    body: dict | None = None
    status: str | None = None
    title: str | None = None


@router.patch("/api/pb/blocks/{block_id}")
def patch_block(block_id: int, body: BlockPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT body, status, title FROM content_block WHERE id=%s", [block_id]
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, f"内容块不存在：{block_id}")
            old_body, old_status, old_title = row

            if body.status is not None and body.status not in ("pending", "online", "offline"):
                raise HTTPException(400, f"状态不合法：{body.status}")

            new_body = body.body if body.body is not None else old_body
            new_status = body.status if body.status is not None else old_status
            new_title = body.title if body.title is not None else old_title

            cur.execute(
                "UPDATE content_block SET body=%s::jsonb, status=%s, title=%s, "
                "source='manual', updated_by='operator', updated_at=now() WHERE id=%s",
                [json.dumps(new_body, ensure_ascii=False), new_status, new_title, block_id],
            )
            if body.status is not None and body.status != old_status:
                _audit(cur, "content_block", block_id, "status", "status",
                       old_status, new_status)
            if body.body is not None and body.body != old_body:
                _audit(cur, "content_block", block_id, "update", "body", old_body, new_body)

    from tools.reindex import rebuild

    rebuilt = rebuild(quiet=True)
    return {"ok": True, "rebuilt": rebuilt}


# ------------------------------------------------------------------ 审计
@router.get("/api/pb/audit")
def audit(limit: int = Query(50, ge=1, le=200)):
    if settings.mode != "prod":
        return {"rows": []}
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT entity, entity_id, action, field, old_value, new_value,
                          operator, created_at
                     FROM audit_log WHERE project_code=%s
                    ORDER BY id DESC LIMIT %s""",
                [settings.project_code, limit],
            )
            cols = [d.name for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {"rows": _jsonable(rows)}


# ------------------------------------------------------------------ 商场知识库
MALL_FIELDS = [
    "name", "address", "service_phone", "parking_phone", "hours",
    "dining_hours", "floors", "entrance", "service_desk", "parking_info",
]


@router.get("/api/mall")
def get_mall():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {', '.join(MALL_FIELDS)} FROM mall WHERE project_code=%s",
                [settings.project_code],
            )
            row = cur.fetchone()
            mall = dict(zip(MALL_FIELDS, row)) if row else {}
            cur.execute(
                """SELECT id, title, content, period_start, period_end, status, source
                     FROM mall_activity WHERE project_code=%s
                    ORDER BY status, id DESC""",
                [settings.project_code],
            )
            cols = [d.name for d in cur.description]
            acts = [dict(zip(cols, r)) for r in cur.fetchall()]
            # 设施点位（不属于某家店铺，挂在商场域）
            cur.execute(
                """SELECT id, title, body->>'text' AS text, body->>'floor' AS floor, status
                     FROM content_block
                    WHERE project_code=%s AND kind='facility'
                    ORDER BY (body->>'floor')::int DESC, id""",
                [settings.project_code],
            )
            fcols = [d.name for d in cur.description]
            facs = [dict(zip(fcols, r)) for r in cur.fetchall()]
    return {"mall": _jsonable(mall), "activities": _jsonable(acts),
            "facilities": _jsonable(facs)}


class MallPatch(BaseModel):
    name: str | None = None
    address: str | None = None
    service_phone: str | None = None
    parking_phone: str | None = None
    hours: str | None = None
    dining_hours: str | None = None
    floors: str | None = None
    entrance: str | None = None
    service_desk: str | None = None
    parking_info: str | None = None


@router.patch("/api/mall")
def patch_mall(body: MallPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {', '.join(fields)} FROM mall WHERE project_code=%s",
                [settings.project_code],
            )
            old = cur.fetchone()
            if old is None:
                raise HTTPException(404, "商场配置不存在")
            old_map = dict(zip(fields, old))
            sets = ", ".join(f"{k} = %s" for k in fields)
            cur.execute(
                f"UPDATE mall SET {sets}, updated_by='operator', updated_at=now() "
                "WHERE project_code=%s",
                list(fields.values()) + [settings.project_code],
            )
            for k, v in fields.items():
                if old_map.get(k) != v:
                    _audit(cur, "mall", settings.project_code, "update", k, old_map.get(k), v)
    # 配置改了立即生效（文档要求：前端即时生效）
    from app.data.store import clear_mall_cache

    clear_mall_cache()
    return {"ok": True}


class MallActivityIn(BaseModel):
    title: str
    content: str
    period_start: str | None = None
    period_end: str | None = None
    status: str = "pending"


class MallActivityPatch(BaseModel):
    title: str | None = None
    content: str | None = None
    status: str | None = None


@router.post("/api/mall/activities")
def create_mall_activity(body: MallActivityIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    if body.status not in ("pending", "online", "offline"):
        raise HTTPException(400, f"状态不合法：{body.status}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO mall_activity(project_code, title, content, period_start,
                                             period_end, status, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s,'operator') RETURNING id""",
                [settings.project_code, body.title, body.content,
                 body.period_start or None, body.period_end or None, body.status],
            )
            new_id = cur.fetchone()[0]
            _audit(cur, "mall_activity", new_id, "create", None, None, body.model_dump())
    return {"ok": True, "id": new_id}


@router.patch("/api/mall/activities/{act_id}")
def patch_mall_activity(act_id: int, body: MallActivityPatch):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "没有要修改的字段")
    if "status" in fields and fields["status"] not in ("pending", "online", "offline"):
        raise HTTPException(400, f"状态不合法：{fields['status']}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {', '.join(fields)} FROM mall_activity WHERE id=%s", [act_id]
            )
            old = cur.fetchone()
            if old is None:
                raise HTTPException(404, f"活动不存在：{act_id}")
            old_map = dict(zip(fields, old))
            sets = ", ".join(f"{k} = %s" for k in fields)
            cur.execute(
                f"UPDATE mall_activity SET {sets}, updated_by='operator', updated_at=now() "
                "WHERE id=%s",
                list(fields.values()) + [act_id],
            )
            for k, v in fields.items():
                if old_map.get(k) != v:
                    _audit(cur, "mall_activity", act_id, "update", k, old_map.get(k), v)
    return {"ok": True}


# ------------------------------------------------------------------ 导出
@router.get("/api/pb/export")
def export_stores():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT store_code, name, biz_category, shop_no, status, store_category,
                          floor, avg_price, rating, is_hot, main_products
                     FROM store WHERE project_code=%s ORDER BY store_code""",
                [settings.project_code],
            )
            rows = cur.fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "店铺列表"
    headers = ["商家编码", "商家名称", "业态分类", "ERP商铺号", "店铺状态",
               "店铺分类", "楼层", "人均消费", "评分", "是否网红店", "主推商品"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2F5597")
    for r in rows:
        ws.append([r[0], r[1], r[2], r[3], "营业" if r[4] == 1 else "闭店",
                   r[5], r[6], r[7], float(r[8]) if r[8] is not None else None,
                   "是" if r[9] else "否", r[10]])
    for i, w in enumerate([12, 20, 12, 14, 10, 14, 8, 10, 8, 10, 24], start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    # HTTP 头只能是 latin-1，中文文件名必须 URL 编码（RFC 5987）
    from urllib.parse import quote

    filename = f"北京时尚购物中心_店铺列表_{datetime.now():%Y%m%d_%H%M}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition":
                f"attachment; filename=stores.xlsx; filename*=UTF-8''{quote(filename)}"
        },
    )


# ------------------------------------------------------------------ 手工同步 ERP
@router.post("/api/pb/sync-erp")
def sync_erp():
    """文档要求的「手工同步 ERP 商家」。真实实现要接甲方 ERP 接口，这里只登记动作。"""
    with _conn() as conn:
        with conn.cursor() as cur:
            _audit(cur, "store", "*", "sync_erp", None, None,
                   {"note": "手工触发 ERP 同步（未接入真实接口）"})
    return {"ok": True, "message": "已登记同步动作；真实 ERP 接口尚未接入"}
