# -*- coding: utf-8 -*-
"""Badcase 日志归因诊断：结合 case 的完整日志证据，定位到具体出错的机制。

诊断阶段（stage）：
    memory     多轮记忆：memory.is_revision（REVISE_HINT / NEGATE_PEOPLE 词表）、
               memory.resolve_query（指代补全 / 追问补全）、memory.inherit_slots（槽位继承）、
               conversation.state 字段（last_topic / last_intent / last_need / last_stores）、
               memory.compress（摘要压缩）
    route      路由：intent_engine.RULES 规则优先级、语义/阈值、llm_intent 兜底、
               query_decompose 子句纠偏、clarify 澄清、capability 能力检查、service_form 分流
    prompt     提示词/生成：generation.system（资料覆盖 / 无依据假设 / 历史约束串扰 / 语气）、
               output.composer 编排、react.planner 规划、quality.judge 质检
    retrieval  检索：召回为空、相关性闸门、排序、实体直连
    knowledge  知识库资料缺失（需要补内容）
    tool       工具 / 外部服务 / LLM 调用失败、ReAct 执行失败
    unknown    证据不足

证据来源：
    message 历史（前面轮次的 role / route / intent_code）、conversation.state、
    turn_trace_log（本轮 SSE trace / flow / 状态前后快照；旧数据可能没有）、
    react_run（ReAct 规划步骤）、intent_miss_log、badcase 中的质检字段。

流程：collect_evidence → rule_diagnose（确定性规则，始终可用）→ 可选 llm_diagnose（复核补充）。
"""

from __future__ import annotations

import json
import re
from datetime import datetime

import psycopg

from app.config import settings
from app.core import memory

# ---------------------------------------------------------------- 证据收集
def _clip(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n - 1] + "…"


def collect_evidence(case: dict) -> dict:
    """从数据库收集该 case 的日志证据。任何查询失败都降级为空，不抛异常。"""
    ev: dict = {"messages": [], "state": {}, "trace": None, "react_runs": [],
                "miss_logs": [], "review_log": None, "state_source": "conversation.state（turn 后）"}
    conv_id = case.get("conversation_id")
    aid = case.get("assistant_message_id")
    if not conv_id or settings.mode != "prod":
        return ev
    try:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                # 对话历史：该助手消息及之前的最近 24 条（按时间正序）
                cur.execute(
                    """SELECT id, role, content, route, intent_code, feedback, created_at
                         FROM message WHERE conversation_id=%s AND id<=%s
                        ORDER BY id DESC LIMIT 24""",
                    [conv_id, int(aid or 0)],
                )
                rows = list(reversed(cur.fetchall()))
                ev["messages"] = [
                    {"id": int(r[0]), "role": r[1], "content": _clip(r[2] or "", 500),
                     "route": r[3] or "", "intent_code": r[4] or "",
                     "feedback": int(r[5] or 0),
                     "created_at": r[6].isoformat() if r[6] else None}
                    for r in rows
                ]
                cur.execute("SELECT state FROM conversation WHERE id=%s", [conv_id])
                st = cur.fetchone()
                ev["state"] = (st[0] or {}) if st and isinstance(st[0], dict) else {}
                cur.execute(
                    """SELECT id, question, status, steps, tool_calls, input_tokens, output_tokens,
                              error, trace, created_at
                         FROM react_run WHERE project_code=%s AND conversation_id=%s
                        ORDER BY id DESC LIMIT 3""",
                    [settings.project_code, str(conv_id)],
                )
                ev["react_runs"] = [
                    {"id": int(r[0]), "question": _clip(r[1] or "", 200), "status": r[2] or "",
                     "steps": int(r[3] or 0), "tool_calls": int(r[4] or 0),
                     "input_tokens": int(r[5] or 0), "output_tokens": int(r[6] or 0),
                     "error": _clip(r[7] or "", 300), "trace": (r[8] or [])[:20],
                     "created_at": r[9].isoformat() if r[9] else None}
                    for r in cur.fetchall()
                ]
                cur.execute(
                    """SELECT question, top_intent, top_score, miss_type, action, created_at
                         FROM intent_miss_log WHERE conversation_id=%s
                        ORDER BY id DESC LIMIT 5""",
                    [str(conv_id)],
                )
                ev["miss_logs"] = [
                    {"question": _clip(r[0] or "", 200), "top_intent": r[1] or "",
                     "top_score": float(r[2] or 0), "miss_type": r[3] or "",
                     "action": r[4] or "", "created_at": r[5].isoformat() if r[5] else None}
                    for r in cur.fetchall()
                ]
                # 该助手消息的自动质检审计记录（即使质检通过没有生成 badcase，也保留在 reply_review_log）
                cur.execute(
                    """SELECT id, passed, score, reason, issues, suggestion, model, created_at
                         FROM reply_review_log WHERE assistant_message_id=%s
                        ORDER BY id DESC LIMIT 1""",
                    [int(aid or 0)],
                )
                rv = cur.fetchone()
                if rv:
                    ev["review_log"] = {
                        "id": int(rv[0]), "passed": bool(rv[1]), "score": int(rv[2] or 0),
                        "reason": _clip(rv[3] or "", 400), "issues": rv[4] or [],
                        "suggestion": _clip(rv[5] or "", 300), "model": rv[6] or "",
                        "created_at": rv[7].isoformat() if rv[7] else None,
                    }
    except Exception:
        pass

    # 本轮执行轨迹（新数据才有）
    try:
        from app.data import trace_repo
        tr = trace_repo.get_turn_trace(int(aid or 0))
        if tr:
            ev["trace"] = tr
            if tr.get("state_before"):
                ev["state_source"] = "turn_trace_log.state_before"
    except Exception:
        ev["trace"] = None

    # 上一条助手回复及其对应的用户问题 / 本轮用户消息（相对当前复盘对象）
    prev_assistant = None
    prev_user = None
    cur_user = None
    last_user = None
    for m in ev["messages"]:
        if m["id"] >= int(aid or 0):
            if m["role"] == "user" and cur_user is None:
                cur_user = m
            continue
        if m["role"] == "user":
            last_user = m
        elif m["role"] == "assistant":
            prev_assistant = m
            prev_user = last_user
    ev["prev_assistant"] = prev_assistant or {}
    ev["prev_user"] = prev_user or {}
    ev["current_user"] = cur_user or {}
    return ev


# ---------------------------------------------------------------- 规则诊断
_TOPIC_CHANGE = re.compile(
    r"没和|没跟|不是和|没有和|没带|不带|带了|带.{0,3}(?:娃|孩子|宝宝)|"
    r"(?:娃|孩子|宝宝).{0,4}来|老公|老婆|先生|太太|一个人|独自|就我俩|就我们俩|"
    r"两个人|俩人|夫妻|朋友|同事|家人"
)


def _expected_intents(q: str) -> set[str]:
    """从用户原话里推断「应当命中」的意图域（用于判断路由是否跑偏）。"""
    exp: set[str] = set()
    if re.search(r"预约", q) and re.search(r"车位|停车位|停车", q):
        exp.add("parking_reserve")
    if re.search(r"餐厅|好吃|吃饭|美食|火锅|川菜|日料|西餐|小吃|聚餐|吃什么|吃点什么", q):
        exp.add("find_dining")
    if re.search(r"母婴室|洗手间|卫生间|厕所|寄存|充电宝|电梯|无障碍", q):
        exp.add("find_facility")
    if re.search(r"买|购物|衣服|羽绒服|化妆品|护肤品|首饰|手表|鞋|包", q):
        exp.add("find_store")
    if re.search(r"停车费|停车多少钱|停车缴费|停车费多少", q):
        exp.add("parking_fee")
    if re.search(r"怎么去|到商场|交通|地铁|公交", q):
        exp.add("mall_info")
    if re.search(r"营业时间|几点关|几点开|wifi|商场地址", q):
        exp.add("mall_info")
    if re.search(r"会员|积分|卡级|权益|升级", q) and not re.search(r"餐厅|好吃|停车|缴费|发票", q):
        exp.add("member_info")
    if re.search(r"开.{0,2}发票|要发票|发票", q):
        exp.add("service_invoice")
    if re.search(r"带我去|导航|怎么走|怎么过去", q) and not re.search(r"怎么去|交通", q):
        exp.add("service_navigate")
    return exp


def _flow_ret(flows: list, fn_prefix: str) -> str:
    for f in flows or []:
        if str(f.get("fn") or "").startswith(fn_prefix):
            return f"{f.get('arg', '')} → {f.get('ret', '')}"
    return ""


