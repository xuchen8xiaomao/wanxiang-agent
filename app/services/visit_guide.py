# -*- coding: utf-8 -*-
"""逛场攻略：把「时间 + 天气 + 动线 + 权益/优惠 + 便民服务 + 偏好追问」
组装成一条**有先后顺序、卡片嵌在文案里**的流式回复。

为什么不再把资料丢给大模型自由发挥：
    路线类回复需要稳定的五段结构（问候 → 时间线 → 权益 → 服务 → 追问），
    并且每张店铺卡片必须和文案段落严格对齐、信息来自知识库。
    这里用确定性模板控结构，SSE 逐段输出 delta（文字）与 rich（嵌入组件）。

实时数据来源：
    · 商户/营业时间/服务台/停车：mall 表
    · 店铺评分/楼层/图片，介绍（profile chunk），优惠（activity chunk / brand_member）
    · 会员等级：已登录会员资料优先；游客自述等级只作参考并明确标注
    · 天气：暂不接外部接口，用 DEFAULT_WEATHER 占位（可替换为天气接口）
"""

from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from ..services import route_plan
from . import member_benefits
from .store_media import (
    brief_intro, clean_offer, image_url, offer_from_benefit,
)

# 天气占位：暂不接外部接口，按北京冬季的晴朗天气输出
DEFAULT_WEATHER = "晴朗，白天约 2℃，风有点凉，出门记得穿暖和一些"

# 触发词：攻略 / 怎么玩 / 怎么安排 / 第一次来 / 逛场路线
GUIDE_HINT = ("攻略", "怎么玩", "怎么安排", "怎么逛", "带我逛", "第一次来",
              "半日游", "一日游", "安排一下", "行程", "逛场路线", "逛场")


def is_guide_query(text: str) -> bool:
    return any(k in text for k in GUIDE_HINT)


# 商场位于北京，营业时段/星期/路线出发时间必须固定按北京时间计算。
# 云端容器（Railway 等）系统时区是 UTC，不能用服务器本地时间，否则晚上会被当成下午、排出已经过去的行程。
SHOP_TZ = ZoneInfo("Asia/Shanghai")


def now_context(now: dt.datetime | None = None) -> dict:
    """当前北京时间、星期、时段（容器为 UTC 时也按 Asia/Shanghai 换算）。"""
    now = now.astimezone(SHOP_TZ) if now is not None else dt.datetime.now(SHOP_TZ)
    weekday = "一二三四五六日"[now.weekday()]
    hour = now.hour
    if hour < 11:
        period, usable = "上午", 3.0
    elif hour < 14:
        period, usable = "中午", 3.0
    elif hour < 18:
        period, usable = "下午", 3.5
    else:
        period, usable = "晚上", 2.5
    return {"weekday": f"周{weekday}", "period": period, "hour": hour,
            "minute": now.minute, "usable_hours": usable}


