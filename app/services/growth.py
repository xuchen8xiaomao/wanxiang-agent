# -*- coding: utf-8 -*-
"""P0 增长底座：全链路埋点、首访激活、漏斗驾驶舱与商户价值周报。

埋点只存元数据（事件/意图/延迟/卡片名等），不复制聊天正文、车牌等敏感内容。
任何埋点异常都被吞掉，绝不影响真实对话与办理。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.config import settings

TZ = ZoneInfo("Asia/Shanghai")

EVENT_LABELS: dict[str, str] = {
    "session_start": "进入会话",
    "user_message": "用户提问",
    "assistant_reply": "助手回复",
    "card_impression": "卡片曝光",
    "card_click": "卡片点击",
    "action_impression": "按钮曝光",
    "action_click": "按钮点击",
    "form_impression": "表单曝光",
    "form_start": "开始填表",
    "form_submit_success": "表单提交成功",
    "bind_plate_success": "绑定车牌成功",
    "feedback_up": "点赞有用",
    "feedback_down": "点踩没用",
    "followup_click": "点击追问建议",
    "quick_prompt_click": "点击快捷问题",
    "activation": "首访激活",
}

# 前端可上报的白名单事件（后端权威事件由服务端直接写）
CLIENT_EVENTS = frozenset({
    "card_click", "action_click", "form_start", "followup_click", "quick_prompt_click",
})
# 能触发激活的“价值动作”：点击卡片/操作按钮、开始填表、预约等表单提交成功、绑牌成功
VALUE_ACTION_EVENTS = ("card_click", "action_click", "form_start", "form_submit_success", "bind_plate_success")

_GREETING_ONLY = re.compile(
    r"^(?:你好|您好|hi|hello|嗨|哈喽|在吗|有人吗|谢谢|谢谢你|谢谢你呀|感谢|好的|好|行|可以|嗯|嗯嗯|哦|噢|ok|okay|收到|明白了?)+$",
    re.I,
)


def _db():
    import psycopg
    return psycopg.connect(settings.pg_dsn, autocommit=True, connect_timeout=3)


def _project() -> str:
    return getattr(settings, "project_code", "mh_sy")


def _clip(v: Any, n: int) -> str:
    return str(v or "")[:n]


def _rate(a: float, b: float) -> float:
    return round(100.0 * float(a) / float(b), 1) if b else 0.0


def is_meaningful_message(text: str) -> bool:
    """是否是有信息量的用户表达（排除纯问候/谢谢/单字确认），用于激活的“正向追问”。"""
    s = re.sub(r"[\s，,。.!！?？~～…]+", "", str(text or ""))
    if len(s) < 2:
        return False
    if _GREETING_ONLY.fullmatch(s):
        return False
    return True


def is_effective_reply(done: dict | None, answer_chars: int) -> bool:
    """是否给到了“有效回答”：有实际文案、非纯问候/投诉安抚/兜底/域外闲聊。

    不把一次兜底或寒暄算成有效回答；安全应急指引等有实质内容的 X 链路仍算有效。
    """
    d = done or {}
    if int(answer_chars or 0) < 8:
        return False
    intent = str(d.get("intent") or "")
    source = str(d.get("source") or "")
    if intent in ("greeting", "chitchat", "complaint", "fallback", "human_transfer", "out_of_domain", "unknown"):
        return False
    if source in ("fallback", "llm_fallback_template", "template_fallback"):
        return False
    return bool(intent)


def prompt_version(key: str = "generation.system") -> str:
    """当前生效 Prompt 的短指纹（随后台 Prompt 覆盖/代码默认变化而变），用于版本归因。"""
    try:
        from app.services import prompt_store
        eff = next((x.get("effective") or "" for x in prompt_store.list_prompts() if x.get("key") == key), "")
        return "gen-" + hashlib.sha1(eff.encode("utf-8")).hexdigest()[:8] if eff else ""
    except Exception:
        return ""


def _safe_meta(meta: dict | None) -> str:
    try:
        return json.dumps(meta or {}, ensure_ascii=False, default=str)
    except Exception:
        return "{}"


def track(event_name: str, *, visitor_id: str = "", conversation_id: str = "", member_id: str | None = None,
          message_id: int | None = None, intent_code: str = "", route: str = "", entry: str = "",
          experiment_group: str = "default", prompt_version: str = "", value_num: float | None = None,
          metadata: dict | None = None) -> bool:
    """写一条增长事件；仅 prod 生效，异常静默返回 False，不影响业务。"""
    if getattr(settings, "mode", "demo") != "prod":
        return False
    name = _clip(event_name, 64)
    if not name:
        return False
    visitor = _clip(visitor_id, 128) or (_clip("conv:" + conversation_id, 128) if conversation_id else "")
    if not visitor:
        return False
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO growth_event(project_code,event_name,visitor_id,conversation_id,member_id,message_id,
                                                intent_code,route,entry,experiment_group,prompt_version,value_num,metadata)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                    [_project(), name, visitor, _clip(conversation_id, 128), member_id, message_id,
                     _clip(intent_code, 64), _clip(route, 16), _clip(entry, 64), _clip(experiment_group, 32) or "default",
                     _clip(prompt_version, 64), value_num, _safe_meta(metadata)])
        return True
    except Exception:
        return False


def ensure_session(visitor_id: str, conversation_id: str, member_id: str | None = None, entry: str = "") -> bool:
    """确保该会话有 session_start（幂等）；is_first_visit 用于区分新/老访客与首访激活队列。"""
    if getattr(settings, "mode", "demo") != "prod" or not visitor_id or not conversation_id:
        return False
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM growth_event WHERE project_code=%s AND visitor_id=%s AND conversation_id=%s AND event_name='session_start' LIMIT 1",
                            [_project(), visitor_id, conversation_id])
                if cur.fetchone():
                    return False
                cur.execute("SELECT 1 FROM growth_event WHERE project_code=%s AND visitor_id=%s AND event_name='session_start' LIMIT 1",
                            [_project(), visitor_id])
                first = cur.fetchone() is None
        return track("session_start", visitor_id=visitor_id, conversation_id=conversation_id, member_id=member_id,
                     entry=entry, metadata={"is_first_visit": first, "entry": entry or "unknown"})
    except Exception:
        return False


def maybe_activate(visitor_id: str, conversation_id: str) -> dict | None:
    """检查并写入首访激活。

    定义（首访会话内）：先获得一次有效回答，之后发生任一价值动作
    （点击卡片/按钮、开始填表、表单提交成功、绑牌成功）或发出了第二个有意义的追问。
    仅访客的第一个会话计入“首访激活”；每位访客只记一次。
    """
    if getattr(settings, "mode", "demo") != "prod" or not visitor_id or not conversation_id:
        return None
    project = _project()
    created = None
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM growth_activation WHERE project_code=%s AND visitor_id=%s", [project, visitor_id])
                if cur.fetchone():
                    return None
                cur.execute("""SELECT conversation_id,member_id,entry,prompt_version,metadata,created_at FROM growth_event
                               WHERE project_code=%s AND visitor_id=%s AND event_name='session_start'
                               ORDER BY created_at ASC,id ASC LIMIT 1""", [project, visitor_id])
                first = cur.fetchone()
                if not first or str(first[0]) != str(conversation_id):
                    return None
                first_conv, member_id, entry, pver, sess_meta, _sess_at = first
                entry = entry or (sess_meta or {}).get("entry") or ""
                cur.execute("""SELECT id,created_at,intent_code,route,prompt_version FROM growth_event
                               WHERE project_code=%s AND visitor_id=%s AND conversation_id=%s
                                 AND event_name='assistant_reply' AND metadata->>'effective'='true'
                               ORDER BY id ASC LIMIT 1""", [project, visitor_id, conversation_id])
                eff = cur.fetchone()
                if not eff:
                    return None
                eff_id, _eff_at, eff_intent, eff_route, eff_pver = eff
                pver = eff_pver or pver
                cur.execute("""SELECT id,created_at,event_name FROM growth_event
                               WHERE project_code=%s AND visitor_id=%s AND conversation_id=%s
                                 AND event_name = ANY(%s) ORDER BY id ASC LIMIT 1""",
                            [project, visitor_id, conversation_id, list(VALUE_ACTION_EVENTS)])
                val = cur.fetchone()
                cur.execute("""SELECT id,created_at FROM growth_event
                               WHERE project_code=%s AND visitor_id=%s AND conversation_id=%s
                                 AND event_name='user_message' AND metadata->>'meaningful'='true'
                               ORDER BY id ASC""", [project, visitor_id, conversation_id])
                msgs = cur.fetchall() or []
                follow = next((m for m in msgs[1:] if m[0] > eff_id), None)
                candidates = []
                if val:
                    candidates.append((val[1], val[0], val[2]))
                if follow:
                    candidates.append((follow[1], follow[0], "followup"))
                if not candidates:
                    return None
                trigger_at, trigger_id, triggered_by = min(candidates, key=lambda x: (x[0], x[1]))
                cur.execute("""SELECT min(created_at) FROM growth_event WHERE project_code=%s AND visitor_id=%s
                                 AND conversation_id=%s AND event_name='user_message' AND metadata->>'meaningful'='true'""",
                            [project, visitor_id, conversation_id])
                first_q = cur.fetchone()[0]
                cur.execute("""INSERT INTO growth_activation(project_code,visitor_id,conversation_id,member_id,first_session_id,
                                                              first_question_at,first_value_at,activated_by,entry,prompt_version)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (project_code,visitor_id) DO NOTHING RETURNING visitor_id""",
                            [project, visitor_id, str(conversation_id), member_id, str(first_conv), first_q, trigger_at,
                             triggered_by, entry, pver])
                inserted = cur.fetchone()
                if inserted:
                    created = {"activated": True, "visitor_id": visitor_id, "conversation_id": str(conversation_id),
                               "activated_by": triggered_by, "triggered_event_id": trigger_id}
                    cur.execute("""INSERT INTO growth_event(project_code,event_name,visitor_id,conversation_id,member_id,
                                                              intent_code,route,entry,prompt_version,metadata)
                                   VALUES (%s,'activation',%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                                [project, visitor_id, str(conversation_id), member_id, eff_intent, eff_route, entry, pver,
                                 _safe_meta({"activated_by": triggered_by, "triggered_event_id": trigger_id,
                                             "is_first_visit": True})])
    except Exception:
        return None
    return created


