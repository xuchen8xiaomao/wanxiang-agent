# -*- coding: utf-8 -*-
"""统一 Tool 注册表 + 配置覆盖（Tool 配置看板的数据源）。

三类注册项：
  pipeline  —— 主流程的固定节点（SSE、上下文、意图、FAQ直答、生成、编排、落库、质检）
  react     —— ReAct 规划器可实际调用的只读工具（受看板启用开关实时控制）
  skill     —— 既有确定性领域技能（来自 domains.base.REGISTRY，展示在业务执行阶段）

展示名称/描述/应用场景/启用状态可被 tool_config 表中的运营覆盖；字段定义（JSON Schema）由代码定义。
"""
from __future__ import annotations

from copy import deepcopy

from app.config import settings

STAGES: list[dict] = [
    {"key": "input", "order": 1, "title": "输入与会话", "short": "输入", "desc": "HTTP 请求进入，建立 SSE 长连接；每个事件即刻 flush 到前端。"},
    {"key": "understand", "order": 2, "title": "意图识别与上下文", "short": "理解", "desc": "多轮指代/修改式追问补全 → 规则+语义多标签意图 → 结构化槽位（预算、设施等）。"},
    {"key": "direct", "order": 3, "title": "规则直答", "short": "直答", "desc": "精确命中通用问答 FAQ 时直接返回回答模板，不调用 LLM。"},
    {"key": "react", "order": 4, "title": "ReAct 复杂/模糊编排", "short": "ReAct", "desc": "仅复杂多意图、多约束或模糊语义的找店/找餐厅进入：Planner 选择工具 → 只读执行 → Observation 回灌 → 有限步数后 Finish。", "highlight": True},
    {"key": "domain", "order": 5, "title": "确定性领域执行", "short": "领域", "desc": "A 停车业务 / B 找店找设施 / C FAQ与知识 / X 固定脚本；金额、权限和写操作永远由确定性代码执行。"},
    {"key": "output", "order": 6, "title": "生成与回复编排", "short": "输出", "desc": "主回答生成或模板 → LLM 把自然语言段落与卡片组交错编排（一条回复一个气泡）。"},
    {"key": "persist", "order": 7, "title": "落库与状态", "short": "落库", "desc": "保存消息，返回 message_id；更新会话意图/楼层/预算等约束，必要时滚动摘要。"},
    {"key": "quality", "order": 8, "title": "后台质检与复盘", "short": "质检", "desc": "回复完成后异步 LLM Judge；用户点踩或质检不通过都进入 Badcase 面板。"},
    {"key": "external", "order": 9, "title": "外部服务（MCP）", "short": "外部", "desc": "通过 MCP Client 接入的外部服务工具（室内导航/停车缴费等），可被代理按需调用。"},
]


def _obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, **({"required": required} if required else {})}


def _prop(type_: str, desc: str, **extra) -> dict:
    return {"type": type_, "description": desc, **extra}