def rule_diagnose(case: dict, ev: dict) -> dict:
    """确定性规则诊断：返回 {findings, notes}，findings 按 confidence 降序。"""
    q = str(case.get("question") or "")
    a = str(case.get("answer") or "")
    route = str(case.get("route") or "")
    intent = str(case.get("intent_code") or "")
    jreason = str(case.get("judge_reason") or "")
    jissues = [str(x) for x in (case.get("judge_issues") or [])]
    jsugg = str(case.get("judge_suggestion") or "")
    jtext = " ".join([jreason, " ".join(jissues), jsugg])
    has_judge = case.get("judge_passed") is not None

    prev = ev.get("prev_assistant") or {}
    prev_intent = str(prev.get("intent_code") or "")
    prev_user = str((ev.get("prev_user") or {}).get("content") or "")
    msgs = ev.get("messages") or []
    trace = ev.get("trace") or {}
    tsteps = trace.get("trace") or []
    flows = trace.get("flow") or []
    has_trace = bool(trace)
    sb = trace.get("state_before") if has_trace else None
    state = sb if isinstance(sb, dict) and sb else (ev.get("state") or {})
    state_after = trace.get("state_after") if has_trace else None
    trace_text = "\n".join(f"{s.get('step', '')}｜{s.get('note', '')}" for s in tsteps)
    missing_trace_note = ("" if has_trace else
                          "该 case 发生在 turn_trace_log 上线前，本轮无 trace 落库，结论基于会话历史/状态/质检推断。")

    findings: list[dict] = []
    notes: list[str] = []
    if missing_trace_note:
        notes.append(missing_trace_note)

    def add(stage: str, mechanism: str, label: str, detail: str, evidence: list | None = None,
            confidence: float = 0.7, suggestion: str = "") -> None:
        findings.append({
            "stage": stage, "mechanism": mechanism, "label": label, "detail": detail,
            "evidence": [str(x)[:300] for x in (evidence or []) if str(x).strip()][:5],
            "confidence": round(max(0.05, min(0.98, float(confidence))), 2),
            "suggestion": suggestion, "source": "rule",
        })

    # ------------------------------------------------------------ 1. memory：修改式/否定式追问
    people_change = bool(_TOPIC_CHANGE.search(q))
    revise_word = bool(memory.REVISE_HINT.search(q))
    explicit_new_domain = bool(re.search(
        r"停车|缴费|发票|会员|积分|营业时间|母婴室|洗手间|卫生间|预约|导航|带我去|怎么走|怎么去|买|购物|寄存|"
        r"餐厅|吃饭|好吃|美食", q))
    followup_suspected = bool(prev_intent) and (people_change or (revise_word and len(q) <= 42)) and not explicit_new_domain
    if followup_suspected and (intent != prev_intent or prev_intent in ("find_dining", "find_store")):
        is_rev = memory.is_revision(q)
        ev_lines = [
            f"本轮用户：{q}",
            f"上轮用户：{_clip(prev_user, 100)}",
            f"上轮助手 route={prev.get('route')} intent={prev_intent}；本轮 route={route} intent={intent}",
        ]
        if not is_rev:
            label = f"memory · REVISE_HINT/NEGATE_PEOPLE 未识别修改式追问（未延续上轮 {prev_intent}）"
            add("memory", "memory.is_revision (REVISE_HINT / NEGATE_PEOPLE)",
                label,
                f"用户本轮在修正上轮的同行人/人群条件，本应延续上轮「{prev_intent}」；"
                f"但 memory.is_revision() 对「{q}」返回 False（REVISE_HINT / NEGATE_PEOPLE 未覆盖这种说法），"
                f"resolve_query 没有把上文主题补进查询，意图被重新判成 {intent or '—'}（{route or '—'} 链路），回复随之漂移。",
                ev_lines, 0.9 if has_judge or intent != prev_intent else 0.78,
                "在 app/core/memory.py 的 NEGATE_PEOPLE / REVISE_HINT 增补「没和…来」「带娃来的」「带了孩子」等"
                "换同行人/人群的表达；并让 resolve_query / pipeline 在检测到人群变化时保留上轮意图域，只修正槽位。")
        else:
            add("memory", "memory.resolve_query / pipeline 意图纠偏",
                f"memory · 已识别修改式追问但意图未延续（{prev_intent} → {intent}）",
                f"memory.is_revision()=True，但本轮主意图仍是 {intent}，没有沿用上轮 {prev_intent}。"
                f"需检查 pipeline 修改式追问纠偏分支（_explicit_switch 判断）或 resolve_query 补全后的意图识别。",
                ev_lines, 0.82,
                "检查 pipeline.py 的修改式追问意图纠偏条件：人群/约束变化不应触发 _explicit_switch；"
                "resolve_query 补上「上文在问」后应让 recognize 仍落在上轮意图。")
        # trace 中是否真的发生了追问补全
        if has_trace and not re.search(r"追问补全|修改式追问|槽位继承", trace_text):
            add("memory", "memory.resolve_query / inherit_slots 未触发",
                "memory · 本轮 trace 中未见「追问补全 / 槽位继承」步骤",
                "turn_trace_log 的本轮 trace 中没有出现追问补全或槽位继承记录，说明多轮上下文机制未介入本轮。",
                [f"trace steps: {' | '.join(str(s.get('step')) for s in tsteps[:12])}"], 0.86,
                "确认 resolve_query / inherit_slots 的触发条件（is_revision / is_followup 与 same_intent）。")

    # ------------------------------------------------------------ 2. memory：指代补全
    pronoun = next((p for p in memory.PRONOUNS if p in q), None)
    if pronoun and prev_intent:
        prev_stores = list(state.get("last_stores") or []) or list((ev.get("state") or {}).get("last_stores") or [])
        resolved_ok = bool(has_trace and re.search(r"追问补全|指代", trace_text))
        if prev_stores and not any(str(s) in a for s in prev_stores[:2]) and not resolved_ok:
            add("memory", "memory.resolve_query（PRONOUNS 指代补全）",
                "memory · 指代消解未生效，答非所问",
                f"本轮含指代词「{pronoun}」，上轮命中的门店是 {'、'.join(map(str, prev_stores[:3]))}，"
                f"但回复没有落到这些实体上，且 trace 中未见指代补全记录。",
                [f"上轮 last_stores={prev_stores[:3]}", f"本轮 {q} → 回复 {_clip(a, 80)}"],
                0.8 if resolved_ok is False else 0.68,
                "检查 memory.PRONOUNS 是否覆盖该指代词，以及 resolve_query 的替换顺序（应在意图识别前执行）。")

    # ------------------------------------------------------------ 3. memory：state 字段 / 摘要
    if has_trace and isinstance(sb, dict):
        if sb.get("last_intent") and prev_intent and sb["last_intent"] != prev_intent:
            add("memory", "conversation.state.last_intent 脏写",
                "memory · state.last_intent 与上轮实际意图不一致",
                f"本轮开始前 state.last_intent={sb.get('last_intent')}，但上一条助手消息记录的意图是 {prev_intent}，"
                f"会导致修改式追问/槽位继承判断失效（same_intent=False）。",
                [f"state_before.last_intent={sb.get('last_intent')}", f"prev assistant.intent_code={prev_intent}"],
                0.72, "检查所有早退分支（FAQ/表单/clarify/闲聊）是否都正确调用 touch_state 并写对 last_intent。")
        if sb.get("last_topic") and prev_user and sb["last_topic"] != prev_user:
            add("memory", "conversation.state.last_topic 漂移",
                "memory · state.last_topic 与上轮用户原话不一致",
                f"state.last_topic 记录的是「{_clip(sb.get('last_topic'), 60)}」，而上轮用户实际说的是「{_clip(prev_user, 60)}」，"
                "追问补全会把错误的上文主题拼进查询。",
                [f"state_before.last_topic={_clip(sb.get('last_topic'), 80)}", f"prev user={_clip(prev_user, 80)}"],
                0.7, "确保 last_topic 只在轮次完成时由本轮 original 覆盖；早退分支不要误写。")
        if sb.get("summary") and sb.get("compressed_turns"):
            notes.append(f"已有滚动摘要：compressed_turns={sb.get('compressed_turns')}，summary 长度 {len(str(sb.get('summary')))}。")
    if (state or {}).get("turn_count") is not None and int(state.get("turn_count") or 0) > memory.MAX_TURNS:
        if not state.get("summary") and int(state.get("compressed_turns") or 0) == 0:
            if pronoun or followup_suspected or re.search(r"刚才|之前|之前那个|上面", q):
                add("memory", "memory.compress / SUMMARY_SYSTEM",
                    "memory · 超轮次但摘要压缩未生效",
                    f"会话已进行 {state.get('turn_count')} 轮（超过 MAX_TURNS={memory.MAX_TURNS}），"
                    "但 summary 为空且 compressed_turns=0，早前上下文无法恢复。",
                    [f"state.turn_count={state.get('turn_count')}", "state.summary=''", "state.compressed_turns=0"],
                    0.6, "检查 memory.need_compress / compress 是否被触发（含早退分支），以及摘要是否成功写回 state。")

    # ------------------------------------------------------------ 4. route：意图误判
    expected = _expected_intents(q)
    is_llm_fb = ("意图LLM兜底" in trace_text) or ("llm_intent.classify" in trace_text)
    if re.search(r"预约", q) and re.search(r"车位|停车位", q) and intent == "service_reserve":
        add("route", "intent_engine.RULES（预约 → service_reserve 优先级）",
            "route · 意图误映射：车位预约被判成通用预约 service_reserve",
            "问句明确是「预约车位」，但意图规则「预约|订位|订座|留位」先命中 service_reserve（通用预约表单），"
            "服务域把它当成门店预约，反问「您想预约哪家」，没有走 parking 域的车位预约技能 parking_reserve。",
            [f"store: route={route}, intent={intent}", "期望：parking_reserve（parking 域已注册车位预约技能）",
             f"回复：{_clip(a, 100)}"], 0.92,
            "在 app/core/intent.py RULES 中把「预约车位/车位预约/约个车位/停车位预约」放到 service_reserve 之前 → parking_reserve；"
            "service_form.handle 也应按对象词（车位/停车位）兜底转停车域。")
    elif expected and intent and intent not in expected and not (memory.is_revision(q) and prev_intent in expected):
        # 如果已确认是修改式追问上下文失败，路由错误作为下游结果，不重复作为根因
        mech = "llm_intent.classify（LLM 意图兜底）" if is_llm_fb else "intent_engine.RULES / 语义识别"
        ev_lines = [f"用户问：{q}", f"期望意图域：{'/'.join(sorted(expected))}", f"实际：route={route}, intent={intent}"]
        fr = _flow_ret(flows, "intent_engine.recognize")
        if fr:
            ev_lines.append(f"flow intent_engine.recognize: {_clip(fr, 160)}")
        add("route", mech,
            f"route · 主意图误判：{intent or '—'}（期望 {'/'.join(sorted(expected))}）",
            f"用户问题的语义应落在 {'/'.join(sorted(expected))}，但路由判成了 {intent}（{route} 链路）"
            + ("；trace 显示经过了 LLM 意图兜底（llm_intent.classify）" if is_llm_fb else "")
            + "，后续检索与回答都基于错误意图。",
            ev_lines, 0.86 if is_llm_fb else 0.76,
            ("检查 app/services/llm_intent.py 的 few-shot/判定门槛；一级规则/语义已是正确域时不应被 LLM 兜底改写。"
             if is_llm_fb else
             "在 app/core/intent.py RULES 调整规则优先级/补充表达，或给该意图补 intent_sample 例句并重新标定阈值；"
             "同时检查 query_decompose 子句纠偏是否把主意图改偏。"))
    # FAQ 规则直答直接吞掉（trace 可证明）
    if has_trace and "FAQ直接命中" in trace_text and intent in ("mall_info", "parking_rule", "member_info"):
        if expected and intent not in expected:
            add("route", "FAQ 直答（faq.direct_match）抢先", "route · FAQ 规则直答抢先拦截",
                "本轮 trace 显示命中 FAQ 规则直答并直接返回模板，但问题实际属于其它意图域，被规则模板抢先吞掉。",
                [x for x in trace_text.splitlines() if "FAQ直接命中" in x][:2], 0.82,
                "确认 pipeline 的 FAQ 直答只对 C 链路且问题属于规则/知识类时生效；收窄 faq.match 的规范化匹配。")

    # ------------------------------------------------------------ 5. prompt：生成层
    # 5.0 前后自相矛盾 / 正文与卡片不一致
    if re.search(r"自相矛盾|前后矛盾|相互矛盾|前后不一致|结论矛盾|"
                 r"(先|前面).{0,16}(没查到|没有查到|资料里?没有|无资料).{0,40}(又|随后|紧接着|后面).{0,20}(找到|列出|给出|推荐|几家)|"
                 r"正文与.{0,8}卡片.{0,14}(不一致|对应不上|未提及)|正文与卡片不一致", jtext):
        add("prompt", "generation.system / output_planner（同一回复前后矛盾、正文与卡片不一致）",
            "prompt · 回复前后自相矛盾：先说「资料里没有/没查到」，紧接着又列出相关门店或卡片",
            "同一轮回复里先断言「资料里没有/没查到」，随后又给出相关门店或卡片；或正文与界面卡片对不上、正文自相矛盾。"
            "根因在生成层没有先汇总各子意图的检索结果再统一结论，且多意图拼接/编排时未校验前后一致与正文-卡片对应关系。",
            [f"回复片段：{_clip(a, 240)}", f"质检：{_clip(jreason, 160)}",
             f"质检问题：{_clip('；'.join(jissues[:2]), 180)}"], 0.86,
            "在 generation.system / output_planner 中增加一致性约束：生成前先汇总本轮所有子意图的检索结果，"
            "对同一意图只能给出一种结论（有结果就列结果，无结果才说没查到）；输出前校验正文与 cards 块一致、"
            "正文提到的门店都在卡片里且卡片不被正文遗漏。并检查多意图拼接（_multi / composer）是否把两次生成的结论直接叠加造成矛盾。")

    # 5.1 多意图并列需求遗漏（「顺便吃个饭」等）
    if re.search(r"顺便|顺带|同时|另外|还要|再去", q) and re.search(
            r"漏掉|遗漏|只回应了|只答了|未给出任何餐饮|未回应.{0,8}(顺便|吃饭|餐饮|并列)|"
            r"没有.{0,8}(餐饮|吃饭).{0,8}(建议|指引)", jtext) and re.search(
            r"吃|餐|购物|买|停车|看|逛", q):
        add("prompt", "generation.system / output_planner（多意图并列需求遗漏）",
            "prompt · 多意图回复只答了主需求，漏掉「顺便」的并列需求",
            f"用户一句话里有并列需求（如「{_clip(q, 40)}」），但回复只覆盖其中一个，另一个需求没有给任何建议。"
            "根因在路由的多意图召回或生成/编排阶段没有把全部子意图合并进最终回复（prompt 未强制覆盖并列需求、"
            "output_planner 未采用次要候选）。",
            [f"用户：{q}", f"回复：{_clip(a, 160)}", f"质检：{_clip(jreason, 120)}"], 0.86,
            "检查 intent_engine 的 clause policy / dispatch 是否识别出并列意图；"
            "在 generation.system、output_planner 中强制「用户并列提出的每个需求都要有对应段落/卡片」；"
            "多意图场景先分别生成再统一编排，避免只保留主意图。")

    # 5.2 召回候选与需求无关（混入无关品牌/噪声卡片）
    if re.search(r"无关品牌|混入.{0,8}无关|(卡片|推荐|品牌|门店|候选).{0,24}(无关|不相关|噪声|干扰|不匹配)|"
                 r"(无关|不相关|噪声|干扰|不匹配).{0,12}(卡片|品牌|门店|候选)", jreason):
        add("retrieval", "retrieval.search / 召回排序（品类/商品关键词未生效）",
            "retrieval · 召回候选与用户需求不匹配（混入无关品牌/噪声卡片）",
            f"用户找的是具体商品/品类（如「{_clip(q, 30)}」），但推荐/卡片中混入了与需求无关的品牌或门店，"
            "说明检索的关键词/品类硬过滤或重排未生效，泛化召回结果被直接展示；"
            "此外若知识库本身没有该商品资料，应如实说明并不要用不相关品牌凑数。",
            [f"用户：{q}", f"质检：{_clip(jreason, 120)}",
             f"质检问题：{_clip('；'.join(jissues[:2]), 160)}"], 0.8,
            "检查 retrieval.search 的品类/商品关键词过滤与重排（max_price/品类/关键词是否硬过滤）；"
            "检索无命中时宁可明确说没有/询问，也不要召回无关品牌；若知识库缺商品维度数据，应补录商品/品类标签或接入 ERP 商品检索。")

    if re.search(r"带娃|婴儿车|宝宝椅|亲子", a) and not re.search(r"带娃|孩子|宝宝|婴儿|亲子", q):
        hist_has_topic = any(re.search(r"带娃|婴儿车|宝宝椅|亲子", str(m.get("content") or ""))
                             for m in msgs if m.get("role") == "user" and m.get("id", 0) < int(ev.get("current_user", {}).get("id") or 10**12))
        state_need = str((sb or ev.get("state") or {}).get("last_need") or "")
        inherited = bool(has_trace and re.search(r"槽位继承：场景/人群|槽位继承：设施约束", trace_text))
        if inherited:
            add("memory", "memory.inherit_slots（场景/人群约束继承）",
                "memory · 槽位继承把过时的人群/设施约束带进本轮",
                "本轮 trace 显示 inherit_slots 继承了场景/人群或设施约束，但用户本轮并未提该约束（或已否定），"
                "生成层据此给出了带娃/婴儿车相关的假设。",
                [f"trace: {_clip(trace_text, 200)}", f"本轮问题：{q}"], 0.88,
                "检查 memory.inherit_slots：same_intent 且非修改式追问才继承；NEGATE_PEOPLE 需覆盖「带娃来的」等新表达；"
                "继承的约束与用户本轮新说法冲突时以本轮为准。")
        else:
            why = []
            if hist_has_topic:
                why.append("更早的对话历史里出现过带娃/婴儿车相关话题")
            if state_need:
                why.append(f"state.last_need={state_need}")
            _assume_conf = 0.8 if re.search(r"擅自假设|无依据|凭空|假设用户", jtext) else 0.72
            if hist_has_topic or state_need:
                _assume_conf += 0.03
            add("prompt", "generation.system（历史约束串扰 / 无依据假设）",
                "prompt · 生成层把历史里的带娃/婴儿车约束带进本轮，或凭空假设用户带娃",
                f"本轮用户没有提带娃/婴儿车，但回复出现「带娃/婴儿车」相关前提"
                + ("；" + "；".join(why) + "，可能来自 generation.build_prompt 注入的历史消息或 state 残留。" if why else "。")
                + " 需要在 prompt 强调「只以用户本轮需求与当前槽位为准，不得沿用被否定/过时的约束」。",
                [f"本轮问题：{q}", f"回复：{_clip(a, 120)}", f"质检：{_clip(jreason, 100)}"] + why[:2],
                _assume_conf,
                "在 generation.system 增加：不得引入用户本轮未提出的假设/约束（如带娃、婴儿车）；历史对话中被否定的条件不得再使用。"
                "同时排查 generation.build_prompt 是否把全部历史原文塞进 prompt 引起串扰。")
    if re.search(r"卡片|候选", jtext) and re.search(r"只|未覆盖|不完整|漏|遗漏|并非全部|没有提", jtext):
        add("prompt", "generation.system（素材覆盖不完整） / output.composer",
            "prompt · 回复只覆盖了部分已检索到的候选门店/信息",
            "路由与检索已给出多家候选卡片，但生成/编排时只提到其中一部分，或漏掉关键候选信息；"
            "需要在 prompt 中强化「基于候选素材做完整、有取舍的说明，不遗漏高相关选项」。",
            [f"质检问题：{'；'.join(jissues[:2])[:200]}", f"质检建议：{_clip(jsugg, 120)}", f"回复：{_clip(a, 120)}"],
            0.74, "在 generation.system / output.composer 增加：若候选卡片有多家，先给选择理由并覆盖主要候选；"
                  "不要只描述其中一两家；不确定的属性不要脑补。")
    if re.search(r"生硬|机械|语气|冰冷|不够亲切|缺少温度模板|模板化|太官方|书面", jtext):
        add("prompt", "generation.system（语气/人设）",
            "prompt · 回复语气生硬、缺少亲切感",
            "质检或用户反馈指出回复语气生硬/机械；需强化 system prompt 的人设与话术包装（先接住情绪、温暖收尾、少官腔）。",
            [f"质检：{_clip(jtext, 160)}"], 0.7,
            "优化 prompt_store 中 generation.system / output.composer 的语气要求，并给正反例；"
            "模板类回复（FAQ、话术库）也需同步润色。")
    if re.search(r"编造|虚构|杜撰|不实|虚假|无中生有|未在资料", jtext) and not re.search(r"未提及|无依据", jtext):
        add("prompt", "generation.system（只依据资料约束失效）",
            "prompt · 生成层出现资料里没有的内容（幻觉）",
            "回复包含资料未支持的门店/价格/优惠/政策信息，需强化「只依据【资料】回答，缺失就如实说明」的约束。",
            [f"质检：{_clip(jtext, 160)}", f"回复：{_clip(a, 120)}"], 0.76,
            "检查 generation.system 的资料约束是否被历史/多意图分工指令稀释；在 build_prompt 中明确标注资料边界。")

    # 确定性列表模板（非 LLM）：只按楼层列出，没有应用人群/设施等限定
    _cons = re.search(r"适合带娃|带娃|亲子|婴儿车|宝宝椅|不辣|包间|靠窗|安静|预算", q)
    if _cons and re.match(r"^\s*为您找到\s*\d+\s*家", a) and re.search(
            r"未|没有|遗漏|忽略|不完整|缺少|限定条件|差异|不一致|无法判断", jtext):
        add("prompt", "generation 确定性列表模板（store 域列表输出）",
            f"prompt/模板 · 确定性列表模板只按楼层列出，未应用「{_cons.group(0)}」限定",
            f"用户明确带限定「{_cons.group(0)}」，但回复是确定性列表模板「为您找到 N 家」，只按楼层罗列餐厅，"
            f"未说明是否满足「{_cons.group(0)}」，也没有引用任何亲子/设施证据；这不是 LLM 生成，"
            "而是模板生成路径没有处理人群/设施约束槽位。",
            [f"问题：{q}", f"回复：{_clip(a, 100)}", f"质检：{_clip(jreason, 100)}"], 0.84,
            "在确定性列表模板（app/core/generation.py / domains/store.py 的列表输出）中：若槽位含 need/amenities"
            "（如亲子、婴儿车），需按证据过滤或在说明中标注「资料未说明是否适合带娃」；带人群/设施约束的查询"
            "建议走 LLM/ReAct 检索生成，不要直接出纯列表模板。")

    # 儿童走失 / 家人走丢：属于紧急安全事件，不能被当成普通设施查询或直接查知识库
    if re.search(r"走失|走丢|跑丢|跑丢|孩子丢了|小孩.{0,3}丢|丢孩子|失联|找不到孩子|找不到小孩", q) and intent not in ("after_sale_lost", "lost_child"):
        add("route", "intent_engine.RULES / 语义识别（走失类紧急事件）",
            "route · 儿童走失被误判为普通设施查询，未走紧急走失指引",
            f"用户说「{q}」是在反映孩子走失的紧急情况，但系统把它当成普通设施查询/知识问答（intent={intent}，route={route}），"
            "回复「抱歉，这个我没查到…打服务台咨询」，没有给出任何应急指引。",
            [f"用户：{q}", f"实际：route={route}, intent={intent}", f"回复：{_clip(a, 120)}"], 0.9,
            "为走失/丢娃/失联类表达新增紧急意图（如 lost_child / after_sale_lost）并走确定性应急话术："
            "立即联系就近服务台并广播寻人、必要时拨打 110；不要检索常规设施知识库，也不要只回「没查到」。")

    # 模糊、低上下文约束的表达被直接路由，而没有先澄清
    if (not expected) and intent not in ("mall_info", "chitchat", "clarify", "") and len(q) <= 18 and not re.search(
            r"停车|缴费|会员|积分|餐厅|吃|买|预约|发票|导航|在哪|走失|走丢|跑丢|丢了", q):
        add("route", "intent_engine.recognize（低约束表达未澄清）",
            f"route · 模糊表达「{_clip(q, 16)}」被直接判成 {intent}，缺少澄清",
            f"用户只说「{q}」，没有出现任何明确的业务对象词；系统却直接路由为 {intent}（{route} 链路）并执行，"
            "没有先确认用户是在问停车费、免费时长还是别的。",
            [f"用户：{q}", f"实际：route={route}, intent={intent}", f"回复：{_clip(a, 100)}"], 0.8,
            "对无明确业务词的短句降低直接路由置信度，走 clarify 或 llm_intent 澄清："
            "先问「您是想查停车费，还是想了解免费时长/计费规则？」再执行。")

    # 会员个性化计算（帮我算进度/还差多少）没有走账户数据，只回了通用规则
    if intent in ("member_info", "member_balance") and re.search(r"帮我算|我这边|我的等级|我的积分|还差|进度|升.{0,4}卡", q) and re.search(
            r"App|自己|门槛|规则|满\s*\d|升级按", a) and re.search(r"未|没有|只|退回|自己|个人|未给出", jtext):
        add("route", "member_info 走 FAQ 规则问答（未接入个人会员数据技能）",
            "route · 会员个性化计算诉求被当成规则问答，只回了升级门槛",
            f"用户要「{_clip(q, 28)}」这类结合本人账户数据的计算，但路由落到 {intent} 的 FAQ 规则问答，"
            "没有调用会员账户数据（当前卡级、累计消费、距下一级差多少），只能回通用门槛规则并让用户自己去 App 查。",
            [f"用户：{q}", f"实际：route={route}, intent={intent}", f"回复：{_clip(a, 100)}"], 0.8,
            "为会员域新增/接入个性化技能（如 member.progress / member.balance）：能取到登录会员的等级与累计消费就"
            "直接算出「距下一等级还差多少」；未登录先温和引导登录。该诉求应路由到账户数据技能而不是 FAQ 模板。")

    # 开票：停车发票被当成通用开票表单
    if intent == "service_invoice" and re.search(r"停车.{0,2}发票|停车票|停车费.{0,2}发票", q) and re.search(
            r"未给出|未说明|未告知|答非所问|未真正|未提供|不完整|泛泛|停车发票", jtext):
        add("route", "domains/service_form.py FORM_SPECS（开票表单未区分票种）",
            "route/领域 · 停车发票被当作通用开票表单处理，未说明停车发票的获取入口",
            "用户明确要「停车发票」，但 service_invoice 表单只给通用抬头/税号/邮箱说明，未区分停车发票，"
            "没有告诉用户停车发票在哪申请、需要关联车牌或停车缴费订单。",
            [f"用户：{q}", f"回复：{_clip(a, 100)}", f"质检：{_clip(jreason, 100)}"], 0.82,
            "在 service_form.py 按票种细分 service_invoice：停车发票关联车牌/停车订单（缴费后在线申请），"
            "消费发票关联门店订单；表单说明与入口链接需对应票种，不要只给通用开票模板。")

    # 领券：表单话术只说留手机号，没说明入口/范围
    if intent == "activity_coupon" and re.search(r"未告知|未说明|如何领取|哪里|入口|适用范围|答一半|不完整|未真正", jtext) and re.search(
            r"领券|券码|手机号", a):
        add("prompt", "domains/service_form.py INTRO / FORM_SPECS（领券话术）",
            "prompt/话术 · 领券表单只说要留手机号，未说明领取方式与适用范围",
            "用户想领券，系统只回「领券需要留一个手机号，券码会发到手机上」，没有说明在哪领取、步骤、券的适用范围和有效期，"
            "属于表单引导话术（service_form.INTRO）不完整。",
            [f"用户：{q}", f"回复：{_clip(a, 100)}", f"质检：{_clip(jreason, 100)}"], 0.78,
            "完善 activity_coupon 的 INTRO 与 FORM_SPECS：说明领取入口/步骤、券适用门店与有效期、到账方式；"
            "并在提交后回执里告知如何查看与使用。")

    # 闲聊兜底：一刀切拒绝，没有接住用户话题
    if (intent in ("chitchat", "guard") or re.search(r"不在我能帮忙的范围", a)) and re.search(
            r"未回应|拒绝|答非所问|未满足|推诿|笑话|闲聊", jtext):
        add("prompt", "router/chitchat.SYSTEM（一律拒绝闲聊）",
            "prompt · 闲聊兜底话术一刀切拒绝，没有接住用户话题",
            "用户是轻松无害的闲聊/玩笑，系统却用固定拒绝话术『不在我能帮忙的范围』，既没回应也没给情绪价值。"
            "根因在 router/chitchat.py 的 SYSTEM/FALLBACK 规则：只要求引导回业务范围，没有允许简短友好地接住闲聊。",
            [f"用户：{q}", f"回复：{_clip(a, 100)}", f"质检：{_clip(jreason, 100)}"], 0.82,
            "调整 router/chitchat.py：对无害闲聊可先简短、友好地回应（如讲一个健康短笑话），再用一句自然的话引导回"
            "找店/停车/会员等服务；不要用固定拒绝模板。同时保留不编造商场事实、不承诺的安全边界。")

    # 通用：回答不完整 / 没有给出明确结论或可操作替代
    if re.search(r"未明确|未正面回答|未比较|应基于已有资料|帮助性不足|缺少.{0,8}替代|"
                 r"(仅|只)建议.{0,8}(咨询|服务台)|只给出.{0,6}建议", jtext):
        add("prompt", "generation.system（回答不完整 / 未给出明确推荐或可操作替代）",
            "prompt · 回复信息不完整：没有给出明确结论或可操作的替代建议",
            f"回复给出了部分建议（「{_clip(a, 120)}」），但没有明确回答用户的核心问题（如哪种方式最方便/是否可行），"
            "也没有给出可操作的替代方案（如用地图查询线路），而是把问题推回服务台。"
            "属于生成层信息不完整、建议不可操作，需要强化「先给明确结论，再给替代路径」。",
            [f"用户：{q}", f"回复：{_clip(a, 160)}", f"质检：{_clip(jreason, 140)}"], 0.8,
            "在 generation.system 增加要求：1) 基于已有资料先给出明确推荐/结论并说明理由；"
            "2) 资料确实缺失时给出具体可操作的替代（如教用户用什么关键词在地图/小程序查询），不要只说「打服务台咨询」；"
            "3) 检查该类问题的检索是否只召回了部分相关资料（如把出入口设施资料也纳入召回）。")

    # 自动质检曾判通过、但用户点踩（通过记录只在 reply_review_log，未回填 badcase）
    rv = ev.get("review_log") or {}
    if rv and rv.get("passed") is True and case.get("judge_passed") is None:
        add("prompt", "quality.judge（自动质检误判通过 / 未回填 badcase）",
            f"质量评估 · 自动质检曾判通过（{rv.get('score')} 分），与用户点踩及本次日志归因结论不一致",
            f"reply_review_log #{rv.get('id')} 在 {rv.get('created_at')} 判定 passed=True、score={rv.get('score')}，"
            f"理由：「{_clip(rv.get('reason'), 140)}」。由于质检通过时不会创建 badcase，随后用户点踩创建了仅 from_user 的 badcase，"
            "judge 字段没有回填（所以面板显示「无自动质检结果」）。该通过结论忽略/低估了本次归因指出的根因问题，"
            "说明 quality.judge 的评分标准偏宽，或没有结合多轮上下文判断主题是否漂移。",
            [f"reply_review_log #{rv.get('id')}: passed=True score={rv.get('score')}",
             f"judge reason: {_clip(rv.get('reason'), 160)}",
             f"用户反馈：{case.get('user_feedback')}（-1 为点踩）"], 0.84,
            "收紧 quality.judge：对多轮追问要结合上轮主题判断是否答偏（例如用户只补充带娃条件，却回母婴室/说查不到应判不通过）；"
            "同时把 reply_review_log 的通过结果回填到用户点踩的 badcase，并在面板标注「自动质检通过但用户点踩」。")

    # ------------------------------------------------------------ 6. knowledge / retrieval
    says_missing = bool(re.search(r"资料里没有|资料里没写|资料没有|查不到|没查到|暂时没查到|无法确认", a))
    judge_wants_info = bool(re.search(r"未提供|没有提供|未给出|不完整|缺失|没有具体|未正面|替代|仅建议|没有给出", jtext))
    # 若质检主诉是「无依据假设 / 只推荐了部分候选 / 无关噪声」，资料缺失只是附带表述，不作为根因
    _judge_other = bool(re.search(r"擅自假设|无依据|只推荐了|未覆盖|无关信息|噪声|假设用户|只提到", jtext))
    if says_missing and judge_wants_info and not _judge_other:
        add("knowledge", "knowledge_base 覆盖缺失 / 检索未命中",
            "knowledge · 知识库缺少回答该问题所需资料（非模型算错）",
            f"助手回复明确说资料里没有/查不到，而用户问题需要该类信息。根因是知识库未收录（如具体公交地铁路线、实时信息），"
            f"需补内容或接外部数据；仅靠 prompt 不能解决。",
            [f"回复：{_clip(a, 140)}", f"质检：{_clip(jreason, 120)}"], 0.78,
            "把缺失的主题补录进 content_block(kind=faq)/知识库并 reindex；实时类信息（公交线路、车位）需接外部服务。"
            "在补齐前，generation.system 应要求给出可操作替代（如引导用地图查询）而不是只建议打服务台。")
    if has_trace and re.search(r"相关性闸门拦截|检索为空|未检索到|结果合并 → 0 条|召回=0", trace_text):
        add("retrieval", "retrieval.search / 相关性闸门",
            "retrieval · 检索召回为空或被相关性闸门拦截",
            "本轮 trace 显示检索没有召回或最高相似度低于相关性阈值，导致生成层无资料可用（或退化为兜底话术）。",
            [x for x in trace_text.splitlines() if re.search(r"相关性闸门|检索为空|未检索到|召回=0", x)][:3],
            0.86, "检查 retrieval.search 的召回/阈值（WX_REL_TH）与 intent→kinds_for 映射；确认用户问法能否命中对应知识类型。")

    # ------------------------------------------------------------ 7. tool / external / LLM 失败
    if has_trace and re.search(r"大模型调用失败|回退模板", trace_text):
        add("tool", "LLM 调用失败 → 模板回退",
            "tool · 大模型调用失败，回复退化为模板",
            "本轮 trace 显示 LLM 调用失败并回退模板生成，回复质量/语气因此下降。",
            [x for x in trace_text.splitlines() if "大模型调用失败" in x or "回退模板" in x][:2], 0.88,
            "检查模型网关连通性、API Key/配额、超时与 max_tokens；补降级日志便于排查。")
    if has_trace and re.search(r"ReAct 试点回退|ReAct.*无效|超出最大步数|超出预算", trace_text):
        add("tool", "ReAct 运行时回退（app/agent/runtime.py）",
            "tool · ReAct 规划未完成并回退确定性流水线",
            "本轮 trace 显示 ReAct 没有正常 finish（超步数/超预算/解析失败），回退到普通流水线，回答质量受影响。",
            [x for x in trace_text.splitlines() if "ReAct" in x][:3], 0.8,
            "检查 react_run.trace 中 Planner 的非法 JSON/工具报错/步数超限；优化 react.planner prompt 或放宽预算。")
    for rr in (ev.get("react_runs") or [])[:1]:
        if rr.get("status") in ("fallback", "error", "clarify"):
            add("tool", f"ReAct 执行异常（status={rr.get('status')}）",
                f"tool · ReAct 运行状态为 {rr.get('status')}",
                f"该会话最近一次 ReAct 运行 status={rr.get('status')}，steps={rr.get('steps')}，"
                f"tool_calls={rr.get('tool_calls')}，error={rr.get('error') or '—'}。",
                [f"react_run #{rr.get('id')} status={rr.get('status')} error={rr.get('error')}"], 0.78,
                "查看 ReAct 轨迹中失败的具体工具调用/Planner 输出；必要时回退到确定性检索并修正工具参数。")
    if has_trace and re.search(r"能力检查：.*未接入|capability_missing|能力未接入", trace_text):
        add("route", "能力检查 / capability 分支",
            "route · 能力检查判定未接入，直接走能力缺失兜底",
            "本轮 trace 显示命中能力缺失分支（skill.available=False 或未注册），没有进入真正的业务执行。",
            [x for x in trace_text.splitlines() if "能力" in x][:3], 0.8,
            "确认该意图对应技能的 available 状态与外部服务接入情况；已接入的服务不应被标成不可用。")

    findings.sort(key=lambda f: -f["confidence"])
    return {"findings": findings, "notes": notes, "has_trace": has_trace,
            "state_source": ev.get("state_source", ""), "missing_trace_note": missing_trace_note}


