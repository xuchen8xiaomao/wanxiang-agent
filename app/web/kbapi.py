# -*- coding: utf-8 -*-
"""通用知识库 CRUD API：由 kbreg 注册表驱动，一套接口覆盖 11 个知识库。"""

from __future__ import annotations

import json
import re
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.config import settings
from app.core.kbreg import KBS, STATUS, serialize

router = APIRouter()


def _conn():
    return psycopg.connect(settings.pg_dsn)


def _kb(key: str):
    kb = KBS.get(key)
    if kb is None:
        raise HTTPException(404, f"没有这个知识库：{key}")
    return kb


def _where(kb, q: str, status: str, filters: dict[str, str] | None = None) -> tuple[str, list]:
    conds: list[str] = ["project_code = %s"]
    params: list[Any] = [settings.project_code]
    for col, frag in kb.fixed.items():
        # frag 是 "= 'facility'" 或 "IN ('a','b')" 这种完整条件片段
        conds.append(f"{col} {frag}")
    if q and kb.search:
        likes = " OR ".join(f"{s} ILIKE %s" for s in kb.search)
        conds.append(f"({likes})")
        params += [f"%{q}%"] * len(kb.search)
    if status:
        conds.append("status = %s")
        params.append(status)
    # 列级筛选：f_<字段>=值1,值2  或  f_<字段>=>=100
    by_field = {c.field: c for c in kb.columns}
    for field, val in (filters or {}).items():
        col = by_field.get(field)
        if col is None or val == "":
            continue
        expr = col.expr or col.field
        text = val.strip()

        # 数值区间写法（>=100 / <3 / =4）
        if col.kind in ("int", "float"):
            m = re.match(r"^(>=|<=|>|<|=)\s*(-?\d+(?:\.\d+)?)$", text)
            if m:
                op = m.group(1)
                num = float(m.group(2)) if col.kind == "float" else int(float(m.group(2)))
                conds.append(f"{expr} {op} %s")
                params.append(num)
                continue

        vals = [v for v in text.split("\x1f") if v != ""]
        if not vals:
            continue
        if len(vals) == 1:
            conds.append(f"{expr} = %s")
            params.append(vals[0])
        else:
            conds.append(f"{expr} = ANY(%s)")
            params.append(vals)
    return " AND ".join(conds), params