# ---------------------------------------------------------------- 新手/回访欢迎与入口场景
_WELCOME_BASE = [
    {"icon": "路", "label": "规划逛场路线", "query": "规划逛场路线", "desc": "时间线 · 店铺卡片 · 权益"},
    {"icon": "店", "label": "找家好吃的店", "query": "3楼有什么适合带娃的餐厅", "desc": "按楼层、品类、场景推荐"},
    {"icon": "停", "label": "停车与到达", "query": "我的停车费多少", "desc": "查停车费、计费规则"},
    {"icon": "卡", "label": "会员权益", "query": "金卡有什么权益", "desc": "卡级礼遇、积分与优惠"},
]
_ENTRY_ORDER = {
    "parking": ["停车与到达", "规划逛场路线", "找家好吃的店", "会员权益"],
    "parking_lot": ["停车与到达", "规划逛场路线", "找家好吃的店", "会员权益"],
    "dining": ["找家好吃的店", "规划逛场路线", "停车与到达", "会员权益"],
    "restaurant": ["找家好吃的店", "规划逛场路线", "停车与到达", "会员权益"],
    "member": ["会员权益", "找家好吃的店", "停车与到达", "规划逛场路线"],
    "service_desk": ["找家好吃的店", "停车与到达", "会员权益", "规划逛场路线"],
}