# ---------------------------------------------------------------- LLM 复核
DIAG_SYSTEM = (
    "你是商场智能体 badcase 的根因分析专家。你会拿到一条 badcase 的完整证据日志：用户问题、助手回复、"
    "路由 route / 意图 intent_code、自动质检结论、前面轮次的对话（含各轮 route/intent）、"
    "多轮记忆状态 conversation.state（last_intent/last_topic/last_need/last_floor/last_stores/last_category/summary/turn_count…）、"
    "本轮执行轨迹 turn_trace_log（SSE trace 步骤、flow 流程事件、state_before/after；旧 case 可能没有）、"
    "ReAct 运行记录、意图未命中日志。\n"
    "请像排查线上 bug 一样，结合证据定位到具体是哪一步机制出错，输出严格 JSON。\n"
    "可选 stage（根因所属模块）：\n"
    "- memory：多轮记忆。具体机制如 memory.is_revision（REVISE_HINT / NEGATE_PEOPLE 词表）未识别修改式/否定式追问；"
    "memory.resolve_query（指代补全 PRONOUNS / 追问补全 FOLLOWUP_HINT）未触发或拼错上文；"
    "memory.inherit_slots 槽位继承错误（继承了过时的人群/设施/预算/楼层约束）；"
    "conversation.state 字段（last_topic / last_intent / last_need / last_stores）错乱/残留/被覆盖；"
    "memory.compress 摘要压缩缺失导致上下文丢失。\n"
    "- route：路由与意图识别。具体机制如 intent_engine.RULES 规则优先级冲突误判主意图（例如「预约个车位」被「预约」规则抢去 service_reserve）；"
    "语义相似度/阈值误判；llm_intent.classify LLM 兜底误判；query_decompose 子句纠偏把主意图改偏；"
    "clarify 不必要的追问；capability 能力检查把可用技能判为未接入；service_form 领域分流错误。\n"
    "- prompt：提示词/生成。具体机制如 generation.system 未按资料完整回答、无依据假设、历史约束串扰、语气生硬；"
    "output.composer 编排问题；react.planner 规划问题；quality.judge 误判/标准过严。\n"
    "- retrieval：检索召回为空/相关性闸门拦截/排序或实体直连错误。\n"
    "- knowledge：知识库未收录回答所需内容（资料缺失），需要补知识库而非改 prompt。\n"
    "- tool：工具/外部服务/LLM 调用失败、ReAct 执行失败。\n"
    "- unknown：证据不足，无法定位。\n"
    "要求：\n"
    "1. 必须给出四个分析字段（why_badcase / chain_analysis / technical_bug / solution），这是最终展示给运营的四点结论，必须按下面的要求写。\n"
    "2. why_badcase：一句话（不超过 80 个汉字）从用户视角说清「这个 case 为什么算 badcase」：用户想要什么，回复错在哪。"
    "例如「用户想找 4 楼人均 100 以内且能放婴儿车的餐厅，本应给出相应餐厅，但回复却称查不到、让用户打服务台。」"
    "不要在这一句里展开技术根因。\n"
    "3. chain_analysis：日志链路分析，按「用户输入 → 多轮记忆/上下文 state → 意图路由 → 检索/技能执行 → 生成与编排 → 最终回复」"
    "逐步说明每一步实际发生了什么、错误具体出现在链路哪一步，必须引用日志里的具体值（上轮 route/intent、本轮 intent、state.last_topic/last_need、"
    "trace 步骤、flow 返回值、质检结论、回复原文等）。本轮没有 turn_trace_log 时，要写明「该 case 早于轨迹落库，无本轮 trace，以下依据历史/状态/质检推断」，"
    "不得编造 trace 步骤。可使用换行分步。\n"
    "4. technical_bug：对应的技术 bug，必须落到真实机制/代码位置（函数、正则、字段、规则顺序、prompt key），不能只说「模型回答不好」。"
    "例如「app/core/memory.py 的 REVISE_HINT / NEGATE_PEOPLE 正则未覆盖『没和…来』『带娃来的』，导致 memory.is_revision()=False，"
    "resolve_query 未补全上文」；或「intent_engine.RULES 中『预约|订位』规则先命中，把车位预约判成 service_reserve」。\n"
    "5. solution：可执行的解决方案：指出具体改哪个文件 / 函数 / 正则 / 规则顺序 / prompt，怎么改，如何验证；"
    "若有多条建议按优先级分点写。\n"
    "6. root_cause 仍要输出：stage 必须是 memory/route/prompt/retrieval/knowledge/tool/unknown 之一，mechanism 写具体机制，"
    "findings 给 1-3 条按置信度降序并引用证据；它们用于计算归因标签与置信度。\n"
    "7. 区分根因与表象；证据不足时（尤其旧 case 无 trace）明确说明并降低 confidence。\n"
    "8. 只输出合法 JSON，不要 Markdown、代码块或额外解释。格式：\n"
    '{"stage":"memory|route|prompt|retrieval|knowledge|tool|unknown",'
    '"mechanism":"具体机制/函数名","label":"简短中文标签（如 memory · REVISE_HINT 未识别修改式追问）",'
    '"summary":"一句话根因结论","detail":"2-4 句分析：哪一步出错、为什么导致该回复",'
    '"evidence":["证据1","证据2"],"confidence":0.0-1.0,'
    '"suggestion":"可执行的修复建议，指明改哪个文件/规则/prompt",'
    '"why_badcase":"①②③④第 1 点：一句话说明为什么是 badcase",'
    '"chain_analysis":"第 2 点：日志链路分析（分步、引用日志值）",'
    '"technical_bug":"第 3 点：对应的具体技术 bug（函数/正则/字段/规则）",'
    '"solution":"第 4 点：可执行的解决方案",'
    '"findings":[{"stage":"...","mechanism":"...","label":"...","detail":"...","evidence":["..."],'
    '"confidence":0.0,"suggestion":"..."}]}'
)


