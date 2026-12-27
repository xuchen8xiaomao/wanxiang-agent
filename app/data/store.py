# -*- coding: utf-8 -*-
"""存储适配层。

同一个接口两种实现：
  MemoryStore —— demo 模式，数据在内存里，零依赖
  PgStore     —— prod 模式，PostgreSQL + pgvector

两条检索路径（关键词 / 向量）在接口层就是分开的，因为它们在 SQL 层
用的是完全不同的索引（GIN 全文索引 / HNSW 向量索引）。
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from app import demo_data


@dataclass
class Chunk:
    block_id: int
    store_code: str | None
    kind: str
    status: str
    biz_category: str | None
    floor: int | None
    text: str
    vec: np.ndarray | None = None


@dataclass
class StoreInfo:
    code: str
    name: str
    category: str
    floor: int | None
    avg_price: int
    rating: float
    is_hot: bool
    alias: list[str] = field(default_factory=list)
    status: int = 1


class Store(Protocol):
    embedder: object

    def keyword_search(self, project, terms, floor, kinds, statuses, limit): ...
    def vector_search(self, project, qvec, floor, kinds, statuses, limit): ...
    def metadata_search(self, project, floor, kinds, statuses, limit): ...
    def chunks_by_store(self, project, store_code, kinds, statuses, limit): ...
    def store_status(self, store_code): ...
    def mall_info(self) -> dict: ...
    def load_history(self, conversation_id, days=30, limit=40) -> list[dict]: ...
    def get_state(self, conversation_id) -> dict: ...
    def save_state(self, conversation_id, state) -> None: ...
    def claim_conversation(self, conversation_id, user_id) -> None: ...
    def create_conversation(self, member_id: str | None = None) -> str: ...
    def brand_benefits(self, store_codes: list[str]) -> list[dict]: ...
    def route_candidates(self, limit: int = 200) -> list[dict]: ...
    def store_plan_details(self, store_codes: list[str]) -> dict[str, dict]: ...
    def mall_activities(self) -> list[dict]: ...
    def category_vocab(self) -> list[str]: ...
    def category_tree(self) -> dict[str, str]: ...
    def update_member_profile(self, member_id: str, tags: list[str], evidence: dict) -> None: ...
    def set_member_plate(self, member_id: str, plate_no: str) -> bool: ...
    def faq_entries(self) -> list[dict]: ...
    def scripts(self) -> dict[str, str]: ...
    def link_for(self, intent: str | None, key: str) -> dict | None: ...
    def bubbles(self, position: str = "home") -> list[dict]: ...
    def get_member(self, member_id: str | None) -> dict | None: ...
    def conversation_member(self, conversation_id) -> str | None: ...
    def set_conversation_member(self, conversation_id, member_id: str | None) -> None: ...
    def stores_by_code(self, codes): ...
    def match_store_names(self, text): ...
    def save_turn(self, conversation_id, user_text, answer, route, intent): ...
    def set_feedback(self, conversation_id, feedback: int, message_id: int | None = None) -> int | None: ...
    def latest_assistant_message(self, conversation_id) -> dict | None: ...
    def stats(self) -> dict: ...


# --------------------------------------------------------------------------
# demo：内存实现
# --------------------------------------------------------------------------
class MemoryStore:
    def __init__(self, embedder) -> None:
        self.embedder = embedder
        self.chunks: list[Chunk] = []
        self.stores: dict[str, StoreInfo] = {}
        self.messages: list[dict] = []
        self._intent_samples: list[tuple[str, np.ndarray]] = []
        self._block_seq = 0
        self._loaded = False

    # -- 初始化 -----------------------------------------------------------
    def bootstrap(self) -> None:
        if self._loaded:
            return
        for row in demo_data.STORES:
            code, name, alias, cat, floor, price, rating, hot, status = row
            self.stores[code] = StoreInfo(
                code=code, name=name, category=cat, floor=floor,
                avg_price=price, rating=rating, is_hot=hot, alias=list(alias),
                status=status,
            )

        for store_code, kind, slot, _title, text, status, _src in demo_data.CONTENT_BLOCKS:
            info = self.stores.get(store_code)
            self._block_seq += 1
            self.chunks.append(
                Chunk(
                    block_id=self._block_seq,
                    store_code=store_code,
                    kind=kind,
                    status=status,
                    biz_category=info.category if info else None,
                    floor=info.floor if info else None,
                    text=text,
                )
            )

        for code, name, text, status in demo_data.FACILITIES:
            self._block_seq += 1
            m = re.match(r"([LB])(\d+)", code)
            floor = None
            if m:
                floor = int(m.group(2)) * (1 if m.group(1) == "L" else -1)
            self.chunks.append(
                Chunk(
                    block_id=self._block_seq,
                    store_code=None,
                    kind="facility",
                    status=status,
                    biz_category=None,
                    floor=floor,
                    text=f"{code}：{text}",
                )
            )

        for intent_code, q, a in demo_data.FAQ:
            self._block_seq += 1
            self.chunks.append(
                Chunk(
                    block_id=self._block_seq,
                    store_code=None,
                    kind="faq",
                    status="online",
                    biz_category=None,
                    floor=None,
                    text=f"{q}：{a}",
                )
            )

        texts = [c.text for c in self.chunks]
        vecs = self.embedder.encode(texts)
        for c, v in zip(self.chunks, vecs):
            c.vec = v

        samples: list[tuple[str, str]] = []
        for intent_code, examples in demo_data.INTENT_SAMPLES.items():
            for ex in examples:
                samples.append((intent_code, ex))
        svecs = self.embedder.encode([s[1] for s in samples])
        self._intent_samples = [(s[0], v) for s, v in zip(samples, svecs)]
        self._loaded = True

    def intent_samples(self) -> list[tuple[str, np.ndarray]]:
        return self._intent_samples

    # -- 检索 -------------------------------------------------------------
    def _filtered(self, project, floor, kinds, statuses) -> list[Chunk]:
        out = []
        for c in self.chunks:
            if c.status not in statuses:
                continue
            # 闭店店铺的所有内容都不对外展示
            if c.store_code:
                info = self.stores.get(c.store_code)
                if info is not None and info.status != 1:
                    continue
            if floor is not None and c.floor != floor:
                continue
            if kinds and c.kind not in kinds:
                continue
            out.append(c)
        return out

    def keyword_search(self, project, terms, floor, kinds, statuses, limit):
        if not terms:
            return []
        pool = self._filtered(project, floor, kinds, statuses)
        scored = []
        for c in pool:
            hits = sum(c.text.count(t) for t in terms)
            # 业态字段也参与匹配：用户问「有西餐吗」，店铺正文里不一定出现"西餐"两个字
            if c.biz_category:
                hits += 2 * sum(1 for t in terms if c.biz_category in t)
            if hits:
                scored.append((c, hits / (len(terms) * 2)))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:limit]

    def vector_search(self, project, qvec, floor, kinds, statuses, limit):
        pool = self._filtered(project, floor, kinds, statuses)
        if not pool:
            return []
        mat = np.vstack([c.vec for c in pool])
        sims = mat @ qvec
        order = np.argsort(-sims)[:limit]
        return [(pool[i], float(sims[i])) for i in order]

    def stores_by_code(self, codes):
        return {c: self.stores[c] for c in codes if c in self.stores}

    def store_status(self, store_code):
        info = self.stores.get(store_code)
        return None if info is None else info.status

    def mall_info(self) -> dict:
        """demo 模式下的商场配置（真实值走数据库）。"""
        return {
            "name": "演示商场",
            "address": "演示地址",
            "service_phone": "010-8888-6666",
            "parking_phone": "010-8888-6688",
            "hours": "周一至周日 10:00-22:00",
            "dining_hours": "餐饮楼层 10:00-22:30",
            "floors": "B2、B1、L1-L6",
            "entrance": "东门、西门、南门、北门",
            "service_desk": "L1 主服务台",
            "parking_info": "停车场位于 B1-B3",
        }

    def metadata_search(self, project, floor, kinds, statuses, limit):
        """纯按结构化条件取，不看语义分。

        用途：用户已经给了明确条件（比如"4楼"），这时候"语义分低"不该成为
        查不到的理由——按楼层直取就是对的。
        """
        pool = self._filtered(project, floor, kinds, statuses)
        pool.sort(
            key=lambda c: (
                c.kind != "profile",
                -(self.stores.get(c.store_code).rating if c.store_code in self.stores else 0),
            )
        )
        return [(c, 1.0) for c in pool[:limit]]

    def chunks_by_store(self, project, store_code, kinds, statuses, limit):
        """按店铺编码直取内容块，不做语义排序。

        用途：用户点名了店名时，这条最强证据不该被召回排序筛掉。
        """
        pool = [
            c for c in self.chunks
            if c.store_code == store_code
            and c.status in statuses
            and (not kinds or c.kind in kinds)
        ]
        info = self.stores.get(store_code)
        if info is not None and info.status != 1:
            return []          # 闭店店铺不返回任何内容
        return [(c, 1.0) for c in pool[:limit]]

    def match_store_names(self, text: str) -> list[str]:
        hits = []
        for code, info in self.stores.items():
            for name in [info.name, *info.alias]:
                if name and name in text:
                    hits.append(code)
                    break
        return hits

    def save_turn(self, conversation_id, user_text, answer, route, intent):
        self._msg_seq = int(getattr(self, "_msg_seq", 0)) + 1
        uid = self._msg_seq
        self._msg_seq += 1
        aid = self._msg_seq
        self.messages.append(
            {
                "conversation_id": conversation_id,
                "user": user_text,
                "answer": answer,
                "route": route,
                "intent": intent,
                "user_message_id": uid,
                "assistant_message_id": aid,
                "feedback": 0,
            }
        )

    def set_feedback(self, conversation_id, feedback: int, message_id: int | None = None) -> int | None:
        for m in reversed(self.messages):
            if m["conversation_id"] != str(conversation_id):
                continue
            if message_id is None or m.get("assistant_message_id") == message_id:
                m["feedback"] = int(feedback)
                return m.get("assistant_message_id")
        return None

    def latest_assistant_message(self, conversation_id) -> dict | None:
        for m in reversed(self.messages):
            if m["conversation_id"] == str(conversation_id):
                return {"id": m.get("assistant_message_id"), "content": m["answer"],
                        "route": m.get("route"), "intent_code": m.get("intent"),
                        "feedback": m.get("feedback", 0)}
        return None

    # -- 多轮上下文（demo 模式用内存实现）-------------------------------
    def load_history(self, conversation_id, days=30, limit=40) -> list[dict]:
        rows = [m for m in self.messages if m["conversation_id"] == str(conversation_id)]
        out: list[dict] = []
        for r in rows[-limit:]:
            out.append({"role": "user", "content": r["user"],
                        "message_id": r.get("user_message_id"), "feedback": 0})
            out.append({"role": "assistant", "content": r["answer"],
                        "message_id": r.get("assistant_message_id"),
                        "feedback": r.get("feedback", 0)})
        return out

    def get_state(self, conversation_id) -> dict:
        return getattr(self, "_states", {}).get(str(conversation_id), {})

    def save_state(self, conversation_id, state) -> None:
        if not hasattr(self, "_states"):
            self._states = {}
        self._states[str(conversation_id)] = dict(state)

    def claim_conversation(self, conversation_id, user_id) -> None:
        for m in self.messages:
            if m["conversation_id"] == str(conversation_id):
                m["user_id"] = user_id

    def brand_benefits(self, store_codes: list[str]) -> list[dict]:
        return []          # demo 模式没有品牌会员数据

    def route_candidates(self, limit: int = 200) -> list[dict]:
        out = []
        for s in self.stores.values():
            if getattr(s, "status", 1) != 1:
                continue
            out.append({
                "store_code": s.code, "name": s.name, "floor": s.floor,
                "biz_category": getattr(s, "biz_category", "") or getattr(s, "category", ""),
                "store_category": getattr(s, "store_category", "") or getattr(s, "category", ""),
                "rating": getattr(s, "rating", 0) or 0,
                "is_hot": getattr(s, "is_hot", False),
            })
        return out[:limit]

    def store_plan_details(self, store_codes: list[str]) -> dict[str, dict]:
        """demo 模式的展示信息：从内存块里拼出介绍与活动。"""
        wanted = set(store_codes or [])
        out: dict[str, dict] = {}
        for code in wanted:
            info = self.stores.get(code)
            if info is None:
                continue
            out[code] = {"logo_image": getattr(info, "logo_image", ""),
                         "profile": "", "activity": ""}
        for c in self.chunks:
            if c.store_code not in out or c.status != "online":
                continue
            if c.kind == "profile" and not out[c.store_code]["profile"]:
                out[c.store_code]["profile"] = c.text
            elif c.kind == "activity" and not out[c.store_code]["activity"]:
                out[c.store_code]["activity"] = c.text
        return out

    def mall_activities(self) -> list[dict]:
        """demo 模式不接活动表，返回空列表，展示层会自动跳过。"""
        return []

    def category_vocab(self) -> list[str]:
        vocab = set()
        for s in self.stores.values():
            for v in (getattr(s, "biz_category", None), getattr(s, "store_category", None)):
                if v:
                    vocab.add(v)
        return sorted(vocab, key=len, reverse=True)

    def category_tree(self) -> dict[str, str]:
        return {
            getattr(s, "biz_category", ""): getattr(s, "store_category", "")
            for s in self.stores.values()
            if getattr(s, "biz_category", None)
        }

    def get_member(self, member_id: str | None) -> dict | None:
        return None

    def update_member_profile(self, member_id: str, tags: list[str], evidence: dict) -> None:
        return None

    def set_member_plate(self, member_id: str, plate_no: str) -> bool:
        # demo 模式没有可持久化的会员表；登录会员的车牌绑定仅在 prod 模式保存
        return False

    def faq_entries(self) -> list[dict]:
        """demo 模式通用问答：来自 built-in FAQ，同样支持直接命中规则模板。"""
        out = []
        for i, (_intent, q, a) in enumerate(getattr(demo_data, "FAQ", []) or [], 1):
            out.append({"id": -i, "title": q, "answer": a, "aliases": [],
                        "category": "通用问答", "quick": "否", "quick_order": 999})
        return out

    def scripts(self) -> dict[str, str]:
        return {}

    def link_for(self, intent: str | None, key: str) -> dict | None:
        return None

    def bubbles(self, position: str = "home") -> list[dict]:
        return []

    def conversation_member(self, conversation_id) -> str | None:
        return getattr(self, "_members", {}).get(str(conversation_id))

    def set_conversation_member(self, conversation_id, member_id: str | None) -> None:
        if not hasattr(self, "_members"):
            self._members = {}
        self._members[str(conversation_id)] = member_id

    def create_conversation(self, member_id: str | None = None) -> str:
        cid = str(uuid.uuid4())
        self.set_conversation_member(cid, member_id)
        return cid

    def stats(self):
        return {
            "chunks": len(self.chunks),
            "stores": len(self.stores),
            "messages": len(self.messages),
        }


# --------------------------------------------------------------------------
# prod：PostgreSQL + pgvector
# --------------------------------------------------------------------------
_VEC_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def _vec_literal(v: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v.tolist()) + "]"


def _safe_term(term: str) -> str:
    return _VEC_RE.sub("", term)


_MALL_CACHE: dict[str, tuple[float, dict]] = {}
_CATEGORY_CACHE: dict[str, tuple[float, list]] = {}
_TREE_CACHE: dict[str, tuple[float, dict]] = {}


def clear_mall_cache() -> None:
    """改完商场配置立即失效，保证「前端即时生效」。"""
    _MALL_CACHE.clear()


class PgStore:
    """生产实现。连接用短连接 + 外部 PgBouncer，避免在应用里做连接池。"""

    def __init__(self, dsn: str, embedder, project: str | None = None) -> None:
        self.dsn = dsn
        self.embedder = embedder
        self.project = project or demo_data.PROJECT_CODE

    def _connect(self):
        import psycopg

        return psycopg.connect(self.dsn, autocommit=True)

    def _search(
        self, sql: str, params: list, limit: int
    ) -> list[tuple[Chunk, float]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params + [limit])
                rows = cur.fetchall()
        return [
            (
                Chunk(
                    block_id=r[0], store_code=r[1], kind=r[2], status=r[3],
                    biz_category=r[4], floor=r[5], text=r[6],
                ),
                float(r[7]),
            )
            for r in rows
        ]

    def keyword_search(self, project, terms, floor, kinds, statuses, limit):
        """中文子串匹配（pg_trgm 索引加速）。

        不用 to_tsquery('zhcfg', ...)：官方镜像没有 zhparser，simple 解析器会把
        整句中文当成一个 token，关键词路径就废了。子串匹配的语义与内存实现一致，
        在这个数据量下更稳。
        """
        clean = [t for t in (_safe_term(x) for x in terms) if t]
        if not clean:
            return []
        patterns = [f"%{t}%" for t in clean]
        sql = """
            SELECT c.block_id, c.store_code, c.kind, c.status, c.biz_category, c.floor,
                   c.chunk_text,
                   (SELECT count(*) FROM unnest(%s::text[]) p WHERE c.chunk_text ILIKE p)
                     + CASE WHEN c.biz_category = ANY(%s) THEN 2 ELSE 0 END AS score
            FROM kb_chunk c
            WHERE c.project_code = %s
              AND c.status = ANY(%s)
              AND (%s::int IS NULL OR c.floor = %s)
              AND (%s::text[] IS NULL OR c.kind = ANY(%s))
              AND (c.chunk_text ILIKE ANY(%s) OR c.biz_category = ANY(%s))
              AND (c.store_code IS NULL OR EXISTS (
                    SELECT 1 FROM store st
                     WHERE st.project_code = c.project_code
                       AND st.store_code = c.store_code AND st.status = 1))
            ORDER BY score DESC
            LIMIT %s
        """
        params = [
            patterns, clean,
            project, statuses, floor, floor,
            kinds or None, kinds or None,
            patterns, clean,
        ]
        return self._search(sql, params, limit)

    def vector_search(self, project, qvec, floor, kinds, statuses, limit):
        sql = """
            SELECT c.block_id, c.store_code, c.kind, c.status, c.biz_category, c.floor,
                   c.chunk_text,
                   1 - (c.embedding <=> %s::vector) AS score
            FROM kb_chunk c
            WHERE c.project_code = %s
              AND c.status = ANY(%s)
              AND c.embedding IS NOT NULL
              AND (%s::int IS NULL OR c.floor = %s)
              AND (%s::text[] IS NULL OR c.kind = ANY(%s))
              AND (c.store_code IS NULL OR EXISTS (
                    SELECT 1 FROM store st
                     WHERE st.project_code = c.project_code
                       AND st.store_code = c.store_code AND st.status = 1))
            ORDER BY c.embedding <=> %s::vector
            LIMIT %s
        """
        lit = _vec_literal(qvec)
        params = [
            lit,
            project, statuses, floor, floor,
            kinds or None, kinds or None,
            lit,
        ]
        return self._search(sql, params, limit)

    def stores_by_code(self, codes):
        if not codes:
            return {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT store_code, name, biz_category, floor, avg_price, rating, is_hot, alias
                    FROM store WHERE store_code = ANY(%s)
                    """,
                    [list(codes)],
                )
                rows = cur.fetchall()
        return {
            r[0]: StoreInfo(
                code=r[0], name=r[1], category=r[2], floor=r[3],
                avg_price=r[4] or 0, rating=float(r[5] or 0), is_hot=bool(r[6]),
                alias=list(r[7] or []),
            )
            for r in rows
        }

    def metadata_search(self, project, floor, kinds, statuses, limit):
        sql = """
            SELECT c.block_id, c.store_code, c.kind, c.status, c.biz_category, c.floor,
                   c.chunk_text, 1.0 AS score
            FROM kb_chunk c
            LEFT JOIN store s
                   ON s.project_code = c.project_code AND s.store_code = c.store_code
            WHERE c.project_code = %s
              AND c.status = ANY(%s)
              AND (%s::int IS NULL OR c.floor = %s)
              AND (%s::text[] IS NULL OR c.kind = ANY(%s))
              AND (c.store_code IS NULL OR EXISTS (
                    SELECT 1 FROM store st
                     WHERE st.project_code = c.project_code
                       AND st.store_code = c.store_code AND st.status = 1))
            ORDER BY (c.kind <> 'profile'), s.rating DESC NULLS LAST
            LIMIT %s
        """
        params = [project, statuses, floor, floor, kinds or None, kinds or None]
        return self._search(sql, params, limit)

    def chunks_by_store(self, project, store_code, kinds, statuses, limit):
        sql = """
            SELECT c.block_id, c.store_code, c.kind, c.status, c.biz_category, c.floor,
                   c.chunk_text, 1.0 AS score
            FROM kb_chunk c
            WHERE c.project_code = %s
              AND c.store_code = %s
              AND c.status = ANY(%s)
              AND (%s::text[] IS NULL OR c.kind = ANY(%s))
              AND EXISTS (SELECT 1 FROM store st
                           WHERE st.project_code = c.project_code
                             AND st.store_code = c.store_code AND st.status = 1)
            ORDER BY (c.kind <> 'profile'), c.kind, c.block_id
            LIMIT %s
        """
        params = [project, store_code, statuses, kinds or None, kinds or None]
        return self._search(sql, params, limit)

    def match_store_names(self, text: str) -> list[str]:
        """用户点名某家店时，直接锁定该店，避免把无关门店混进卡片。"""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT store_code FROM store
                    WHERE strpos(regexp_replace(%s, '\\s', '', 'g'),
                                 regexp_replace(name, '\\s', '', 'g')) > 0
                       -- 简称前缀：门店名前 3 个字出现在问题里（山缓缓 → 山缓缓火锅）
                       OR (length(name) >= 3
                           AND strpos(regexp_replace(%s, '\\s', '', 'g'),
                                      left(regexp_replace(name, '\\s', '', 'g'), 3)) > 0)
                       OR EXISTS (
                            SELECT 1 FROM unnest(coalesce(alias, ARRAY[]::text[])) a
                            WHERE a <> ''
                              AND strpos(regexp_replace(%s, '\\s', '', 'g'),
                                         regexp_replace(a, '\\s', '', 'g')) > 0
                       )
                    """,
                    [text, text, text],
                )
                return [r[0] for r in cur.fetchall()]

    def store_status(self, store_code):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status FROM store WHERE project_code=%s AND store_code=%s",
                    [self.project, store_code],
                )
                row = cur.fetchone()
        return None if row is None else row[0]

    def mall_info(self) -> dict:
        """商场配置。带 60 秒缓存，保存配置时会被主动清掉。"""
        import time

        now = time.time()
        cache = _MALL_CACHE.get(self.project)
        if cache and now - cache[0] < 60:
            return cache[1]
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT name, address, service_phone, parking_phone, hours,
                              dining_hours, floors, entrance, service_desk, parking_info
                         FROM mall WHERE project_code=%s""",
                    [self.project],
                )
                row = cur.fetchone()
                cols = [d.name for d in cur.description]
        info = dict(zip(cols, row)) if row else MemoryStore(self.embedder).mall_info()
        _MALL_CACHE[self.project] = (now, info)
        return info

    def intent_samples(self) -> list[tuple[str, np.ndarray]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT i.code, s.embedding::text
                    FROM intent_sample s JOIN intent i ON i.id = s.intent_id
                    WHERE i.status = 1
                    """
                )
                rows = cur.fetchall()
        out = []
        for code, vec_text in rows:
            arr = np.fromstring(vec_text.strip("[]"), sep=",", dtype=np.float32)
            out.append((code, arr))
        return out

    def save_turn(self, conversation_id, user_text, answer, route, intent):
        # 冒烟/评测会传 "smoke-session" 这种非 UUID 字符串，这里统一转换，
        # 否则 uuid 列会报 invalid input syntax。
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO conversation(id, project_code) VALUES (%s, %s) "
                    "ON CONFLICT (id) DO UPDATE SET last_active_at = now()",
                    [cid, self.project],
                )
                cur.execute(
                    "INSERT INTO message(conversation_id, role, content, route, intent_code) "
                    "VALUES (%s,'user',%s,NULL,NULL), (%s,'assistant',%s,%s,%s)",
                    [cid, user_text, cid, answer, route, intent],
                )

    def set_feedback(self, conversation_id, feedback: int, message_id: int | None = None) -> int | None:
        """给指定助手消息（不传则最近一条）打反馈：1 赞 / -1 踩 / 0 清除。返回消息 id。"""
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    if message_id is None:
                        cur.execute(
                            "UPDATE message SET feedback=%s WHERE id=("
                            " SELECT id FROM message WHERE conversation_id=%s AND role='assistant'"
                            " ORDER BY id DESC LIMIT 1) RETURNING id", [feedback, cid])
                    else:
                        cur.execute(
                            "UPDATE message SET feedback=%s WHERE id=%s AND conversation_id=%s "
                            "AND role='assistant' RETURNING id", [feedback, int(message_id), cid])
                    row = cur.fetchone()
                    return int(row[0]) if row else None
        except Exception:
            return None

    def latest_assistant_message(self, conversation_id) -> dict | None:
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT id, content, route, intent_code, feedback FROM message "
                        "WHERE conversation_id=%s AND role='assistant' ORDER BY id DESC LIMIT 1",
                        [cid])
                    r = cur.fetchone()
                    if not r:
                        return None
                    return {"id": int(r[0]), "content": r[1] or "", "route": (r[2] or "").strip(),
                            "intent_code": r[3] or "", "feedback": int(r[4] or 0)}
        except Exception:
            return None

    # -- 多轮上下文 ------------------------------------------------------
    def load_history(self, conversation_id, days=30, limit=40) -> list[dict]:
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id, role, content, feedback FROM message
                        WHERE conversation_id = %s
                          AND created_at > now() - make_interval(days => %s)
                        ORDER BY id DESC LIMIT %s""",
                    [cid, days, limit],
                )
                rows = cur.fetchall()
        return [{"role": r[1], "content": r[2], "message_id": int(r[0]),
                 "feedback": int(r[3] or 0)} for r in reversed(rows)]

    def get_state(self, conversation_id) -> dict:
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT state FROM conversation WHERE id=%s", [cid])
                row = cur.fetchone()
        return (row[0] or {}) if row else {}

    def save_state(self, conversation_id, state) -> None:
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO conversation(id, project_code) VALUES (%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET last_active_at = now()",
                    [cid, self.project],
                )
                cur.execute(
                    "UPDATE conversation SET state=%s::jsonb, last_active_at=now() WHERE id=%s",
                    [json.dumps(state, ensure_ascii=False), cid],
                )

    def claim_conversation(self, conversation_id, user_id) -> None:
        """游客切登录后把会话认领给该用户（文档：保留当前上下文）。"""
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE conversation SET user_id=%s, guest_id=NULL WHERE id=%s",
                    [user_id, cid],
                )

    def brand_benefits(self, store_codes: list[str]) -> list[dict]:
        if not store_codes:
            return []
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT store_code, brand_name, tier, benefit_type, value_text, note
                         FROM brand_member
                        WHERE project_code=%s AND store_code = ANY(%s) AND status='online'
                        ORDER BY store_code, benefit_type""",
                    [self.project, list(store_codes)],
                )
                cols = [d.name for d in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]

    def category_vocab(self) -> list[str]:
        """所有出现过的业态/一级分类词，用于从用户问题里识别品类。

        按长度倒序，保证「火锅自助」优先于「火锅」被匹配到。
        """
        import time

        now = time.time()
        cache = _CATEGORY_CACHE.get(self.project)
        if cache and now - cache[0] < 300:
            return cache[1]
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT DISTINCT biz_category FROM store
                        WHERE project_code=%s AND biz_category IS NOT NULL
                       UNION
                       SELECT DISTINCT store_category FROM store
                        WHERE project_code=%s AND store_category IS NOT NULL""",
                    [self.project, self.project],
                )
                vocab = sorted({r[0] for r in cur.fetchall() if r[0]}, key=len, reverse=True)
        _CATEGORY_CACHE[self.project] = (now, vocab)
        return vocab

    def category_tree(self) -> dict[str, str]:
        """细分店铺分类 → 概括业态，用于按大类过滤（如「餐厅」只出餐饮美食）。"""
        import time

        now = time.time()
        cache = _TREE_CACHE.get(self.project)
        if cache and now - cache[0] < 300:
            return cache[1]
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT DISTINCT store_category, biz_category FROM store
                        WHERE project_code=%s AND store_category IS NOT NULL""",
                    [self.project])
                tree = {r[0]: r[1] for r in cur.fetchall() if r[0]}
        _TREE_CACHE[self.project] = (now, tree)
        return tree

    def route_candidates(self, limit: int = 200) -> list[dict]:
        """路线规划的候选池：所有营业中的店铺，热门与高分优先。"""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT store_code, name, floor, biz_category, store_category,
                              coalesce(rating,0) AS rating, is_hot
                         FROM store
                        WHERE project_code=%s AND status=1
                        ORDER BY is_hot DESC, coalesce(rating,0) DESC, store_code
                        LIMIT %s""",
                    [self.project, limit],
                )
                cols = [d.name for d in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]

    def store_plan_details(self, store_codes: list[str]) -> dict[str, dict]:
        """路线/卡片展示用的店铺信息：图片 + 在线介绍 + 在线门店活动。"""
        if not store_codes:
            return {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT s.store_code, s.logo_image,
                              (SELECT k.chunk_text FROM kb_chunk k
                                WHERE k.project_code = s.project_code
                                  AND k.store_code = s.store_code
                                  AND k.kind = 'profile' AND k.status = 'online'
                                ORDER BY k.block_id LIMIT 1) AS profile,
                              (SELECT k.chunk_text FROM kb_chunk k
                                WHERE k.project_code = s.project_code
                                  AND k.store_code = s.store_code
                                  AND k.kind = 'activity' AND k.status = 'online'
                                ORDER BY k.block_id LIMIT 1) AS activity
                         FROM store s
                        WHERE s.project_code=%s AND s.store_code = ANY(%s)""",
                    [self.project, list(store_codes)],
                )
                cols = [d.name for d in cur.description]
                rows = cur.fetchall()
        return {r[0]: dict(zip(cols, r)) for r in rows}

    def mall_activities(self) -> list[dict]:
        """当前在线的商场活动（按日期过滤），供路线攻略推权益/优惠。"""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT title, content, period_start, period_end
                         FROM mall_activity
                        WHERE project_code=%s AND status='online'
                          AND (period_start IS NULL OR period_start <= CURRENT_DATE)
                          AND (period_end IS NULL OR period_end >= CURRENT_DATE)
                        ORDER BY id""",
                    [self.project],
                )
                rows = cur.fetchall()
        return [
            {"title": r[0], "content": r[1],
             "period_start": r[2].isoformat() if r[2] else "",
             "period_end": r[3].isoformat() if r[3] else ""}
            for r in rows
        ]

    # -- 新建会话 / 身份隔离 ---------------------------------------------
    def create_conversation(self, member_id: str | None = None) -> str:
        """新建一条空会话并绑定到指定身份，返回会话 id（uuid）。

        注意：history/state/save_turn 等所有读写入口都会把外部 conversation_id
        经 uuid5(NAMESPACE_URL, id) 映射成表的 uuid 主键；这里插入时必须使用
        同一个映射值，否则会建出一条查不到消息的“孤儿会话”。
        """
        raw_id = str(uuid.uuid4())
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, raw_id))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO conversation(id, project_code, member_id, user_id) "
                    "VALUES (%s, %s, %s, %s)",
                    [cid, self.project, member_id, member_id],
                )
        return raw_id

    # -- 会员 ------------------------------------------------------------
    def get_member(self, member_id: str | None) -> dict | None:
        if not member_id:
            return None
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id, nickname, level, points, plate_no, phone, tags, tag_evidence
                         FROM member WHERE project_code=%s AND id=%s""",
                    [self.project, member_id],
                )
                row = cur.fetchone()
                if row is None:
                    return None
                cols = [d.name for d in cur.description]
        return dict(zip(cols, row))

    def conversation_member(self, conversation_id) -> str | None:
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT member_id FROM conversation WHERE id=%s", [cid])
                row = cur.fetchone()
        return row[0] if row else None

    def update_member_profile(self, member_id: str, tags: list[str], evidence: dict) -> None:
        if not member_id:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE member SET tags=%s::jsonb, tag_evidence=%s::jsonb, "
                    "last_seen_at=now(), updated_at=now() WHERE id=%s",
                    [json.dumps(tags or [], ensure_ascii=False),
                     json.dumps(evidence or {}, ensure_ascii=False), member_id],
                )

    def set_member_plate(self, member_id: str, plate_no: str) -> bool:
        """登录会员绑定/更新车牌，下一次检索会员资料与查停车费时自动带出。"""
        if not member_id or not plate_no:
            return False
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE member SET plate_no=%s, updated_at=now() "
                    "WHERE project_code=%s AND id=%s",
                    [plate_no, self.project, member_id],
                )
                return cur.rowcount > 0

    def faq_entries(self) -> list[dict]:
        """通用问答知识库的在线 FAQ（content_block.kind='faq'）。

        body 里除正文 text 外还承载规则直答所需的元数据：
          aliases      同义问法（“|”分隔的文本，运营可在通用问答知识库编辑）
          category     分类，用于看板/展示
          quick        是否放在 C 端首页默认问题（“是”/“否”）
          quick_order  首页快捷排序（可选）
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id, title, body, status FROM content_block
                        WHERE project_code=%s AND kind='faq' AND status='online'
                        ORDER BY id""",
                    [self.project],
                )
                rows = cur.fetchall()
        out = []
        for fid, title, body, status in rows:
            body = body or {}
            if isinstance(body, str):
                try:
                    body = json.loads(body)
                except Exception:
                    body = {"text": body}
            raw_alias = body.get("aliases") or ""
            if isinstance(raw_alias, list):
                aliases = [str(x).strip() for x in raw_alias if str(x).strip()]
            else:
                aliases = [x.strip() for x in re.split(r"[|｜\n；;]+", str(raw_alias)) if x.strip()]
            try:
                qorder = int(body.get("quick_order") or 999)
            except Exception:
                qorder = 999
            out.append({
                "id": fid,
                "title": title or "",
                "answer": str(body.get("text") or ""),
                "aliases": aliases,
                "category": str(body.get("category") or ""),
                "quick": "是" if str(body.get("quick") or "").lower() in ("是", "true", "1", "yes") else "否",
                "quick_order": qorder,
                "status": status,
            })
        return out

    # -- 配置类知识库（话术 / 链接 / 气泡）--------------------------------
    def scripts(self) -> dict[str, str]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT key, content FROM script WHERE project_code=%s AND status='online'",
                    [self.project],
                )
                return {k: v for k, v in cur.fetchall()}

    def link_for(self, intent: str | None, key: str) -> dict | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT key, label, link FROM action_link
                        WHERE project_code=%s AND key=%s AND status='online'
                          AND (intent = %s OR intent IS NULL)
                        ORDER BY (intent = %s) DESC, sort_no
                        LIMIT 1""",
                    [self.project, key, intent, intent],
                )
                row = cur.fetchone()
                if row is None:
                    return None
                return {"key": row[0], "label": row[1], "link": row[2]}

    def bubbles(self, position: str = "home") -> list[dict]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT title, subtitle, icon, link FROM bubble
                        WHERE project_code=%s AND position=%s AND status='online'
                        ORDER BY weight DESC, id""",
                    [self.project, position],
                )
                cols = ["title", "subtitle", "icon", "link"]
                return [dict(zip(cols, r)) for r in cur.fetchall()]

    def set_conversation_member(self, conversation_id, member_id: str | None) -> None:
        """登录/登出时挂接或解除会员，会话状态本身不动（对话可以继续）。"""
        cid = str(uuid.uuid5(uuid.NAMESPACE_URL, str(conversation_id)))
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO conversation(id, project_code) VALUES (%s,%s) "
                    "ON CONFLICT (id) DO UPDATE SET last_active_at = now()",
                    [cid, self.project],
                )
                cur.execute(
                    "UPDATE conversation SET member_id=%s, user_id=%s, last_active_at=now() "
                    "WHERE id=%s",
                    [member_id, member_id, cid],
                )

    def stats(self):
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM kb_chunk")
                chunks = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM store")
                stores = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM message")
                msgs = cur.fetchone()[0]
        return {"chunks": chunks, "stores": stores, "messages": msgs}


def build_store(cfg, embedder):
    if cfg.mode == "prod":
        return PgStore(cfg.pg_dsn, embedder, project=cfg.project_code)
    store = MemoryStore(embedder)
    store.bootstrap()
    return store