def welcome_payload(visitor_id: str = "", entry: str = "") -> dict:
    """首会话/回访欢迎内容：按访客阶段、入口场景定制问候与可点击的第一步。"""
    entry = _clip(entry, 64) or "admin_console"
    asked = activated = False
    if visitor_id and getattr(settings, "mode", "demo") == "prod":
        try:
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM growth_event WHERE project_code=%s AND visitor_id=%s AND event_name='user_message' LIMIT 1",
                                [_project(), visitor_id])
                    asked = cur.fetchone() is not None
                    cur.execute("SELECT 1 FROM growth_activation WHERE project_code=%s AND visitor_id=%s", [_project(), visitor_id])
                    activated = cur.fetchone() is not None
        except Exception:
            pass
    prompts = list(_WELCOME_BASE)
    order = [x["label"] for x in _WELCOME_BASE]
    if entry in _ENTRY_ORDER:
        prompts.sort(key=lambda x: _ENTRY_ORDER[entry].index(x["label"]) if x["label"] in _ENTRY_ORDER[entry] else 99)
        order = [x["label"] for x in prompts]
    if not asked:
        headline = "第一次来？直接点一个想做的，或者告诉我您今天想怎么逛"
        subtitle = "我是小尚，北京时尚购物中心的逛场助手。不用记命令，点下面的快捷入口或直接说需求就能开始；找店找美食、停车、会员权益和商场服务都可以交给我。"
        stage = "new"
    elif not activated:
        headline = "欢迎回来，今天想先逛哪儿？"
        subtitle = "上次聊到哪儿都记得。您可以点一个场景马上开始，也可以直接问我营业时间、停车、餐厅或会员权益。"
        stage = "returning"
    else:
        headline = "欢迎回来，今天还想逛点什么？"
        subtitle = "我是小尚。想找店、找好吃的、查停车或会员服务，直接告诉我就好；有新想法也可以从下面随便挑一个。"
        stage = "activated"
    return {"ok": True, "stage": stage, "is_new": not asked, "activated": activated, "entry": entry,
            "headline": headline, "subtitle": subtitle, "prompts": prompts}