_PIPELINE: list[dict] = [
    {
        "key": "pipeline.chat_sse", "name": "对话入口与 SSE 推送", "stage": "input", "kind": "pipeline", "icon": "⇄",
        "runtime": "HTTP / FastAPI StreamingResponse",
        "description": "接收 /chat 请求，以 text/event-stream 逐事件推送 trace/delta/cards/done/end；每条回复结束后调度后台质检。",
        "scenarios": ["全部 C 端对话", "后台嵌入测试面板"],
        "input_schema": _obj({"message": _prop("string", "用户原话"), "conversation_id": _prop("string", "会话 UUID，可选"), "member_id": _prop("string", "模拟会员 ID，可选")}, ["message"]),
        "output_schema": _obj({"events": _prop("array", "SSE 事件序列：meta/trace/flow/delta/cards/action/rich/citations/done/end")}),
    },
    {
        "key": "pipeline.reply_bubble", "name": "单气泡流式渲染", "stage": "input", "kind": "pipeline", "icon": "▢",
        "runtime": "浏览器前端",
        "description": "每条助手回复只创建一个 reply-bubble；交错的 delta 段落与 inline-cards 卡片组都嵌套在同一气泡内，👍/👎 在气泡下方。",
        "scenarios": ["普通文本回复", "正文与店铺卡片交错的多意图回复"],
        "input_schema": _obj({"delta.text": _prop("string", "自然语言片段"), "cards.cards": _prop("array", "门店卡片组")}),
        "output_schema": _obj({"ui": _prop("string", "一个气泡 + 若干段落/卡片组")}),
    },
    {
        "key": "memory.resolve_query", "name": "多轮指代 / 修改式追问补全", "stage": "understand", "kind": "pipeline", "icon": "↩",
        "runtime": "memory.resolve_query",
        "description": "把省略主题的修改式追问补全上文，例如“算了还是看4楼吧…”自动关联上一轮“适合带娃的餐厅”。",
        "scenarios": ["指代消解：那家店/它", "短追问：还有吗/3楼呢", "修改式追问：算了/还是/改成/换成"],
        "input_schema": _obj({"text": _prop("string", "本轮原话"), "state": _prop("object", "会话状态：last_topic/last_intent/last_floor/预算等")}, ["text", "state"]),
        "output_schema": _obj({"resolved": _prop("string", "补全后的查询"), "notes": _prop("array", "补全说明"), "inherited_slots": _prop("object", "继承的楼层/品类/预算/设施约束")}),
    },
    {
        "key": "intent.recognize", "name": "多标签意图识别", "stage": "understand", "kind": "pipeline", "icon": "◎",
        "runtime": "规则 + bge-m3 语义（intent.recognize）",
        "description": "规则命中给 1.0，语义相似度补足第二/第三意图；修改式追问会纠偏，婴儿车等设施约束不会误切换领域。",
        "scenarios": ["单意图分流", "多意图候选发现", "修改式追问意图延续/切换"],
        "input_schema": _obj({"text": _prop("string", "补全后的用户消息")}, ["text"]),
        "output_schema": _obj({"primary": _prop("string", "主意图 code"), "route": _prop("string", "A/B/C/X"), "intents": _prop("array", "多标签及置信度/来源"), "need_escalate": _prop("boolean", "是否低置信")}),
    },
    {
        "key": "nlu.extract_slots", "name": "槽位抽取与约束继承", "stage": "understand", "kind": "pipeline", "icon": "⊞",
        "runtime": "规则抽取（nlu.extract_slots + memory.inherit_slots）",
        "description": "抽取楼层、餐饮/购物细分品类、人均预算上限、亲子场景、可放婴儿车/宝宝椅、车牌、会员等级，并按需继承上轮。",
        "scenarios": ["4楼餐厅", "人均别超过100", "最好能放婴儿车", "给儿子买羽绒服", "跨天停车"],
        "input_schema": _obj({"text": _prop("string", "本轮/补全消息")}, ["text"]),
        "output_schema": _obj({"floor": _prop("integer", "楼层"), "category": _prop("string", "餐饮细类"), "shop_category": _prop("string", "购物细类"), "max_price": _prop("integer", "人均预算上限"), "amenities": _prop("array", "设施约束"), "need": _prop("string", "人群/场景"), "max_price": _prop("integer", "预算上限")}),
    },
    {
        "key": "intent_library", "name": "意图路由库", "stage": "understand", "kind": "library", "icon": "☷",
        "runtime": "intent + intent_sample（数据库，可运营维护）",
        "description": "原「意图与日志 → 意图库」已整合到这里：展示全部意图编码、名称、所属链路、例句数量与向量兜底例句。",
        "scenarios": ["查看路由覆盖", "检查语义兜底样本", "工具阶段的意图入口索引"],
        "input_schema": _obj({"query": _prop("string", "用户表达")}),
        "output_schema": _obj({"intent": _prop("string", "标准意图 code"), "route": _prop("string", "链路"), "samples": _prop("array", "意图例句")}),
    },
    {
        "key": "faq.direct_match", "name": "FAQ 规则直答", "stage": "direct", "kind": "pipeline", "icon": "≡",
        "runtime": "通用问答知识库（content_block.kind='faq'）",
        "description": "规范化后标准问题或同义问法完全一致即直接返回回答模板并填充占位符，不向量检索、不调用 LLM。",
        "scenarios": ["首页默认 FAQ：跨天停车怎么计费/母婴室在哪/营业时间/积分抵扣", "其它 FAQ 标准问法/同义问法"],
        "input_schema": _obj({"query": _prop("string", "用户原话")}, ["query"]),
        "output_schema": _obj({"source": _prop("string", "faq_direct"), "faq.id": _prop("integer", "命中 FAQ ID"), "answer": _prop("string", "填充占位符后的模板回答")}),
    },
    {
        "key": "agent.react_runtime", "name": "ReAct 有界控制器", "stage": "react", "kind": "pipeline", "icon": "∞", "configurable": False,
        "runtime": "app.agent.runtime（Planner LLM + Tool Executor）",
        "description": "只在复杂多意图/多约束或模糊语义的找店/找餐厅进入。Planner 每步只输出一个 JSON 动作；执行只读工具并把 Observation 回灌；最多 4 次工具调用，失败自动回退确定性流水线。",
        "scenarios": ["逛街买羽绒服顺便吃饭", "4楼人均≤100能放婴儿车", "模糊找店/找餐厅推荐", "硬约束无解时尝试放宽软约束"],
        "input_schema": _obj({"question": _prop("string", "用户原话"), "slots": _prop("object", "预算/楼层/设施等约束")}),
        "output_schema": _obj({"status": _prop("string", "finished/clarify/fallback"), "draft_answer": _prop("string", "基于 Observation 的回答草稿"), "selected_store_codes": _prop("array", "最终精选门店编码")}),
    },
    {
        "key": "output.primary_generation", "name": "主回答生成（LLM / 模板）", "stage": "output", "kind": "pipeline", "icon": "✎",
        "runtime": "generation.stream / 业务模板",
        "description": "B/C 链路按实际执行子技能决定：确定性模板直接列出店名/价格，或 LLM 依据检索资料生成；多意图/ReAct 下主回答只是草稿，不直接展示。",
        "scenarios": ["资料问答", "推荐类门店导购", "确定性分类列表模板"],
        "input_schema": _obj({"context": _prop("string", "检索资料/领域上下文"), "message": _prop("string", "用户问题")}),
        "output_schema": _obj({"answer_draft": _prop("string", "主回答草稿"), "llm": _prop("object", "模型、输入/输出 token、API/估算来源")}),
    },
    {
        "key": "output.compose_reply", "name": "完整回复编排（正文 + 卡片组）", "stage": "output", "kind": "pipeline", "icon": "▤",
        "runtime": "output_planner.compose_reply（LLM）",
        "description": "把已确定的主回答/草稿、候选门店卡片组织成 blocks：自然语言引导段 → 对应卡片组 → 下一段。校验门店名归属、每组≤3张、总计≤6张；异常保守回退。",
        "scenarios": ["多意图图文混排", "ReAct 多步检索结果组织", "A/C 已锁定主回答后的补充编排"],
        "input_schema": _obj({"primary_answer": _prop("string", "主草稿/已锁定回答"), "primary_cards": _prop("array", "主意图卡片"), "candidates": _prop("array", "其它意图卡片与证据")}),
        "output_schema": _obj({"blocks": _prop("array", "text/cards 交错块（有序）"), "use": _prop("array", "采用的次要意图"), "reason": _prop("string", "编排理由")}),
    },
    {
        "key": "store.save_turn", "name": "消息落库与会话状态更新", "stage": "persist", "kind": "pipeline", "icon": "▣",
        "runtime": "store.save_turn / save_state",
        "description": "保存用户与助手消息，返回 assistant message_id 给前端反馈按钮；更新 last_intent/楼层/品类/预算/设施约束，必要时触发滚动摘要压缩。",
        "scenarios": ["每轮对话结束", "多轮约束继承", "反馈与 Badcase 绑定消息"],
        "input_schema": _obj({"conversation_id": _prop("string", "会话"), "user_text": _prop("string", "用户原话"), "answer": _prop("string", "最终文案"), "route": _prop("string", "链路"), "intent": _prop("string", "主意图")}),
        "output_schema": _obj({"message_id": _prop("integer", "助手消息主键"), "state": _prop("object", "更新后的会话状态")}),
    },
    {
        "key": "quality.reply_review", "name": "后台自动质检（LLM Judge）", "stage": "quality", "kind": "pipeline", "icon": "✓",
        "runtime": "reply_review.auto_review（后台异步 LLM）",
        "description": "回复完成后异步评审是否完整切题、有无漏掉多意图、无关噪声或自相矛盾；通过/不通过全量记 reply_review_log（含 judge token），不通过自动进 badcase。",
        "scenarios": ["每条完成的助手回复（含规则模板/FAQ/ReAct）", "多意图漏答检测", "自动质检成本审计"],
        "input_schema": _obj({"question": _prop("string", "用户问题"), "answer": _prop("string", "最终回复文案"), "cards": _prop("array", "展示的卡片名称")}),
        "output_schema": _obj({"passed": _prop("boolean", "是否通过"), "score": _prop("integer", "0-100"), "reason": _prop("string", "结论"), "issues": _prop("array", "问题列表"), "suggestion": _prop("string", "修改建议")}),
    },
    {
        "key": "quality.feedback_badcase", "name": "用户反馈与 Badcase 复盘", "stage": "quality", "kind": "pipeline", "icon": "⚑",
        "runtime": "/api/feedback + badcase_repo",
        "description": "每条回复下方 👍/👎 精确绑定 message_id；👎 自动进入 Badcase，与自动质检不通过记录合并；看板支持筛选和标记处理。",
        "scenarios": ["用户主动点踩", "自动质检不通过", "关闭/重开复盘记录"],
        "input_schema": _obj({"conversation_id": _prop("string", "会话"), "message_id": _prop("integer", "助手消息 ID"), "feedback": _prop("integer", "1 赞 / -1 踩 / 0 清除", enum=[1, 0, -1])}),
        "output_schema": _obj({"badcase": _prop("object", "id/status"), "from_user": _prop("boolean", "用户点踩来源")}),
    },
]


