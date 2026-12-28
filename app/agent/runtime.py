# -*- coding: utf-8 -*-
"""有界 ReAct 试点运行时：只服务复杂/模糊的找店、找餐厅链路。

控制流：Planner LLM 每步输出一个 JSON 动作 → 白名单只读工具执行 → Observation 回灌 → 直到
finish / clarify / 达到步数上限。任何失败/超预算都返回 status=fallback，由主流水线继续兜底。
"""
from __future__ import annotations

import json
import time

from app.adapters.llm import capture_llm, merge_llm_meta, summarize_calls
from app.services.output_planner import _extract_json, _clip

from . import registry
from .tools import ReActToolbox, _SPEC_BY_NAME, public_tool_specs

TARGET_INTENTS = {"find_store", "find_dining"}


def should_route(cfg, decision, slots: dict, original: str) -> tuple[bool, str]:
    """是否进入 ReAct 的确定性门禁：只让复杂/模糊的找店、找餐厅进入。"""
    if not getattr(cfg, "react_enabled", True):
        return False, "ReAct 试点已关闭"
    primary = decision.primary
    target_preds = [p for p in decision.intents
                    if p.intent in TARGET_INTENTS and (p.source == "rule" or p.score >= 0.60)]
    if not target_preds:
        return False, "非找店/找餐厅目标域"
    if primary.intent not in TARGET_INTENTS and not decision.need_escalate:
        return False, "主意图是确定性业务域，不交由 ReAct 接管"
    # 多意图：至少两个目标域内候选达到高置信（规则或语义≥0.75）
    strong = [p for p in decision.intents if p.intent in TARGET_INTENTS and (p.source in ("rule", "context") or p.score >= 0.75)]
    multi = len({p.intent for p in strong}) >= 2
    fuzzy = bool(decision.need_escalate) or (primary.intent in TARGET_INTENTS and primary.source == "semantic" and primary.score < 0.82)
    complex_constraints = bool(slots.get("amenities")) or slots.get("max_price") is not None
    if multi:
        return True, "复杂多意图：" + " + ".join(p.intent for p in strong)
    if complex_constraints:
        reasons = []
        if slots.get("max_price") is not None:
            reasons.append(f"人均预算≤{slots['max_price']}元")
        if slots.get("amenities"):
            reasons.append("设施约束：" + "、".join(slots["amenities"]))
        return True, "复杂多约束：" + "，".join(reasons)
    if fuzzy:
        return True, f"模糊语义：主候选 {primary.intent} 置信度 {primary.score}"
    return False, "简单单意图，走确定性流水线"


REACT_SYSTEM = (
    "你是商场智能助手的 ReAct 任务规划器（只读工具试点）。你只能通过白名单工具查询真实资料，"
    "不能编造门店、商品、价格、评分、优惠、设施或库存。每轮只输出一个合法 JSON 对象，不要 Markdown、代码块或解释文字。\n"
    "工作方式：Reason（简短判断还缺什么）→ 选择一个 action 调用工具 → 系统返回 Observation → 再判断下一步。\n"
    "可用动作：\n"
    '1) 调用工具：{"action":"工具名","arguments":{...},"reason":"这一步想确认什么（简短）"}\n'
    '2) 信息足够，结束：{"action":"finish","draft_answer":"基于 Observation 的简洁回答草稿，自然亲切地叙述，语气柔和周到，不编造缺失属性",'
    '"selected_store_codes":["最终要展示的 store_code，从 Observation 里选，最多6个"],"reason":"为什么这些足够回答"}\n'
    '3) 确实无法继续且必须问用户：{"action":"clarify","question":"一个具体的问题","reason":"为什么需要澄清"}\n'
    "决策规则：\n"
    "- 先覆盖用户所有明确需求：购物/餐饮等并列需求分别检索，别只做一半。\n"
    "- 硬约束（必须、只、不超过/别超过、明确楼层）不能被擅自忽略；软条件（最好、优先、希望）在无结果/结果差时可尝试放宽后重查，并在草稿里说明取舍。\n"
    "- 预算/楼层过滤由工具执行。工具返回空就检查是否约束太严，可调整关键词或放宽软条件；仍然没有就如实说无并给可行替代。\n"
    "- 工具资料没有写的属性（例如婴儿车、宝宝椅、不辣、童装尺码、库存、折扣）一律视为“无明确证据”，不能声称满足；可调用 get_store_detail 核查，仍无证据则应如实提醒确认。\n"
    "- 推荐要克制：最终 selected_store_codes 只挑真正相关、有代表性的，通常每个需求 2-3 家、总共不超过 6 家；不要把所有候选都堆出来。\n"
    "- 不要重复调用完全相同的工具和参数；不要调用未列出的工具。\n"
    f"- 最多允许 {getattr(__import__('app.config', fromlist=['settings']).settings, 'react_max_tools', 4)} 次工具调用，尽早 finish。"
)