# ---------------------------------------------------------------- 指标聚合
def _window(days: int, offset: int = 0) -> tuple[int, int]:
    """当前/上一周期窗口（以 now 为终点，单位天）：返回 (更早的天数, 更近的天数)。"""
    days = max(1, min(int(days or 7), 90))
    return ((offset + 1) * days, offset * days)


def _snapshot(cur, days: int, offset: int = 0) -> dict:
    lower, upper = _window(days, offset)
    win = "created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)"
    base = [_project(), lower, upper]
    cur.execute(f"""
        SELECT
          count(DISTINCT visitor_id) FILTER (WHERE event_name='session_start') AS visitors,
          count(DISTINCT conversation_id) FILTER (WHERE event_name='session_start') AS sessions,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='session_start' AND metadata->>'is_first_visit'='true') AS new_visitors,
          count(*) FILTER (WHERE event_name='user_message') AS user_messages,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='user_message' AND metadata->>'meaningful'='true') AS asked_visitors,
          count(*) FILTER (WHERE event_name='assistant_reply') AS assistant_replies,
          count(*) FILTER (WHERE event_name='assistant_reply' AND metadata->>'effective'='true') AS effective_replies,
          count(*) FILTER (WHERE event_name='assistant_reply' AND COALESCE(metadata->>'effective','false')<>'true') AS ineffective_replies,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='assistant_reply' AND metadata->>'effective'='true') AS effective_visitors,
          count(*) FILTER (WHERE event_name='card_impression') AS card_impressions,
          count(*) FILTER (WHERE event_name='card_click') AS card_clicks,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='card_click') AS card_click_visitors,
          count(*) FILTER (WHERE event_name='action_impression') AS action_impressions,
          count(*) FILTER (WHERE event_name='action_click') AS action_clicks,
          count(*) FILTER (WHERE event_name='form_impression') AS form_impressions,
          count(*) FILTER (WHERE event_name='form_start') AS form_starts,
          count(*) FILTER (WHERE event_name='form_submit_success') AS form_submit_success,
          count(*) FILTER (WHERE event_name='bind_plate_success') AS bind_plate_success,
          count(*) FILTER (WHERE event_name='feedback_up') AS feedback_up,
          count(*) FILTER (WHERE event_name='feedback_down') AS feedback_down,
          count(*) FILTER (WHERE event_name='followup_click') AS followup_clicks,
          count(DISTINCT visitor_id) FILTER (WHERE event_name = ANY(%s)) AS value_action_visitors,
          count(DISTINCT visitor_id) FILTER (WHERE event_name IN ('form_submit_success','bind_plate_success')) AS completed_visitors,
          coalesce(sum((metadata->>'tokens')::numeric) FILTER (WHERE event_name='assistant_reply'),0) AS total_tokens,
          coalesce(avg((metadata->>'latency_ms')::numeric) FILTER (WHERE event_name='assistant_reply'),0) AS avg_latency_ms,
          coalesce(avg((metadata->>'tokens')::numeric) FILTER (WHERE event_name='assistant_reply'),0) AS avg_tokens
        FROM growth_event WHERE project_code=%s AND {win}
    """, [list(VALUE_ACTION_EVENTS), *base])
    row = cur.fetchone()
    cols = [d.name for d in cur.description]
    m = {k: (float(v) if k in ("total_tokens", "avg_latency_ms", "avg_tokens") else int(v or 0)) for k, v in zip(cols, row)}
    cur.execute("""SELECT count(*) FROM growth_activation WHERE project_code=%s
                   AND activated_at > now() - make_interval(days => %s) AND activated_at <= now() - make_interval(days => %s)""",
                [_project(), lower, upper])
    m["activated_visitors"] = int(cur.fetchone()[0] or 0)
    cur.execute("SELECT count(*) FROM growth_activation WHERE project_code=%s", [_project()])
    m["total_activated"] = int(cur.fetchone()[0] or 0)
    m["effective_answer_rate"] = _rate(m["effective_replies"], m["assistant_replies"])
    m["first_visit_activation_rate"] = _rate(m["activated_visitors"], m["new_visitors"])
    m["activation_rate"] = _rate(m["activated_visitors"], m["visitors"])
    m["value_action_rate"] = _rate(m["value_action_visitors"], m["asked_visitors"])
    m["card_ctr"] = _rate(m["card_clicks"], m["card_impressions"])
    m["action_ctr"] = _rate(m["action_clicks"], m["action_impressions"])
    m["completed_actions"] = m["form_submit_success"] + m["bind_plate_success"]
    m["satisfaction_rate"] = _rate(m["feedback_up"], m["feedback_up"] + m["feedback_down"])
    m["cost_per_effective_token"] = round(m["total_tokens"] / m["effective_replies"], 1) if m["effective_replies"] else 0.0
    return m