def _react_defs() -> list[dict]:
    from .tools import TOOL_SPECS
    out = []
    for s in TOOL_SPECS:
        out.append({
            "key": s["key"], "name": s["name"], "stage": "react", "kind": "react", "icon": s.get("icon", "⚙"),
            "runtime": "ReAct 可调用 · 只读", "configurable": True,
            "description": s["description"], "scenarios": s["scenarios"],
            "input_schema": s["input_schema"], "output_schema": s["output_schema"],
            "notes": s.get("notes", []),
        })
    return out


def _skill_defs() -> list[dict]:
    from app.domains.base import _ensure_loaded, REGISTRY
    _ensure_loaded()
    icons = {"parking": "停", "store": "店", "facility": "设", "mall": "场", "member": "会", "activity": "活", "service": "服", "after_sale": "售", "payment": "缴"}
    out = []
    for s in REGISTRY.values():
        props = {k: _prop("string", v) for k, v in (s.slots or {}).items()}
        out.append({
            "key": f"skill.{s.name}", "name": s.name, "stage": "domain", "kind": "skill", "icon": icons.get(s.domain, "技"),
            "runtime": f"确定性领域技能 · {s.domain}", "configurable": False,
            "description": s.description,
            "scenarios": [f"触发意图：{' / '.join(s.intents) if s.intents else '—'}", f"输出形态：{s.output}；LLM：{'允许/需要' if s.use_llm else '不使用'}"],
            "input_schema": _obj(props), "output_schema": _obj({"output": _prop("string", f"{s.output}；fallback={s.fallback or '—'}")}),
            "skill": {"domain": s.domain, "name": s.name, "intents": s.intents, "slots": s.slots,
                      "tools": s.tools, "data": s.data, "use_llm": s.use_llm, "output": s.output,
                      "fallback": s.fallback, "notes": s.notes, "available": s.available},
        })
    return out