def _obs_summary(obs: dict) -> dict:
    """给下一轮 Planner 的 Observation 摘要（保留证据、去掉体积大的字段）。"""
    if not isinstance(obs, dict):
        return {"ok": False, "error": "invalid observation"}
    if "items" in obs:
        return {"ok": obs.get("ok"), "tool": obs.get("tool"), "count": obs.get("count"),
                "items": [{k: it.get(k) for k in ("store_code", "name", "floor", "category", "rating", "avg_price", "evidence")}
                          for it in (obs.get("items") or [])[:5]],
                "notes": (obs.get("notes") or [])[-4:]}
    if "detail" in obs:
        return {"ok": obs.get("ok"), "tool": obs.get("tool"), "detail": obs.get("detail"), "note": obs.get("note") or obs.get("error", "")}
    return {k: obs.get(k) for k in ("ok", "error", "tool", "note") if k in obs}


def _persist(result: dict, cfg, conversation_id: str, question: str, intent: str, route: str, latency_ms: float) -> int | None:
    if getattr(cfg, "mode", "") != "prod":
        return None
    try:
        import psycopg
        from psycopg.types.json import Jsonb
        usage = result.get("usage") or {}
        trace = result.get("trace_steps") or []
        with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO react_run(project_code, conversation_id, question, intent_code, route, status,
                           steps, tool_calls, llm_calls, input_tokens, output_tokens, cached_input_tokens,
                           latency_ms, trace, answer, error)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    [cfg.project_code, str(conversation_id), question[:2000], intent, route, result.get("status", "error"),
                     len(trace), int(result.get("tool_calls") or 0), int(result.get("llm_calls") or 0),
                     int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0),
                     int(usage.get("cached_input_tokens") or 0), round(float(latency_ms), 1), Jsonb(trace),
                     str(result.get("draft_answer") or result.get("question") or "")[:6000], str(result.get("error") or "")[:1000]],
                )
                return int(cur.fetchone()[0])
    except Exception:
        return None