def _daily(cur, days: int) -> list[dict]:
    lower, upper = _window(days, 0)
    cur.execute("""
        SELECT to_char(created_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD') d,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='session_start') visitors,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='user_message' AND metadata->>'meaningful'='true') asked,
          count(DISTINCT visitor_id) FILTER (WHERE event_name='assistant_reply' AND metadata->>'effective'='true') effective,
          count(DISTINCT visitor_id) FILTER (WHERE event_name = ANY(%s)) value_actions
        FROM growth_event WHERE project_code=%s AND created_at > now() - make_interval(days => %s)
                             AND created_at <= now() - make_interval(days => %s)
        GROUP BY 1 ORDER BY 1
    """, [list(VALUE_ACTION_EVENTS), _project(), lower, upper])
    by = {}
    for d, visitors, asked, effective, va in cur.fetchall():
        by[d] = {"date": d, "visitors": int(visitors or 0), "asked": int(asked or 0),
                 "effective": int(effective or 0), "activated": 0, "value_actions": int(va or 0)}
    cur.execute("""SELECT to_char(activated_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD'), count(*)
                   FROM growth_activation WHERE project_code=%s AND activated_at > now() - make_interval(days => %s)
                     AND activated_at <= now() - make_interval(days => %s) GROUP BY 1""", [_project(), lower, upper])
    for d, n in cur.fetchall():
        by.setdefault(d, {"date": d, "visitors": 0, "asked": 0, "effective": 0, "activated": 0, "value_actions": 0})["activated"] = int(n or 0)
    return [by[k] for k in sorted(by)]


def _intents(cur, days: int) -> list[dict]:
    lower, upper = _window(days, 0)
    cur.execute("""SELECT intent_code, count(*) replies,
                     count(*) FILTER (WHERE metadata->>'effective'='true') effective,
                     coalesce(avg((metadata->>'latency_ms')::numeric),0) avg_ms
                   FROM growth_event WHERE project_code=%s AND event_name='assistant_reply'
                     AND created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)
                   GROUP BY 1 ORDER BY replies DESC, intent_code LIMIT 12""", [_project(), lower, upper])
    try:
        from app.core.nlu import NAME_OF
    except Exception:
        NAME_OF = {}
    rows = []
    for code, replies, effective, avg_ms in cur.fetchall():
        code = str(code or "unknown")
        rows.append({"intent_code": code, "label": NAME_OF.get(code) or code, "replies": int(replies or 0),
                     "effective": int(effective or 0), "avg_ms": round(float(avg_ms or 0), 1)})
    return rows


def _compare(cur: dict, prev: dict) -> dict:
    out = {}
    pct_keys = ("visitors", "sessions", "new_visitors", "user_messages", "effective_replies", "card_clicks",
                "action_clicks", "form_submit_success", "bind_plate_success", "completed_actions", "total_tokens")
    pp_keys = ("effective_answer_rate", "first_visit_activation_rate", "value_action_rate", "card_ctr", "satisfaction_rate")
    for k in pct_keys:
        c, p = float(cur.get(k) or 0), float(prev.get(k) or 0)
        out[k] = {"current": cur.get(k, 0), "previous": prev.get(k, 0),
                  "delta_pct": round(100.0 * (c - p) / p, 1) if p else None}
    for k in pp_keys:
        c, p = float(cur.get(k) or 0), float(prev.get(k) or 0)
        out[k] = {"current": cur.get(k, 0), "previous": prev.get(k, 0), "delta_pp": round(c - p, 1)}
    return out