def _external_defs() -> list[dict]:
    """外部 MCP 工具（由 WX_MCP_SERVERS 配置的服务，经 MCP Client 调用）。"""
    from app.mcp import catalog
    out = []
    for t in catalog.load_external_tools():
        out.append({
            "key": f"external.{t.get('name')}", "name": t.get("name"), "stage": "external",
            "kind": "external", "icon": "外", "configurable": False,
            "runtime": "外部 MCP 服务（app/mcp/client）",
            "description": t.get("description", ""),
            "scenarios": [f"来自 MCP 服务：{t.get('_server', '')}"],
            "input_schema": t.get("inputSchema", {}),
            "output_schema": {},
        })
    return out


def base_definitions() -> list[dict]:
    return deepcopy(_PIPELINE) + _react_defs() + _skill_defs() + _external_defs()


# ---------------------------------------------------------------- 运营覆盖
_MEM_OVERRIDES: dict[str, dict] = {}


def _load_overrides() -> dict[str, dict]:
    if settings.mode != "prod":
        return dict(_MEM_OVERRIDES)
    try:
        import psycopg
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT tool_key, display_name, description, scenario, enabled FROM tool_config WHERE project_code=%s", [settings.project_code])
                rows = cur.fetchall()
        return {r[0]: {"display_name": r[1], "description": r[2], "scenario": r[3], "enabled": bool(r[4])} for r in rows}
    except Exception:
        return {}