def _extract_json(text: str) -> dict:
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        d = json.loads(s)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    i = s.find("{")
    if i < 0:
        raise ValueError("no json")
    d, _ = json.JSONDecoder().raw_decode(s[i:])
    if not isinstance(d, dict):
        raise ValueError("not object")
    return d


def _llm_input(case: dict, ev: dict, rule: dict) -> str:
    """给 LLM 的精简证据包（控制 token）。"""
    trace = ev.get("trace") or {}
    pack = {
        "case": {
            "question": case.get("question"), "answer": _clip(case.get("answer"), 1200),
            "route": case.get("route"), "intent_code": case.get("intent_code"),
            "from_user": bool(case.get("from_user")), "from_judge": bool(case.get("from_judge")),
            "judge_passed": case.get("judge_passed"), "judge_score": case.get("judge_score"),
            "judge_reason": _clip(case.get("judge_reason"), 500),
            "judge_issues": case.get("judge_issues") or [],
            "judge_suggestion": _clip(case.get("judge_suggestion"), 300),
            "user_feedback": case.get("user_feedback"),
        },
        "conversation_recent": [
            {"id": m.get("id"), "role": m.get("role"), "route": m.get("route"),
             "intent": m.get("intent_code"), "content": _clip(m.get("content"), 220)}
            for m in (ev.get("messages") or [])[-12:]
        ],
        "state": {k: v for k, v in (ev.get("state") or {}).items()
                  if k in ("turn_count", "last_intent", "last_topic", "last_need", "last_floor",
                           "last_category", "last_max_price", "last_amenities", "last_stores",
                           "summary", "compressed_turns", "bound_plate")},
        "state_before": trace.get("state_before") if trace else None,
        "state_after": trace.get("state_after") if trace else None,
        "turn_trace": None if not trace else {
            "trace": [{"step": s.get("step"), "note": _clip(s.get("note"), 200)} for s in (trace.get("trace") or [])[:40]],
            "flow": [{"fn": f.get("fn"), "arg": _clip(f.get("arg"), 120), "ret": _clip(f.get("ret"), 180)}
                     for f in (trace.get("flow") or [])[:30]],
            "done": {k: trace.get("done", {}).get(k) for k in ("route", "intent", "source", "multi_intent", "react")},
        },
        "react_runs": [{"id": r.get("id"), "status": r.get("status"), "steps": r.get("steps"),
                        "tool_calls": r.get("tool_calls"), "error": r.get("error"),
                        "question": r.get("question")} for r in (ev.get("react_runs") or [])[:2]],
        "miss_logs": (ev.get("miss_logs") or [])[:3],
        "reply_review_log": ev.get("review_log"),
        "rule_findings_preview": [
            {"stage": f.get("stage"), "mechanism": f.get("mechanism"), "label": f.get("label"),
             "confidence": f.get("confidence")} for f in (rule.get("findings") or [])[:3]
        ],
        "note_distinguish": "若本轮发生在 turn_trace_log 上线前，则 turn_trace=null 属正常，不要据此臆造 trace 内容。",
    }
    return json.dumps(pack, ensure_ascii=False, default=str)