@router.get("/api/kb2/{key}/values")
def kb_column_values(key: str, field: str, request: Request, limit: int = 300):
    """某一列的可选值（给表头筛选下拉用）。

    联动：会带上当前其它列的筛选条件（以及搜索词/状态），
    但**排除本列自身**——否则选完值后其它值就消失了，没法再改。
    """
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    kb = _kb(key)
    col = next((c for c in kb.columns if c.field == field), None)
    if col is None:
        raise HTTPException(404, f"没有这一列：{field}")

    filters = {k[2:]: v for k, v in request.query_params.items()
               if k.startswith("f_") and v != ""}
    filters.pop(field, None)
    q = request.query_params.get("q", "")
    status = request.query_params.get("status", "")

    expr = col.expr or col.field
    where, params = _where(kb, q, status, filters)
    sql = (f"SELECT {expr} AS v, count(*) AS n FROM {kb.table} "
           f"WHERE {where} AND {expr} IS NOT NULL "
           f"GROUP BY {expr} ORDER BY n DESC, v LIMIT {max(1, min(limit, 1000))}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = [{"v": str(r[0]), "n": r[1]} for r in cur.fetchall()]
            cur.execute(f"SELECT count(*) FROM {kb.table} WHERE {where}", params)
            total = cur.fetchone()[0]
    return {"field": field, "label": col.label, "values": rows, "total": total}


@router.get("/api/kb2/list")
def kb_list():
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    out = []
    with _conn() as conn:
        with conn.cursor() as cur:
            for kb in KBS.values():
                where, params = _where(kb, "", "")
                cur.execute(f"SELECT count(*) FROM {kb.table} WHERE {where}", params)
                out.append({**serialize(kb), "count": cur.fetchone()[0]})
    return {"kbs": out}


@router.get("/api/kb2/{key}")
def kb_rows(key: str, request: Request, q: str = "", status: str = "", page: int = 1, size: int = 20):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    kb = _kb(key)
    filters = {k[2:]: v for k, v in request.query_params.items()
               if k.startswith("f_") and v != ""}
    where, params = _where(kb, q, status, filters)
    size = max(1, min(size, 100))
    offset = (max(1, page) - 1) * size

    cols = ", ".join(f"{c.expr or c.field} AS {c.field}" for c in kb.columns)
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {kb.table} WHERE {where}", params)
            total = cur.fetchone()[0]
            cur.execute(
                f"SELECT {kb.pk} AS __pk, {cols} FROM {kb.table} "
                f"WHERE {where} ORDER BY {kb.order} LIMIT {size} OFFSET {offset}",
                params,
            )
            fields = [d.name for d in cur.description]
            rows = [dict(zip(fields, r)) for r in cur.fetchall()]
    return {"meta": serialize(kb), "total": total, "page": page, "size": size,
            "rows": _jsonable(rows)}


def _jsonable(rows: list[dict]) -> list[dict]:
    from datetime import date, datetime
    from decimal import Decimal

    out = []
    for r in rows:
        o = {}
        for k, v in r.items():
            if isinstance(v, (date, datetime)):
                o[k] = v.strftime("%Y-%m-%d %H:%M") if isinstance(v, datetime) else str(v)
            elif isinstance(v, Decimal):
                o[k] = float(v)
            elif isinstance(v, (dict, list)):
                o[k] = v
            else:
                o[k] = v
        out.append(o)
    return out


def _coerce(col, value):
    if value is None or value == "":
        return None
    if col.kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if col.kind == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if col.kind == "bool":
        return value in (True, "1", 1, "true", "True")
    return value


class RowIn(BaseModel):
    values: dict[str, Any]


def _write_target(c):
    """列的可写目标：
       write 显式配置优先；
       否则只要不是计算列（有 expr），就用字段名本身当列名。
    """
    if c.write:
        return c.write
    if c.expr:
        return None
    return c.field


@router.post("/api/kb2/{key}")
def kb_create(key: str, body: RowIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    kb = _kb(key)
    if not kb.creatable:
        raise HTTPException(400, "这个知识库不支持新增")

    plain, jsonb = [], []
    for c in kb.columns:
        target = _write_target(c)
        if not target or c.field not in body.values:
            continue
        v = _coerce(c, body.values[c.field])
        if target.startswith("json:"):
            jsonb.append((target.split(":", 1)[1], v))
        else:
            plain.append((target, v))

    names = ["project_code"] + [p[0] for p in plain]
    vals: list[Any] = [settings.project_code] + [p[1] for p in plain]
    marks = ["%s"] * len(names)

    if jsonb:
        obj = {k: v for k, v in jsonb}
        names.append("body")
        vals.append(json.dumps(obj, ensure_ascii=False))
        marks.append("%s::jsonb")
    if kb.table == "content_block":
        kinds = re.findall(r"'([^']+)'", kb.fixed.get("kind", ""))
        if len(kinds) == 1:
            kind_val = kinds[0]
        else:
            kind_val = body.values.get("kind")
            if not kind_val:
                raise HTTPException(
                    400, "新增店铺内容需要指定 kind（basic/profile/dish/activity）")
        names.append("kind")
        vals.append(kind_val)
        marks.append("%s")

    sql = f"INSERT INTO {kb.table} ({', '.join(names)}) VALUES ({', '.join(marks)}) RETURNING {kb.pk}"
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, vals)
            new_id = cur.fetchone()[0]
    _maybe_reindex(kb)
    return {"ok": True, "id": new_id}


@router.patch("/api/kb2/{key}/{pk}")
def kb_update(key: str, pk: str, body: RowIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    kb = _kb(key)

    sets, params, json_sets = [], [], []
    for c in kb.columns:
        target = _write_target(c)
        if not target or c.field not in body.values:
            continue
        v = _coerce(c, body.values[c.field])
        if target.startswith("json:"):
            json_sets.append((target.split(":", 1)[1], v))
        else:
            sets.append(f"{target} = %s")
            params.append(v)

    if not sets and not json_sets:
        raise HTTPException(400, "没有可修改的字段")

    with _conn() as conn:
        with conn.cursor() as cur:
            for jkey, jval in json_sets:
                cur.execute(
                    f"UPDATE {kb.table} SET body = jsonb_set(coalesce(body,'{{}}'::jsonb), "
                    f"%s, to_jsonb(%s::text)), updated_at = now() "
                    f"WHERE {kb.pk} = %s AND project_code = %s",
                    ["{" + jkey + "}", "" if jval is None else str(jval), pk,
                     settings.project_code])
            if sets:
                cur.execute(
                    f"UPDATE {kb.table} SET {', '.join(sets)} "
                    f"WHERE {kb.pk} = %s AND project_code = %s",
                    params + [pk, settings.project_code])
    _maybe_reindex(kb)
    return {"ok": True}


@router.delete("/api/kb2/{key}/{pk}")
def kb_delete(key: str, pk: str):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    kb = _kb(key)
    if not kb.deletable:
        raise HTTPException(400, "这个知识库不支持删除")
    with _conn() as conn:
        with conn.cursor() as cur:
            if kb.table == "content_block":
                cur.execute("DELETE FROM kb_chunk WHERE block_id = %s", [pk])
            cur.execute(
                f"DELETE FROM {kb.table} WHERE {kb.pk} = %s AND project_code = %s",
                [pk, settings.project_code])
            if cur.rowcount == 0:
                raise HTTPException(404, f"没有找到：{pk}")
    _maybe_reindex(kb)
    return {"ok": True}


def _maybe_reindex(kb) -> None:
    """改了内容就要重建向量，否则检索到旧文本。这里只做增量。"""
    if not kb.reindex:
        return
    try:
        from tools.reindex import rebuild

        rebuild(quiet=True)
    except Exception:
        pass