def get_catalog() -> dict:
    ovs = _load_overrides()
    defs = base_definitions()
    for d in defs:
        ov = ovs.get(d["key"]) or {}
        d["default_name"] = d["name"]
        d["default_description"] = d["description"]
        d["default_scenario"] = "；".join(d.get("scenarios") or [])
        d.setdefault("configurable", d["kind"] == "react")
        if ov.get("display_name"):
            d["name"] = ov["display_name"]
        if ov.get("description"):
            d["description"] = ov["description"]
        if ov.get("scenario"):
            d["scenario"] = ov["scenario"]
        else:
            d["scenario"] = d["default_scenario"]
        d["enabled"] = bool(ov["enabled"]) if "enabled" in ov and ov["enabled"] is not None else True
        d["overridden"] = bool(ov)
    return {"stages": STAGES, "tools": defs,
            "stats": {"total": len(defs), "react": sum(1 for d in defs if d["kind"] == "react"),
                      "skills": sum(1 for d in defs if d["kind"] == "skill"),
                      "pipeline": sum(1 for d in defs if d["kind"] == "pipeline"),
                      "enabled": sum(1 for d in defs if d.get("enabled")),
                      "react_enabled": sum(1 for d in defs if d["kind"] == "react" and d.get("enabled"))}}


def save_tool_config(tool_key: str, *, display_name=None, description=None, scenario=None, enabled=None) -> dict | None:
    known = {d["key"]: d for d in base_definitions()}
    if tool_key not in known:
        return None
    if settings.mode != "prod":
        ov = _MEM_OVERRIDES.setdefault(tool_key, {})
        for k, v in (("display_name", display_name), ("description", description), ("scenario", scenario), ("enabled", enabled)):
            if v is not None:
                ov[k] = v
        return {"ok": True}
    old = _load_overrides().get(tool_key) or {}
    vals = {
        "display_name": old.get("display_name") if display_name is None else str(display_name).strip()[:120],
        "description": old.get("description") if description is None else str(description).strip()[:1000],
        "scenario": old.get("scenario") if scenario is None else str(scenario).strip()[:1000],
        "enabled": old.get("enabled", True) if enabled is None else bool(enabled),
    }
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO tool_config(project_code, tool_key, display_name, description, scenario, enabled, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s,now())
                   ON CONFLICT (project_code, tool_key) DO UPDATE SET
                     display_name=EXCLUDED.display_name, description=EXCLUDED.description,
                     scenario=EXCLUDED.scenario, enabled=EXCLUDED.enabled, updated_at=now()""",
                [settings.project_code, tool_key, vals["display_name"], vals["description"], vals["scenario"], vals["enabled"]],
            )
    return {"ok": True}


def reset_tool_config(tool_key: str) -> bool:
    if settings.mode != "prod":
        return _MEM_OVERRIDES.pop(tool_key, None) is not None
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tool_config WHERE project_code=%s AND tool_key=%s", [settings.project_code, tool_key])
            return cur.rowcount > 0


def enabled_react_tool_keys() -> set[str]:
    ovs = _load_overrides()
    keys = set()
    for s in _react_defs():
        ov = ovs.get(s["key"]) or {}
        if ov.get("enabled", True):
            keys.add(s["key"].replace("react.", "", 1))
    return keys