async def llm_diagnose(case: dict, ev: dict, rule: dict) -> dict:
    """用当前配置的 LLM 复核规则诊断。失败返回 {ok: False, error}，不影响规则结果。"""
    try:
        from app.adapters.llm import build_llm
        llm = build_llm(settings)
        if getattr(llm, "name", "") != "deepseek":
            return {"ok": False, "error": "当前为模板模式（WX_LLM=template），跳过 LLM 复核"}
        prompt = "请基于以下证据做根因诊断并输出 JSON：\n" + _llm_input(case, ev, rule)
        text = ""
        async for delta in llm.astream(prompt=prompt, seed="", system=DIAG_SYSTEM, max_tokens=3000):
            text += delta
        if not text.strip():
            return {"ok": False, "error": "LLM 返回空"}
        try:
            d = _extract_json(text)
        except Exception as exc:
            # 输出被截断/不是合法 JSON：返回可读错误，规则诊断仍然生效
            return {"ok": False, "error": f"LLM 输出解析失败（{type(exc).__name__}: {exc}），长度 {len(text)}"}
        return {"ok": True, "raw": d}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _norm_llm(d: dict) -> dict:
    """规范化 LLM 输出为与规则 findings 相同的结构。"""
    def f(x: dict, conf: float | None = None) -> dict:
        return {
            "stage": str(x.get("stage") or "unknown").strip(),
            "mechanism": str(x.get("mechanism") or "").strip(),
            "label": str(x.get("label") or "").strip(),
            "detail": str(x.get("detail") or x.get("summary") or "").strip(),
            "evidence": [str(e)[:300] for e in (x.get("evidence") or [])][:5],
            "confidence": round(max(0.05, min(0.98, float(conf if conf is not None else x.get("confidence", 0.6)))), 2),
            "suggestion": str(x.get("suggestion") or "").strip(),
            "source": "llm",
        }
    out = f(d)
    fs = [f(x) for x in (d.get("findings") or []) if isinstance(x, dict)][:3]
    return {
        "root": out, "findings": fs,
        "why_badcase": str(d.get("why_badcase") or "").strip(),
        "chain_analysis": str(d.get("chain_analysis") or "").strip(),
        "technical_bug": str(d.get("technical_bug") or "").strip(),
        "solution": str(d.get("solution") or "").strip(),
    }