def overview(days: int = 7) -> dict:
    """增长驾驶舱聚合：指标、漏斗、趋势、需求热度、环比、周报 Markdown。"""
    days = max(1, min(int(days or 7), 90))
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT now()")
                now = cur.fetchone()[0]
                cur_m = _snapshot(cur, days, 0)
                prev_m = _snapshot(cur, days, 1)
                daily = _daily(cur, days)
                intents = _intents(cur, days)
        funnel = [
            {"key": "visitors", "label": "进入会话", "desc": "有 session_start 的访客", "count": cur_m["visitors"]},
            {"key": "asked", "label": "真实提问", "desc": "发出有信息量的提问", "count": cur_m["asked_visitors"]},
            {"key": "effective", "label": "获得有效回答", "desc": "回复有实质内容且非兜底/寒暄", "count": cur_m["effective_visitors"]},
            {"key": "activated", "label": "首访激活", "desc": "有效回答后点击/开始填表/完成行动，或发出第二个有意义追问", "count": cur_m["activated_visitors"]},
            {"key": "completed", "label": "完成深度行动", "desc": "表单提交成功 / 绑定车牌成功", "count": cur_m["completed_visitors"]},
        ]
        prev = 0
        for i, step in enumerate(funnel):
            step["rate_from_prev"] = _rate(step["count"], prev) if i else (100.0 if step["count"] else 0.0)
            step["rate_from_top"] = _rate(step["count"], funnel[0]["count"])
            prev = step["count"]
        data = {
            "ok": True, "days": days, "generated_at": now.isoformat() if hasattr(now, "isoformat") else str(now),
            "generated_at_local": now.astimezone(TZ).strftime("%Y-%m-%d %H:%M") if hasattr(now, "astimezone") else str(now),
            "metrics": cur_m, "previous": prev_m, "compare": _compare(cur_m, prev_m),
            "funnel": funnel, "daily": daily, "intents": intents,
            "definitions": {
                "effective_answer": "助手回复有至少 8 字实质文本，且意图不是 greeting/chitchat/complaint/fallback/human_transfer/out_of_domain；X 链路的应急指引等实质答案仍算有效。",
                "activation": "仅访客的第一个会话：先获得一次有效回答，之后点击卡片/操作按钮、开始填表、表单提交成功、绑牌成功，或发出第二个有信息量的追问（排除纯问候/谢谢/单字确认）。每位访客只记一次。",
                "value_action_rate": "本期发生价值动作的访客数 ÷ 本期有真实提问的访客数。",
                "first_visit_activation_rate": "本期首访激活人数 ÷ 本期首次访问访客数。",
            },
        }
        data["report_markdown"] = build_report(data)
        return data
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "days": days}


def _fmt_int(v: Any) -> str:
    try:
        return f"{int(round(float(v or 0))):,}"
    except Exception:
        return "0"


