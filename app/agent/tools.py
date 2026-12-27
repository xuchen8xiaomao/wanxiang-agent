# -*- coding: utf-8 -*-
"""ReAct 可调用的只读工具：显式 JSON Schema + 真实检索执行 + 规范化 Observation。

首批只开放复杂找店/找餐厅所需的三个只读工具，不允许任何写库、发券、改会员、支付等动作。
"""
from __future__ import annotations

from app.core import retrieval
from app.core.nlu import SHOP_CATEGORY_WORDS, _cards_from_chunks

_ITEM_SCHEMA = {
    "type": "object",
    "description": "候选门店；未找到明确证据的属性不会出现在 evidence 中，绝不推断为“满足”。",
    "properties": {
        "store_code": {"type": "string", "description": "门店编码，可用于 get_store_detail"},
        "name": {"type": "string"}, "floor": {"type": "integer"},
        "category": {"type": "string"}, "rating": {"type": "number"},
        "avg_price": {"type": "integer", "description": "人均价格；0 表示资料缺失"},
        "evidence": {"type": "array", "items": {"type": "string"}, "description": "检索到的原文证据片段"},
    },
}
_OBS_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"}, "count": {"type": "integer"},
        "items": {"type": "array", "items": _ITEM_SCHEMA},
        "notes": {"type": "array", "items": {"type": "string"}, "description": "过滤/召回过程说明，例如按预算剔除多少家"},
    },
}

TOOL_SPECS: list[dict] = [
    {
        "key": "react.search_stores", "tool_name": "search_stores", "name": "购物门店检索",
        "icon": "购", "description": "按购物细分品类、商品关键词、楼层、人均预算检索服饰/美妆等门店；只读。",
        "scenarios": ["逛街买羽绒服/外套/美妆等多约束推荐", "多意图中的购物子任务", "模糊购物语义先广泛检索再收敛"],
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "购物细分品类，如 服饰鞋包/化妆品/运动户外/黄金首饰/钟表/奢侈品/玩具", "enum": ["服饰鞋包", "化妆品", "运动户外", "黄金首饰", "钟表", "奢侈品", "玩具", "儿童服饰", "鞋靴"]},
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "商品或风格关键词，如 羽绒服、防风外套、儿童、逛街"},
                "floor": {"type": "integer", "minimum": -2, "maximum": 8, "description": "限定楼层；不确定时不要填"},
                "max_price": {"type": "integer", "minimum": 1, "description": "人均价格上限；资料没有价格的门店不会被当作满足预算"},
            },
            "required": ["keywords"],
        },
        "output_schema": _OBS_SCHEMA,
        "notes": ["商品款式/尺码/童装库存等资料没有明确记载时必须如实说明，可调用 get_store_detail 再核查", "不得编造门店或商品"],
    },
    {
        "key": "react.search_dining", "tool_name": "search_dining", "name": "餐厅检索",
        "icon": "餐", "description": "按楼层、细分菜系、人均预算、亲子/口味等关键词检索餐厅；只读。",
        "scenarios": ["带娃/亲子餐厅推荐", "4楼人均不超100", "火锅不辣有包间等分步骤找店", "多意图中的餐饮子任务"],
        "input_schema": {
            "type": "object",
            "properties": {
                "floor": {"type": "integer", "minimum": -2, "maximum": 8, "description": "限定楼层；不确定时不要填"},
                "max_price": {"type": "integer", "minimum": 1, "description": "人均预算上限；工具硬过滤，缺失价格不算满足"},
                "category": {"type": "string", "description": "细分品类/菜系，如 火锅/川菜/日料/东北菜/茶饮果汁；泛化时留空"},
                "keywords": {"type": "array", "items": {"type": "string"}, "description": "场景、口味、设施等需求词，如 亲子、不辣、包间、宝宝椅、婴儿车"},
                "need": {"type": "string", "description": "人群/场景，如 亲子；无则留空"},
            },
            "required": [], "additionalProperties": False,
        },
        "output_schema": _OBS_SCHEMA,
        "notes": ["预算由工具硬过滤", "婴儿车/宝宝椅/不辣等没有明确原文证据时不能声称满足，应说明需确认或建议放宽条件"],
    },
    {
        "key": "react.get_store_detail", "tool_name": "get_store_detail", "name": "门店详情核查",
        "icon": "详", "description": "对检索到的候选门店继续查介绍、主推商品/菜品、优惠、价格、设施相关原文证据；只读。",
        "scenarios": ["进一步确认宝宝椅/婴儿车/包间/不辣/材质/优惠", "比较候选门店再做最终推荐"],
        "input_schema": {
            "type": "object",
            "properties": {
                "store_code": {"type": "string", "description": "来自 search_stores / search_dining 结果的门店编码"},
                "aspects": {"type": "array", "items": {"type": "string", "enum": ["介绍", "商品", "菜品", "优惠", "设施", "价格"]}, "description": "重点核查的方面，仅用于提示关注点，返回仍以库内证据为准"},
            },
            "required": ["store_code"], "additionalProperties": False,
        },
        "output_schema": {"type": "object", "properties": {"ok": {"type": "boolean"}, "detail": {"type": "object", "description": "门店资料与实际证据片段"}}},
        "notes": ["只返回知识库真实存在的资料；找不到某个设施/商品证据就明确缺失"],
    },
]
_SPEC_BY_NAME = {s["tool_name"]: s for s in TOOL_SPECS}