# ---------------------------------------------------------------- 四点式结论（规则兜底）
def _first_sentence(text: str, limit: int = 150) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    m = re.match(r"(.+?[。！？!?])", s)
    out = m.group(1) if m else s
    return out if len(out) <= limit else out[:limit - 1] + "…"


def _fmt_state(st: dict) -> str:
    keys = ("turn_count", "last_intent", "last_topic", "last_need", "last_floor", "last_category",
            "last_max_price", "last_amenities", "compressed_turns")
    parts = []
    for k in keys:
        if k in (st or {}) and st[k] not in (None, "", []):
            v = st[k]
            if isinstance(v, list):
                v = "、".join(map(str, v))
            parts.append(f"{k}={_clip(v, 60)}")
    if (st or {}).get("summary"):
        parts.append(f"summary 长度={len(str(st['summary']))}")
    return "；".join(parts)


def _rule_why_badcase(case: dict, ev: dict, rc: dict) -> str:
    """一句话说明为什么是 badcase（用户视角）。优先用质检理由的第一句，没有质检时按根因类型写。"""
    q = str(case.get("question") or "")
    a = str(case.get("answer") or "")
    jr = str(case.get("judge_reason") or "")
    prev_intent = str((ev.get("prev_assistant") or {}).get("intent_code") or "")
    stage = rc.get("stage") or "unknown"
    label = str(rc.get("label") or "")
    # 有质检/用户反馈的一句话结论时优先使用（质检理由通常已经是精炼的一句话）
    if jr.strip():
        return _first_sentence(jr, 160)
    if "未识别修改式追问" in label or "已识别修改式追问" in label:
        return (f"用户说「{_clip(q, 40)}」是在补充/修改同行人和带娃条件，本应继续上轮"
                f"「{prev_intent or '相关'}」话题，但回复却答偏到别的内容，没解决用户真正的问题。")
    if "槽位继承" in label:
        return f"用户这轮并没有提带娃/相关约束，回复却沿用了过时或错误的人群/设施约束，给出了不贴合本轮需求的内容。"
    if "指代" in label:
        return f"用户说「{_clip(q, 40)}」是在指代上轮提到的门店/对象，但回复没有落到对应实体上，答非所问。"
    if "车位预约" in label:
        return f"用户想预约停车位（「{_clip(q, 40)}」），回复却反问要预约哪家门店，没有给出车位预约的方式。"
    if "模糊表达" in label:
        return f"用户只说「{_clip(q, 40)}」，意图还不明确，系统却直接当成 {case.get('intent_code') or '某个业务'} 处理，没有先问清用户想要什么。"
    if "会员个性化" in label:
        return f"用户想让系统结合本人会员等级算进度，回复却只念了通用升级门槛、让用户自己去 App 查，没解决个性化诉求。"
    if "走失" in label:
        return f"用户说「{_clip(q, 40)}」是在反映儿童走失的紧急情况，回复却当成普通设施查询并说没查到，没有给出任何应急指引。"
    if "停车发票" in label:
        return f"用户要的是停车发票，回复却只给通用开票表单说明，没说明停车发票的获取入口，答非所问。"
    if "领券" in label:
        return f"用户想领停车券，回复只说要留手机号，没说明怎么领、券适用哪些门店，帮助不完整。"
    if "闲聊" in label:
        return f"用户只是轻松地问候/闲聊（「{_clip(q, 30)}」），回复却用固定话术生硬拒绝，没有接住用户话题。"
    if stage == "prompt" and "模板" in label:
        return f"用户明确想找「{_clip(q, 40)}」，回复却只是按楼层罗列门店，没有结合带娃/设施等限定条件说明，答非所问。"
    if stage == "knowledge":
        return f"用户问「{_clip(q, 40)}」，知识库里/资料本应有帮助回答的信息，但回复却称查不到并让用户打服务台，没解决问题。"
    if stage == "unknown":
        if str(case.get("from_user")) == "True" or case.get("user_feedback") == -1:
            return f"用户对回复「{_clip(a, 70)}」点了踩，认为没有解决「{_clip(q, 50)}」的问题。"
        return f"用户问「{_clip(q, 50)}」，但回复「{_clip(a, 70)}」没有很好地回应核心诉求。"
    # 其它有明确质检理由但未命中的分支（上面已优先使用 jr）
    return f"用户问「{_clip(q, 50)}」，但回复「{_clip(a, 70)}」没有解决用户的核心问题。"