def build_report(data: dict) -> str:
    """把驾驶舱数据写成商户能直接看的价值周报（Markdown，适合复制到企业微信/飞书或导出 PDF）。"""
    m = data.get("metrics") or {}
    cmp_ = data.get("compare") or {}

    def delta_text(key: str, pp: bool = False) -> str:
        c = cmp_.get(key) or {}
        if pp:
            d = c.get("delta_pp")
            if d is None:
                return ""
            return f"（较上期 {'+' if d >= 0 else ''}{d} 个百分点）"
        d = c.get("delta_pct")
        if d is None:
            return ""
        return f"（较上期 {'+' if d >= 0 else ''}{d}%）"

    days = data.get("days") or 7
    funnel_lines = ["| 阶段 | 人数 | 较上一阶段 | 较首次进入 |", "| --- | ---: | ---: | ---: |"]
    for s in data.get("funnel") or []:
        funnel_lines.append(f"| {s['label']} | {_fmt_int(s['count'])} | {s['rate_from_prev']}% | {s['rate_from_top']}% |")
    demand_lines = ["| 需求 | 回答数 | 有效回答 | 平均耗时 |", "| --- | ---: | ---: | ---: |"]
    for it in (data.get("intents") or [])[:8]:
        demand_lines.append(f"| {it['label']} | {_fmt_int(it['replies'])} | {_fmt_int(it['effective'])} | {it['avg_ms']} ms |")
    if len(demand_lines) == 2:
        demand_lines.append("| （本期暂无对话数据） | 0 | 0 | — |")
    issues = []
    if m.get("ineffective_replies", 0):
        issues.append(f"{_fmt_int(m['ineffective_replies'])} 条回复为无效/兜底/寒暄，占全部回复的 {round(100 - m.get('effective_answer_rate', 0), 1)}%，建议回看 Badcase 与未命中知识。")
    if m.get("feedback_down", 0):
        issues.append(f"收到 {_fmt_int(m['feedback_down'])} 次「没用」反馈，建议逐条进入 Badcase 归因。")
    if m.get("action_clicks", 0) and m.get("action_ctr", 0) < 5:
        issues.append(f"操作按钮点击率仅 {m['action_ctr']}%，可检查按钮文案、位置或是否真正可办理。")
    if m.get("form_impressions", 0) and m.get("form_starts", 0) == 0:
        issues.append("已有表单曝光但无人开始填写，建议检查表单入口与必填项是否过重。")
    if not issues:
        issues.append("本期无显著异常；继续保持有效回答与行动转化。")
    top_demand = (data.get("intents") or [{}])[0].get("label") or "—"
    lines = [
        f"# 北京时尚购物中心 · Agent 增长与商户价值周报（近 {days} 天）",
        "",
        f"> 生成时间：{data.get('generated_at_local') or ''}　｜　口径：真实对话与行动埋点，不含评测回放流量",
        "",
        "## 一、本周摘要",
        f"- 共服务 **{_fmt_int(m.get('visitors', 0))} 位用户、{_fmt_int(m.get('sessions', 0))} 个会话**；收到 {_fmt_int(m.get('user_messages', 0))} 条用户消息，产生 {_fmt_int(m.get('effective_replies', 0))} 条有效回答，有效回答率 **{m.get('effective_answer_rate', 0.0)}%**。",
        f"- 本期新访客 {_fmt_int(m.get('new_visitors', 0))} 位，**首访激活率 {m.get('first_visit_activation_rate', 0.0)}%**{delta_text('first_visit_activation_rate', True)}；点击卡片/按钮、开始填表、提交成功或绑牌的价值行动率 **{m.get('value_action_rate', 0.0)}%**。",
        f"- 用户行动：卡片曝光 {_fmt_int(m.get('card_impressions', 0))} 次、点击 {_fmt_int(m.get('card_clicks', 0))} 次（CTR {m.get('card_ctr', 0.0)}%）；表单提交成功 {_fmt_int(m.get('form_submit_success', 0))} 个，绑牌成功 {_fmt_int(m.get('bind_plate_success', 0))} 次。",
        f"- 口碑与成本：有用 {_fmt_int(m.get('feedback_up', 0))} / 没用 {_fmt_int(m.get('feedback_down', 0))}，满意度 {m.get('satisfaction_rate', 0.0)}%；平均回复耗时 {_fmt_int(m.get('avg_latency_ms', 0))} ms，助手侧共消耗约 {_fmt_int(m.get('total_tokens', 0))} tokens，每条有效回答约 {_fmt_int(m.get('cost_per_effective_token', 0))} tokens。",
        f"- 最受关注的需求：**{top_demand}**。",
        "",
        "## 二、用户旅程漏斗（人数）",
        *funnel_lines,
        "",
        "## 三、需求热度 TOP",
        *demand_lines,
        "",
        "## 四、下周优先改进",
        *[f"- {x}" for x in issues],
        "",
        "## 五、口径说明",
        "- 有效回答：回复有实质内容（≥8字），且不是纯问候、闲聊、投诉安抚、兜底或转人工。",
        "- 首访激活：只在访客的第一个会话内计算；先获得有效回答，之后发生价值动作（点卡片/按钮、开始填表、表单提交成功、绑牌成功）或发出第二个有意义追问。",
        "- 数据来自真实聊天与前端行动事件；测试面板回放/离线评测不计入增长报表。",
    ]
    return "\n".join(lines) + "\n"
