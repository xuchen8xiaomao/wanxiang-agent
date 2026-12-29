# -*- coding: utf-8 -*-
"""流程编排层：只负责「按顺序把各模块串起来」。

具体职责：
  闸门 → 读会话状态 → 意图/槽位 → 按链路分发 → 生成 → 落库

意图规则、检索融合、精排等**不在这里**，见 nlu.py；
领域业务逻辑见 domains/；外部系统适配见 services/。
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

import numpy as np

from . import demo_data

from app.adapters.llm import (
    capture_llm, summarize_calls, merge_llm_meta, empty_llm_meta,
)
from app.core import generation, intent as intent_engine, memory, retrieval
from app.core.turn_context import TurnContext
from app.capabilities import REGISTRY, CapabilityEnv
from app.policies import (
    llm_intent_enabled, should_adopt_llm_result, clarification_reply, resolved_intent_name,
    apply_clause_policy, build_dining_directive,
)
from app.domains import dispatch
from app.data import misslog, profile_repo
from app.agent import runtime as react_runtime
from app.services import faq as faq_service
from app.services import llm_intent as llm_intent_service
from app.services import output_planner, visit_guide, starter as starter_service
from app.router import chitchat as router_chitchat
from app.router import guard as router_guard
from app.domains.base import find_skill
from app.core.nlu import (
    RULES, ROUTE_OF, NAME_OF, COMPLAINT, GREETING, CATEGORY_WORDS,
    KIND_HINT, NAME_INTENTS, INTENT_TERMS, QUESTION_NOISE, FLOOR_CN,
    Card, Ctx, extract_slots, expand_terms, classify,
    rerank_by_title, rrf_fuse, _cards_from_chunks, _strip_noise,
)


def _sse(event: str, data: dict) -> dict:
    return {"event": event, "data": data}


def _flow(fn: str, arg: str, ret: str) -> dict:
    """流程事件：给 C 端「内部流程」面板用。"""
    return {"event": "flow",
            "data": {"fn": fn, "arg": str(arg)[:180], "ret": str(ret)[:240]}}



_NEGATIVE = re.compile(r"没查到|没有查到|查不到|没有.{0,6}(信息|记录|数据)|无法确认|帮不上")
# 部分否定但给出了替代推荐（“没查到专门店，不过可以看看这些品牌/楼层”）：
# 这不是“完全没结果”，相关卡片仍应保留在回答里。
_PARTIAL_RECOMMEND = re.compile(
    r"可看|可以看|可以逛|可以选|不妨|供参考|帮你找到|为您找到|为你找到|可以考虑|"
    r"推荐[^。；]{0,16}(?:店|品牌|看看|逛逛)|建议[^。；]{0,14}(?:看看|逛逛|去[^。；]{0,8}楼|到[^。；]{0,8}楼)"
)
_EMITTED_CARDS: list = []


def _bigrams(s: str) -> set[str]:
    s = (s or "").strip()
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else set()


def _cards_conflict(answer: str, cards: list) -> bool:
    """答案是否定说法，且与卡片（名称/品类）无任何二元组重叠 → 卡片是噪声。

    只看店名不够：答案可能说「火锅都在4楼」但不点名门店，这时卡片是对的。
    """
    if not cards or not _NEGATIVE.search(answer):
        return False
    # 只是没找到完全匹配的专门店、但给出了可看的替代门店/品牌 → 卡片是补充推荐，不是噪声
    if _PARTIAL_RECOMMEND.search(answer or ""):
        return False
    bag = _bigrams(answer)
    for c in cards:
        for field in ("name", "category"):
            text = c.get(field, "") if isinstance(c, dict) else getattr(c, field, "")
            if _bigrams(str(text)) & bag:
                return False
    return True


def _remember_cards(payload) -> None:
    try:
        for c in payload or []:
            _EMITTED_CARDS.append(c)
    except Exception:
        pass


def _intent_source(decision, intent_code: str) -> str:
    return next((p.source for p in decision.intents if p.intent == intent_code), "")


def _build_multi_candidates(results, decision) -> list[dict]:
    """把次要意图检索/执行结果整理成给输出规划 LLM 的候选包（不直接展示）。"""
    out: list[dict] = []
    for code, res in results or []:
        cards = list(getattr(res, "cards", None) or [])
        ev: list[str] = []
        for line in str(getattr(res, "context", "") or "").splitlines():
            s = line.strip()
            if s and s not in ev:
                ev.append(s[:500])
            if len(ev) >= 4:
                break
        snapshot = str(getattr(res, "reply", "") or getattr(res, "seed", "") or "")
        if not ev and snapshot:
            ev = [snapshot[:500]]
        out.append({
            "intent": code,
            "name": NAME_OF.get(code, code),
            "source": _intent_source(decision, code) or "candidate",
            "has_cards": bool(cards),
            "cards": cards,
            "evidence": ev,
            "snapshot": snapshot[:500],
        })
    return out


def _selected_multi(results, plan: dict | None):
    """按 LLM 输出规划选中的候选 intent 过滤结果。"""
    ids = set((plan or {}).get("use") or [])
    return [(c, r) for c, r in (results or []) if c in ids]


def _multi_done_info(plan: dict | None) -> dict | None:
    if not plan:
        return None
    return {"form": plan.get("form"), "used": list(plan.get("use") or []),
            "reason": plan.get("reason") or ""}



async def _respond_impl(ctx: TurnContext, message: str, conversation_id: str, llm, starter_id: str | None = None):
    """主流程实现：产出 SSE 事件流（由下方 respond 包装器统一补 LLM 用量标注）。"""
    t0 = time.perf_counter()
    trace: list[dict] = []

    # 商场配置（服务电话、营业时间等）每轮实时取，不在启动时快照，
    # 这样后台改完配置立刻生效（store 内部有 60 秒缓存，保存时主动清）
    try:
        mall = ctx.store.mall_info()
    except Exception:
        mall = ctx.mall or {}
    phone = mall.get("service_phone") or "商场服务台"
    mall_name = mall.get("name") or "商场"
    parking_phone = mall.get("parking_phone") or phone

    def fill(text: str, **extra) -> str:
        """把文案里的占位符替换成真实值。

        同时支持 {{parking_phone}}（旧写法）和 {phone}（话术库写法）。
        """
        text = text.replace("{{", "{").replace("}}", "}")
        mapping = {
            "parking_phone": parking_phone,
            "service_phone": phone,
            "phone": phone,
            "mall_name": mall_name,
            "stores": "",
        }
        mapping.update({k: str(v) for k, v in extra.items()})
        for k, v in mapping.items():
            text = text.replace("{" + k + "}", v)
        return text

    # 话术库：优先用后台配置，取不到就退回代码里的默认值
    try:
        scripts = ctx.store.scripts()
    except Exception:
        scripts = {}

    def say(key: str, default: str, **extra) -> str:
        return fill(scripts.get(key) or default, **extra)

    def action(key: str, default_label: str, intent_code: str | None = None,
               type_: str | None = None) -> dict:
        row = None
        try:
            row = ctx.store.link_for(intent_code, key)
        except Exception:
            row = None
        return {
            "label": (row or {}).get("label") or default_label,
            "type": type_ or key,
            "link": (row or {}).get("link"),
        }

    # 本请求的能力执行环境：只绑定本请求的回调，多意图/主流程/Registry共用同一套契约
    _cap_env = CapabilityEnv(say=say, action=action, fill=fill, build_cards=_cards_from_chunks)

    def mark(step: str, extra: str = "") -> None:
        trace.append(
            {"step": step, "ms": round((time.perf_counter() - t0) * 1000, 1), "note": extra}
        )

    mark("收到请求")
    yield _sse("trace", {"step": "收到请求", "ms": 0})

    # ---- 多轮上下文：读会话状态，把追问补全 ---------------------------
    original = message
    try:
        state = ctx.store.get_state(conversation_id) or memory.empty_state()
    except Exception:
        state = memory.empty_state()
    resolved, mem_notes = memory.resolve_query(message, state)
    inherited_slots: dict = {}

    # ---- 会员身份（来自登录，不是会话状态）----------------------------
    member: dict | None = None
    member_id = None
    try:
        member_id = ctx.store.conversation_member(conversation_id)
        member = ctx.store.get_member(member_id)
    except Exception:
        member = None
    if member:
        yield _sse("trace", {"step": f"会员身份：{member.get('nickname') or ''}"
                                     f"（{member.get('level')}，{member.get('points')} 积分）",
                             "ms": round((time.perf_counter() - t0) * 1000, 1)})
        # ---- 长期用户画像：每次进入对话都从画像知识库读取最新版本 ----
        try:
            member_profile = profile_repo.get_profile(member_id)
            if member_profile:
                member["profile"] = member_profile
                yield _sse("trace", {
                    "step": (f"加载用户画像：v{member_profile.get('version', 1)}"
                             f"（已沉淀 {member_profile.get('source_conversations', 0)} 次会话）"),
                    "note": (member_profile.get("summary") or "")[:110],
                    "ms": round((time.perf_counter() - t0) * 1000, 1)})
            else:
                yield _sse("trace", {"step": "用户画像：暂无，本轮结束后自动沉淀",
                                     "ms": round((time.perf_counter() - t0) * 1000, 1)})
        except Exception:
            pass
        # ---- 过程证据：本轮问题里的偏好词只累计为证据，不改正式画像 ----
        # 正式画像与成员标签统一在「会话结束」时由 profile_kb 总结提炼后更新，
        # 避免把一次随口提及误当成长期偏好。
        try:
            from .services import profile as _profile

            hit_tags = _profile.extract_tags(original)
            if hit_tags:
                ev, _promoted = _profile.accumulate(
                    member.get("tag_evidence") or {}, hit_tags, member.get("tags") or []
                )
                ctx.store.update_member_profile(member_id, member.get("tags") or [], ev)
                member["tag_evidence"] = ev
                yield _sse("trace", {
                    "step": f"画像证据：本轮识别 {'、'.join(hit_tags)}",
                    "note": "只累计过程证据，正式画像将在结束会话时统一总结更新",
                    "ms": round((time.perf_counter() - t0) * 1000, 1)})
        except Exception:
            pass
    # 轨迹里的轮次 = 当前这条消息是当前身份独立记忆中的第几轮；
    # 切换身份后新会话从 0 开始，因此第一句会明确显示「本轮第 1 轮」。
    _completed_turns = int(state.get("turn_count") or 0)
    yield _sse("trace", {"step": f"会话状态：本轮第 {_completed_turns + 1} 轮"
                                 + (f"，已压缩摘要 {len(state.get('summary',''))} 字" if state.get("summary") else ""),
                         "note": (f"该身份独立记忆，此前已完成 {_completed_turns} 轮" if _completed_turns
                                  else "新会话 · 该身份尚无历史记忆，从第 1 轮开始"),
                         "ms": round((time.perf_counter() - t0) * 1000, 1)})
    if resolved != message:
        yield _sse("trace", {"step": f"追问补全：{message} → {resolved}",
                             "ms": round((time.perf_counter() - t0) * 1000, 1),
                             "note": "；".join(mem_notes)})
        message = resolved

    def touch_state(intent_code: str, names: list[str] | None = None) -> None:
        """早退分支也要记一轮，否则轮数对不上、上下文丢了。"""
        try:
            st = dict(state)
            st["turn_count"] = int(st.get("turn_count") or 0) + 1
            st["last_intent"] = intent_code
            st["last_topic"] = original
            if inherited_slots.get("floor") is not None:
                st["last_floor"] = inherited_slots["floor"]
            if names:
                st["last_stores"] = list(names)[:5]
            ctx.store.save_state(conversation_id, st)
        except Exception:
            pass

    # ---- 首屏 Starter：显式入口 id 才进入；看招牌菜/重排路线只认上轮 Starter 留的上下文标记 ----
    _starter_sid = starter_id if starter_id in starter_service.STARTER_IDS else starter_service.followup_starter(original, state)
    if _starter_sid:
        mark("首屏 Starter", f"id={_starter_sid}")
        yield _sse("trace", {"step": f"小尚场景应答：{_starter_sid}", "ms": trace[-1]["ms"]})
        try:
            _st = await starter_service.build_reply(ctx, _starter_sid, original, member, llm, state=state)
        except Exception as exc:  # 异常回退旧链路，不能卡住用户
            _st = None
            yield _sse("trace", {"step": f"Starter 异常，回退普通问答（{type(exc).__name__}）",
                                 "ms": round((time.perf_counter() - t0) * 1000, 1)})
        if _st:
            _sm = _st.get("llm") or {}
            if _sm.get("called") or _sm.get("error"):
                yield _sse("trace", {"step": ("小尚文案：模型润色完成" if _sm.get("called") and _st.get("copy_source") == "llm"
                                                else "小尚文案：使用确定性模板"),
                                     "note": (f"template={_st.get('template_version')} · "
                                              + ("已通过事实/篇幅校验" if _st.get("copy_source") == "llm" else "模型空返回或未通过校验，使用同一事实包兜底")),
                                     "ms": round((time.perf_counter() - t0) * 1000, 1), "llm": _sm})
            else:
                yield _sse("trace", {"step": "小尚文案：确定性模板（未调用大模型）",
                                     "note": f"template={_st.get('template_version')} · 取数/选店/图片由代码决定",
                                     "ms": round((time.perf_counter() - t0) * 1000, 1)})
            _cp = _st["copy"]
            yield _sse("delta", {"text": _cp["opening"] + "\n" + _cp["pitch"]})
            for _kind, _data in _st.get("media") or []:
                yield _sse(_kind, _data)
            yield _sse("delta", {"text": "\n" + _cp["question"]})
            _chips = _st.get("chips") or []
            if _chips:
                yield _sse("rich", {"type": "followup_chips", "chips": _chips})
            _done = {"route": _st.get("route") or "B", "intent": _st.get("intent") or f"starter_{_starter_sid}",
                     "trace": trace, "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                     "starter": {"id": _starter_sid, "template_version": _st.get("template_version"),
                                 "copy_source": _st.get("copy_source"), "chosen_offer": _st.get("chosen_offer") or "",
                                 "context_summary": _st.get("context_summary") or {}}}
            yield _sse("done", _done)
            ctx.store.save_turn(conversation_id, original, _st.get("history_text") or _st.get("answer") or "", _done["route"], _done["intent"])
            touch_state(_st.get("state_intent") or _done["intent"], _st.get("store_names") or [])
            try:
                _st_state = ctx.store.get_state(conversation_id) or {}
                if _starter_sid in starter_service.STARTER_IDS:
                    _st_state["starter_last"] = _starter_sid
                ctx.store.save_state(conversation_id, _st_state)
            except Exception:
                pass
            return

    # ---- 前置闸门 -------------------------------------------------------
    if re.search(COMPLAINT, message):
        mark("前置闸门", "投诉")
        reply = say("complaint", "非常抱歉让您遇到不愉快的体验。您可以直接联系商场服务台，我们会第一时间帮您处理。")
        yield _sse("trace", {"step": "前置闸门：投诉", "ms": trace[-1]["ms"]})
        yield _sse("delta", {"text": reply})
        yield _sse("done", {"route": "X", "intent": "complaint", "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, reply, "X", "complaint")
        touch_state("complaint")
        return

    if re.search(GREETING, message):
        mark("前置闸门", "闲聊")
        reply = say("greeting", "您好，很高兴陪您逛北京时尚购物中心。想找好吃的、好逛的店，或者要问停车、会员服务，都可以直接告诉我；要是还没想好，也可以说说今天想怎么逛，我帮您一起挑。")
        yield _sse("trace", {"step": "前置闸门：闲聊", "ms": trace[-1]["ms"]})
        yield _sse("delta", {"text": reply})
        yield _sse("done", {"route": "X", "intent": "greeting", "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, reply, "X", "greeting")
        touch_state("greeting")
        return

    # ---- 高优先级安全剧本：走失/急病/火警等先给应急指引，不走普通门店检索 --------
    try:
        from app.services.safety_scripts import emergency_script
        _emerg = emergency_script(original, phone)
    except Exception:
        _emerg = None
    if _emerg:
        mark(_emerg["step"])
        yield _sse("trace", {"step": _emerg["step"] + " → 立即给出应急指引并提示联系现场人员/急救",
                             "ms": trace[-1]["ms"]})
        yield _sse("delta", {"text": _emerg["reply"]})
        yield _sse("done", {"route": "X", "intent": _emerg["code"], "trace": trace,
                            "total_ms": trace[-1]["ms"], "source": "fixed_safety_script"})
        ctx.store.save_turn(conversation_id, original, _emerg["reply"], "X", _emerg["code"])
        touch_state(_emerg["code"])
        return

    # ---- 低约束口语的歧义澄清（如「我待了挺久了」）-------------------------
    # 这类句子没有出现任何业务对象词，直接按向量/语义路由到停车费并追问车牌是过度执行；
    # 先用确定性追问确认用户意图（查停车费？还是了解免费时长/计费规则？）。
    if re.match(r"^\s*(?:我)?(?:已经)?(?:待|呆|停)了?(?:挺|很|好|好久|好长|一阵|一会|蛮)?(?:久|长时间)(?:了)?[，。.!！?？\s]*$", original or ""):
        _clar = ("您是指停车停了挺久吗？想查停车费的话，麻烦告诉我车牌号（或登录会员账号），我帮您查；"
                 "如果想了解免费时长、计费规则，我也可以直接跟您说。")
        mark("歧义澄清", "低约束时长表达 → 先确认停车费/规则")
        yield _flow("intent.clarify_guard", original, "无明确业务对象词 → clarify，不直接执行 parking_fee")
        yield _sse("trace", {"step": "用户表达缺少业务对象（只提到“待了挺久”）→ 先澄清是查停车费还是了解规则",
                             "ms": trace[-1]["ms"]})
        yield _sse("delta", {"text": _clar})
        yield _sse("done", {"route": "X", "intent": "clarify", "trace": trace,
                            "total_ms": trace[-1]["ms"], "source": "ambiguity_guard"})
        ctx.store.save_turn(conversation_id, original, _clar, "X", "clarify")
        touch_state("clarify")
        return

    # 语义/检索只使用去铺垫后的紧凑业务串；槽位与安全仍看原始 resolved 文本（保留“时间紧”等需求）
    from app.services.query_preprocess import compact_query
    _search_message = compact_query(message) or message

    # ---- 向量化（只算一次，意图和检索复用）------------------------------
    vec = ctx.embedder.encode([_search_message])[0]
    mark("向量化")
    yield _sse("trace", {"step": "向量化（意图与检索复用）", "ms": trace[-1]["ms"]})

    # ---- 分流 -----------------------------------------------------------
    decision = intent_engine.recognize(message, ctx.embedder, ctx.cfg.intent_threshold,
                                       tau_accept=ctx.cfg.intent_tau_accept)

    # ---- 修改式追问的意图纠偏 -------------------------------------------
    # 「算了还是看4楼吧，人均别超过100，最好能放婴儿车」省略了“餐厅”，
    # 当前句里的“婴儿车”只是对就餐场所的设施约束，不能把整句判成“找设施”。
    # 只要带修正/否定语气且上轮意图仍可从上下文延续，就沿用上轮主意图；
    # 若用户明确切换到新的业务意图（如“算了还是查停车费吧”），则允许切换。
    _prev_intent = str(state.get("last_intent") or "")
    if _prev_intent and _prev_intent in NAME_OF and memory.is_revision(original):
        try:
            _cur_primary = intent_engine.recognize(
                original, ctx.embedder, ctx.cfg.intent_threshold,
                tau_accept=ctx.cfg.intent_tau_accept).primary
            _amenity_constraint = (
                _cur_primary.intent == "find_facility"
                and bool(re.search(r"放.{0,3}婴儿车|婴儿车.{0,4}(?:进|放|推)|可推婴儿车|带婴儿车|童车|宝宝推车|宝宝椅|儿童餐椅|儿童座椅", original))
            )
            _named_store = False
            try:
                _named_store = bool(ctx.store.match_store_names(original))
            except Exception:
                pass
            _explicit_switch = (
                _cur_primary.intent != _prev_intent and (
                    (_cur_primary.source == "rule" and not _amenity_constraint)
                    or (_cur_primary.source == "semantic" and _cur_primary.score >= max(ctx.cfg.intent_threshold, 0.80))
                    or _named_store
                )
            )
            if _cur_primary.intent != _prev_intent:
                if _explicit_switch:
                    # 用户真的换了任务（如“算了还是查停车费吧”/点名另一家店）：
                    # 用当前句本身的意图，且不再把上文主题拼进槽位/检索文本，避免旧品类污染新任务。
                    # 点名了已知门店（如“算了还是看优衣库吧”）时，直接落到 find_store，不让语义噪声带偏。
                    _target = "find_store" if _named_store else _cur_primary.intent
                    _cp = next((p for p in decision.intents if p.intent == _target), None)
                    if _cp is None:
                        _cp = intent_engine.Prediction(
                            _target, ROUTE_OF.get(_target, "C"),
                            1.0 if _named_store else _cur_primary.score,
                            "rule" if _named_store else _cur_primary.source)
                    decision.intents = [_cp] + [p for p in decision.intents if p.intent != _target]
                    decision.primary = _cp
                    decision.need_escalate = False
                    decision.why = f"修改式追问中明确切换到新意图 {_target}"
                    message = original
                    vec = ctx.embedder.encode([original])[0]
                else:
                    _pp = next((p for p in decision.intents if p.intent == _prev_intent), None)
                    if _pp is None:
                        _pp = intent_engine.Prediction(_prev_intent, ROUTE_OF.get(_prev_intent, "C"), 1.0, "context")
                    else:
                        _pp = intent_engine.Prediction(_prev_intent, _pp.route, _pp.score, "context")
                    decision.intents = [_pp] + [p for p in decision.intents if p.intent != _prev_intent]
                    decision.primary = _pp
                    decision.need_escalate = False
                    decision.why = (f"修改式追问 → 延续上一轮意图 {_prev_intent}"
                                    + ("；当前句的婴儿车/座椅是场所设施约束，不是切换为找设施" if _amenity_constraint else ""))
        except Exception:
            pass

    # 单轮复杂句里也可能同时出现「餐厅」和「能放婴儿车/宝宝椅」：后者是场所设施约束，
    # 不能因为规则先命中“婴儿车→找设施”就把整句主意图判成找设施。
    if decision.primary.intent == "find_facility" and re.search(
            r"放.{0,3}婴儿车|婴儿车.{0,4}(?:进|放|推)|可推婴儿车|带婴儿车|童车|宝宝推车|宝宝椅|儿童餐椅|儿童座椅", original):
        _target_p = next((p for p in decision.intents if p.intent in ("find_dining", "find_store")
                          and p.source in ("rule", "context")), None)
        if _target_p is not None:
            decision.primary = _target_p
            decision.intents = [_target_p] + [p for p in decision.intents if p.intent != _target_p.intent]
            decision.need_escalate = False
            decision.why = f"设施约束语义修正 → {_target_p.intent}（婴儿车/宝宝椅是对场所的要求，不是找设施）"

    # 两段式意图识别第二级：一级规则+bge-m3 低置信 → LLM 复核（仅困难样本，不改变高置信规则/语义结果）
    if llm_intent_enabled(decision, ctx.cfg, llm):
        _stage1 = f"{decision.primary.intent}({decision.primary.source},{decision.primary.score})"
        _fb = await llm_intent_service.classify(llm, original)
        _fb_meta = _fb.get("llm") or empty_llm_meta()
        if should_adopt_llm_result(_fb):
            if _fb.get("decision") is not None:
                decision = _fb["decision"]
            _fb_intent = resolved_intent_name(_fb)
            mark("意图LLM兜底", f"{_fb.get('primary')} {(_fb.get('intents') or [])}")
            yield _flow("llm_intent.classify", original, f"stage1_low={_stage1} → llm primary={_fb.get('primary')} intents={_fb.get('intents')} confidence={_fb.get('confidence')} need_clarify={_fb.get('need_clarify')}")
            yield _sse("trace", {"step": f"意图识别第二级（LLM兜底）：{NAME_OF.get(_fb_intent, _fb_intent)}",
                                 "note": f"一级低置信 {_stage1} → LLM 判定 {_fb_intent} {_fb.get('intents')}；{_fb.get('reason') or ''}",
                                 "ms": trace[-1]["ms"], "llm": _fb_meta})
            _reply = clarification_reply(_fb)
            if _reply:
                # 原句缺少关键对象/多种合理解释：先问清一个关键点，属于成功的需求澄清，不猜测执行
                mark("意图澄清", _reply[:100])
                yield _flow("intent.clarify", original, "need_clarify=True → 发起具体追问，不猜测执行")
                yield _sse("trace", {"step": "意图存在歧义 → 先追问关键信息", "note": _reply[:120],
                                     "ms": trace[-1]["ms"]})
                yield _sse("delta", {"text": _reply})
                yield _sse("done", {"route": "X", "intent": "clarify", "trace": trace,
                                    "total_ms": trace[-1]["ms"], "source": "llm_clarification",
                                    "clarify_for": _fb_intent})
                ctx.store.save_turn(conversation_id, original, _reply, "X", "clarify")
                touch_state("clarify")
                return
        else:
            _why = _fb.get("reason") or _fb.get("error") or "未采用"
            mark("意图LLM兜底", f"不接管：{_why}")
            yield _flow("llm_intent.classify", original, f"stage1_low={_stage1} → llm not_adopted: {_why}")
            yield _sse("trace", {"step": "意图识别第二级（LLM兜底）：判定域外或不可用 → 保留低置信兜底",
                                 "note": _why, "ms": trace[-1]["ms"], "llm": _fb_meta})

    # ---- 子句级多意图补全（统一策略，线上与测试运行器共用）------------------
    if not decision.need_escalate:
        try:
            _tau = getattr(ctx.cfg, "intent_tau_accept", 0.62)
            _ci = apply_clause_policy(
                decision, original,
                lambda clause: intent_engine.recognize(
                    clause, ctx.embedder, ctx.cfg.intent_threshold, tau_accept=_tau),
            )
            if _ci.get("changed_primary"):
                yield _flow("query_decompose.primary", original,
                            f"first_clause={_ci.get('first_clause')!r} → primary={decision.primary.intent}; whole_top={_ci.get('old_primary')}")
                yield _sse("trace", {"step": f"主次纠偏：首个子句是{NAME_OF.get(decision.primary.intent, decision.primary.intent)} → 作为主意图",
                                     "note": f"整句向量原首选 {_ci.get('old_primary')}，现在保留为并行的次需求", "ms": trace[-1]["ms"]})
            if _ci.get("added"):
                yield _flow("query_decompose.augment", original,
                            f"primary={decision.primary.intent} + secondary={_ci['added']}")
                yield _sse("trace", {"step": "子句级多意图补全：" + "、".join(NAME_OF.get(x, x) for x in _ci["added"]),
                                     "note": f"主意图保持 {decision.primary.intent}，补充并行需求供多意图检索与回复", "ms": trace[-1]["ms"]})
        except Exception:
            pass

    intent, route, score, why = decision.intent, decision.route, decision.primary.score, decision.why
    yield _flow("intent_engine.recognize", message,
                f"primary={intent} route={route} score={score} intents={[p.intent for p in decision.intents]}")
    mark(f"意图判断 → {NAME_OF.get(intent, intent)}", why)
    yield _sse("trace", {"step": f"意图判断：{NAME_OF.get(intent, intent)}（{route} 链路）",
                         "ms": trace[-1]["ms"], "note": why})

    # ---- FAQ 规则直答：直接命中「通用问答」知识库 → 原样返回回答模板，不调用 LLM ----
    # 高精度：标准问题或同义问法规范化后完全一致才算直接命中；未命中才走后续 RAG/LLM。
    # 只在 C 链路（规则/知识类）生效：A 链路是实时查费/缴费、B 链路是找店/设施出卡片，
    # 都不能被 FAQ 规则模板抢先——否则「停车多少钱」会被"停车怎么收费"模板吞掉，查不到本人费用。
    try:
        _faq_hit = faq_service.match(original, ctx.store.faq_entries())
    except Exception:
        _faq_hit = None
    if _faq_hit and route == "C":
        _entry = _faq_hit.get("entry") or {}
        _reply = fill(_entry.get("answer") or "")
        _by = _faq_hit.get("matched_by")
        _via = ("标准问题" if _by == "title"
                else f"同义问法「{_faq_hit.get('alias') or ''}」")
        mark("FAQ直接命中", _entry.get("title", ""))
        yield _flow("faq.direct_match", original,
                    f"id={_entry.get('id')} via={_by} category={_entry.get('category') or '-'} "
                    f"template=1 llm=0")
        yield _sse("trace", {
            "step": f"FAQ直接命中：{_entry.get('title') or ''}（规则模板，未调用 LLM）",
            "note": f"命中方式：{_via} · 分类：{_entry.get('category') or '通用问答'} · 直接返回知识库回答模板",
            "ms": trace[-1]["ms"]})
        yield _sse("delta", {"text": _reply})
        yield _sse("done", {
            "route": route, "intent": intent, "trace": trace,
            "total_ms": trace[-1]["ms"], "source": "faq_direct",
            "faq": {"id": _entry.get("id"), "title": _entry.get("title") or "",
                    "category": _entry.get("category") or "",
                    "matched_by": _by, "matched_alias": _faq_hit.get("alias") or ""}})
        ctx.store.save_turn(conversation_id, original, _reply, route, intent)
        touch_state(intent)
        return

    # ---- 意图未命中：先判安全，再决定闲聊还是继续检索 ---------------------
    low_conf = decision.need_escalate
    if low_conf:
        gcode, gfrag = router_guard.check(message)
        if gcode:
            reply = router_guard.reply_for(gcode, say)
            mark("安全判定", gcode)
            yield _sse("trace", {"step": f"安全判定：{gcode}（{gfrag}）→ 固定提醒",
                                 "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": reply})
            yield _sse("done", {"route": "X", "intent": f"guard_{gcode}", "trace": trace,
                                "total_ms": trace[-1]["ms"]})
            misslog.record(message, f"guard_{gcode}", "refuse", intent, score, conversation_id)
            ctx.store.save_turn(conversation_id, original, reply, "X", f"guard_{gcode}")
            touch_state(f"guard_{gcode}")
            return
        yield _sse("trace", {"step": "安全判定：未违规 → 先试着通用检索",
                             "ms": trace[-1]["ms"]})

    # ---- 能力缺失：技能存在但外部系统没接 -------------------------------
    # 和"没查到"必须区分：这里是"我懂你要什么，但这项服务没开通"，
    # 答案是「怎么做 + 入口」，不是「抱歉没查到」。
    _skill_now = find_skill(intent)
    if (_skill_now is not None and not _skill_now.available
            and intent not in ("service_reserve", "service_invoice", "activity_coupon",
                                "after_sale_return", "service_navigate", "member_balance",
                                "parking_reserve")):
        reply = (f"{_skill_now.description.split('：')[0]}这项服务我这边暂时还开不了，"
                 f"需要到北京时尚购物中心 App 里操作，我先给您留个入口。")
        yield _flow("domains.capability_check", f"skill={_skill_now.name}",
                    "available=False → 能力缺失分支")
        yield _sse("trace", {"step": f"能力检查：{_skill_now.name} 未接入 → 说明边界 + 给入口",
                             "ms": trace[-1]["ms"]})
        yield _sse("action", action("contact", "联系服务台", intent))
        yield _sse("delta", {"text": reply})
        yield _sse("done", {"route": "X", "intent": intent, "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, reply, "X", intent)
        touch_state(intent)
        return

    # ---- 会员余额：直接查本人数据，未登录则引导登录 ----------------------
    if intent == "member_balance":
        from app.domains import DomainRequest

        res_mb = REGISTRY.execute(ctx, DomainRequest(
            intent=intent, query=message, original=original, conversation_id=conversation_id,
            slots={}, state=state, member=member, vec=vec, route="X"), _cap_env)
        for step in res_mb.trace:
            mark(step)
            yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
        yield _flow("capabilities.execute", f"intent={intent}",
                    f"status={res_mb.status} 已登录={bool(member)}")
        for act in res_mb.actions:
            yield _sse("action", act)
        yield _sse("delta", {"text": res_mb.reply})
        yield _sse("done", {"route": "X", "intent": intent, "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, res_mb.reply, "X", intent)
        touch_state(intent)
        return

    # ---- 会员个性化：结合本人等级算升级进度 --------------------------------
    # 问「帮我算一下我这边 / 我的等级怎么才能往上走」是个人账户计算诉求，不能只回通用升级门槛 FAQ。
    if intent == "member_info" and re.search(
            r"帮我算|我这边|我的(?:等级|卡级|积分|会员)|我的.{0,4}(?:等级|卡级)|还差|进度|怎么才能往|怎么升|升到|冲.{0,2}卡|累计消费",
            original or ""):
        _levels = [("积分卡", 0), ("银卡", 2000), ("金卡", 8000), ("白金卡", 30000), ("黑金卡", 100000)]
        m = member or {}
        if m.get("id") or m.get("member_id"):
            lv = m.get("level") or "积分卡"
            pts = m.get("points") or 0
            names = [x[0] for x in _levels]
            if lv == "黑金卡":
                _mp_reply = (f"您现在是黑金卡（最高等级），已经到顶啦，不用再升级。当前积分 {pts} 分，"
                             "积分可在结算时抵扣，100 时尚星抵 1 元。")
            else:
                idx = names.index(lv) if lv in names else 0
                next_lv, need_spend = _levels[min(idx + 1, len(_levels) - 1)]
                _mp_reply = (f"您现在是{lv}，当前积分 {pts} 分。升级到{next_lv}需要累计消费满 {need_spend:,} 元。"
                             f"目前会员账户里只同步了您的卡级和积分，没有记录累计消费金额，所以我暂时算不出还差多少。"
                             "您可以在会员中心查看累计消费金额后告诉我，我马上帮您算距下一级还差多少；"
                             "另外提醒您，达到门槛后等级即时生效。")
            _mp_actions = []
        else:
            _mp_reply = ("查您的当前等级和升级进度需要先登录会员账号（请在右上角选择会员身份登录），我才能看到您的卡级和积分。"
                         "升级按累计消费算：满 2000 元升银卡、8000 元金卡、3 万元白金卡、10 万元黑金卡。"
                         "登录后我帮您看当前卡级；您也可以把累计消费金额告诉我，我直接帮您算距下一级还差多少。")
            _mp_actions = [action("login", "登录会员", intent)] if action else []
        mark("会员等级进度（确定性）", "个人会员计算诉求")
        yield _flow("domains.member.handle_progress", original, "prompt=member_info 个性化计算 → 确定性答复")
        yield _sse("trace", {"step": "会员权益域：识别为个人等级进度计算（不再只回通用升级门槛）",
                             "ms": trace[-1]["ms"]})
        for _a in _mp_actions:
            yield _sse("action", _a)
        yield _sse("delta", {"text": _mp_reply})
        yield _sse("done", {"route": "C", "intent": intent, "trace": trace,
                            "total_ms": trace[-1]["ms"], "source": "member_progress"})
        ctx.store.save_turn(conversation_id, original, _mp_reply, "C", intent)
        touch_state(intent)
        return

    # ---- 表单型服务：预约 / 开票 -----------------------------------------
    # 出口三选一：追问门店 → 出表单 → 说明这家不支持（给电话/到店）
    if intent in ("service_reserve", "service_invoice", "activity_coupon",
                 "after_sale_return", "service_navigate", "parking_reserve"):
        from app.domains import DomainRequest

        # 表单/强门店依赖能力统一经 Registry；门店识别由 service_form adapter 在能力内完成
        res_sf = REGISTRY.execute(ctx, DomainRequest(
            intent=intent, query=message, original=original, conversation_id=conversation_id,
            slots={}, state=state, member=member, vec=vec, route="X"), _cap_env)
        for step in res_sf.trace:
            mark(step)
            yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
        yield _flow("capabilities.execute",
                    f"intent={intent} mode=form",
                    f"status={res_sf.status} form={'有' if res_sf.form else '无'} actions={len(res_sf.actions or [])}")
        if res_sf.form:
            yield _sse("form", res_sf.form)
        for act in res_sf.actions:
            yield _sse("action", act)
        yield _sse("delta", {"text": res_sf.reply})
        yield _sse("done", {"route": "X", "intent": intent, "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, res_sf.reply, "X", intent)
        touch_state(intent)
        return

    slots = extract_slots(message)
    # 会员等级槽位：账户卡级优先；未登录时保留用户自述等级（仅作参考，不当作已核实身份）
    stated_level = slots.get("member_level")
    if member and member.get("level"):
        slots["member_level"] = member["level"]
        level_source = "会员身份"
    elif stated_level:
        level_source = "用户提及"
    else:
        slots["member_level"] = "游客"
        level_source = "未登录默认"
    # 槽位继承放在分类之后：只有“像追问 + 同意图”才沿用上一轮的楼层/业态
    inherited_slots, inherit_notes = memory.inherit_slots(message, state, intent)
    if inherit_notes:
        yield _sse("trace", {"step": "；".join(inherit_notes),
                             "ms": round((time.perf_counter() - t0) * 1000, 1)})
    for k, v in inherited_slots.items():
        slots.setdefault(k, v)

    # 游客通过「绑定车牌」输入框绑定的车牌只存在本次会话 state 中，这里带进槽位供查费使用
    if not member and state.get("bound_plate"):
        slots.setdefault("plate", str(state["bound_plate"]))

    # 品类识别：用库里真实出现过的业态词匹配，比手工词表全
    # （手工表里没有「自助餐」，只能匹配到泛化的「餐饮」）
    try:
        vocab = ctx.store.category_vocab()
    except Exception:
        vocab = []
    hit_cat = next((v for v in vocab if len(v) >= 2 and v in message), None)
    if hit_cat and len(hit_cat) > len(slots.get("category") or ""):
        slots["category"] = hit_cat        # 更具体的词覆盖泛化词
        yield _sse("trace", {"step": f"品类识别：{hit_cat}",
                             "ms": round((time.perf_counter() - t0) * 1000, 1)})
    # 按要求车牌不做脱敏：槽位、流程回放与轨迹都展示完整车牌
    yield _flow("extract_slots", message, slots)
    mark("槽位抽取", str(slots))
    yield _sse("trace", {"step": f"槽位：{slots or '无'}", "ms": trace[-1]["ms"]})
    yield _sse("trace", {"step": f"会员等级槽位：{slots['member_level']}（{level_source}）",
                         "ms": round((time.perf_counter() - t0) * 1000, 1),
                         "note": ("用户自述未登录，仅按该等级展示参考权益"
                                  if (level_source == "用户提及") else "")})

    # ---- ReAct 试点：仅复杂多意图/多约束/模糊语义的找店、找餐厅进入 ----------
    _react_decision = False
    _react_reason = ""
    try:
        _react_decision, _react_reason = react_runtime.should_route(ctx.cfg, decision, slots, original)
    except Exception:
        _react_decision, _react_reason = False, ""
    if _react_decision:
        try:
            _react = await react_runtime.run(
                ctx.cfg, ctx, llm, question=original, decision=decision, slots=slots,
                conversation_id=conversation_id, original=original, member=member)
        except Exception as _exc:
            _react = {"status": "fallback", "error": f"{type(_exc).__name__}: {_exc}", "trace_steps": []}
        # 无论完成/澄清/失败回退，Planner 每一步都单独展示并计入 LLM 用量
        for _rs in (_react.get("trace_steps") or []):
            _act = _rs.get("action") or "planner"
            _obs = _rs.get("observation") or {}
            _summary = ""
            if "items" in _obs:
                _summary = f"返回 {_obs.get('count', len(_obs.get('items') or []))} 家候选"
            elif "detail" in _obs:
                _summary = "取回门店详情/原文证据"
            elif _obs.get("error"):
                _summary = f"未执行/失败：{_obs.get('error')}"
            elif _rs.get("action") == "finish":
                _summary = "结束推理，选定 " + "、".join(_obs.get("selected_store_codes") or []) 
            elif _rs.get("action") == "clarify":
                _summary = "需要向用户澄清"
            _step_note = "；".join(x for x in [(_rs.get("reason") or "")[:180], _summary] if x)
            yield _sse("trace", {
                "step": f"ReAct 第{_rs.get('step')}步 · {_act}",
                "note": _step_note, "ms": trace[-1]["ms"], "llm": _rs.get("llm")})
        _rstatus = _react.get("status")
        if _rstatus == "clarify":
            _q = str(_react.get("question") or "可以再补充一下具体需求吗？")
            mark("ReAct澄清", _react_reason)
            yield _sse("trace", {"step": "ReAct 结束：信息不足，向用户追问", "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": _q})
            _state = dict(state)
            _state["turn_count"] = int(_state.get("turn_count") or 0) + 1
            _state["last_intent"] = intent
            _state["last_topic"] = original
            try:
                ctx.store.save_state(conversation_id, _state)
            except Exception:
                pass
            yield _sse("done", {"route": route, "intent": intent, "trace": trace, "total_ms": trace[-1]["ms"],
                                "react": {"status": "clarify", "steps": _react.get("steps", 0),
                                          "tool_calls": _react.get("tool_calls", 0), "run_id": _react.get("run_id")}})
            ctx.store.save_turn(conversation_id, original, _q, route, intent)
            return
        if _rstatus != "finished":
            # 失败/超步数/超预算：原确定性流水线继续兜底；已发生的 Planner token 仍保留在 trace/累计里
            yield _sse("trace", {"step": "ReAct 试点回退 → 继续确定性流水线",
                                 "note": (_react.get("error") or "未完成")[:180], "ms": trace[-1]["ms"]})
        else:
            _groups = list(_react.get("groups") or [])
            _pg = _groups[0]
            _pcode = _pg["intent"]
            _pcards = list(_pg["cards"])
            _rcands = [{"intent": _g["intent"], "name": NAME_OF.get(_g["intent"], _g["intent"]),
                        "source": "rule", "cards": list(_g["cards"]), "evidence": []} for _g in _groups[1:]]
            _rplan = await output_planner.compose_reply(
                llm, original, NAME_OF.get(_pcode, _pcode), _pcode,
                _react.get("draft_answer") or "", _pcards, _rcands, primary_locked=False)
            _rblocks = list(_rplan.get("blocks") or [])
            _rnt = sum(1 for b in _rblocks if b.get("type") == "text")
            _rnc = sum(len(b.get("cards") or []) for b in _rblocks if b.get("type") == "cards")
            mark("ReAct回复编排", f"{_rnt} 段正文 + {_rnc} 张卡片")
            yield _sse("trace", {
                "step": f"ReAct 回复编排：{_rnt} 段正文 + {_rnc} 张卡片（卡片嵌入对应段落）",
                "note": (_rplan.get("reason") or "")[:200], "ms": trace[-1]["ms"], "llm": _rplan.get("llm")})
            _rtexts: list[str] = []
            for _b in _rblocks:
                if _b.get("type") == "text" and _b.get("text"):
                    _rtexts.append(_b["text"])
                    yield _sse("delta", {"text": _b["text"]})
                elif _b.get("type") == "cards" and _b.get("cards"):
                    _remember_cards(_b["cards"])
                    yield _sse("cards", {"cards": _b["cards"]})
            _ranswer = "\n\n".join(_rtexts) or (_react.get("draft_answer") or "")
            _selected = list(_react.get("selected_store_codes") or [])
            try:
                ctx.store.save_turn(conversation_id, original, _ranswer, route, intent)
            except Exception:
                pass
            try:
                _st = dict(state)
                _st["turn_count"] = int(_st.get("turn_count") or 0) + 1
                _st["last_intent"] = intent
                _st["last_topic"] = original
                if slots.get("floor") is not None:
                    _st["last_floor"] = slots["floor"]
                if slots.get("category"):
                    _st["last_category"] = slots["category"]
                _st["last_need"] = slots.get("need") or ""
                _st["last_max_price"] = slots.get("max_price")
                _st["last_amenities"] = list(slots.get("amenities") or [])
                _sel_names = [c.get("name") for _b in _rblocks if _b.get("type") == "cards" for c in (_b.get("cards") or []) if isinstance(c, dict) and c.get("name")]
                if _sel_names:
                    _st["last_stores"] = _sel_names[:5]
                ctx.store.save_state(conversation_id, _st)
            except Exception:
                pass
            _rdone = {"route": route, "intent": intent, "trace": trace, "total_ms": trace[-1]["ms"],
                      "react": {"status": "finished", "steps": _react.get("steps", 0),
                                "tool_calls": _react.get("tool_calls", 0), "run_id": _react.get("run_id"),
                                "selected_store_codes": _selected},
                      "multi_intent": {"form": "blocks", "used": list(_rplan.get("use") or []),
                                       "reason": _rplan.get("reason") or ""}}
            yield _sse("done", _rdone)
            return

    # ---- 多品牌会员权益对比（超出原文档范围，见变更申请）------------------
    if re.search(r"对比|比较|区别|差异|哪个更|哪家好", message):
        cmp_codes = ctx.store.match_store_names(message)
        if len(cmp_codes) >= 2:
            mark("权益对比", f"{len(cmp_codes)} 个品牌")
            yield _sse("trace", {"step": f"识别到多品牌对比：{len(cmp_codes)} 个品牌",
                                 "ms": trace[-1]["ms"]})
            try:
                rows = ctx.store.brand_benefits(cmp_codes)
            except Exception:
                rows = []
            infos = ctx.store.stores_by_code(cmp_codes)
            names = [infos[c].name if c in infos else c for c in cmp_codes]

            by_store: dict[str, list[dict]] = {}
            for r in rows:
                by_store.setdefault(r["store_code"], []).append(r)
            lines = []
            missing = []
            for code, name in zip(cmp_codes, names):
                items = by_store.get(code) or []
                if not items:
                    missing.append(name)
                    continue
                lines.append(f"{name}：")
                for it in items:
                    lines.append(f"  - {it['benefit_type']}（{it['tier']}）：{it['value_text']}")
            context = "【品牌会员权益】\n" + "\n".join(lines) if lines else "（无数据）"
            if missing:
                context += f"\n（以下品牌暂无权益数据：{'、'.join(missing)}）"

            yield _sse("action", action("member", "查看会员权益", "member_info"))
            seed = context
            answer = ""
            compare_error = ""
            with capture_llm() as compare_calls:
                try:
                    async for delta in llm.astream(
                        prompt=f"{context}\n\n【用户问题】\n{message}",
                        seed=seed,
                        max_tokens=2000,
                        system=("你是商场会员权益顾问。根据资料逐个品牌对比会员权益，"
                                "每个品牌列 2-3 条要点后再给一句总结。"
                                "只用资料里的信息，不要编造；资料缺失的品牌要明确说明。"
                                "输出纯文本，不要使用 Markdown 标记（如 ** 加粗）。"),
                    ):
                        answer += delta
                        yield _sse("delta", {"text": delta})
                except Exception as exc:
                    compare_error = type(exc).__name__
            llm_meta = summarize_calls(compare_calls)
            yield _sse("trace", {"step": ("权益对比 · 大模型生成" if not compare_error
                                                else f"对比生成失败：{compare_error}"),
                                 "ms": round((time.perf_counter() - t0) * 1000, 1),
                                 "llm": llm_meta})
            if not answer.strip():
                # 模型没吐内容（网关偶发空流）→ 至少把权益原文给用户，不能空着
                yield _sse("trace", {"step": "对比生成返回空，回退权益原文",
                                     "ms": trace[-1]["ms"]})
                answer = context
                yield _sse("delta", {"text": context})

            yield _sse("done", {"route": "C", "intent": "compare_benefit", "trace": trace,
                                "total_ms": trace[-1]["ms"]})
            ctx.store.save_turn(conversation_id, original, answer, "C", "compare_benefit")
            touch_state("compare_benefit", names)
            return

    # ---- 逛场攻略：问候 → 时间流程图（卡片嵌入）→ 权益优惠 → 三项服务 → 偏好追问 ----
    if visit_guide.is_guide_query(message) or re.search(
            r"规划.*(路线|行程|逛|安排)|半天.*逛|下午.*逛|逛.*路线", message):
        facts = visit_guide.collect(ctx, message, member, slots)
        plan = facts.get("plan") or []
        answer = visit_guide.render(facts)       # 纯文本版：落库历史与兜底
        yield _flow("visit_guide.collect", message,
                    f"会员等级={facts['level']}({facts['level_source']}) "
                    f"偏好={facts['prefs']} 时长={facts['hours_wanted']}h "
                    f"动线={len(plan)} 站 活动={len(facts['activities'])}")

        mark("逛场攻略", f"会员等级={facts['level']}，动线 {len(plan)} 站")
        yield _sse("trace", {
            "step": (f"逛场攻略：{facts['level']} · {facts['now']['period']} · "
                     f"{facts['hours_wanted']:g} 小时 · {len(plan)} 站 · "
                     f"{facts['start_at']}—{facts['end_at']}"),
            "ms": trace[-1]["ms"],
            "note": (f"偏好来源：{facts['prefs_source']}；"
                     + "；".join(facts["prefs"])
                     + (f"；{facts['level_note']}" if facts.get("level_note") else ""))})
        yield _sse("trace", {
            "step": "话术生成：按「问候开场 → 时间线 → 权益优惠 → 3 项服务 → 偏好追问」流式输出",
            "ms": round((time.perf_counter() - t0) * 1000, 1),
            "note": "店铺卡片以时间线节点形式嵌入文案；不调用大模型，资料与结构可控"})
        mark("路线话术流式输出")
        # 文字 delta 与嵌入组件 rich 按顺序交替发出：前端收到即渲染，不再先弹卡片
        for item in visit_guide.iter_response(facts):
            yield _sse(item["event"], item["data"])
            await asyncio.sleep(0.012 if item["event"] == "delta" else 0.03)
        yield _flow("visit_guide.stream", f"plan={len(plan)} member_level={facts['level']}",
                    f"answer_chars={len(answer)} rich=时间线+权益+服务")
        mark("逛场攻略输出完成", f"文本 {len(answer)} 字")
        yield _sse("done", {"route": "B", "intent": "visit_plan", "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, answer, "B", "visit_plan")
        touch_state("visit_plan", [s.name for s in plan])
        return

    # ---- 多意图：先对所有候选意图并行检索/执行，不在检索层丢弃语义近邻 ------
    # 注意：这里只准备候选资料，绝不直接拼到最终回答；是否采用、采用什么输出形式，
    # 统一由输出环节的 LLM 规划器（output_planner）决定。
    _results: list = []
    _multi_candidates: list[dict] = []
    _secs = dispatch.candidates(decision)
    if _secs:
        try:
            _results = dispatch.run(ctx, message, slots, vec, decision,
                                    say, action, fill, _cards_from_chunks, member=member)
        except Exception:
            _results = []
        _multi_candidates = _build_multi_candidates(_results, decision)
        for icode, _res in _results:
            mark("多意图候选", icode)
            _src = _intent_source(decision, icode)
            _src_cn = "语义近邻" if _src == "semantic" else ("规则命中" if _src == "rule" else ("子句独立判定" if _src == "clause" else _src))
            _cnt = len(getattr(_res, "cards", None) or [])
            yield _sse("trace", {
                "step": f"多意图候选检索：{NAME_OF.get(icode, icode)}",
                "note": f"{_src_cn} · 候选资料{(' ' + str(_cnt) + ' 张卡片') if _cnt else '已取回'}，交由输出规划判断是否采用",
                "ms": trace[-1]["ms"]})

    # ---- 缴费支付：停车缴费闭环（A 事务，专用分支，先于通用 A 链路）---------
    if intent == "payment_pay":
        from app.domains import DomainRequest

        res_pay = REGISTRY.execute(ctx, DomainRequest(
            intent=intent, query=message, original=original, conversation_id=conversation_id,
            slots=slots, state=state, member=member, vec=vec, route="A"), _cap_env)
        for step in res_pay.trace:
            mark(step)
            yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
        yield _flow("capabilities.execute", f"intent={intent} 已登录={bool(member)}",
                    f"status={res_pay.status}")
        for act in res_pay.actions:
            yield _sse("action", act)
        yield _sse("delta", {"text": res_pay.reply})
        if res_pay.cards:
            _remember_cards(res_pay.cards)
            yield _sse("cards", {"cards": res_pay.cards})
        yield _sse("done", {"route": "A", "intent": intent, "trace": trace,
                            "total_ms": trace[-1]["ms"]})
        ctx.store.save_turn(conversation_id, original, res_pay.reply, "A", intent)
        touch_state(intent, res_pay.store_names)
        return

    # ---- A 链路：业务事务，不经过大模型（已迁到 domains/parking）---------
    if route == "A":
        from app.domains import DomainRequest

        res = REGISTRY.execute(ctx, DomainRequest(
            intent=intent, query=message, original=original, conversation_id=conversation_id,
            slots=slots, state=state, member=member, vec=vec, route="A"), _cap_env)
        yield _flow("capabilities.execute", f"intent={intent} mode=deterministic route=A",
                    f"status={res.status} actions={len(res.actions or [])} cards={len(res.cards or [])}")
        for step in res.trace:
            mark(step)
            yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
        # ---- 输出环节：确定的业务主回答保持原样；编排 LLM 只补充其它需求的正文/卡片 ----
        _primary_cards = list(res.cards or [])
        _plan = None
        if _multi_candidates:
            _plan = await output_planner.compose_reply(
                llm, original, NAME_OF.get(intent, intent), intent,
                res.reply, _primary_cards, _multi_candidates, primary_locked=True)
            _pb = list(_plan.get("blocks") or [])
            _nt = sum(1 for b in _pb if b.get("type") == "text")
            _nc = sum(len(b.get("cards") or []) for b in _pb if b.get("type") == "cards")
            mark("多意图回复编排", f"{_nt} 段补充正文 + {_nc} 张卡片")
            yield _sse("trace", {
                "step": f"多意图回复编排：{_nt} 段补充正文 + {_nc} 张卡片（卡片嵌入对应段落）",
                "note": (("采用 " + "、".join(_plan.get("use") or []) + "；") if _plan.get("use") else "仅保留主回答；")
                        + (_plan.get("reason") or ""),
                "ms": trace[-1]["ms"], "llm": _plan.get("llm")})
        _sel = _selected_multi(_results, _plan)
        _, _sec_actions, _ = dispatch.merge(_sel) if _sel else ([], [], "")
        for act in res.actions:
            yield _sse("action", act)
        for act in _sec_actions:
            yield _sse("action", act)
        # 1) 确定性业务主回答（金额/车牌/权益不改写） + 主卡片
        _reply = res.reply
        yield _sse("delta", {"text": res.reply})
        if _primary_cards:
            _remember_cards(_primary_cards)
            yield _sse("cards", {"cards": _primary_cards})
        # 2) 编排后的其他需求：自然语言引导段 → 对应卡片组 → 下一段…
        for _b in list((_plan or {}).get("blocks") or []):
            if _b.get("type") == "text" and _b.get("text"):
                _reply = _reply.rstrip() + "\n\n" + _b["text"]
                yield _sse("delta", {"text": _b["text"]})
            elif _b.get("type") == "cards" and _b.get("cards"):
                _remember_cards(_b["cards"])
                yield _sse("cards", {"cards": _b["cards"]})
        _done = {"route": "A", "intent": intent, "trace": trace,
                 "total_ms": trace[-1]["ms"]}
        if _plan:
            _done["multi_intent"] = _multi_done_info(_plan)
        yield _sse("done", _done)
        ctx.store.save_turn(conversation_id, message, _reply, "A", intent)
        touch_state(intent, res.store_names)
        return

    # ---- B / C：两路召回（实现见 retrieval.py）---------------------------
    floor = slots.get("floor") if route == "B" else None
    fused, notes, kw, best_vec = retrieval.search(
        ctx, _search_message, intent, route, slots, vec, ctx.cfg.recall_k
    )
    yield _flow("retrieval.search",
                f"intent={intent} route={route} slots={slots}",
                f"召回={len(fused)} 关键词={len(kw)} 最高向量={best_vec:.3f}")
    for note in notes:
        mark("检索", note)
        yield _sse("trace", {"step": note, "ms": trace[-1]["ms"]})

    # ---- 实体直连：用户点名了某家店，就只给它出卡片 -----------------------
    # 注意：即使关键词那一路没命中、向量分很低，实体命中也要生效——
    # 用户明确说了店名，这就是最强证据，不需要再看语义分。
    entity_codes = ctx.store.match_store_names(message)
    # 店名是子串关系时只保留最长的：问「爱慕先生」不该命中「爱慕」
    if len(entity_codes) > 1:
        try:
            infos = ctx.store.stores_by_code(entity_codes)
            names = {c: (getattr(infos.get(c), "name", "") or "") for c in entity_codes}
            entity_codes = [
                c for c in entity_codes
                if not any(n and names[c] and names[c] != n and names[c] in n
                           for n in names.values())
            ]
        except Exception:
            pass
    entity_locked = False
    if entity_codes:
        locked: list[tuple] = []
        # 点名了店铺就不再受当前链路的 kinds 限制——
        # 否则问「X 几点关门」（C 链路只查 faq）会查不到这家店的任何内容。
        entity_kinds = ["basic", "profile", "dish", "activity", "facility"]
        for code in entity_codes:
            locked.extend(
                ctx.store.chunks_by_store(
                    ctx.cfg.project_code, code, entity_kinds, ["online"], 10
                )
            )
        if not locked:
            locked = [(c, s) for c, s in fused if c.store_code in entity_codes]
        if locked:
            fused = locked
            entity_locked = True
            mark("实体直连", ",".join(entity_codes))
            yield _sse("trace", {"step": f"实体直连：锁定 {', '.join(entity_codes)}",
                                 "ms": trace[-1]["ms"]})
        else:
            # 点名了某家店，但这家店没有任何可检索内容。
            # 区分两种情况：店铺已闭店 / 店铺在但还没写内容。
            closed_codes = [
                c for c in entity_codes
                if ctx.store.store_status(c) == 0
            ]
            if closed_codes:
                names = [
                    ctx.store.stores_by_code([c]).get(c).name
                    if ctx.store.stores_by_code([c]).get(c) else c
                    for c in closed_codes
                ]
                reply = say("store_closed", "「{stores}」现在显示是闭店状态。如果您想再确认一下，可以拨打服务台 {phone}。", stores="、".join(names))
                mark("实体命中但已闭店", ",".join(closed_codes))
                yield _sse("trace", {"step": "实体命中，但该店铺已闭店 → 告知闭店",
                                     "ms": trace[-1]["ms"]})
            else:
                reply = say("store_empty", "这家店目前还没录入详细内容，可能是刚开业。您可以拨打服务台 {phone} 问问。")
                mark("实体命中但无内容", "未录内容")
                yield _sse("trace", {"step": "实体命中，但该店暂无内容 → 兜底",
                                     "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": reply})
            yield _sse("done", {"route": route, "intent": intent, "trace": trace,
                                "total_ms": trace[-1]["ms"]})
            ctx.store.save_turn(conversation_id, message, reply, route, intent)
            touch_state(intent)
            return
    elif intent in NAME_INTENTS and kw:
        # 名称类查询（找店铺/找设施）走精确匹配，不让语义噪声混进来
        fused = kw
        mark("名称类查询", "只用关键词命中")
        yield _sse("trace", {"step": "名称类查询：只采用关键词精确命中",
                             "ms": trace[-1]["ms"]})

    mark("RRF 融合", f"{len(fused)} 条")
    yield _sse("trace", {"step": f"结果合并 → {len(fused)} 条", "ms": trace[-1]["ms"]})

    # ---- 相关性闸门：证据不够就不要硬答（防幻觉）--------------------------
    # 实体命中时不走闸门：店名是硬证据。
    gated = False
    if fused and not entity_locked and not (
        bool(kw) or best_vec >= ctx.cfg.relevance_threshold
    ):
        gated = True
        mark("相关性闸门", f"最高 {best_vec:.2f} < {ctx.cfg.relevance_threshold}")
        yield _sse("trace", {"step": f"相关性闸门拦截：最高相似度 {best_vec:.2f} 低于阈值",
                             "ms": trace[-1]["ms"]})
        fused = []

    # ---- 结构化兜底：用户给了明确条件（楼层），就不该因为语义分低而查不到 ----
    if not fused and route == "B" and floor is not None:
        structured = ctx.store.metadata_search(
            ctx.cfg.project_code, floor, retrieval.kinds_for(intent, route), ["online"], 10
        )
        if structured:
            fused = rrf_fuse([structured])
            gated = False
            mark("结构化兜底", f"按 {floor} 楼直取 {len(fused)} 条")
            yield _sse("trace", {"step": f"结构化兜底：按 {floor} 楼直接取 {len(fused)} 条",
                                 "ms": trace[-1]["ms"]})

    # ---- 空结果兜底 -----------------------------------------------------
    if not fused:
        # 只有「条件太严」才放宽；「压根没证据」不许放宽，否则就是硬答
        if not gated:
            relaxed = ctx.store.vector_search(
                ctx.cfg.project_code, vec, None, retrieval.kinds_for(intent, route), ["online"], 10
            )
            if relaxed:
                fused = rrf_fuse([relaxed])
                yield _sse("trace", {"step": "放宽楼层条件后补召回",
                                     "ms": trace[-1]["ms"]})
        if not fused:
            # 判"该闲聊"还是"该说没查到"：
            #   低置信 → 闲聊
            #   问题里没有任何商场线索（无楼层/品类/店名/关键词）且检索为空 → 闲聊
            #   有线索（问 3 楼某店）只是没查到 → 给电话兜底
            no_clue = not slots and not entity_codes and not kw
            if low_conf or no_clue:
                # 未命中意图 + 通用检索也没结果 → 闲聊收尾，而不是"没查到+电话"
                with capture_llm() as chitchat_calls:
                    reply = await router_chitchat.reply(llm, message, ctx.mall.get("name", ""))
                chitchat_meta = summarize_calls(chitchat_calls)
                mark("闲聊兜底")
                yield _sse("trace", {"step": "未命中意图且检索为空 → 闲聊收尾",
                                     "ms": trace[-1]["ms"], "llm": chitchat_meta})
                yield _sse("delta", {"text": reply})
                yield _sse("done", {"route": "X", "intent": "chitchat", "trace": trace,
                                    "total_ms": trace[-1]["ms"]})
                misslog.record(message, "out_of_domain", "chitchat", intent, score, conversation_id)
                ctx.store.save_turn(conversation_id, original, reply, "X", "chitchat")
                touch_state("chitchat")
                return
            reply = say("fallback", "抱歉，这个我没查到。您可以拨打{mall_name}服务台电话 {phone} 咨询。")
            yield _sse("trace", {"step": "无可靠结果 → 兜底话术 + 服务电话",
                                 "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": reply})
            yield _sse("done", {"route": route, "intent": intent, "trace": trace,
                                "total_ms": trace[-1]["ms"]})
            ctx.store.save_turn(conversation_id, message, reply, route, intent)
            touch_state(intent)
            return

    # ---- B：先流式输出文案，再把卡片嵌进同一条消息（不再抢先弹卡片）--------
    cards: list = []
    payload: list = []
    deferred_cards: list = []
    no_llm = False
    if route == "B":
        skill = find_skill(intent)
        skill_used = skill          # 域内实际执行的子技能（决定是否使用 LLM）
        res_b = None
        _b_cap = REGISTRY.get(intent)
        if _b_cap and _b_cap.executable and _b_cap.available:
            from app.domains import DomainRequest, store as store_domain

            req_b = DomainRequest(intent=intent, query=message, original=original,
                                  conversation_id=conversation_id, slots=slots,
                                  state=state, member=member, vec=vec, route=route,
                                  precomputed_fused=fused)
            if _b_cap.domain == "store":
                # find_store/find_dining 只是入口意图：域内还细分 brand/category/recommend，
                # 真正决定是否允许 LLM 润色的是该子技能；执行统一走 Capability Registry。
                skill_used = store_domain.skill_of(store_domain.sub_intent(req_b))
            res_b = REGISTRY.execute(ctx, req_b, _cap_env)
        if res_b is not None:
            yield _flow("capabilities.execute",
                        f"intent={intent} mode={getattr(_b_cap, 'mode', '')}",
                        f"status={res_b.status} cards={len(res_b.cards or [])}")
            for step in res_b.trace:
                mark(step)
                yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
            if res_b.status != "ok":
                yield _sse("delta", {"text": res_b.reply})
                yield _sse("done", {"route": route, "intent": intent, "trace": trace,
                                    "total_ms": trace[-1]["ms"]})
                ctx.store.save_turn(conversation_id, original, res_b.reply, route, intent)
                touch_state(intent)
                return
            payload = list(res_b.cards or [])
            mark("卡片组装")
            yield _sse("trace", {"step": f"卡片组装 {len(payload)} 张（嵌在文案流里输出）",
                                 "ms": trace[-1]["ms"]})
            _remember_cards(payload)
            context, seed = res_b.context, res_b.seed
            cards = res_b.store_names      # 只用于写回会话状态
            # 实际执行的子技能声明不用大模型时才走模板；推荐类子技能允许 LLM 组织文案
            no_llm = not skill_used.use_llm
        else:
            cards = _cards_from_chunks(ctx, fused, limit=5)
            payload = [c.__dict__ for c in cards]
            mark("卡片组装")
            yield _sse("trace", {"step": f"卡片组装 {len(cards)} 张（嵌在文案流里输出）",
                                 "ms": trace[-1]["ms"]})
            _remember_cards(payload)
            context = "\n".join(
                f"【门店：{c.name}｜{c.category or '未分类'}｜{c.floor if c.floor is not None else '楼层未标'}楼｜"
                f"{'人均' + str(c.avg_price) + '元' if c.avg_price else '人均未标'}｜"
                f"{str(c.rating) + '分' if c.rating else '暂无评分'}】{('资料摘录：' + str(c.snippet or '')[:180]) if c.snippet else ''}"
                for c in cards)
            seed = (
                f"为您找到 {len(cards)} 家符合条件的门店："
                + "、".join(c.name for c in cards)
                + "。"
                + (f"其中 {cards[0].name} 在 {cards[0].floor} 楼，值得优先考虑。"
                   if cards and cards[0].floor else "")
            )
    else:
        payload = []
        # C 链路：已迁移到 Registry 的能力统一 execute；尚未迁移的域保留兼容适配
        skill = find_skill(intent)
        res_skill = None
        _c_cap = REGISTRY.get(intent)
        if skill and skill.available:
            from app.domains import DomainRequest

            req_c = DomainRequest(intent=intent, query=message, original=original,
                                  conversation_id=conversation_id, slots=slots,
                                  state=state, member=member, vec=vec, route=route,
                                  precomputed_fused=fused)
            if _c_cap and _c_cap.executable and _c_cap.available:
                res_skill = REGISTRY.execute(ctx, req_c, _cap_env)
            if res_skill is not None:
                yield _flow("capabilities.execute", f"intent={intent}",
                            f"status={res_skill.status} ctx_chars={len(res_skill.context or '')}")
        if res_skill is not None and res_skill.status == "ok":
            context, seed = res_skill.context, res_skill.seed
            for step in res_skill.trace:
                mark(step)
                yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
        elif res_skill is not None:
            # 技能判定无结果：直接回它的兜底话术，不再走向量重搜
            for step in res_skill.trace:
                mark(step)
                yield _sse("trace", {"step": step, "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": res_skill.reply})
            yield _sse("done", {"route": route, "intent": intent, "trace": trace,
                                "total_ms": trace[-1]["ms"]})
            ctx.store.save_turn(conversation_id, original, res_skill.reply, route, intent)
            touch_state(intent)
            return
        else:
            snippets = [fill(c.text) for c, _ in fused[:3]]
            context = "\n".join(snippets)
            seed = snippets[0] if snippets else "抱歉，暂时没有查到相关信息。"

    # ---- 多意图候选不在这里直接并入：等主回答生成后由输出规划 LLM 决定 ----

    # ---- 生成（流式，带历史消息）----------------------------------------
    # 引用溯源：把喂给模型的检索来源摘出来，随答案一起返回给前端
    _KIND_CN = {"basic": "店铺介绍", "profile": "店铺详情", "dish": "菜品",
                "activity": "活动", "facility": "设施", "faq": "问答"}
    _citations: list[dict] = []
    _seen_cit: set = set()
    _cite_codes = {getattr(c, "store_code", None) for c, _ in (fused or [])[:5]}
    _cite_codes.discard(None)
    _cite_names: dict = {}
    if _cite_codes:
        try:
            _infos = ctx.store.stores_by_code(list(_cite_codes)) or {}
            _cite_names = {code: getattr(_infos.get(code), "name", "") or ""
                           for code in _cite_codes}
        except Exception:
            _cite_names = {}
    for _c, _ in (fused or [])[:5]:
        _name = _cite_names.get(getattr(_c, "store_code", None), "") or ""
        _kind = getattr(_c, "kind", "") or ""
        _title = _name or _KIND_CN.get(_kind, _kind or "知识片段")
        if _title in _seen_cit:
            continue
        _seen_cit.add(_title)
        _citations.append({"title": _title, "kind": _kind})

    if no_llm:
        # 技能声明 use_llm=False：主回答用业务确定性模板，不改写金额/店名
        primary_answer = seed
        if route == "B" and payload and not _multi_candidates and _cards_conflict(primary_answer, payload):
            yield _sse("trace", {"step": "答案是否定的，且未提及卡片门店 → 不展示卡片",
                                 "ms": trace[-1]["ms"]})
            payload = []

        # ---- 输出环节：多意图时由编排 LLM 把模板草稿重组为“正文段→卡片组→正文段” ----
        _plan = None
        _sec_actions: list = []
        if _multi_candidates:
            _plan = await output_planner.compose_reply(
                llm, original, NAME_OF.get(intent, intent), intent,
                primary_answer, list(payload or []), _multi_candidates, primary_locked=False)
            _pb = list(_plan.get("blocks") or [])
            _nt = sum(1 for b in _pb if b.get("type") == "text")
            _nc = sum(len(b.get("cards") or []) for b in _pb if b.get("type") == "cards")
            mark("多意图回复编排", f"{_nt} 段正文 + {_nc} 张卡片")
            yield _sse("trace", {
                "step": f"多意图回复编排：{_nt} 段正文 + {_nc} 张卡片（卡片嵌入对应段落）",
                "note": (("采用 " + "、".join(_plan.get("use") or []) + "；") if _plan.get("use") else "仅保留主回答；")
                        + (_plan.get("reason") or ""),
                "ms": trace[-1]["ms"], "llm": _plan.get("llm")})
            _cont_texts: list[str] = []
            for _b in _pb:
                if _b.get("type") == "text" and _b.get("text"):
                    _cont_texts.append(_b["text"])
                    yield _sse("delta", {"text": _b["text"]})
                elif _b.get("type") == "cards" and _b.get("cards"):
                    _remember_cards(_b["cards"])
                    yield _sse("cards", {"cards": _b["cards"]})
            answer = "\n\n".join(_cont_texts) or primary_answer
            _sel = _selected_multi(_results, _plan)
            _, _sec_actions, _ = dispatch.merge(_sel) if _sel else ([], [], "")
            payload = []
            deferred_cards = []
            mark("模板草稿已由 LLM 编排为完整回复")
            yield _sse("trace", {"step": "主意图模板草稿 → LLM 重组为完整自然回复（卡片随对应段落嵌入）",
                                 "ms": trace[-1]["ms"]})
        else:
            answer = primary_answer
            mark("模板输出（技能声明不用大模型）")
            yield _sse("trace", {"step": "技能声明不用大模型 → 输出主回答（无额外补充）",
                                 "ms": trace[-1]["ms"]})
            yield _sse("delta", {"text": answer})
            # 单意图：卡片紧跟文案之后，前端把它嵌进同一条消息里
            if route == "B" and payload:
                yield _sse("cards", {"cards": payload})
            if deferred_cards:
                yield _sse("cards", {"cards": deferred_cards})
        for act in _sec_actions:
            yield _sse("action", act)
        if _citations:
            yield _sse("citations", {"citations": _citations})
        _done = {"route": route, "intent": intent, "trace": trace,
                 "total_ms": trace[-1]["ms"]}
        if _plan:
            _done["multi_intent"] = _multi_done_info(_plan)
        yield _sse("done", _done)
        ctx.store.save_turn(conversation_id, original, answer, route, intent)
        touch_state(intent, cards if isinstance(cards, list) else [])
        return

    mark("开始生成")
    mem_line = generation.member_block(member)
    if mem_line:
        context = mem_line + context
        prof = (member or {}).get("profile") or {}
        step = ("已注入会员信息与用户画像（"
                + (f"画像 v{prof.get('version', 1)}" if prof else "等级/积分/偏好")
                + "）")
        yield _sse("trace", {"step": step,
                             "note": ((prof.get("summary") or "")[:100] if prof else ""),
                             "ms": trace[-1]["ms"]})
    if ctx.cfg.llm_backend != "deepseek":
        yield _sse("trace", {"step": "模板生成（demo 模式）", "ms": trace[-1]["ms"]})

    recent = generation.load_history(ctx, conversation_id)
    if state.get("summary"):
        yield _sse("trace", {"step": f"注入历史：摘要 + 最近 {len(recent)//2} 轮",
                             "ms": trace[-1]["ms"]})

    pieces: list[str] = []
    gen_error = ""
    # 有多意图候选时：本次生成只负责主意图，不对其它候选需求下“没查到”等结论，
    # 避免主回答说“餐饮没查到”而输出规划又补上餐饮卡片，造成自相矛盾。
    _gen_system = None
    try:
        from app.services import prompt_store as _prompt_store
        _base_gen_system = _prompt_store.get_prompt("generation.system", "") or (getattr(llm, "system", "") or "")
    except Exception:
        _base_gen_system = getattr(llm, "system", "") or ""
    if _base_gen_system and ctx.cfg.llm_backend == "deepseek":
        _gen_system = _base_gen_system
    if _multi_candidates:
        _primary_name = NAME_OF.get(intent, intent)
        _gen_system = ((_gen_system or (_base_gen_system)) +
            "\n【多意图分工（本轮必须遵守）】用户这句话包含多个需求。你本次只负责主意图"
            f"「{_primary_name}」，只依据【资料】把主意图回答好；不要评价、不要声称“没查到/没有”"
            "其它需求（例如餐饮、停车等），它们会由输出规划单独补充。主资料只能部分满足时，"
            "先给出最接近的可用选择并如实说明边界，不要编造具体商品或优惠。")
    # B 链路且有多意图候选：主生成先产出“草稿”，不直接流给用户；
    # 随后由回复编排器把正文段落和卡片组交错编排成一条完整回复，再统一输出。
    if intent == "find_dining":
        # 只读本请求 TurnContext.dining，提示词构造由餐饮策略统一负责
        _gen_system = build_dining_directive(getattr(ctx, "dining", None), _gen_system)
    _buffer_primary = (route == "B" and bool(_multi_candidates))
    with capture_llm() as generation_calls:
        async for kind, gen_chunk in generation.stream(
            llm, generation.build_prompt(_search_message, context, user_original=original), seed, history=recent,
            system=_gen_system,
        ):
            if kind == "delta":
                pieces.append(gen_chunk)
                if not _buffer_primary:
                    yield _sse("delta", {"text": gen_chunk})
            else:                               # error：记录并继续，stream 内已降级
                gen_error = str(gen_chunk or "error")
    generation_meta = summarize_calls(generation_calls)
    # 模型用量在调用完成后才拿得到：成功/失败都补一条带 token 的轨迹步骤
    if ctx.cfg.llm_backend == "deepseek" or gen_error:
        if gen_error:
            step_name = f"大模型调用失败，回退模板（{gen_error}）"
            mark("生成失败", gen_error)
        else:
            step_name = "大模型生成完成（草稿，待编排）" if _buffer_primary else "大模型生成完成（流式）"
        note_parts = []
        if generation_meta.get("called"):
            note_parts.append(f"输入 {generation_meta['input_tokens']} / 输出 {generation_meta['output_tokens']} tokens")
            if generation_meta.get("estimated"):
                note_parts.append("用量为估算值")
        elif gen_error:
            note_parts.append("调用未成功，未取得 token 用量")
        yield _sse("trace", {"step": step_name,
                             "ms": round((time.perf_counter() - t0) * 1000, 1),
                             "note": "；".join(note_parts),
                             "llm": generation_meta})

    answer = generation.answer_of(seed, pieces)
    yield _flow("generation.stream",
                f"prompt_chars={len(generation.build_prompt(_search_message, context, user_original=original))}",
                f"answer_chars={len(answer)}")
    # 单意图才用“否定回答撤回卡片”的保守启发式；多意图时主卡片属于主意图已检索结果，
    # 部分否定（如“没有羽绒服专柜，但可以看看这些服饰店”）不能把相关门店卡清空。
    if route == "B" and payload and not _multi_candidates and _cards_conflict(answer, payload):
        yield _sse("trace", {"step": "答案是否定的，且未提及卡片门店 → 不展示卡片",
                             "ms": trace[-1]["ms"]})
        payload = []

    # ---- 输出环节：LLM 把自然语言段落与门店卡片组交错编排成完整回复 ----
    # B 链路：主回答还是“草稿”，由编排器产出完整 blocks（正文→卡片→正文→卡片）；
    # C 链路：主回答已流式展示，编排器只产出其后的补充 blocks（primary_locked=True）。
    _plan = None
    if _multi_candidates:
        if route == "B":
            _plan = await output_planner.compose_reply(
                llm, original, NAME_OF.get(intent, intent), intent,
                answer, list(payload or []), _multi_candidates, primary_locked=False)
        else:
            _plan = await output_planner.compose_reply(
                llm, original, NAME_OF.get(intent, intent), intent,
                answer, [], _multi_candidates, primary_locked=True)
        _blocks = list(_plan.get("blocks") or [])
        _n_text = sum(1 for b in _blocks if b.get("type") == "text")
        _n_card = sum(len(b.get("cards") or []) for b in _blocks if b.get("type") == "cards")
        mark("多意图回复编排", f"{_n_text} 段正文 + {_n_card} 张卡片")
        yield _sse("trace", {
            "step": f"多意图回复编排：{_n_text} 段正文 + {_n_card} 张卡片（卡片嵌入对应段落）",
            "note": (("采用 " + "、".join(_plan.get("use") or []) + "；") if _plan.get("use") else "仅保留主回答；")
                    + (_plan.get("reason") or ""),
            "ms": trace[-1]["ms"], "llm": _plan.get("llm")})
        _cont_texts: list[str] = []
        for _b in _blocks:
            if _b.get("type") == "text":
                _t = _b.get("text") or ""
                if _t:
                    _cont_texts.append(_t)
                    yield _sse("delta", {"text": _t})
            elif _b.get("type") == "cards" and _b.get("cards"):
                _remember_cards(_b["cards"])
                yield _sse("cards", {"cards": _b["cards"]})
        if route == "B":
            # 新建完整回复：丢弃未展示的草稿/原始整包卡片，只保留编排后的正文
            answer = "\n\n".join(_cont_texts) or answer
        elif _cont_texts:
            answer = answer.rstrip() + "\n\n" + "\n\n".join(_cont_texts)
        # 编排后的卡片已按块发出，不再在回答末尾整包堆出；仅保留选中次要意图的动作
        payload = []
        deferred_cards = []
        _sel = _selected_multi(_results, _plan)
        _, _sec_actions, _ = dispatch.merge(_sel) if _sel else ([], [], "")
        for act in _sec_actions:
            yield _sse("action", act)
    else:
        # 单意图普通回复（例如“帮我儿子买件羽绒服”或预算筛选后的唯一门店）：
        # 正文后面跟本意图的卡片；前端会把同一回复的正文与卡片放进同一个气泡。
        if route == "B" and payload:
            yield _sse("cards", {"cards": payload})
        if deferred_cards:
            yield _sse("cards", {"cards": deferred_cards})
    if _citations:
        yield _sse("citations", {"citations": _citations})
    mark("完成")
    _done = {"route": route, "intent": intent, "trace": trace,
             "total_ms": trace[-1]["ms"]}
    if _plan:
        _done["multi_intent"] = _multi_done_info(_plan)
    yield _sse("done", _done)
    ctx.store.save_turn(conversation_id, original, answer, route, intent)
    yield _flow("store.save_turn", f"conv={conversation_id}",
                f"route={route} intent={intent} answer_chars={len(answer)}")

    # ---- 更新会话状态，必要时做滚动摘要压缩 -----------------------------
    try:
        turn = int(state.get("turn_count", 0)) + 1
        state["turn_count"] = turn
        state["last_intent"] = intent
        state["last_topic"] = original
        if slots.get("floor") is not None:
            state["last_floor"] = slots["floor"]
        if slots.get("category"):
            state["last_category"] = slots["category"]
        # 约束更新：本轮已合并继承槽位，所以“本轮值”就是截至当前仍生效的完整约束；
        # 改了楼层/预算就覆盖旧值，没提的（且本轮是追问）已由 inherit_slots 继承。
        state["last_need"] = slots.get("need") or ""
        state["last_max_price"] = slots.get("max_price")
        state["last_amenities"] = list(slots.get("amenities") or [])
        # cards 在不同分支可能是 Chunk 对象、卡片 dict 或店名字符串（领域层 store_names）
        store_names = [
            c if isinstance(c, str) else (c.get("name", "") if isinstance(c, dict) else getattr(c, "name", ""))
            for c in (cards or [])
        ]
        store_names = [x for x in store_names if x]
        if store_names:
            state["last_stores"] = store_names[:5]

        full_history = ctx.store.load_history(conversation_id, days=30, limit=200)
        total_turns = len(full_history) // 2
        if memory.need_compress(state, total_turns):
            dropped, keep = memory.split_for_compress(full_history)
            with capture_llm() as compress_calls:
                new_summary = await memory.compress(llm, state.get("summary", ""), dropped)
            compress_meta = summarize_calls(compress_calls)
            state["summary"] = new_summary
            state["compressed_turns"] = total_turns - len(keep) // 2
            yield _sse("trace", {"step": f"上下文压缩完成：{total_turns} 轮 → 摘要 + 最近 {len(keep)//2} 轮",
                                 "ms": round((time.perf_counter() - t0) * 1000, 1),
                                 "llm": compress_meta})
        ctx.store.save_state(conversation_id, state)
    except Exception as exc:
        yield _sse("trace", {"step": f"会话状态更新失败（不影响回答）：{type(exc).__name__}: {exc}",
                             "ms": round((time.perf_counter() - t0) * 1000, 1)})


async def respond(ctx: Ctx, message: str, conversation_id: str, llm, starter_id: str | None = None):
    """对外主流程包装器：给每条执行轨迹补 llm 元数据，并汇总到 done。

    每个 trace 事件都有 llm:
      {called, model, input_tokens, output_tokens, total_tokens,
       cached_input_tokens, calls, usage_source, estimated}
    未调用 = called False + 零 token；调用了 = 模型名 + 真实 usage（缺失时估算并标记）。
    done 事件延迟到所有收尾步骤（含滚动摘要压缩）完成后发出，保证总账完整。
    """
    # 应用级 Ctx 只含只读依赖；每个请求在这里拿到独立的请求级状态，后续所有下游只接收 request_ctx。
    request_ctx = TurnContext.from_app_ctx(ctx)
    collected: list[dict] = []
    buffered_done: dict | None = None
    # ---- badcase 归因证据采集：本轮 SSE trace / flow / 状态前后快照 ----------
    _trace_log: list[dict] = []
    _flow_log: list[dict] = []
    try:
        _state_before = dict(request_ctx.store.get_state(conversation_id) or {})
    except Exception:
        _state_before = {}
    async for ev in _respond_impl(request_ctx, message, conversation_id, llm, starter_id=starter_id):
        kind = ev.get("event")
        data = ev.get("data")
        if kind == "trace":
            data = dict(data or {})
            meta = data.get("llm") or empty_llm_meta()
            data["llm"] = meta
            try:
                _trace_log.append({"step": str(data.get("step") or "")[:200],
                                   "note": str(data.get("note") or "")[:300],
                                   "ms": data.get("ms"),
                                   "llm": {"called": bool(meta.get("called")),
                                           "model": meta.get("model")}})
            except Exception:
                pass
            if meta.get("called"):
                collected.append(meta)
            yield {"event": "trace", "data": data}
        elif kind == "done":
            buffered_done = dict(data or {})
        elif kind == "flow":
            try:
                _flow_log.append({"fn": str((data or {}).get("fn") or "")[:80],
                                  "arg": str((data or {}).get("arg") or "")[:200],
                                  "ret": str((data or {}).get("ret") or "")[:300]})
            except Exception:
                pass
            yield ev
        else:
            yield ev
    if buffered_done is not None:
        buffered_done["llm"] = merge_llm_meta(collected)
        buffered_done["llm_step_calls"] = len(collected)
        # 落库已完成：把助手消息 id 带回前端，用于给“这一条回复”精确绑定 👍/👎 与 badcase
        _mid = None
        try:
            _last_msg = request_ctx.store.latest_assistant_message(conversation_id)
            if _last_msg and _last_msg.get("id") is not None:
                buffered_done["message_id"] = _last_msg["id"]
                _mid = _last_msg["id"]
        except Exception:
            pass
        yield {"event": "done", "data": buffered_done}
        # 保存本轮执行轨迹（供 badcase 细粒度归因）；任何异常都不影响回答
        if _mid is not None:
            try:
                from app.data import trace_repo
                try:
                    _state_after = dict(request_ctx.store.get_state(conversation_id) or {})
                except Exception:
                    _state_after = {}
                _done_for_log = {k: v for k, v in buffered_done.items() if k != "trace"}
                trace_repo.save_turn_trace(
                    conversation_id=conversation_id,
                    assistant_message_id=_mid,
                    question=message,
                    route=str(buffered_done.get("route") or ""),
                    intent_code=str(buffered_done.get("intent") or ""),
                    trace=_trace_log, flow=_flow_log,
                    state_before=_state_before, state_after=_state_after,
                    done=_done_for_log,
                )
            except Exception:
                pass