def _rule_chain_analysis(case: dict, ev: dict, rc: dict) -> str:
    """日志链路分析：按 用户输入 → 多轮记忆/state → 意图路由 → 检索/执行 → 生成回复 → 质检，引用具体日志值。"""
    q = str(case.get("question") or "")
    a = str(case.get("answer") or "")
    route = str(case.get("route") or "—")
    intent = str(case.get("intent_code") or "—")
    trace = ev.get("trace") or {}
    tsteps = trace.get("trace") or []
    flows = trace.get("flow") or []
    sb = trace.get("state_before") if trace else None
    st = (sb if isinstance(sb, dict) and sb else (ev.get("state") or {})) or {}
    prev = ev.get("prev_assistant") or {}
    prev_user = ev.get("prev_user") or {}
    lines: list[str] = []

    # 1) 用户输入 + 上轮上下文
    lines.append(f"【1. 用户输入】用户本轮：「{_clip(q, 160)}」")
    if prev:
        lines.append(
            f"【2. 多轮上下文】上一轮用户：「{_clip(prev_user.get('content'), 90) or '（无）'}」；"
            f"上轮助手落库 route={prev.get('route') or '—'}、intent={prev.get('intent_code') or '—'}。"
            f"本轮助手落库 route={route}、intent={intent}。"
        )
    else:
        lines.append(f"【2. 多轮上下文】该会话此前无助手回复记录；本轮落库 route={route}、intent={intent}。")

    # 2) state 快照
    st_txt = _fmt_state(st)
    src = ev.get("state_source") or "conversation.state"
    lines.append(f"【3. 记忆状态】{src}：{st_txt or '（空 / 无可读字段）'}")

    # 3) 本轮执行轨迹
    if tsteps:
        steps = []
        for s in tsteps[:14]:
            step = str(s.get("step") or "")
            note = str(s.get("note") or "")
            steps.append(step + (f"（{_clip(note, 70)}）" if note else ""))
        lines.append("【4. 本轮执行轨迹 trace】" + " → ".join(steps) + (" → …" if len(tsteps) > 14 else ""))
        key_flows = []
        for f in flows:
            fn = str(f.get("fn") or "")
            if any(k in fn for k in ("intent_engine.recognize", "extract_slots", "retrieval.search", "generation.stream",
                                     "query_decompose", "llm_intent", "capabilities.execute", "service_form")):
                key_flows.append(f"{fn}：{_clip(f.get('arg'), 70)} → {_clip(f.get('ret'), 110)}")
        if key_flows:
            lines.append("【5. 关键 flow】" + "；".join(key_flows[:4]))
    else:
        lines.append("【4. 本轮执行轨迹 trace】该 case 早于 turn_trace_log 落库上线，本轮无 trace/flow 可回放；"
                     "以下依据落库的消息 route/intent、会话 state、回复文本与质检结论推断，不能臆造具体 trace 步骤。")

    # 4) 最终回复 + 质检
    lines.append(f"【6. 最终回复】系统记录 route={route}、intent={intent}，回复原文：「{_clip(a, 220)}」。")
    if case.get("judge_reason") or case.get("judge_issues"):
        jtxt = str(case.get("judge_reason") or "")
        issues = "；".join(str(x) for x in (case.get("judge_issues") or [])[:2])
        lines.append(f"【7. 质检结论】{_clip(jtxt, 160)}" + (f"（要点：{_clip(issues, 160)}）" if issues else "")
                     + f"；Judge 评分 {case.get('judge_score')}，passed={case.get('judge_passed')}。")
    elif case.get("from_user"):
        lines.append("【7. 用户反馈】用户对这条回复点了踩（未解决用户问题）；无自动质检结论。")
    else:
        lines.append("【7. 质检结论】（无自动质检记录）")

    # 5) 错误定位
    lines.append(f"【8. 链路错误定位】{rc.get('label') or ''}。{rc.get('detail') or ''}")
    return "\n".join(lines)