class ToolArgumentError(ValueError):
    pass


def _clip(s, n):
    s = " ".join(str(s or "").replace("\ue000", "").replace("\ue001", "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _as_int(v, name, lo=None, hi=None):
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except Exception:
        raise ToolArgumentError(f"{name} 必须是整数")
    if lo is not None and n < lo:
        raise ToolArgumentError(f"{name} 不能小于 {lo}")
    if hi is not None and n > hi:
        raise ToolArgumentError(f"{name} 不能大于 {hi}")
    return n


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in v.replace("，", ",").replace("、", ",").split(",") if x.strip()]
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return [str(v)]


class ReActToolbox:
    """一次 ReAct 运行内的工具执行器。只持有只读查询与本次已取回卡片，不写任何业务表。"""

    def __init__(self, ctx, question: str, member: dict | None = None):
        self.ctx = ctx
        self.question = question
        self.member = member or {}
        self.cards: dict[str, dict] = {}          # store_code -> card dict（带 intent）
        self.card_intent: dict[str, str] = {}
        self.card_order: list[str] = []

    # ------------------------------------------------------------ 内部检索
    def _search(self, intent: str, query: str, slots: dict, limit: int = 5) -> dict:
        limit = max(1, min(int(limit or 5), 6))
        vec = self.ctx.embedder.encode([query])[0]
        fused, notes, kw, best = retrieval.search(
            self.ctx, query, intent, "B", slots, vec, self.ctx.cfg.recall_k)
        if not fused:
            return {"ok": True, "count": 0, "items": [], "notes": list(notes) + ["没有检索到符合条件的门店；可减少硬约束或检查是否楼层/品类/预算过严，不要编造结果。"], "best_vector": round(float(best or 0), 3)}
        cards = _cards_from_chunks(self.ctx, fused, limit=limit)
        ev_map: dict[str, list[str]] = {}
        for chunk, _score in fused:
            code = getattr(chunk, "store_code", None)
            if not code:
                continue
            txt = _clip(getattr(chunk, "text", ""), 280)
            if txt and txt not in ev_map.setdefault(code, []):
                ev_map[code].append(txt)
        items = []
        for card in cards:
            code = card.store_code or ""
            if not code:
                continue
            d = dict(getattr(card, "__dict__", {}) or {})
            d["intent"] = intent
            self.cards[code] = {**self.cards.get(code, {}), **d}
            self.card_intent[code] = intent
            if code not in self.card_order:
                self.card_order.append(code)
            ev = ev_map.get(code) or ([str(d.get("snippet"))] if d.get("snippet") else [])
            items.append({
                "store_code": code, "name": d.get("name") or getattr(card, "name", ""),
                "floor": d.get("floor"), "category": d.get("category"),
                "rating": d.get("rating"), "avg_price": d.get("avg_price"),
                "evidence": ev[:2],
            })
        return {"ok": True, "count": len(items), "items": items, "notes": list(notes), "best_vector": round(float(best or 0), 3)}

    # ------------------------------------------------------------ 三个工具
    def search_stores(self, args: dict) -> dict:
        kw = _as_list(args.get("keywords"))
        category = str(args.get("category") or "").strip()
        if not category:
            for word in kw:
                if word in SHOP_CATEGORY_WORDS:
                    category = SHOP_CATEGORY_WORDS[word]
                    break
        floor = _as_int(args.get("floor"), "floor", -2, 8)
        max_price = _as_int(args.get("max_price"), "max_price", 1, 1000000)
        if not kw and not category:
            raise ToolArgumentError("search_stores 至少需要 keywords 或 category")
        slots: dict = {}
        if floor is not None:
            slots["floor"] = floor
        if category:
            slots["shop_category"] = category
        if max_price is not None:
            slots["max_price"] = max_price
        q = " ".join(kw + ([category] if category else []))
        out = self._search("find_store", q, slots, args.get("limit", 5))
        out["tool"] = "search_stores"
        out["query"] = {"category": category or "", "keywords": kw, "floor": floor, "max_price": max_price}
        return out

    def search_dining(self, args: dict) -> dict:
        kw = _as_list(args.get("keywords"))
        category = str(args.get("category") or "").strip()
        floor = _as_int(args.get("floor"), "floor", -2, 8)
        max_price = _as_int(args.get("max_price"), "max_price", 1, 1000000)
        need = str(args.get("need") or "").strip()
        slots: dict = {}
        # 原句里的口味/场景/价格敏感度（“清淡不油/一人食/久坐聊天”）是真实用户约束，
        # Planner 即使只传了 category/keywords 也不能丢；工具参数中的显式楼层/预算优先。
        try:
            from app.services.dining_advisor import extract_prefs
            from app.services.query_preprocess import compact_query
            slots.update(extract_prefs(self.question))
            core = compact_query(self.question)
        except Exception:
            core = ""
        if floor is not None:
            slots["floor"] = floor
        slots["category"] = category or "餐饮"
        if max_price is not None:
            slots["max_price"] = max_price
        if need:
            slots["need"] = need
        q = " ".join([core] + kw + [category or "餐厅"] + ([need] if need else []))
        out = self._search("find_dining", q, slots, args.get("limit", 5))
        out["tool"] = "search_dining"
        out["query"] = {"category": category or "", "keywords": kw, "floor": floor, "max_price": max_price, "need": need}
        return out

    def get_store_detail(self, args: dict) -> dict:
        code = str(args.get("store_code") or "").strip()
        if not code:
            raise ToolArgumentError("get_store_detail 需要 store_code")
        cached = self.cards.get(code) or {}
        info = None
        try:
            info = (self.ctx.store.stores_by_code([code]) or {}).get(code)
        except Exception:
            info = None
        if not cached and not info:
            return {"ok": False, "error": f"未找到门店 {code}，只能查询本轮检索结果或知识库中真实存在的门店编码", "detail": {}}
        evidence: list[str] = []
        try:
            got = self.ctx.store.chunks_by_store(
                self.ctx.cfg.project_code, code, ["basic", "profile", "dish", "activity"], ["online"], 12)
            for item in got or []:
                ch = item[0] if isinstance(item, (tuple, list)) else item
                t = _clip(getattr(ch, "text", ""), 320)
                if t and t not in evidence:
                    evidence.append(t)
        except Exception:
            pass
        if not evidence and cached.get("snippet"):
            evidence = [str(cached["snippet"])]
        detail = {
            "store_code": code,
            "name": cached.get("name") or getattr(info, "name", ""),
            "floor": cached.get("floor") if cached.get("floor") is not None else getattr(info, "floor", None),
            "category": cached.get("category") or getattr(info, "category", ""),
            "rating": cached.get("rating") if cached.get("rating") is not None else getattr(info, "rating", None),
            "avg_price": cached.get("avg_price") if cached.get("avg_price") is not None else getattr(info, "avg_price", 0),
            "description": _clip(cached.get("description") or cached.get("intro") or "", 420),
            "offers": cached.get("offers") or cached.get("offer") or [],
            "evidence": evidence[:5],
        }
        return {"ok": True, "tool": "get_store_detail", "detail": detail,
                "note": "只列出了库内存在的资料。没有出现的属性（如婴儿车、宝宝椅、尺码、库存、是否不辣）视为无明确证据，不能推断为满足。"}

    # ------------------------------------------------------------ 执行入口
    async def execute(self, tool_name: str, args: dict | None) -> dict:
        # 工具授权来自 Capability Registry 投影（已迁移+可用+只读）；Tool看板的 enabled 再在 Planner 层收窄
        from app.capabilities import REGISTRY
        spec = _SPEC_BY_NAME.get(tool_name)
        if not spec or tool_name not in REGISTRY.react_tool_names():
            return {"ok": False, "error": f"工具 {tool_name} 未被 Capability Registry 授权为只读 ReAct 工具"}
        args = args if isinstance(args, dict) else {}
        try:
            if tool_name == "search_stores":
                return self.search_stores(args)
            if tool_name == "search_dining":
                return self.search_dining(args)
            if tool_name == "get_store_detail":
                return self.get_store_detail(args)
            return {"ok": False, "error": "工具尚未实现"}
        except ToolArgumentError as exc:
            return {"ok": False, "error": f"参数不合法：{exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"工具执行异常：{type(exc).__name__}: {exc}"}


def public_tool_specs() -> list[dict]:
    """给 Planner prompt 的工具声明：先由 Capability Registry 投影授权白名单，再由运行时应用 tool_config。"""
    from app.capabilities import REGISTRY
    allowed = REGISTRY.react_tool_names()
    return [{"name": s["tool_name"], "description": s["description"],
             "input_schema": s["input_schema"], "notes": s.get("notes", [])}
            for s in TOOL_SPECS if s["tool_name"] in allowed]
