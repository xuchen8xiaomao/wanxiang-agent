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
    "entry_exposure": "入口触达曝光",
    "session_start": "进入会话",
    "revisit": "老客复访进入",
    "session_end": "主动结束会话",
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
    "feedback_clear": "取消反馈",
    "followup_click": "点击追问建议",
    "quick_prompt_click": "点击快捷问题",
    "game_start": "互动游戏开始",
    "game_complete": "互动游戏完成",
    "game_to_chat_click": "游戏结果带入提问",
    "activation": "首访激活",
}

# 前端可上报的白名单事件（后端权威事件由服务端直接写）
CLIENT_EVENTS = frozenset({
    "entry_exposure", "card_click", "action_click", "form_start", "followup_click", "quick_prompt_click",
    "game_start", "game_complete", "game_to_chat_click",
})
# 能触发激活的“价值动作”：点击卡片/操作按钮、开始填表、预约等表单提交成功、绑牌成功
VALUE_ACTION_EVENTS = ("card_click", "action_click", "form_start", "form_submit_success", "bind_plate_success")

_GREETING_ONLY = re.compile(
    r"^(?:你好|您好|hi|hello|嗨|哈喽|在吗|有人吗|谢谢|谢谢你|谢谢你呀|感谢|好的|好|行|可以|嗯|嗯嗯|哦|噢|ok|okay|收到|明白了?)+$",
    re.I,
)
# 续聊动因分类：钩子（助手主动抛出下一步邀请/问题）与供给（承接上轮给出的信息）
_HOOK_OFFER = re.compile(
    r"要不要|需要我|想不想|可以帮您|我可以帮|需要的话|随时告诉我|还可以帮|也可以帮|您看要不要|要我帮|"
    r"您想|您希望|您更想|如果有需要|可以告诉我|告诉我.{0,12}(?:帮|再)|点击.{0,8}(?:按钮|下方|这里)"
)
_ACCEPT_HOOK = re.compile(r"^(?:好|好的|好呀|可以|行|要|需要|那就|帮我|看看吧|看看|说一下|说说|是的|对|嗯|ok|行吧|麻烦了|有劳)", re.I)
# 强指代/省略/修订：本身就必须依赖上轮供给才能理解。
_SUPPLY_REF = re.compile(
    r"那家|这家|那款|这个|那个|它|它们|那边|这里|刚才|上面|前面|这几家|这两个|第一个|第二家|"
    r"还是|算了|改成|换成|再推荐|还有吗|还有别的|还有没有|怎么样|好吃吗|呢[？?]?"
)
# 弱属性追问：只有极短省略句（如“几点关门？”“有宝宝椅吗？”）才按承接上轮处理；
# 带完整新主语的独立问题（如“商场营业时间是几点”“停车怎么收费”）必须归 new_topic。
_WEAK_SUPPLY_REF = re.compile(
    r"几点|多少钱|在哪|(?:能|可以|有|要).{0,8}(?:吗|么)|吗|么|呢|多少|哪里|哪家|怎么|能不能|有没有|好不好|行不行|贵不贵"
)
_NEW_TOPIC_HINT = re.compile(
    r"停车|缴费|积分|会员|发票|开票|营业时间|商场|客服|投诉|售后|wifi|Wi-?Fi|母婴室|洗手间|卫生间|电梯|地铁|公交|打车|失物|广播|寄存|充电宝|急救|药|婴儿车|轮椅",
    re.I,
)


# 动态意图（未在 intent 配置表中）及系统意图的中文话题名；退出会话表不直接暴露英文枚举。
_EXTRA_INTENT_LABELS = {
    "clarify": "需要澄清", "greeting": "问候寒暄", "chitchat": "闲聊", "complaint": "投诉安抚",
    "fallback": "兜底/未命中", "human_transfer": "转人工", "out_of_domain": "域外问题", "unknown": "未知话题",
    "emergency_lost_person": "紧急求助·人员走失", "parking_reserve": "车位预约", "service_reserve": "预约/订位",
    "service_invoice": "开具发票", "after_sale_return": "退换货", "activity_coupon": "领券", "service_navigate": "场内导航",
    "member_balance": "积分/余额查询", "payment_pay": "停车缴费支付",
}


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