def _snippets(ctx, kinds: list[str], terms: list[str], limit: int = 3) -> list[str]:
    try:
        project = ctx.cfg.project_code
        rows = ctx.store.keyword_search(project, terms, None, kinds, ["online"], limit * 3)
    except Exception:
        return []
    out, seen = [], set()
    for c, _s in rows:
        t = (c.text or "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
        if len(out) >= limit:
            break
    return out


PERIOD_HINT = {"上午": ("上午", 3.0), "早上": ("上午", 3.0), "中午": ("中午", 2.0),
               "下午": ("下午", 3.5), "晚上": ("晚上", 2.5), "傍晚": ("晚上", 2.5)}

_NOMINAL_START = {"上午": 10 * 60, "中午": 11 * 60 + 30, "下午": 14 * 60, "晚上": 18 * 60}
_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _fmt_time(minutes: int) -> str:
    minutes = int(minutes) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _parse_hours_range(hours_text: str) -> tuple[int, int]:
    """从「周一至周日 10:00-22:00」里取开门、关门时间（分钟）。"""
    found = re.findall(r"(\d{1,2})\s*[:：]\s*(\d{2})", hours_text or "")
    if len(found) >= 2:
        opening = int(found[0][0]) * 60 + int(found[0][1])
        closing = int(found[1][0]) * 60 + int(found[1][1])
        if closing > opening:
            return opening, closing
    return 10 * 60, 22 * 60


def _parse_clock(text: str) -> int | None:
    """识别用户明确说的出发时间（24 小时制 14:00 / 下午两点 / 晚上6点半）。"""
    m = re.search(r"(?<!\d)([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)", text or "")
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(
        r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*(\d{1,2}|[一二两三四五六七八九十])\s*[点时時]"
        r"\s*(半|([0-5]?\d)\s*分?)?", text or "")
    if not m:
        return None
    prefix, raw_h, half, raw_m = m.groups()
    hour = int(raw_h) if raw_h.isdigit() else _CN_NUM.get(raw_h)
    if hour is None or hour > 23:
        return None
    if prefix in ("下午", "傍晚", "晚上") and hour < 12:
        hour += 12
    elif prefix == "中午" and hour < 11:
        hour += 12
    minute = 0
    if half == "半":
        minute = 30
    elif raw_m:
        minute = int(raw_m)
    return hour * 60 + minute


def _plan_start(now: dict, text: str, hours_text: str,
                requested_period: str | None) -> tuple[int, int]:
    """返回 (出发分钟, 0=今天/1=明天)。过去的时段自动顺延。"""
    opening, closing = _parse_hours_range(hours_text)
    now_min = int(now["hour"]) * 60 + int(now.get("minute") or 0)
    period = requested_period or now["period"]
    actual_period = now.get("actual_period") or now["period"]
    clock = _parse_clock(text)
    offset = 0
    if clock is not None:
        start = clock
        if start < now_min - 1:
            offset = 1
    else:
        start = _NOMINAL_START.get(period, 14 * 60)
        if start < now_min + 5:
            if period == actual_period and now_min < closing - 30:
                # 当前时段：从最近的 10 分钟刻度出发，不排一个已经过去的点
                start = ((now_min + 5 + 9) // 10) * 10
            else:
                offset = 1
                start = _NOMINAL_START.get(period, 14 * 60)
    if start >= closing - 20:
        # 已接近或超过闭店时间：改到次日该时段
        offset = 1
        start = _NOMINAL_START.get(period, opening)
        if start >= closing - 20:
            start = opening
    return start, offset


def _pick_activities(all_acts: list[dict], prefs: list[str], plan: list,
                     source: str) -> list[dict]:
    """从当前有效的商场活动里挑最多 2 条与本次路线相关的。"""
    picked: list[dict] = []
    cats = " ".join((getattr(s, "category", "") or "") + " " + (getattr(s, "name", "") or "")
                    for s in plan)
    for a in all_acts or []:
        title = a.get("title") or ""
        if not title:
            continue
        text = (title + (a.get("content") or ""))
        if ("亲子" in text or "儿童" in text or "工坊" in text) and not (
                "亲子" in prefs or any(k in cats for k in ("儿童", "玩具", "亲子", "乐园", "冰", "溜冰"))):
            continue
        if "会员日" in text and source == "guest":
            continue
        if ("冬季" in text or "焕新" in text) and not any(
                p in prefs for p in ("服饰", "美妆", "奢侈品", "运动")):
            continue
        picked.append(a)
        if len(picked) >= 2:
            break
    return picked


def collect(ctx, message: str, member: dict | None, slots: dict | None = None) -> dict:
    """分路取数并排好时间线；返回结构化 facts，供模板与流式组件共用。"""
    slots = slots or {}
    store = ctx.store
    try:
        mall = store.mall_info() or getattr(ctx, "mall", {}) or {}
    except Exception:
        mall = getattr(ctx, "mall", {}) or {}

    # ---- 时间：用户明确说了时段就以用户为准 --------------------------------
    now = now_context()
    now["actual_period"] = now["period"]
    requested_period = None
    for k, (period, usable) in PERIOD_HINT.items():
        if k in message:
            requested_period = period
            now = dict(now, period=period, usable_hours=usable)
            break
    hours_text = mall.get("hours") or "10:00-22:00"
    start_min, day_offset = _plan_start(now, message, hours_text, requested_period)

    # ---- 会员等级槽位：账户卡级优先，游客自述仅作参考 ----------------------
    # pipeline 会给未登录用户填默认值「游客」，那不是用户自述，要按 guest 处理
    stated = slots.get("member_level")
    if not stated or stated == "游客":
        stated = member_benefits.detect_level(message)
    actual = (member or {}).get("level") if member else None
    if actual:
        level, level_source = actual, "member"
    elif stated:
        level, level_source = stated, "stated"
    else:
        level, level_source = "游客", "guest"
    level_note = ""
    if actual and stated and actual != stated:
        level_note = f"用户提到{stated}，与账户卡级不一致，以账户{actual}为准"

    # ---- 时长与偏好 --------------------------------------------------------
    wanted = route_plan.detect_hours(message)
    if wanted is None:
        wanted = now["usable_hours"]
    _opening, closing = _parse_hours_range(hours_text)
    available = max(0.5, (closing - start_min - 10) / 60.0)
    hours = min(wanted, max(0.75, available))
    hours = max(0.5, int(hours * 4) / 4.0)

    explicit_prefs = route_plan.detect_prefs(message)
    profile_tags = [t for t in ((member or {}).get("tags") or []) if t in route_plan.PREF_MAP]
    anchor_added = False
    if explicit_prefs:
        prefs, prefs_source = list(dict.fromkeys(explicit_prefs)), "message"
    elif profile_tags:
        prefs, prefs_source = list(dict.fromkeys(profile_tags)), "profile"
        # 会员画像只有购物偏好时，替 TA 留一站给美食
        if "美食" not in prefs and "轻食" not in prefs:
            prefs = prefs + ["美食"]
            anchor_added = True
    else:
        prefs, prefs_source = list(route_plan.DEFAULT_PREFS), "default"

    try:
        cands = store.route_candidates(limit=400)
    except Exception:
        cands = []
    plan = route_plan.build_plan(cands, hours, prefs)

    # ---- 补齐每站的图片、介绍、优惠、到店时刻 ------------------------------
    codes = [s.store_code for s in plan if s.store_code]
    details: dict = {}
    benefits_by_store: dict[str, list[dict]] = {}
    try:
        details = store.store_plan_details(codes) if codes else {}
    except Exception:
        details = {}
    try:
        for row in (store.brand_benefits(codes) if codes else []) or []:
            benefits_by_store.setdefault(row.get("store_code") or "", []).append(row)
    except Exception:
        benefits_by_store = {}

    for i, s in enumerate(plan):
        d = details.get(s.store_code) or {}
        s.image = image_url(d.get("logo_image"))
        intro = brief_intro(d.get("profile"), s.name)
        if not intro:
            intro = f"位于{route_plan.floor_label(s.floor)}，主营{s.category or '精选好物'}。"
        s.intro = intro
        offer = clean_offer(d.get("activity"), s.name)
        if not offer:
            rows = benefits_by_store.get(s.store_code) or []
            offer = offer_from_benefit(rows[0] if rows else None)
        if not offer:
            if level_source == "member":
                offer = f"时尚星积分按{level}卡级累计"
            elif level_source == "stated":
                offer = f"注册并成为{level}可享对应积分礼遇"
            else:
                offer = "注册会员后可累计时尚星积分"
        s.offer = offer
    # 时间流程图：每站有开始/结束时刻，站点之间留步行时间
    cursor = start_min
    for i, s in enumerate(plan):
        s.start_at = _fmt_time(cursor)
        cursor += int(s.minutes)
        s.end_at = _fmt_time(cursor)
        if i < len(plan) - 1:
            cursor += route_plan.WALK_MINUTES
        # 只在计划到店时间恰逢午餐/晚餐高峰、且确为高分/热门正餐时提醒取号；不编造实时等位人数。
        s.queue_tip = route_plan.meal_queue_tip(s, s.start_at)
    end_at = plan[-1].end_at if plan else _fmt_time(start_min)

    # ---- 商场活动 ----------------------------------------------------------
    try:
        all_acts = store.mall_activities() if hasattr(store, "mall_activities") else []
    except Exception:
        all_acts = []
    activities = _pick_activities(all_acts or [], prefs, plan, level_source)

    # ---- 可能需要的美食/餐饮候选（保留在 facts 里便于后续扩展）-------------
    restaurants = [c for c in cands
                   if "餐饮" in (c.get("biz_category") or "")
                   or (c.get("store_category") or "").endswith(("餐厅", "火锅", "自助"))]
    restaurants.sort(key=lambda c: (-(c.get("rating") or 0), str(c.get("store_code") or "")))

    member_info = {
        "id": (member or {}).get("id") if member else None,
        "nickname": (member or {}).get("nickname") if member else "",
        "level": level,
        "points": ((member or {}).get("points") or 0) if member else 0,
        "tags": ((member or {}).get("tags") or []) if member else [],
    }
    facts: dict = {
        "now": now,
        "weather": DEFAULT_WEATHER,
        "hours": hours_text,
        "mall_name": mall.get("name") or "北京时尚购物中心",
        "address": mall.get("address") or "",
        "dining_hours": mall.get("dining_hours") or "",
        "service_phone": mall.get("service_phone") or "",
        "parking_phone": mall.get("parking_phone") or "",
        "service_desk": mall.get("service_desk") or "L1 主服务台",
        "parking_info": mall.get("parking_info") or "",
        "member": member_info,
        "level": level,
        "level_source": level_source,
        "level_note": level_note,
        "stated_level": stated,
        "plan": plan,
        "restaurants": restaurants[:3],
        "activities": activities,
        "transport": [],
        "hours_wanted": hours,
        "prefs": prefs,
        "prefs_source": prefs_source,
        "anchor_added": anchor_added,
        "start_min": start_min,
        "day_offset": day_offset,
        "start_at": plan[0].start_at if plan else _fmt_time(start_min),
        "end_at": end_at,
        "explicit_prefs": explicit_prefs,
    }
    return facts


def _pref_phrase(facts: dict) -> str:
    prefs = facts["prefs"]
    source = facts["prefs_source"]
    if source == "message":
        return "按你说的「" + "、".join(prefs) + "」偏好"
    if source == "profile":
        base = [p for p in prefs if not (facts.get("anchor_added") and p == "美食")]
        phrase = "结合你的" + "、".join(base) + "偏好"
        if facts.get("anchor_added"):
            phrase += "，再留一站给美食"
        return phrase
    return "按「吃点好的、逛逛喜欢的、顺便看看美妆」的节奏"


def _total_hours(facts: dict) -> str:
    h = float(facts.get("hours_wanted") or 3)
    return f"{h:g} 小时"


def build_intro(facts: dict) -> str:
    """问候语 + 简短开场介绍（第一段先流式输出）。"""
    now = facts["now"]
    hour = int(now.get("hour") or 12)
    if hour < 11:
        salute = "上午好"
    elif hour < 14:
        salute = "中午好"
    elif hour < 18:
        salute = "下午好"
    else:
        salute = "晚上好"
    actual = facts.get("level_source") == "member"
    nickname = (facts.get("member") or {}).get("nickname") or ""
    emoji = "🌤️" if hour < 11 else "🍽️" if hour < 14 else "☕" if hour < 18 else "🌙"
    greeting = f"{nickname}，{salute}呀{emoji}～" if actual and nickname else f"{salute}呀{emoji}～欢迎来到{facts.get('mall_name') or '北京时尚购物中心'}！"

    period = now["period"]
    if facts.get("day_offset"):
        day_part = f"明天{period}"
    else:
        day_part = f"今天{now['weekday']}{period}"
    weather = facts.get("weather") or ""
    pref_phrase = _pref_phrase(facts)
    plan = facts.get("plan") or []
    total_h = _total_hours(facts)
    if plan:
        route_part = (f"我为你安排了约 {total_h}的逛场路线，共 {len(plan)} 站："
                      f"从 {facts['start_at']} 出发，预计 {facts['end_at']} 逛完")
    else:
        route_part = "暂时没排出合适的路线，我先把实用信息放下面"

    source = facts.get("level_source")
    level = facts.get("level") or "游客"
    if source == "member":
        vip = f"作为你的{level}会员，我把专属权益和停车礼遇都放在路线下面啦。"
    elif source == "stated":
        vip = (f"按你提到的{level}等级，我也把对应的权益和优惠整理在路线后面了，"
               f"登录后可以核对并使用哦。")
    else:
        vip = "登录会员后，还能按你的卡级解锁停车减免和专属礼遇哦。"

    intro = (f"{day_part}，天气{weather}。{pref_phrase}，{route_part}。{vip}")
    return greeting + "\n" + intro


def _timeline_payload(facts: dict) -> dict:
    plan = facts.get("plan") or []
    sub = (f"{'明天' if facts.get('day_offset') else ''} {facts['start_at']}—{facts['end_at']} · "
           f"共 {len(plan)} 站 · 约 {_total_hours(facts)}")
    return {"type": "timeline_start", "title": "为你排好的逛场时间线", "subtitle": sub}


def _timeline_node(facts: dict, idx: int, stop) -> dict:
    return {
        "type": "timeline_node",
        "index": idx + 1,
        "count": len(facts.get("plan") or []),
        "badge": f"第 {idx + 1} 站",
        "start": stop.start_at,
        "end": stop.end_at,
        "duration": ("约 1 小时" if int(stop.minutes or 0) == 60 else f"约 {stop.minutes} 分钟"),
        "queue_tip": getattr(stop, "queue_tip", ""),
        "transfer": (f"步行约 {route_plan.WALK_MINUTES} 分钟到下一站"
                     if idx < len(facts.get("plan") or []) - 1 else "到这里就圆满收尾啦"),
        "store": {
            "store_code": stop.store_code,
            "name": stop.name,
            "floor": stop.floor,
            "floor_label": route_plan.floor_label(stop.floor),
            "category": stop.category,
            "rating": stop.rating,
            "avg_price": stop.avg_price,
            "image": stop.image,
            "intro": stop.intro,
            "offer": stop.offer,
            "reason": stop.reason,
            "queue_tip": getattr(stop, "queue_tip", ""),
        },
    }


def _benefits_payload(facts: dict) -> dict:
    level = facts.get("level") or "游客"
    source = facts.get("level_source") or "guest"
    data = member_benefits.benefits_for(level)
    title, subtitle = member_benefits.title_for(level, source)
    if source == "member":
        subtitle += f" · 当前积分 {int((facts.get('member') or {}).get('points') or 0)}"
    return {
        "type": "benefits",
        "level": level,
        "source": source,
        "title": title,
        "subtitle": subtitle,
        "items": data["items"],
        "activities": facts.get("activities") or [],
        "tip": data.get("tip") or "",
    }


def _services_payload(facts: dict) -> dict:
    level = facts.get("level") or "游客"
    parking_base = (facts.get("parking_info") or "停车场位于 B1-B3，入口在商场东侧，每小时 6 元")
    # mall 表口径里带「会员可享 2 小时减免」的通用说法，分卡级时去掉，改用权益表口径
    parking_base = parking_base.split("，会员")[0].rstrip("。")
    parking_perk = member_benefits.benefits_for(level).get("parking") or ""
    parking_text = f"{parking_base}；{parking_perk}。".replace("；。", "。")

    hours = (facts.get("hours") or "10:00-22:00").strip().rstrip("。")
    dining = (facts.get("dining_hours") or "").strip().rstrip("。")
    hours_text = f"商场营业时间：{hours}"
    if dining:
        hours_text += f"；{dining}"
    hours_text += "。"

    phone = facts.get("service_phone") or ""
    desk = (facts.get("service_desk") or "L1 主服务台").rstrip("。")
    service_text = f"{desk}，可咨询会员权益、商场活动与到店帮助"
    if phone:
        service_text += f"；服务电话 {phone}"
    service_text += "。"

    return {
        "type": "services",
        "title": "你很可能需要的 3 项服务",
        "items": [
            {"badge": "停", "title": "停车与到达", "text": parking_text},
            {"badge": "时", "title": "营业时间", "text": hours_text},
            {"badge": "询", "title": "服务台", "text": service_text},
        ],
    }


def build_followup(facts: dict) -> str:
    return ("对了，这次更想好好吃一顿、重点逛某个品类，还是希望节奏再紧凑一点？"
            "告诉我你的偏好，我马上帮你重新排一条～")


def _followup_chips(facts: dict) -> dict:
    return {"type": "followup_chips", "chips": [
        "想吃点好的", "想重点逛美妆", "带孩子一起逛", "时间紧凑一点",
    ]}


def render(facts: dict) -> str:
    """纯文本版（也是落库历史记录的内容）：与流式组件展示的信息一致。"""
    lines: list[str] = [build_intro(facts), ""]
    plan = facts.get("plan") or []
    lines.append(f"【为你排好的逛场时间线 · 共 {len(plan)} 站】")
    for i, s in enumerate(plan, 1):
        lines.append(f"{s.start_at}–{s.end_at}｜第 {i} 站｜{route_plan.floor_label(s.floor)} {s.name}（{s.category}）")
        if s.intro:
            lines.append(f"  店铺介绍：{s.intro}")
        if s.offer:
            lines.append(f"  到店优惠：{s.offer}")
        lines.append(f"  建议停留：{'约 1 小时' if int(s.minutes or 0) == 60 else f'约 {s.minutes} 分钟'}")
        if getattr(s, "queue_tip", ""):
            lines.append(f"  用餐提醒：{s.queue_tip}")
    lines.append("")

    b = _benefits_payload(facts)
    lines.append(f"【{b['title']}】{b['subtitle']}")
    for it in b["items"]:
        lines.append(f"· {it['title']}：{it['text']}")
    for a in b.get("activities") or []:
        period = ""
        if a.get("period_start") and a.get("period_end"):
            period = f"（{a['period_start']} 至 {a['period_end']}）"
        lines.append(f"· 商场活动｜{a.get('title', '')}{period}：{a.get('content', '')}")
    if b.get("tip"):
        lines.append(f"温馨提示：{b['tip']}")
    lines.append("")

    sv = _services_payload(facts)
    lines.append(f"【{sv['title']}】")
    for it in sv["items"]:
        lines.append(f"· {it['title']}：{it['text']}")
    lines.append("")
    lines.append(build_followup(facts))
    return "\n".join(lines)


def _chunks(text: str, size: int = 14):
    for i in range(0, len(text), size):
        yield text[i:i + size]


def iter_response(facts: dict):
    """按顺序产出 SSE 事件：delta（文本流）与 rich（嵌入组件）。"""
    intro = build_intro(facts)
    # 段落之间由前端 rich 组件的间距承担，不在纯文本块里塞多余空行
    for piece in _chunks(intro, 12):
        yield {"event": "delta", "data": {"text": piece}}
    yield {"event": "rich", "data": _timeline_payload(facts)}
    for i, stop in enumerate(facts.get("plan") or []):
        yield {"event": "rich", "data": _timeline_node(facts, i, stop)}
    yield {"event": "rich", "data": _benefits_payload(facts)}
    yield {"event": "rich", "data": _services_payload(facts)}
    for piece in _chunks(build_followup(facts), 12):
        yield {"event": "delta", "data": {"text": piece}}
    yield {"event": "rich", "data": _followup_chips(facts)}


# 保留旧常量名，避免外部脚本 import 时失败（路线类回复已改为确定性模板，不调用它）
SYSTEM = (
    "你是北京时尚购物中心的导购顾问。请只依据【资料】回答问题，不编造门店、价格、活动；"
    "输出纯文本，语气亲切、具体、简洁。"
)