def _rule_four_parts(case: dict, ev: dict, rc: dict) -> dict:
    why = _rule_why_badcase(case, ev, rc)
    chain = _rule_chain_analysis(case, ev, rc)
    mech = str(rc.get("mechanism") or "").strip()
    detail = str(rc.get("detail") or "").strip()
    tech = f"{mech}：{detail}" if mech and mech not in detail else (detail or mech or "现有日志不足以定位到具体技术机制。")
    solution = str(rc.get("suggestion") or "").strip() or "补充本轮 trace 日志后重新分析；或人工查看完整对话后修复对应机制。"
    return {"why_badcase": why, "chain_analysis": chain, "technical_bug": tech, "solution": solution}


# ---------------------------------------------------------------- 综合入口
def _merge_findings(rule_findings: list[dict], llm_items: list[dict]) -> list[dict]:
    seen: list[tuple[str, str]] = []
    merged: list[dict] = []
    for item in list(rule_findings) + list(llm_items):
        key = (str(item.get("stage")), str(item.get("mechanism"))[:60])
        if key in seen:
            continue
        seen.append(key)
        merged.append(item)
    merged.sort(key=lambda f: -float(f.get("confidence") or 0))
    return merged[:8]


def _attribution_of(rc: dict) -> str:
    label = str(rc.get("label") or "").strip()
    if not label:
        label = f"{rc.get('stage', 'unknown')} · {rc.get('mechanism', '')}"
    return label[:220]


async def diagnose(case: dict, *, use_llm: bool = True) -> dict:
    """完整诊断：收集证据 → 规则诊断 → （可选）LLM 复核 → 合并。"""
    ev = collect_evidence(case)
    rule = rule_diagnose(case, ev)
    llm_raw = None
    if use_llm:
        llm_raw = await llm_diagnose(case, ev, rule)
    llm_norm = _norm_llm(llm_raw["raw"]) if (llm_raw or {}).get("ok") else None

    rule_findings = list(rule.get("findings") or [])
    llm_findings = (llm_norm.get("findings") or []) if llm_norm else []
    llm_rc = llm_norm.get("root") if llm_norm else None

    # 根因选择：规则高置信（>=0.8）优先，否则优先可用的 LLM 结论，再退回规则
    rule_rc = rule_findings[0] if rule_findings else None
    if rule_rc and float(rule_rc.get("confidence") or 0) >= 0.8:
        rc = dict(rule_rc); rc["decided_by"] = "rule"
    elif llm_rc:
        rc = dict(llm_rc); rc["decided_by"] = "llm"
    elif rule_rc:
        rc = dict(rule_rc); rc["decided_by"] = "rule"
    else:
        rc = {"stage": "unknown", "mechanism": "", "label": "unknown · 证据不足，暂无法定位具体机制",
              "detail": "现有日志（对话历史、质检、状态、轨迹）不足以判定根因，请人工复核或补充日志。",
              "evidence": [], "confidence": 0.3,
              "suggestion": "补充本轮 trace 日志后重新分析；或人工查看完整对话。", "source": "rule",
              "decided_by": "rule"}

    merged = _merge_findings(rule_findings, llm_findings)
    if not merged:
        merged = [rc]

    # 四点式结论：① 为什么是 badcase ② 日志链路分析 ③ 对应技术 bug ④ 解决方案
    # 规则兜底始终可用；LLM 复核且根因阶段一致时，用 LLM 写得更有条理的版本覆盖对应字段
    four = _rule_four_parts(case, ev, rc)
    if llm_norm and str((llm_rc or {}).get("stage") or "") == str(rc.get("stage") or ""):
        for k in ("why_badcase", "chain_analysis", "technical_bug", "solution"):
            v = str(llm_norm.get(k) or "").strip()
            if v:
                four[k] = v

    # 证据包（精简后可入库/展示）
    trace = ev.get("trace") or {}
    evidence_pack = {
        "messages": [
            {"id": m.get("id"), "role": m.get("role"), "route": m.get("route"),
             "intent_code": m.get("intent_code"), "content": _clip(m.get("content"), 360)}
            for m in (ev.get("messages") or [])[-12:]
        ],
        "state": {k: v for k, v in (ev.get("state") or {}).items()
                  if k in ("turn_count", "last_intent", "last_topic", "last_need", "last_floor",
                           "last_category", "last_max_price", "last_amenities", "last_stores",
                           "summary", "compressed_turns")},
        "state_source": ev.get("state_source"),
        "has_turn_trace": bool(trace),
        "trace_steps": [{"step": s.get("step"), "note": _clip(s.get("note"), 220), "ms": s.get("ms")}
                        for s in (trace.get("trace") or [])[:50]],
        "flow": [{"fn": f.get("fn"), "arg": _clip(f.get("arg"), 140), "ret": _clip(f.get("ret"), 200)}
                 for f in (trace.get("flow") or [])[:30]],
        "state_before": trace.get("state_before"),
        "state_after": trace.get("state_after"),
        "react_runs": ev.get("react_runs") or [],
        "miss_logs": ev.get("miss_logs") or [],
        "review_log": ev.get("review_log"),
    }

    out = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "engine": "rules+llm" if llm_norm else "rules",
        "root_cause": rc,
        "findings": merged,
        "notes": rule.get("notes") or [],
        "llm": ({"ok": True, "root": llm_rc,
                 "findings": llm_findings} if llm_norm else
                ({"ok": False, "error": (llm_raw or {}).get("error", "")} if use_llm else None)),
        "evidence": evidence_pack,
        "attribution": _attribution_of(rc),
        # 四点式结论（面板按 1/2/3/4 展开）
        "why_badcase": four["why_badcase"],
        "chain_analysis": four["chain_analysis"],
        "technical_bug": four["technical_bug"],
        "solution": four["solution"],
    }
    return out