def _norm_text(s: str) -> str:
    return re.sub(r"[\s，,。.!！?？~～…：:；;\"'“”‘’]+", "", str(s or "")).lower()


def last_hook_meta(visitor_id: str, conversation_id: str) -> dict:
    """读取最近一条 assistant_reply 的钩子元数据（结构化按钮/表单/追问建议/text_offer）。"""
    if getattr(settings, "mode", "demo") != "prod" or not conversation_id:
        return {}
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT metadata FROM growth_event WHERE project_code=%s AND conversation_id=%s
                                 AND event_name='assistant_reply' ORDER BY id DESC LIMIT 1""", [_project(), conversation_id])
                row = cur.fetchone()
        return (row[0] or {}) if row else {}
    except Exception:
        return {}


def classify_continuation(message: str, history: list[dict] | None, trigger_source: str = "free_text",
                          prev_hook: dict | None = None) -> str:
    """续聊动因初判（只对同一会话首轮之后的有信息量用户消息）。

    返回：''（首轮/非有效）/ supply_followup（承接上轮供给的信息）/ hook_followup（响应助手钩子）/ new_topic。
    规则：显式点击追问建议=钩子；命中上轮按钮/追问建议文案或接受邀请=钩子；
    指代/省略/修订/追问上轮实体属性=供给型续聊；独立新问题=new_topic（不计入两类）。
    """
    if not is_meaningful_message(message):
        return ""
    hist = list(history or [])
    prior_assistant = [m for m in hist if str(m.get("role") or "") == "assistant" and str(m.get("content") or "").strip()]
    if not prior_assistant:
        return ""
    # 历史应以助手上一轮结尾才是同一会话的连续后续
    if hist and str(hist[-1].get("role") or "") != "assistant":
        return ""
    prev_text = str(prior_assistant[-1].get("content") or "")
    msg = str(message or "").strip()
    if str(trigger_source or "") == "hook":
        return "hook_followup"
    meta = prev_hook or {}
    hook_types = list(meta.get("hook_types") or [])
    hook_texts = [str(x) for x in (meta.get("hook_texts") or []) if str(x).strip()]
    nm = _norm_text(msg)
    for ht in hook_texts:
        nh = _norm_text(ht)
        if len(nh) >= 2 and (nm == nh or nh in nm and len(nh) >= 3 or (nm in nh and len(nm) >= 3)):
            return "hook_followup"
    if (hook_types or _HOOK_OFFER.search(prev_text)) and _ACCEPT_HOOK.search(msg):
        return "hook_followup"
    try:
        from app.core import memory
        if memory.is_revision(msg):
            return "supply_followup"
    except Exception:
        pass
    if _SUPPLY_REF.search(msg):
        return "supply_followup"
    # 极短省略追问可以继承上轮实体；若出现上轮没有的新领域词，则视为独立新话题。
    # 例：推荐餐厅后“几点关门/有宝宝椅吗”→供给；“停车怎么收费/商场营业时间是几点”→新话题。
    prev_norm = _norm_text(prev_text)
    new_domain = [w.lower() for w in _NEW_TOPIC_HINT.findall(msg) if w.lower() not in prev_norm]
    if len(_norm_text(msg)) <= 10 and not new_domain and _WEAK_SUPPLY_REF.search(msg):
        return "supply_followup"
    return "new_topic"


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


def mark_return_visit(visitor_id: str, conversation_id: str, member_id: str | None = None, entry: str = "") -> bool:
    """同一会话被老客重新打开：距上次活动≥30分钟才记一次 revisit（复访进入），页面短时间刷新不重复计。"""
    if getattr(settings, "mode", "demo") != "prod" or not visitor_id or not conversation_id:
        return False
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("""SELECT max(created_at), now() FROM growth_event WHERE project_code=%s AND visitor_id=%s
                                 AND conversation_id=%s AND event_name IN ('session_start','revisit','user_message','assistant_reply')""",
                            [_project(), visitor_id, conversation_id])
                last, now = cur.fetchone()
        if last is None:
            return False
        gap = (now - last).total_seconds() / 60.0
        if gap < 30:
            return False
        return track("revisit", visitor_id=visitor_id, conversation_id=conversation_id, member_id=member_id,
                     entry=entry, metadata={"gap_minutes": round(gap, 1), "entry": entry or "unknown"})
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
    {"icon": "路", "starter_id": "route", "label": "规划逛场路线", "query": "规划逛场路线", "desc": "看天气与偏好，先排一条轻松路线"},
    {"icon": "店", "starter_id": "dining", "label": "找家好吃的店", "query": "找家好吃的店", "desc": "说说您的口味，小尚帮您挑一家"},
    {"icon": "停", "starter_id": "parking", "label": "停车与到达", "query": "停车与到达", "desc": "入口、收费与您的停车礼遇"},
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


def _funnel_obj(name: str, code: str, desc: str, raw: list[tuple[str, str, str, int]], rates: list[tuple[str, str, str, float]], overall: list[tuple[str, str, float]] | None = None) -> dict:
    layers = []
    for i, (key, label, en, count) in enumerate(raw):
        prev = raw[i - 1][3] if i else count
        layers.append({"key": key, "code": f"{code.lower()}_{key}", "label": label, "en": en, "count": int(count or 0),
                       "rate_from_prev": _rate(count, prev) if i else None,
                       "rate_from_top": _rate(count, raw[0][3])})
    return {"name": name, "code": code, "desc": desc, "layers": layers,
            "rates": [{"key": k, "label": lbl, "formula": formula, "value": v} for k, lbl, formula, v in rates],
            "overall": [{"key": k, "label": lbl, "value": v} for k, lbl, v in (overall or [])]}


def _acquisition_funnel(cur, days: int) -> dict:
    lower, upper = _window(days, 0)
    win = "created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)"
    cur.execute(f"""
        WITH fs AS (
          SELECT DISTINCT ON (visitor_id) visitor_id, conversation_id, created_at
          FROM growth_event WHERE project_code=%s AND event_name='session_start'
            AND metadata->>'is_first_visit'='true' AND {win}
          ORDER BY visitor_id, created_at ASC, id ASC
        ), reach AS (
          SELECT visitor_id FROM fs
          UNION
          SELECT DISTINCT visitor_id FROM growth_event WHERE project_code=%s AND event_name='entry_exposure'
            AND COALESCE(metadata->>'is_new','false')='true' AND {win}
        ), asked AS (
          SELECT DISTINCT ge.visitor_id FROM growth_event ge JOIN fs ON fs.visitor_id=ge.visitor_id AND fs.conversation_id=ge.conversation_id
          WHERE ge.project_code=%s AND ge.event_name='user_message' AND ge.metadata->>'meaningful'='true'
        ), eff AS (
          SELECT DISTINCT ge.visitor_id FROM growth_event ge JOIN asked a ON a.visitor_id=ge.visitor_id
            JOIN fs ON fs.visitor_id=ge.visitor_id AND fs.conversation_id=ge.conversation_id
          WHERE ge.project_code=%s AND ge.event_name='assistant_reply' AND ge.metadata->>'effective'='true'
        ), act AS (
          SELECT DISTINCT fs.visitor_id FROM fs JOIN growth_activation ga ON ga.project_code=%s AND ga.visitor_id=fs.visitor_id
            JOIN eff e ON e.visitor_id=fs.visitor_id
        )
        SELECT (SELECT count(*) FROM reach),(SELECT count(*) FROM fs),(SELECT count(*) FROM asked),
               (SELECT count(*) FROM eff),(SELECT count(*) FROM act)
    """, [_project(), lower, upper, _project(), lower, upper, _project(), _project(), _project()])
    r = cur.fetchone()
    reach, entry, asked, eff, act = [int(x or 0) for x in r]
    rates_raw = [
        ("entry_conversion_rate", "入口引流率", "首访进站用户数 ÷ 入口触达用户数", _rate(entry, reach)),
        ("first_question_rate", "首问转化率", "首问用户数 ÷ 首访进站用户数", _rate(asked, entry)),
        ("first_answer_effectiveness_rate", "首答有效率", "首答有效用户数 ÷ 首问用户数", _rate(eff, asked)),
        ("activation_conversion_rate", "激活转化率", "首访激活用户数 ÷ 首答有效用户数", _rate(act, eff)),
    ]
    return _funnel_obj("新客首访激活漏斗", "NVAF", "本期首次访问的新客，从触达、进站到首访激活", [
        ("reach_users", "入口触达用户数", "Reach Users", reach),
        ("entry_users", "首访进站用户数", "Entry Users", entry),
        ("first_question_users", "首问用户数", "First-Asked Users", asked),
        ("effective_answer_users", "首答有效用户数", "Effectively-Answered Users", eff),
        ("activated_users", "首访激活用户数", "Activated Users", act),
    ], rates_raw, [
        ("first_visit_activation_rate", "首访激活率", _rate(act, entry)),
        ("reach_to_activation_rate", "新客触达激活率", _rate(act, reach)),
    ])


def _returning_funnel(cur, days: int) -> dict:
    lower, upper = _window(days, 0)
    win = "created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)"
    cur.execute(f"""
        WITH opening AS (
          SELECT DISTINCT visitor_id FROM growth_event WHERE project_code=%s AND event_name IN ('session_start','revisit')
            AND created_at <= now() - make_interval(days => %s)
        ), returned AS (
          SELECT DISTINCT o.visitor_id FROM opening o JOIN growth_event ge ON ge.project_code=%s AND ge.visitor_id=o.visitor_id
            AND ge.event_name IN ('session_start','revisit') AND ge.{win}
        ), asked AS (
          SELECT DISTINCT r.visitor_id FROM returned r JOIN growth_event ge ON ge.project_code=%s AND ge.visitor_id=r.visitor_id
            AND ge.event_name='user_message' AND ge.metadata->>'meaningful'='true' AND ge.{win}
        ), served AS (
          SELECT DISTINCT r.visitor_id FROM returned r JOIN asked a ON a.visitor_id=r.visitor_id
            JOIN growth_event ge ON ge.project_code=%s AND ge.visitor_id=r.visitor_id
            AND ge.event_name='assistant_reply' AND ge.metadata->>'effective'='true' AND ge.{win}
        ), follow_cnt AS (
          SELECT visitor_id, count(*) n FROM growth_event WHERE project_code=%s AND event_name='user_message'
            AND metadata->>'meaningful'='true' AND {win} GROUP BY visitor_id
        ), acted AS (
          SELECT DISTINCT s.visitor_id FROM served s WHERE EXISTS (
            SELECT 1 FROM growth_event ge WHERE ge.project_code=%s AND ge.visitor_id=s.visitor_id
              AND ge.event_name = ANY(%s) AND ge.{win}
          ) OR EXISTS (SELECT 1 FROM follow_cnt fc WHERE fc.visitor_id=s.visitor_id AND fc.n >= 2)
        )
        SELECT (SELECT count(*) FROM opening),(SELECT count(*) FROM returned),(SELECT count(*) FROM asked),
               (SELECT count(*) FROM served),(SELECT count(*) FROM acted)
    """, [_project(), lower, _project(), lower, upper, _project(), lower, upper, _project(), lower, upper,
          _project(), lower, upper, _project(), list(VALUE_ACTION_EVENTS), lower, upper])
    r = cur.fetchone()
    opening, returned, asked, served, acted = [int(x or 0) for x in r]
    rates_raw = [
        ("return_rate", "复访回流率", "复访回流用户数 ÷ 期初存量用户数", _rate(returned, opening)),
        ("returning_question_rate", "复访提问率", "复访提问用户数 ÷ 复访回流用户数", _rate(asked, returned)),
        ("returning_effectiveness_rate", "复访应答有效率", "复访有效应答用户数 ÷ 复访提问用户数", _rate(served, asked)),
        ("returning_value_conversion_rate", "复访价值转化率", "复访价值用户数 ÷ 复访有效应答用户数", _rate(acted, served)),
    ]
    return _funnel_obj("存量用户复访价值漏斗", "RUVF", "期初已存在的老客，本期复访后再次获得价值", [
        ("opening_cohort_users", "期初存量用户数", "Opening Cohort Users", opening),
        ("returned_users", "复访回流用户数", "Returned Users", returned),
        ("returning_question_users", "复访提问用户数", "Returning Question Users", asked),
        ("returning_served_users", "复访有效应答用户数", "Returning Served Users", served),
        ("returning_value_users", "复访价值用户数", "Returning Value Users", acted),
    ], rates_raw, [
        ("cohort_value_reactivation_rate", "存量价值唤醒率", _rate(acted, opening)),
    ])


def _first_session_sources(cur, days: int) -> dict:
    lower, upper = _window(days, 0)
    win = "created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)"
    cur.execute(f"""
        WITH fs AS (
          SELECT DISTINCT ON (visitor_id) visitor_id, conversation_id, created_at
          FROM growth_event WHERE project_code=%s AND event_name='session_start'
            AND metadata->>'is_first_visit'='true' AND {win}
          ORDER BY visitor_id, created_at ASC, id ASC
        ), fmsg AS (
          SELECT DISTINCT ON (fs.visitor_id) fs.visitor_id, ge.metadata->>'trigger_source' AS src,
                 ge.metadata->>'meaningful' AS meaningful
          FROM fs JOIN growth_event ge ON ge.project_code=%s AND ge.visitor_id=fs.visitor_id AND ge.conversation_id=fs.conversation_id
          WHERE ge.event_name='user_message' AND ge.metadata->>'meaningful'='true'
          ORDER BY fs.visitor_id, ge.id ASC
        )
        SELECT COALESCE(src,'unknown') AS src, count(*) FROM fmsg WHERE meaningful='true' GROUP BY 1
    """, [_project(), lower, upper, _project()])
    counts = {str(k): int(v or 0) for k, v in cur.fetchall()}
    def pick(*keys):
        return sum(counts.get(k, 0) for k in keys)
    # 只认正式来源；历史事件缺少字段、首轮即 hook 或其他旧枚举统一归“其他”。
    preset = pick("preset_scenario")
    free = pick("free_text")
    game = pick("game_result", "game")
    known = {"preset_scenario", "free_text", "game_result", "game"}
    other = sum(v for k, v in counts.items() if k not in known)
    cur.execute(f"""SELECT count(*) FROM growth_event ge JOIN (
          SELECT DISTINCT visitor_id, conversation_id FROM growth_event WHERE project_code=%s AND event_name='session_start'
            AND metadata->>'is_first_visit'='true' AND {win}
        ) fs ON fs.visitor_id=ge.visitor_id AND fs.conversation_id=ge.conversation_id
        WHERE ge.project_code=%s AND ge.event_name='quick_prompt_click'""", [_project(), lower, upper, _project()])
    preset_clicks = int(cur.fetchone()[0] or 0)
    cur.execute(f"""SELECT count(DISTINCT ge.visitor_id) FILTER (WHERE ge.event_name IN ('game_start','game_result','game')) ,
                     count(DISTINCT ge.visitor_id) FILTER (WHERE ge.event_name='game_complete')
                   FROM growth_event ge JOIN (
                     SELECT DISTINCT visitor_id FROM growth_event WHERE project_code=%s AND event_name='session_start'
                       AND metadata->>'is_first_visit'='true' AND {win}
                   ) fs ON fs.visitor_id=ge.visitor_id
                   WHERE ge.project_code=%s AND ge.event_name IN ('game_start','game_complete','game_result','game') AND ge.{win}""",
                [_project(), lower, upper, _project(), lower, upper])
    gs, gc = cur.fetchone(); game_starts = int(gs or 0); game_completes = int(gc or 0)
    cur.execute(f"SELECT count(DISTINCT visitor_id) FROM growth_event WHERE project_code=%s AND event_name='session_start' AND metadata->>'is_first_visit'='true' AND {win}", [_project(), lower, upper])
    new_total = int(cur.fetchone()[0] or 0)
    items = [
        {"key": "preset_scenario", "label": "刚需场景问询", "users": preset, "share": _rate(preset, new_total), "metric": "点击量", "actions": preset_clicks, "desc": "点击欢迎/快捷入口（如找餐厅、查停车费、会员权益、服务台）"},
        {"key": "free_text_personal", "label": "个性问题输入", "users": free, "share": _rate(free, new_total), "metric": "输入人数", "actions": free, "desc": "用户自由输入自己的情境/情绪/个性化需求"},
        {"key": "interactive_game", "label": "互动游戏", "users": game, "share": _rate(game, new_total), "metric": "开始→完成", "actions": game_starts, "game_completes": game_completes, "desc": "测测本命菜等主题互动游戏（结果带入提问）"},
    ]
    return {"denominator_new_visitors": new_total, "items": items, "other_users": other,
            "preset_clicks": preset_clicks, "game_starts": game_starts, "game_completes": game_completes}


def _continuation_motives(cur, days: int) -> dict:
    lower, upper = _window(days, 0)
    cur.execute("""SELECT COALESCE(metadata->>'continuation_type','') AS t, count(*) AS turns,
                     count(DISTINCT conversation_id) AS sessions, count(DISTINCT visitor_id) AS visitors
                   FROM growth_event WHERE project_code=%s AND event_name='user_message'
                     AND created_at > now() - make_interval(days => %s) AND created_at <= now() - make_interval(days => %s)
                   GROUP BY 1""", [_project(), lower, upper])
    by = {str(t): {"turns": int(n or 0), "sessions": int(s or 0), "visitors": int(v or 0)} for t, n, s, v in cur.fetchall()}
    supply = by.get("supply_followup", {"turns": 0, "sessions": 0, "visitors": 0})
    hook = by.get("hook_followup", {"turns": 0, "sessions": 0, "visitors": 0})
    new_topic = by.get("new_topic", {"turns": 0, "sessions": 0, "visitors": 0})
    total = supply["turns"] + hook["turns"]
    return {"items": [
                {"key": "supply_followup", "label": "上轮供给的信息", "turns": supply["turns"], "sessions": supply["sessions"], "visitors": supply["visitors"], "share": _rate(supply["turns"], total), "desc": "承接上轮推荐/规则/证据继续追问（如“那家几点关门”“有宝宝椅吗”）"},
                {"key": "hook_followup", "label": "钩子", "turns": hook["turns"], "sessions": hook["sessions"], "visitors": hook["visitors"], "share": _rate(hook["turns"], total), "desc": "响应助手抛出的下一步邀请/追问建议/行动按钮"},
            ], "total_continuations": total, "new_topic_turns": new_topic["turns"]}


_ACTIVITY_EVENTS = {"user_message", "assistant_reply", "card_click", "action_click", "form_start", "form_submit_success",
                    "bind_plate_success", "followup_click", "quick_prompt_click"}


def _exit_analysis(cur, now, days: int) -> dict:
    """按活跃片段计算退出会话：主动结束/新建会话，或静默≥30分钟。"""
    period_start = now - timedelta(days=days)
    idle = timedelta(minutes=30)
    cur.execute("""SELECT id,visitor_id,conversation_id,event_name,created_at,message_id,intent_code,route,metadata
                   FROM growth_event WHERE project_code=%s AND created_at <= now()
                     AND event_name IN ('session_start','revisit','session_end','user_message','assistant_reply',
                                        'feedback_up','feedback_down','feedback_clear','card_click','action_click',
                                        'form_start','form_submit_success','bind_plate_success','followup_click','quick_prompt_click')
                   ORDER BY conversation_id, created_at ASC, id ASC""", [_project()])
    cols = [d.name for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    episodes: list[dict] = []
    current: dict[str, dict] = {}
    feedback_latest: dict[int, str] = {}

    def finalize(conv: str, exit_time, reason: str):
        ep = current.pop(conv, None)
        if not ep:
            return
        ep["exit_time"] = exit_time
        ep["exit_kind"] = reason
        episodes.append(ep)

    for r in rows:
        conv = str(r["conversation_id"] or "")
        if not conv:
            continue
        ev = str(r["event_name"] or "")
        at = r["created_at"]
        if ev in ("session_start", "revisit"):
            if conv in current:
                prev = current[conv]
                if prev.get("has_activity"):
                    if ev == "revisit" or (at - prev["last_activity"]) > idle:
                        finalize(conv, prev["last_activity"] + idle, "idle")
                    else:
                        finalize(conv, at, "new_session")
                else:
                    current.pop(conv, None)
            current[conv] = {"visitor_id": r["visitor_id"], "conversation_id": conv, "start": at, "last_activity": at,
                             "has_activity": False, "last_reply": None, "explicit_end": None}
            continue
        if ev == "session_end":
            finalize(conv, at, "explicit")
            continue
        if ev in ("feedback_up", "feedback_down", "feedback_clear"):
            mid = r["message_id"]
            if mid is not None:
                feedback_latest[int(mid)] = ev
            continue
        if ev in _ACTIVITY_EVENTS:
            ep = current.get(conv)
            if ep and ep.get("has_activity") and (at - ep["last_activity"]) > idle:
                finalize(conv, ep["last_activity"] + idle, "idle")
                ep = None
            if ep is None:
                ep = {"visitor_id": r["visitor_id"], "conversation_id": conv, "start": at, "last_activity": at,
                      "has_activity": False, "last_reply": None, "explicit_end": None}
                current[conv] = ep
            ep["has_activity"] = True
            ep["last_activity"] = at
            if ev == "assistant_reply":
                ep["last_reply"] = r
    for conv, ep in list(current.items()):
        if not ep.get("has_activity"):
            continue
        if ep["last_activity"] + idle <= now:
            finalize(conv, ep["last_activity"] + idle, "idle")
    # 只统计最后活动发生在当前周期、且已确认退出的片段
    eps = [ep for ep in episodes if ep.get("has_activity") and period_start < ep["last_activity"] <= now]
    try:
        from app.core.nlu import NAME_OF
    except Exception:
        NAME_OF = {}
    topics: dict[str, dict] = {}
    total_eff = total_up = total_down = 0
    kind_counts: dict[str, int] = {}
    for ep in eps:
        lr = ep.get("last_reply")
        if lr is None:
            code, label, effective, mid = "unanswered", "未获回复/异常", False, None
        else:
            code = str(lr.get("intent_code") or "unknown")
            label = NAME_OF.get(code) or _EXTRA_INTENT_LABELS.get(code) or code
            md = lr.get("metadata") or {}
            effective = bool(md.get("effective"))
            mid = lr.get("message_id")
        fb = feedback_latest.get(int(mid)) if mid is not None else None
        up = 1 if fb == "feedback_up" else 0
        down = 1 if fb == "feedback_down" else 0
        t = topics.setdefault(code, {"intent_code": code, "label": label, "exits": 0, "effective_count": 0,
                                    "feedback_up": 0, "feedback_down": 0})
        t["exits"] += 1
        t["effective_count"] += 1 if effective else 0
        t["feedback_up"] += up
        t["feedback_down"] += down
        total_eff += 1 if effective else 0
        total_up += up
        total_down += down
        kind_counts[str(ep.get("exit_kind") or "idle")] = kind_counts.get(str(ep.get("exit_kind") or "idle"), 0) + 1
    total = len(eps)
    topic_rows = []
    for t in sorted(topics.values(), key=lambda x: (-x["exits"], x["label"])):
        t["share"] = _rate(t["exits"], total)
        t["effective_rate"] = _rate(t["effective_count"], t["exits"])
        t["feedback_total"] = t["feedback_up"] + t["feedback_down"]
        t["satisfaction_rate"] = _rate(t["feedback_up"], t["feedback_total"]) if t["feedback_total"] else None
        t["feedback_coverage"] = _rate(t["feedback_total"], t["exits"])
        topic_rows.append(t)
    return {"total_exits": total, "exit_kind_counts": kind_counts, "topics": topic_rows,
            "overall": {"exits": total, "effective_count": total_eff, "effective_rate": _rate(total_eff, total),
                        "feedback_up": total_up, "feedback_down": total_down,
                        "satisfaction_rate": _rate(total_up, total_up + total_down) if (total_up + total_down) else None,
                        "feedback_coverage": _rate(total_up + total_down, total)},
            "idle_timeout_minutes": 30, "active_not_counted": sum(1 for ep in current.values() if ep.get("has_activity"))}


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
                acq = _acquisition_funnel(cur, days)
                ret = _returning_funnel(cur, days)
                first_sources = _first_session_sources(cur, days)
                continuation = _continuation_motives(cur, days)
                exit_analysis = _exit_analysis(cur, now, days)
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
            "funnels": {"acquisition": acq, "returning": ret},
            "first_session_sources": first_sources,
            "continuation_motives": continuation,
            "exit_analysis": exit_analysis,
            "definitions": {
                "effective_answer": "助手回复有至少 8 字实质文本，且意图不是 greeting/chitchat/complaint/fallback/human_transfer/out_of_domain；X 链路的应急指引等实质答案仍算有效。",
                "activation": "仅访客的第一个会话：先获得一次有效回答，之后点击卡片/操作按钮、开始填表、表单提交成功、绑牌成功，或发出第二个有信息量的追问（排除纯问候/谢谢/单字确认）。每位访客只记一次。",
                "value_action_rate": "本期发生价值动作的访客数 ÷ 本期有真实提问的访客数。",
                "first_visit_activation_rate": "首访激活用户数 ÷ 首访进站用户数（NVAF L5÷L2）。",
                "acquisition_funnel": "新客首访激活漏斗 NVAF：入口触达用户数 → 首访进站用户数 → 首问用户数 → 首答有效用户数 → 首访激活用户数；每层为同一批新客的子集，按人去重。",
                "returning_funnel": "存量用户复访价值漏斗 RUVF：期初存量用户数（统计期前有访问的老客）→ 复访回流用户数 → 复访提问用户数 → 复访有效应答用户数 → 复访价值用户数；每层按人去重、同属期初老客队列。",
                "first_session_sources": "新访客首个会话首次有效提问的触发来源：preset_scenario=点击快捷/场景入口；free_text=自由输入个性问题；game_result=互动游戏结果带入；按访客唯一归类，另展示快捷点击/游戏参与次数。",
                "continuation": "同一会话首轮之后的有意义用户消息：supply_followup=承接上轮助手供给的信息继续追问；hook_followup=响应助手主动抛出的下一步邀请、追问建议或行动按钮；new_topic=独立新话题，不计入两类。",
                "exit_session": "退出会话 = 用户主动结束/新建会话/切换身份，或同一活跃片段静默≥30分钟；按退出片段最后一轮助手回复的意图统计话题、有效回答与最后一条消息的👍/👎。",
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
    funnels = data.get("funnels") or {}

    def funnel_md(f: dict) -> list[str]:
        out = [f"### {f.get('name')}（{f.get('code')}）", "", "| 层级 | 人数 | 较上一层 | 较首层 |", "| --- | ---: | ---: | ---: |"]
        for s in f.get("layers") or []:
            prev_txt = "—" if s.get("rate_from_prev") is None else f"{s['rate_from_prev']}%"
            out.append(f"| {s['label']} | {_fmt_int(s['count'])} | {prev_txt} | {s['rate_from_top']}% |")
        rs = "；".join(f"{r['label']} {r['value']}%" for r in (f.get("rates") or []))
        ov = "；".join(f"{r['label']} {r['value']}%" for r in (f.get("overall") or []))
        out += ["", f"层间转化：{rs}" + (f"；{ov}" if ov else ""), ""]
        return out

    if funnels:
        funnel_lines = []
        for f in (funnels.get("acquisition"), funnels.get("returning")):
            if f:
                funnel_lines += funnel_md(f)
    else:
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
        "## 二、用户旅程漏斗",
        "",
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