async def run(cfg, ctx, llm, *, question: str, decision, slots: dict, conversation_id: str = "",
              original: str = "", member: dict | None = None) -> dict:
    """执行有界 ReAct。返回 status=finished/clarify/fallback/error；不抛异常给主流程。"""
    t_start = time.perf_counter()
    intent_code, route = decision.intent, decision.route
    enabled_keys = registry.enabled_react_tool_keys() if hasattr(registry, "enabled_react_tool_keys") else {s["tool_name"] for s in []}
    allowed_specs = [s for s in public_tool_specs() if s["name"] in enabled_keys]
    toolbox = ReActToolbox(ctx, original or question, member)
    trace_steps: list[dict] = []
    observations: list[dict] = []
    all_metas: list[dict] = []
    tool_calls = 0
    max_tools = int(getattr(cfg, "react_max_tools", 4))
    max_llm_tokens = int(getattr(cfg, "react_max_tokens", 4500))

    def current_result(status: str, **extra) -> dict:
        usage = merge_llm_meta(all_metas) if all_metas else summarize_calls([])
        result = {"status": status, "draft_answer": "", "selected_store_codes": [], "groups": [],
                  "steps": len(trace_steps), "tool_calls": tool_calls, "llm_calls": int(usage.get("calls") or 0),
                  "usage": usage, "trace_steps": trace_steps, "observations": observations,
                  "error": "", **extra}
        result["latency_ms"] = round((time.perf_counter() - t_start) * 1000, 1)
        result["run_id"] = _persist(result, cfg, conversation_id, question, intent_code, route, result["latency_ms"])
        return result

    if llm is None or not allowed_specs:
        return current_result("fallback", error="ReAct 未配置 LLM 或看板已禁用全部只读工具")
    if tool_calls > max_tools:
        return current_result("fallback", error="超步数上限")

    # 给 Planner 的约束/事实均来自确定性槽位与工具 Observation
    goal = {"question": question, "slots": {k: v for k, v in (slots or {}).items() if k != "member_level"},
            "member_level": (slots or {}).get("member_level") or "游客"}

    for step_no in range(1, max_tools + 2):
        remaining = max_tools - tool_calls
        prompt_parts = [
            "【用户目标与已知约束】\n" + json.dumps(goal, ensure_ascii=False),
            "【本轮已启用的只读工具（JSON Schema）】\n" + json.dumps(allowed_specs, ensure_ascii=False),
            "【已执行的工具与 Observation】\n" + (json.dumps(observations, ensure_ascii=False) if observations else "（尚未调用任何工具）"),
            f"\n【当前状态】第 {step_no} 次规划；已用工具调用 {tool_calls}/{max_tools}；最多还可调用 {remaining} 次。"
            + ("已达到工具调用上限，下一步必须 finish 或 clarify。" if remaining <= 0 else "")
            + "\n请只输出一个 JSON 动作。",
        ]
        prompt = "\n\n".join(prompt_parts)
        text = ""
        call_error = ""
        try:
            from app.services import prompt_store
            _react_system = prompt_store.get_prompt("react.planner", REACT_SYSTEM) or REACT_SYSTEM
        except Exception:
            _react_system = REACT_SYSTEM
        with capture_llm() as calls:
            try:
                async for delta in llm.astream(prompt=prompt, seed="", system=_react_system, max_tokens=1400):
                    text += delta
            except Exception as exc:
                call_error = f"{type(exc).__name__}: {exc}"
        meta = summarize_calls(calls)
        all_metas.append(meta)
        step: dict = {"step": step_no, "action": "", "arguments": {}, "reason": "", "llm": meta,
                      "observation": None, "ok": False, "latency_ms": round((time.perf_counter() - t_start) * 1000, 1)}
        trace_steps.append(step)
        if call_error or not text.strip():
            step["error"] = call_error or "Planner 返回空"
            return current_result("fallback", error="Planner 调用失败：" + step["error"])
        try:
            data = _extract_json(text)
        except Exception:
            step["error"] = "Planner 返回非 JSON"
            return current_result("fallback", error=step["error"])
        action = str(data.get("action") or data.get("tool") or "").strip()
        args = data.get("arguments") or data.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        reason = _clip(data.get("reason") or data.get("thought_summary") or "", 240)
        step.update({"action": action, "arguments": args, "reason": reason})
        if action in ("finish", "clarify"):
            step["ok"] = True
            if action == "clarify":
                q = str(data.get("question") or "").strip()
                if not q:
                    return current_result("fallback", error="clarify 缺少 question")
                step["observation"] = {"ok": True, "clarification": q}
                return current_result("clarify", question=q)
            draft = str(data.get("draft_answer") or data.get("answer") or "").strip()
            raw_sel = data.get("selected_store_codes") or data.get("selected_codes") or []
            if isinstance(raw_sel, str):
                raw_sel = [raw_sel]
            selected: list[str] = []
            for c in raw_sel if isinstance(raw_sel, (list, tuple)) else []:
                c = str(c or "").strip()
                if c in toolbox.cards and c not in selected:
                    selected.append(c)
                if len(selected) >= 6:
                    break
            # Planner 忘了选就给每个已检索意图保留靠前的少量候选，避免空卡
            if not selected:
                seen_intents: dict[str, int] = {}
                for c in toolbox.card_order:
                    code_i = toolbox.card_intent.get(c, "")
                    if seen_intents.get(code_i, 0) < 2:
                        selected.append(c)
                        seen_intents[code_i] = seen_intents.get(code_i, 0) + 1
                    if len(selected) >= 6:
                        break
            groups: list[dict] = []
            by_intent: dict[str, list[dict]] = {}
            for c in selected:
                code_i = toolbox.card_intent.get(c, "")
                by_intent.setdefault(code_i, []).append(toolbox.cards[c])
            for code_i, cards_i in by_intent.items():
                groups.append({"intent": code_i, "cards": cards_i})
            step["observation"] = {"ok": True, "selected_store_codes": selected, "groups": [{"intent": g["intent"], "count": len(g["cards"])} for g in groups]}
            if not selected:
                return current_result("fallback", error="finish 时没有任何已检索到的门店可展示")
            if not draft:
                draft = "根据查询到的门店资料，为您整理如下。"
            return current_result("finished", draft_answer=draft, selected_store_codes=selected, groups=groups)
        # ---------------- 工具动作 ----------------
        if action not in {s["name"] for s in allowed_specs}:
            step["error"] = f"动作/工具 {action or '(空)'} 不在本轮启用白名单中"
            step["observation"] = {"ok": False, "error": step["error"]}
            # 模型选了被看板禁用的工具时，给一次纠错提示后继续（不执行）
            observations.append({"step": step_no, "action": action, "result": step["observation"]})
            continue
        if tool_calls >= max_tools:
            step["error"] = "达到工具调用上限，仍尝试调用工具"
            return current_result("fallback", error=step["error"])
        tool_calls += 1
        obs = await toolbox.execute(action, args)
        step["ok"] = bool(obs.get("ok"))
        step["observation"] = _obs_summary(obs)
        observations.append({"step": step_no, "action": action, "arguments": args, "result": _obs_summary(obs)})
        if int(meta.get("total_tokens") or 0) and sum(int(m.get("total_tokens") or 0) for m in all_metas) > max_llm_tokens:
            return current_result("fallback", error="Planner token 预算超限")

    return current_result("fallback", error="超过最大规划步数仍未 finish")
