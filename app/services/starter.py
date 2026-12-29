# -*- coding: utf-8 -*-
"""首屏 Starter 应答：小尚亲切、简短、带图、有上下文、有来有往。

设计稿见 docs/首屏引导回复设计.md。几条工程边界：
  * 只有显式 starter_id（dining / route / parking）才进入本流程；真实问“我的停车费多少”照旧。
  * 选店/选路线/权益/活动/图片由确定性代码决定，LLM 只把已确认事实改写得更自然。
  * 外部天气、节假日取不到就省略，不拿写死天气充当实时数据；LLM 不合格也回退同一套事实文案。
  * 所有首屏回复最多三句、一个核心追问、一到三张图卡/信息卡；更多内容留给用户继续问。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
from typing import Any
from zoneinfo import ZoneInfo

from . import dining_advisor, member_benefits, route_plan, store_media, visit_guide

STARTER_IDS = ("dining", "route", "parking")
STARTER_INTERNAL = ("dining_menu",)
VERSION = "starter-v1"


def followup_starter(message: str, state: dict | None) -> str:
    """首屏追问里普通 NLU 容易误判的两类：看选中店的招牌菜、按已给路线重排。
    只在上轮确实由 Starter 产生、且意图仍停留在对应场景时接管，不影响普通餐饮/攻略请求。
    """
    st = state or {}
    msg = str(message or "")
    if st.get("starter_last") == "dining" and st.get("last_intent") == "find_dining" and st.get("last_stores") and re.search(r"招牌菜|什么菜|菜单", msg):
        return "dining_menu"
    if st.get("starter_last") == "route" and st.get("last_intent") == "visit_plan" and re.search(r"重新规划.*(逛场路线|路线)|重新做.*攻略|重新排|逛场攻略", msg):
        return "route"
    return ""
TZ = ZoneInfo("Asia/Shanghai")
MALL_LAT, MALL_LON = 39.9042, 116.4074

# --------------------------------------------------------------------------- 文案 Prompt
STARTER_SYSTEM = """你是“小尚”，北京时尚购物中心的逛场助手：亲切、周到、有分寸的客服型顾问。
像熟悉这里的朋友陪用户逛，不喊“亲爱的家人/尊贵的宾客”，不堆感叹号或颜文字；可以用少量贴切的小表情让语气更愉快，但不靠表情卖萌或代替信息。

【本轮是首屏 Starter 回复，只写开口、主推、收束】
1. 开口：用一句自然的话接住具体情境（昵称/首访/真实天气或节日等），不写万能欢迎词，不夸张共情。
2. 主推：先给明确建议，再用一到两句说明为什么适合此刻的您，最多两条有证据的理由。楼层、评分、价格、权益等细节交给卡片，不逐项复读。
3. 收束：只用一句礼貌、具体的追问把话递回去，保持与给定问题草稿相同的选择，不给问卷。不用“还有什么可以帮您”。
4. 全程 2–4 句、约 90–190 个汉字；短句、口语、第一人称，不用 Markdown、编号清单。全篇自然点缀 1–3 个与内容相关的小表情（如开场用 🌙/☀️，餐饮用 🍜/🥗，路线用 🗺️，停车用 🚗/🅿️，提醒用 ⏳），不要每句都加、不连续堆叠、不放进数字或门店名称中间。
5. 可以温柔，不要油腻、不奉承、不制造焦虑；“您”用得像自然对话，不反复堆砌。涉及逛场路线时，各站停留已按业态估算（普通零售约15分钟、轻餐饮约30分钟、正餐45–60分钟），不要再自行给普通店铺安排40分钟；若 route.queue_reminders 非空，pitch 必须提醒对应热门餐厅在高峰时段可能要等位并建议提前取号，不编造具体等位时长或人数。

【事实与个性化边界】
6. 只可使用【事实包】。门店、楼层、评分、人均、菜品、优惠、停车权益、天气、节日均不得补全或推测；证据没有的卖点不写，不把商场主推说成“全城第一/最适合所有人”。
7. 若 weather.summary 有值，opening 必须自然带出这份真实天气（如晴朗/阴天及温度或体感），这是首屏的时令关怀，不能省略；若 plan_day 是明天，使用 weather 里已经给出的明日摘要。若 calendar 不是“无已确认的节日”，opening 也必须自然带到该节日名（如“再过几天就是元旦”）；把天气与节日合成一句温暖开场，不要堆到 pitch，也不要只提节日漏掉天气。已打烊/餐饮已收档就按 dining_status 如实说明并明确“明天”，绝不能写“现在来吃正合适”或安排今天已过去的行程。
8. “懂我”一次最多两处，只来自用户真实画像或情境。可自然提到与当前场景有关的偏好/预算；不直接罗列标签，不推断敏感身份。入口名只代表需求，不代表新客：事实包没明确说首次到访时，绝不能称用户“第一次来”“新客”或假设不熟悉，会员按真实昵称/卡级称呼。资料没有明确写的亲子设施、宝宝椅、免费赠送等，绝不能自行声称。
9. 推荐的商业权益/主推只在与用户不冲突时自然提到；若事实包没有可不提，不硬塞广告。

【输出】
只输出一个 JSON 对象，不要代码块、解释或思考过程：
{"opening":"...","pitch":"...","question":"..."}
opening 一句，pitch 一至两句，question 一句且只有一个核心问句。门店、图片、按钮由后台渲染，不在文案里写 HTML/链接。"""


# --------------------------------------------------------------------------- 天气 / 日历
_WMO = {
    0: ("晴朗", "clear"), 1: ("大致晴朗", "clear"), 2: ("多云", "cloud"), 3: ("阴天", "cloud"),
    45: ("有雾", "fog"), 48: ("有雾", "fog"), 51: ("毛毛雨", "rain"), 53: ("小雨", "rain"), 55: ("小雨", "rain"),
    56: ("冻毛毛雨", "rain"), 57: ("冻毛毛雨", "rain"), 61: ("小雨", "rain"), 63: ("中雨", "rain"), 65: ("大雨", "rain"),
    66: ("冻雨", "rain"), 67: ("冻雨", "rain"), 71: ("小雪", "snow"), 73: ("中雪", "snow"), 75: ("大雪", "snow"),
    77: ("雪粒", "snow"), 80: ("阵雨", "rain"), 81: ("阵雨", "rain"), 82: ("强阵雨", "rain"),
    85: ("阵雪", "snow"), 86: ("阵雪", "snow"), 95: ("雷雨", "rain"), 96: ("雷雨", "rain"), 99: ("雷雨", "rain"),
}
_WEATHER_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_CAL_CACHE: dict[int, tuple[float, dict]] = {}
_CAL_OK: set[int] = set()


def _weather_day(code, tmin, tmax, feels: float | None = None) -> dict:
    desc, kind = _WMO.get(int(code or 0), ("晴到多云", "clear"))
    lo, hi = int(round(float(tmin))), int(round(float(tmax)))
    out = {"desc": desc, "kind": kind, "min": lo, "max": hi,
           "summary": f"{desc}，{lo}～{hi}℃", "rain": kind in ("rain", "snow"), "cold": hi <= 10}
    if feels is not None:
        out["feels"] = int(round(float(feels)))
        out["summary"] += f"，体感{out['feels']}℃"
        out["cold"] = out["cold"] or out["feels"] <= 10
    out["hot"] = hi >= 28
    return out


async def fetch_weather(force: bool = False) -> dict:
    """北京商场区域实况/两日预报（Open-Meteo，无密钥）。失败/过期只返回 fresh=False。"""
    now_ts = time.time()
    cached = _WEATHER_CACHE.get("data")
    if cached and not force:
        ttl = 1800 if cached.get("fresh") else 30
        if now_ts - float(_WEATHER_CACHE.get("at") or 0) < ttl:
            return cached
    data = None
    last_exc: Exception | None = None
    params = {
        "latitude": MALL_LAT, "longitude": MALL_LON,
        "current": "temperature_2m,apparent_temperature,is_day,weather_code,precipitation",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max",
        "timezone": "Asia/Shanghai", "forecast_days": 2,
    }
    for _attempt in range(1):
        try:
            import httpx
            # 实测上游偶发 ~2s；首请求给 5s 上限，命中半小时缓存后不再等待。失败则省略天气，不阻塞主回答。
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=2.5), follow_redirects=True) as client:
                r = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
                r.raise_for_status()
                raw = r.json()
            cur, daily = raw.get("current") or {}, raw.get("daily") or {}
            today = _weather_day(cur.get("weather_code", (daily.get("weather_code") or [0])[0]),
                                 (daily.get("temperature_2m_min") or [-99])[0],
                                 (daily.get("temperature_2m_max") or [-99])[0], cur.get("apparent_temperature"))
            tomorrow = _weather_day((daily.get("weather_code") or [0, 0])[1],
                                    (daily.get("temperature_2m_min") or [0, 0])[1],
                                    (daily.get("temperature_2m_max") or [0, 0])[1])
            prep = (daily.get("precipitation_probability_max") or [0, 0])
            today["precip_prob"], tomorrow["precip_prob"] = int(prep[0] or 0), int(prep[1] or 0)
            data = {"fresh": True, "source": "open-meteo", "fetched_at": now_ts,
                    "today": today, "tomorrow": tomorrow}
            break
        except Exception as exc:
            last_exc = exc
            continue
    if data is None:
        data = {"fresh": False, "source": "unavailable", "reason": type(last_exc).__name__ if last_exc else "error", "fetched_at": now_ts}
    _WEATHER_CACHE.update({"at": time.time(), "data": data})
    return data


async def _holiday_year(year: int) -> dict:
    now_ts = time.time()
    cached = _CAL_CACHE.get(year)
    if cached and year in _CAL_OK and now_ts - cached[0] < 6 * 3600:
        return cached[1]
    data: dict = {}
    ok = False
    for _attempt in range(2):
        try:
            import httpx
            # 节假日接口经代理实测单年约 1.6–2s；允许重试一次，仍失败则明确 fresh=False。
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=2.5), follow_redirects=True) as client:
                r = await client.get(f"https://timor.tech/api/holiday/year/{year}", params={"type": "Y"})
                r.raise_for_status()
                raw = r.json()
            got = raw.get("holiday") if raw.get("code") == 0 and isinstance(raw.get("holiday"), dict) else None
            if got:
                data, ok = got, True
                break
        except Exception:
            continue
    if ok:
        _CAL_CACHE[year] = (time.time(), data)
        _CAL_OK.add(year)
    else:
        _CAL_CACHE[year] = (time.time(), {})
        _CAL_OK.discard(year)
    return data


async def fetch_calendar(now: dt.datetime) -> dict:
    """权威节假日接口（可失败）：当天节日 + 未来 7 天内最近节日；不联网编造。"""
    today = now.date()
    all_years: dict[int, dict] = {}
    years = list(dict.fromkeys([today.year, (today + dt.timedelta(days=7)).year]))
    vals = await asyncio.gather(*[_holiday_year(y) for y in years])
    for y, v in zip(years, vals):
        all_years[y] = v
    today_name, upcoming = "", None
    for i in range(0, 8):
        d = today + dt.timedelta(days=i)
        info = (all_years.get(d.year) or {}).get(d.strftime("%m-%d")) or {}
        if info.get("holiday") is True and info.get("name"):
            if i == 0:
                today_name = str(info["name"])
            elif upcoming is None:
                upcoming = {"name": str(info["name"]), "days": i}
    return {"fresh": all(y in _CAL_OK for y in years), "source": "timor.tech", "today_name": today_name,
            "upcoming": upcoming, "is_weekend": now.weekday() >= 5}


def _weather_phrase(weather: dict | None, tomorrow: bool = False) -> str:
    if not weather or not weather.get("fresh"):
        return ""
    d = (weather or {}).get("tomorrow" if tomorrow else "today") or {}
    if not d.get("summary"):
        return ""
    return ("明天" if tomorrow else "今天") + str(d["summary"])


def _calendar_phrase(cal: dict | None) -> str:
    if not cal or not cal.get("fresh"):
        return ""
    if cal.get("today_name"):
        return "今天是" + str(cal["today_name"])
    up = cal.get("upcoming") or {}
    n = int(up.get("days") or 0)
    if n == 1:
        return f"明天就是{up.get('name')}"
    if n == 2:
        return f"后天就是{up.get('name')}"
    if 3 <= n <= 5:
        return f"再过{n}天就是{up.get('name')}"
    return ""


def _context_sentence(weather: dict | None, cal: dict | None, tomorrow: bool = False) -> str:
    parts = [x for x in (_weather_phrase(weather, tomorrow), _calendar_phrase(cal)) if x]
    return "；".join(parts)


def _now(now: dt.datetime | None = None) -> dt.datetime:
    return now.astimezone(TZ) if now else dt.datetime.now(TZ)


def _salute(now: dt.datetime) -> str:
    h = now.hour
    return "上午好" if h < 11 else "中午好" if h < 14 else "下午好" if h < 18 else "晚上好"


def _greet(member: dict | None, now: dt.datetime) -> str:
    nick = str((member or {}).get("nickname") or "").strip()
    emoji = "🌤️" if now.hour < 11 else "🍽️" if now.hour < 14 else "☕" if now.hour < 18 else "🌙"
    return (f"{nick}，{_salute(now)}呀{emoji}" if nick else f"{_salute(now)}呀{emoji}")


def _hours_open(now: dt.datetime, text: str) -> tuple[bool, str]:
    op, cl = visit_guide._parse_hours_range(text)
    cur = now.hour * 60 + now.minute
    if op <= cur < cl:
        return True, ""
    if cur < op:
        return False, f"今天{op // 60:02d}:{op % 60:02d}开门"
    return False, f"明天{op // 60:02d}:{op % 60:02d}开门"


def _dining_status(now: dt.datetime, mall: dict | None) -> dict:
    """餐饮首屏不推荐“马上收档”的一顿：距闭店不足45分钟视作今日不再安排，改说明天。"""
    text = str((mall or {}).get("dining_hours") or (mall or {}).get("hours") or "10:00-22:00")
    op, cl = visit_guide._parse_hours_range(text)
    cur = now.hour * 60 + now.minute
    op_s = f"{op // 60:02d}:{op % 60:02d}"
    if op <= cur < cl:
        if cl - cur >= 45:
            return {"open": True, "state": "open", "plan_tomorrow": False, "note": "正在营业"}
        return {"open": False, "state": "closing_soon", "plan_tomorrow": True,
                "note": f"餐饮楼层即将收档（{cl // 60:02d}:{cl % 60:02d} 闭店），只能做明日推荐，绝不能说现在就去吃"}
    if cur < op:
        return {"open": False, "state": "before_open", "plan_tomorrow": False,
                "note": f"餐饮楼层今天 {op_s} 才开门，可做今日推荐，但要说清开门后再去"}
    return {"open": False, "state": "closed", "plan_tomorrow": True,
            "note": "今日餐饮已打烊，只能做明日推荐，绝不能说现在就去吃"}


_FESTIVAL_NAMES = ("元旦", "春节", "除夕", "清明节", "劳动节", "端午节", "中秋节", "国庆节", "重阳节", "儿童节", "妇女节", "情人节")


# --------------------------------------------------------------------------- 用户画像（只读、相关）
def _dedupe(seq) -> list[str]:
    out: list[str] = []
    for x in seq or []:
        t = str(x or "").strip()
        if t and t not in out:
            out.append(t)
    return out


def _person(member: dict | None) -> dict:
    m = member or {}
    p = m.get("profile") or {}
    tags = _dedupe([*(m.get("tags") or []), *(p.get("preferences") or [])])
    interests = _dedupe(p.get("interests") or [])
    needs = _dedupe(p.get("needs") or [])
    return {"nickname": str(m.get("nickname") or "").strip(), "level": str(m.get("level") or "").strip(),
            "tags": tags, "interests": interests, "needs": needs,
            "profile_version": p.get("version") if p else None,
            "is_member": bool(m.get("id") or m.get("nickname"))}


def _weekday_cn(d: int) -> str:
    return "一二三四五六日"[d]


def _activity_applicable(text: str, now: dt.datetime) -> bool:
    """对营销台自由文本做保守可用性判断：看不出是否有效的优惠不冒充“今天可享”。"""
    t = str(text or "")
    if not t or "已结束" in t:
        return False
    wd = now.weekday()  # Mon=0
    m = re.search(r"周([一二三四五六日])至周([一二三四五六日])", t)
    if m:
        a, b = "一二三四五六日".index(m.group(1)), "一二三四五六日".index(m.group(2))
        if not (a <= wd <= b):
            return False
    elif "工作日" in t and wd >= 5:
        return False
    for day, idx in zip("一二三四五六日", range(7)):
        if f"每周{day}" in t and wd != idx:
            return False
    for d in re.findall(r"20\d{2}-\d{2}-\d{2}", t):
        try:
            if now.date() > dt.date.fromisoformat(d):
                return False
        except ValueError:
            pass
    return True


def _usable_offer(raw: str | None, name: str, now: dt.datetime) -> str:
    cleaned = store_media.clean_offer(raw, name)
    return cleaned if cleaned and _activity_applicable(cleaned, now) else ""


# --------------------------------------------------------------------------- 餐饮
def _dining_prefs(member: dict | None, weather: dict | None, tomorrow: bool = False) -> tuple[dict, list[str], bool]:
    p = _person(member)
    text = " ".join(p["tags"] + p["interests"] + p["needs"])
    prefs = dining_advisor.extract_prefs(text)
    if "轻食" in text or "清淡" in text:
        # 轻食是餐饮场景，优先于“高颜值甜品”这类兴趣词；不能因为画像出现甜品就只推蛋糕。
        prefs["taste"] = ["清淡"]
        prefs.pop("temperature", None)
    elif "甜" in text and not prefs.get("taste"):
        prefs["taste"] = ["甜"]
    # 白名单：只把餐饮体验相关维度带入，不把“美妆/奢侈品/数码”误当口味。
    for k in list(prefs):
        if k not in {"taste", "temperature", "scene", "price_sensitive", "party", "amenities", "max_price"}:
            prefs.pop(k, None)
    user_specific = bool(prefs)
    wx = (weather or {}).get("tomorrow" if tomorrow else "today") or {}
    cold = bool((weather or {}).get("fresh") and wx.get("cold"))
    # 天气只作为小幅情境加权，不写进画像偏好，也不压过口味/预算/口碑。
    return prefs, p["tags"], user_specific, cold


def _dish_from_doc(doc: dict, name: str) -> dict | None:
    pat = re.compile(r"推荐菜品\d+：" + re.escape(name) + r"的([^，。]+)，售价\s*([0-9.]+)\s*元(?:，([^。]+))?")
    m = pat.search(doc.get("text") or "")
    if not m:
        return None
    return {"name": m.group(1).strip(), "price": float(m.group(2)), "note": (m.group(3) or "").strip()}


def _all_dishes(doc: dict, name: str) -> list[dict]:
    pat = re.compile(r"推荐菜品\d+：" + re.escape(name) + r"的([^，。]+)，售价\s*([0-9.]+)\s*元(?:，([^。]+))?")
    out = []
    for m in pat.finditer(doc.get("text") or ""):
        out.append({"name": m.group(1).strip(), "price": float(m.group(2)), "note": (m.group(3) or "").strip()})
    return out


def _dining_menu_plan(ctx, state: dict, member: dict | None, now: dt.datetime) -> dict | None:
    """首屏主推店的下一步「看招牌菜」：只读该店已有菜品证据，不重新推荐别家。"""
    name = str((state.get("last_stores") or [""])[0] or "")
    docs = dining_advisor._load_docs(ctx) if name else []
    doc = next((d for d in docs if d.get("name") == name or (name and (name in d.get("name", "") or d.get("name", "") in name))), None)
    if not doc:
        return None
    dishes = _all_dishes(doc, doc["name"])[:2]
    pp = _person(member)
    greet = f"{pp['nickname']}，" if pp["nickname"] else ""
    opening = f"{greet}您说的是{route_plan.floor_label(int(getattr(doc.get('chunk'), 'floor', 0) or 0))}的「{doc['name']}」呀。"
    if dishes:
        bits = []
        for d in dishes:
            note = next((x.strip() for x in str(d.get("note") or "").split("，") if x.strip()), "")
            bits.append(f"{d['name']}（{d['price']:g}元" + (f"，{note}" if note else "") + "）")
        pitch = _food_emoji(doc.get("store_category")) + " 资料里记着的招牌有" + "、".join(bits) + "，我可以再帮您细看口味。"
    else:
        pitch = "这家店的菜品资料里暂时没有列到具体招牌名，我可以继续帮您看店铺介绍和位置。"
    question = "您对哪一道更感兴趣？也可以告诉我忌口，我帮您看看有没有更合口味的。"
    return {"starter_id": "dining_menu", "route": "B", "intent": "starter_dining_menu", "state_intent": "find_dining",
            "copy": {"opening": opening, "pitch": pitch, "question": question},
            "facts": {"starter": "dining_menu", "selected_store": {"name": doc["name"], "dishes": dishes}, "person": {"nickname": pp["nickname"]}},
            "chips": [{"label": "换一家再推荐", "message": "想换换口味，再推荐一家好吃的餐厅"}],
            "media": [], "store_names": [doc["name"]],
            "history_details": "招牌菜：" + "、".join(f"{d['name']}（{d['price']:g}元）" for d in dishes),
            "question_anchors": ["哪一道", "口味"], "chosen_offer": ""}


def _pick_dining(ctx, member: dict | None, now: dt.datetime, weather: dict | None, tomorrow: bool = False) -> dict | None:
    docs = dining_advisor._load_docs(ctx)
    if not docs:
        return None
    prefs, profile_tags, user_specific, cold = _dining_prefs(member, weather, tomorrow)
    offer_time = now + dt.timedelta(days=1) if tomorrow else now
    codes = [d["code"] for d in docs]
    try:
        details = ctx.store.store_plan_details(codes) or {}
    except Exception:
        details = {}
    try:
        benefits: dict[str, list[dict]] = {}
        for row in ctx.store.brand_benefits(codes) or []:
            benefits.setdefault(str(row.get("store_code") or ""), []).append(row)
    except Exception:
        benefits = {}
    maxp = prefs.get("max_price")
    ranked: list[tuple[float, int, dict]] = []
    for d in docs:
        price = int(d.get("avg_price") or 0)
        if maxp is not None and not (0 < price <= int(maxp)):
            continue
        if not prefs.get("taste") and d.get("store_category") in dining_advisor._NON_MEAL_CATS:
            continue
        if user_specific:
            score, matched, unknown = dining_advisor._score(d, prefs)
            if any(x in u for u in unknown for x in ("不符", "不是清淡正餐", "偏冷食", "不是甜品")):
                continue
        else:
            # 没有真实餐饮偏好的会员/游客：先按口碑选正餐。
            score, matched = dining_advisor._generic_score(d)
            unknown = []
        # 冷天只对“热食”给小幅情境加权，不让一个天气标签把首推换成低口碑店，更不冒充用户口味。
        if cold and prefs.get("taste") != ["甜"] and any(t.get("dimension") == "temperature" and t.get("tag") == "热食" for t in d.get("experience_tags") or []):
            score += 0.75 if user_specific else 0.8
            matched = list(matched) + ["热食"]
        detail = details.get(d["code"]) or {}
        offer = _usable_offer(detail.get("activity"), d["name"], offer_time)
        if offer:
            score += 0.35  # 同为匹配候选，优先当下可享权益；不压过硬约束
        ranked.append((score, int(d.get("rating") or 0), {"doc": d, "matched": matched, "offer": offer,
                                                             "activity": detail.get("activity") or "",
                                                             "detail": detail}))
    if not ranked:
        return None
    ranked.sort(key=lambda x: (-x[0], -x[1], str(x[2]["doc"]["name"])))
    top = ranked[0][2]
    d = top["doc"]
    detail = top["detail"]
    offer = top["offer"]
    if not offer:
        rows = benefits.get(d["code"]) or []
        offer = store_media.offer_from_benefit(rows[0] if rows else "")
    intro = store_media.brief_intro(detail.get("profile") or (d.get("texts") or [""])[0], d["name"])
    if not intro:
        intro = f"位于{route_plan.floor_label(int(d['floor']))}，主营{d.get('store_category') or '精选餐饮'}。"
    floor = int(d.get("floor") or getattr(d.get("chunk"), "floor", 0) or 0)
    return {"code": d["code"], "name": d["name"], "floor": floor, "floor_label": route_plan.floor_label(floor),
            "category": d.get("store_category") or "", "rating": float(d.get("rating") or 0),
            "avg_price": int(d.get("avg_price") or 0), "image": store_media.image_url(detail.get("logo_image")),
            "intro": intro, "offer": offer, "offer_raw": top["activity"], "dish": _dish_from_doc(d, d["name"]),
            "matched": list(top["matched"] or []), "prefs": prefs, "profile_tags": profile_tags}


def _food_emoji(category: str) -> str:
    c = str(category or "")
    for keys, em in ((("面馆", "面", "粉"), "🍜"), (("寿司", "日本料理", "刺身"), "🍣"),
                     (("牛排", "西餐", "烧肉", "烤肉"), "🥩"), (("火锅", "涮肉", "汤", "锅"), "🍲"),
                     (("甜品", "蛋糕", "烘焙", "冰淇淋"), "🍰"), (("咖啡", "茶馆"), "☕"),
                     (("轻食", "沙拉", "素食"), "🥗"), (("茶饮", "果汁", "饮品"), "🧋")):
        if any(k in c for k in keys):
            return em
    return "🍽️"


def _dining_plan(ctx, member, now, weather, calendar) -> dict | None:
    try:
        mall = ctx.store.mall_info() or {}
    except Exception:
        mall = {}
    dining_state = _dining_status(now, mall)
    plan_tomorrow = bool(dining_state.get("plan_tomorrow"))
    chosen = _pick_dining(ctx, member, now, weather, tomorrow=plan_tomorrow)
    if not chosen:
        return None
    pp = _person(member)
    wx = weather.get("tomorrow" if plan_tomorrow else "today") if weather and weather.get("fresh") else {}
    cold = bool(wx.get("cold"))
    matched_s = " ".join(chosen["matched"])
    prefs = chosen["prefs"]
    # ---- 有证据的个性化理由（不把画像标签硬说成餐厅属性） ----
    reasons: list[str] = []
    if prefs.get("max_price") and chosen["avg_price"]:
        reasons.append(f"您之前提过人均不超过{int(prefs['max_price'])}元，这家约{chosen['avg_price']}元，在预算内")
    if "清淡" in (prefs.get("taste") or []) and "清淡" in matched_s:
        reasons.append("口味偏清淡，和您平时的轻食偏好很合拍")
    elif "甜" in (prefs.get("taste") or []) and "甜食" in matched_s:
        reasons.append("甜口选择正合您喜欢的甜品")
    if "亲子" == prefs.get("party") and "亲子" in matched_s:
        reasons.append("门店标签里明确有亲子友好证据，带孩子更省心")
    day_word = "明天" if plan_tomorrow else "今天"
    hot_match = "热食" in matched_s
    if cold and hot_match and not reasons:
        reasons.append(f"热乎乎的一餐，正适合{day_word}这么冷的天")
    if not reasons and cold and hot_match:
        reasons.append(f"而且热乎的正餐，{day_word}吃着更舒服")
    if not reasons and pp["is_member"]:
        lead = f"您是我们的{pp['level']}会员" if pp["level"] else "您是我们的会员"
        reasons.append(lead + "，逛累了更该坐下来好好吃一顿")
    greet = _greet(member, now)
    ctx_s = _context_sentence(weather, calendar, tomorrow=plan_tomorrow)
    if dining_state.get("open"):
        opening = greet + "。" + (ctx_s + "。" if ctx_s else "")
    elif plan_tomorrow:
        if dining_state.get("state") == "closing_soon":
            opening = greet + "，餐饮楼层马上要收档，今天来不及慢慢吃，先帮您记下一家，明天再去。"
        else:
            opening = greet + "，餐饮楼层已收档，先帮您记下一家，明天再去。"
        if ctx_s:
            opening += ctx_s + "。"
    else:
        op_s = f"{visit_guide._parse_hours_range(str(mall.get('dining_hours') or '10:00-22:00'))[0] // 60:02d}:{visit_guide._parse_hours_range(str(mall.get('dining_hours') or '10:00-22:00'))[0] % 60:02d}"
        opening = greet + f"，餐饮楼层今天 {op_s} 才开门，我先帮您记下一家，开门后正好去。" + (ctx_s + "。" if ctx_s else "")
    # 避免开头堆太多“。”，短句自然连起来
    opening = opening.replace("。", "，", 1) if dining_state.get("open") and opening.endswith("。") and len(opening.split("。")) > 2 else opening
    # ---- 具体推荐 ----
    dish = chosen.get("dish")
    lead = ""
    if prefs.get("max_price") or any("轻食" in x or "清淡" in x or "甜品" in x for x in pp["tags"]):
        lead = ""
    elif pp["is_member"] and pp["tags"]:
        lead = f"平时偏爱{'、'.join(pp['tags'][:2])}的您，明天这顿也别将就。"
    elif not pp["is_member"] or not pp["tags"]:
        lead = "选择多也不用纠结，我先按口碑帮您挑了一家。"
    base = f"{chosen['floor_label']}的「{chosen['name']}」（{chosen['category'] or '餐饮'}，人均约{chosen['avg_price']}元）"
    pitch = lead + _food_emoji(chosen["category"]) + " " + ("明天先给您挑好" if plan_tomorrow else "今天先给您挑了") + base
    if reasons:
        pitch += "：" + reasons[0] + ("；" + reasons[1] if len(reasons) > 1 else "")
    pitch += "。"
    if dish:
        pitch += f"{dish['name']}也是店里的招牌之一。"
    if chosen.get("offer"):
        pitch += "到店权益也放在卡片里了。"
    pitch = pitch.replace("。。", "。").replace("；。", "。")
    question = "您想先看看这家的招牌菜和口味，还是让我换一家更合您心意的？"
    signature_light = "清淡" in (prefs.get("taste") or [])
    chips = [
        {"label": "看这家的招牌菜", "message": "这家店有什么招牌菜？"},
        ({"label": "换换口味再推荐", "message": "想换换口味，再推荐一家好吃的餐厅"} if signature_light else
         {"label": "换一家更清淡的", "message": "换一家更清淡的餐厅"}),
        {"label": "人均100以内再挑", "message": "人均100元以内有什么好吃的"},
    ]
    card = {"store_code": chosen["code"], "name": chosen["name"], "floor": chosen["floor"], "floor_label": chosen["floor_label"],
            "category": chosen["category"], "rating": chosen["rating"], "avg_price": chosen["avg_price"],
            "image": chosen["image"], "intro": chosen["intro"], "offer": chosen["offer"],
            "reason": "；".join(reasons[:2]) or (dish["name"] + "是招牌之一" if dish else "")}
    facts = {"starter": "dining", "person": {"nickname": pp["nickname"], "level": pp["level"], "preferences": pp["tags"][:4]},
             "time": {"now": now.isoformat(timespec="minutes"), "weekday": "周" + _weekday_cn(now.weekday()),
                      "plan_day": day_word, "dining_status": dining_state.get("note")},
             "weather": ({"summary": wx.get("summary"), "cold": cold} if wx else {"available": False}),
             "calendar": (_calendar_phrase(calendar) or "无已确认的节日"), "selected_store": {
                 "name": chosen["name"], "floor": chosen["floor_label"], "category": chosen["category"],
                 "rating": chosen["rating"], "avg_price": chosen["avg_price"], "dish": (f"{dish['name']}，{dish['price']:g}元" if dish else ""),
                 "offer": chosen["offer"], "evidence_reasons": reasons[:2]}}
    fallback = {"opening": re.sub(r"。{2,}", "。", opening), "pitch": pitch, "question": question}
    return {"starter_id": "dining", "route": "B", "intent": "starter_dining", "state_intent": "find_dining",
            "copy": fallback, "facts": facts, "chips": chips,
            "media": [("cards", {"cards": [card]})], "store_names": [chosen["name"]],
            "history_details": f"【{chosen['floor_label']} {chosen['name']}】{chosen['category']}，评分{chosen['rating']:g}，人均约{chosen['avg_price']}元。" + (f"招牌：{dish['name']}（{dish['price']:g}元）。" if dish else "") + (f"优惠：{chosen['offer']}。" if chosen['offer'] else ""),
            "question_anchors": ["招牌菜", "换"], "chosen_offer": chosen.get("offer") or ""}


# --------------------------------------------------------------------------- 路线
# 追问不是问卷：先给时间/美食的顺手微调，再用少量“关系/同行/购物目的”chips 了解真实需求。
# (偏好 key, chip 文案, 实际发送消息)；新增维度只需在这里加一项并在 route_plan.PREF_MAP 有对应映射。
_ROUTE_SITUATION_CHIPS: tuple[tuple[str, str, str], ...] = (
    ("亲子", "带孩子一起逛", "想带孩子一起逛，按亲子偏好重新规划逛场路线"),
    ("约会", "情侣约会", "想和另一半约会，按情侣约会偏好重新规划逛场路线"),
    ("聚会", "朋友小聚", "想和朋友小聚，按朋友聚会偏好重新规划逛场路线"),
    ("服饰", "想买衣服", "想重点买衣服，按服饰偏好重新规划逛场路线"),
    ("美妆", "看看美妆新品", "想看看美妆新品，按美妆偏好重新规划逛场路线"),
    ("数码", "看数码新品", "想看看数码新品，按数码偏好重新规划逛场路线"),
    ("运动", "逛运动户外", "想逛逛运动户外，按运动偏好重新规划逛场路线"),
)


def _route_followup_chips(hours: float, plan: list, prefs: list[str], source: str, message: str = "") -> list[dict]:
    """按当前路线动态生成追问 chips，最多 7 个（桌面一行放得下），避免给已经明确的偏好重复提问。"""
    known = set(prefs) if source != "default" else set()  # 默认节奏不是用户画像，相关维度仍可探索
    out: list[dict] = []
    can_compact = hours > 1.25 and len(plan) > 1
    if can_compact:
        out.append({"label": "时间紧凑一点", "message": "时间紧凑一点，按1小时重新规划逛场路线"})
    food_only = list(prefs) == ["美食"]
    if food_only:
        out.append({"label": "换点清淡轻食", "message": "想吃清淡些，按轻食偏好重新规划逛场路线"})
    else:
        out.append({"label": "美食多留一会儿", "message": "想把美食留得更从容，按美食偏好重新规划逛场路线"})
    if "半天" not in str(message or "") and hours < 3.25:
        out.append({"label": "安排半天慢慢逛", "message": "帮我重新规划半天的逛场路线"})
    for key, label, msg in _ROUTE_SITUATION_CHIPS:
        if key in known or len(out) >= 7:
            continue
        out.append({"label": label, "message": msg})
    return out


def _route_plan(ctx, message: str, member: dict | None, now: dt.datetime, weather: dict | None, calendar: dict | None, slots=None) -> dict | None:
    facts = visit_guide.collect(ctx, message, member, slots or {})
    plan = list(facts.get("plan") or [])[:3]
    if not plan:
        return None
    tomorrow = bool(facts.get("day_offset"))
    # collect 仍为兼容旧攻略；这里把首屏卡片收紧为最多三站、只保留经日期/星期验证的优惠。
    for stop in plan:
        stop.offer = _usable_offer(getattr(stop, "offer", ""), stop.name, now)
    total_min = sum(int(s.minutes or 0) for s in plan) + route_plan.WALK_MINUTES * (len(plan) - 1)
    hours = max(0.5, round(total_min / 60.0, 1))
    first, last = plan[0], plan[-1]
    pp = _person(member)
    prefs = list(facts.get("prefs") or [])
    source = facts.get("prefs_source") or "default"
    reasons: list[str] = []
    wx_day = (weather or {}).get("tomorrow" if tomorrow else "today") if weather and weather.get("fresh") else {}
    wx = weather.get("today") if weather and weather.get("fresh") else {}
    day_word = "明天" if tomorrow else "今天"
    opening = _greet(member, now) + "。"
    # 首访→轻路线；会员→按偏好；不把默认偏好说成用户的爱好
    if source == "profile" and prefs:
        shown = [x for x in prefs if not (facts.get("anchor_added") and x == "美食")]
        if shown:
            why = f"按您偏爱的{'、'.join(shown)}，" + ("再留一站给美食，" if facts.get("anchor_added") else "") + "我给您排了"
        else:
            why = "结合您的会员偏好，我给您排了"
    elif source == "message" and prefs:
        topic_words = {"亲子": "亲子同游", "约会": "一场两个人的约会", "聚会": "朋友小聚", "服饰": "服饰穿搭之旅",
                       "美妆": "美妆好物之旅", "数码": "数码新品之旅", "运动": "运动户外行程", "轻食": "清爽轻食", "美食": "好好吃一顿"}
        topics = "、".join(topic_words.get(x, x) for x in prefs)
        why = f"按您刚说的，想安排{topics}，我重新给您排了"
    else:
        why = "路线不用您费心做攻略，我先按吃点好的、逛逛喜欢的、顺便看看美妆的节奏，给您排了"
    if tomorrow:
        opening = opening.rstrip("。") + f"，现在已经闭店啦，我把路线先排到明天。"
    ctx_s = _context_sentence(weather, calendar, tomorrow=tomorrow)
    if ctx_s:
        opening += ctx_s + "。"
    pitch = f"🗺️ {why}一条约{hours:g}小时的轻路线，只留{len(plan)}站：从{route_plan.floor_label(first.floor)}的「{first.name}」开始，一路逛到{route_plan.floor_label(last.floor)}的「{last.name}」。"
    # 自然带一个“商场当下想推”的活动/门店优惠；只在适用于当天且有相关品类/门店时提。
    promo = ""
    try:
        acts = ctx.store.mall_activities() or []
    except Exception:
        acts = []
    for a in acts:
        title, content = str(a.get("title") or ""), str(a.get("content") or "")
        if not _activity_applicable(title + " " + content, now):
            continue
        # 只带出与路线里实际经过的品类相关的活动，避免答非所问的硬广。
        relevant = []
        if any(k in content for k in ("服饰鞋包", "黄金珠宝")):
            for s in plan:
                txt = (s.name or "") + " " + (s.category or "")
                if any(k in txt for k in ("服饰", "服装", "鞋", "包", "珠宝", "黄金", "钟表", "奢侈品", "配饰", "箱包")):
                    relevant.append(s)
        if relevant:
            m = re.search(r"(?:服饰鞋包品类|服饰鞋包)([^。]+)", content)
            if m:
                promo = f"最近「{title}」正在进行，路线里经过的『{relevant[0].name}』可以顺路看看，具体权益以门店为准。"
                break
    if not promo:
        off_stop = next((s for s in plan if s.offer), None)
        if off_stop:
            promo = f"路线里的「{off_stop.name}」最近可享：{off_stop.offer}。"
    # 热门正餐+到店处于用餐高峰：文案给一条取号提醒，卡片内对应门店也有提示；不声称实时等位人数。
    queue_stops = [s for s in plan if getattr(s, "queue_tip", "")]
    if queue_stops:
        q = queue_stops[0]
        short_tip = q.queue_tip.replace("时段人气较旺，可能要等位", "可能等位")
        pitch += f"⏳「{q.name}」{short_tip}。"
    # 回退模板保持短小：商场活动/到店优惠已由带图卡片承载；模型润色时仍可自然带出 facts.route.campaign_note。
    # 避免引导语重复和标点堆叠
    pitch = pitch.replace("。。", "。")
    # 追问多层维度：节奏/停留可以先微调；同行关系、购物目的通过可点 chips 继续了解，不一次问成问卷。
    chips = _route_followup_chips(hours, plan, prefs, source, message)
    can_compact = hours > 1.25 and len(plan) > 1
    food_only = list(prefs) == ["美食"]
    if can_compact and not food_only:
        question = "您看这个节奏合心意吗？想再紧凑一点、把美食留久些，还是有别的同行人或心愿想告诉我？"
    elif can_compact and food_only:
        question = "您看这个节奏合心意吗？想再紧凑一点、换点清淡轻食，还是告诉我同行的人或今天最想买什么？"
    else:
        second = "换点清淡轻食" if food_only else "给美食多留些时间"
        question = f"您看这样安排合心意吗？想{second}，还是告诉我同行的人、今天最想逛什么？"
    payload = {"type": "timeline_start", "title": "小尚先给您排的轻路线", "subtitle": f"{day_word} {first.start_at}—{last.end_at} · 共 {len(plan)} 站 · 约 {hours:g} 小时"}
    nodes = []
    for i, s in enumerate(plan):
        n = visit_guide._timeline_node({"plan": plan}, i, s)
        # 卡片上只保留可核验的到店优惠；不显示已过期的活动。
        n["store"]["offer"] = s.offer
        nodes.append(n)
    facts_view = {"starter": "route", "person": {"nickname": pp["nickname"], "level": pp["level"], "preferences": pp["tags"][:4]},
                  "time": {"now": now.isoformat(timespec="minutes"), "weekday": "周" + _weekday_cn(now.weekday()), "plan_day": day_word},
                  "weather": ({"summary": wx_day.get("summary"), "cold": bool(wx_day.get("cold"))} if wx_day else {"available": False}),
                  "calendar": (_calendar_phrase(calendar) or "无已确认的节日"),
                  "route": {"duration_hours": hours, "preference_source": source, "preferences_used": prefs if source != "default" else [],
                            "stops": [{"name": s.name, "floor": route_plan.floor_label(s.floor), "category": s.category, "time": f"{s.start_at}–{s.end_at}", "offer": s.offer,
                                       "stay_minutes": s.minutes, "verified_reason_terms": s.reason, "queue_tip": getattr(s, "queue_tip", "")} for s in plan],
                            "duration_policy": "普通零售约15分钟、快取/便利店约5分钟、轻餐饮约30分钟、正餐45–60分钟；目的性服务如美甲护理约45分钟",
                            "queue_reminders": [{"store": s.name, "tip": s.queue_tip} for s in queue_stops], "campaign_note": promo}}
    fallback = {"opening": re.sub(r"。{2,}", "。", opening), "pitch": pitch, "question": question}
    return {"starter_id": "route", "route": "B", "intent": "starter_route", "state_intent": "visit_plan",
            "copy": fallback, "facts": facts_view, "chips": chips,
            "media": [("rich", payload)] + [("rich", n) for n in nodes], "store_names": [s.name for s in plan],
            "history_details": "\n".join(f"第{i + 1}站 {s.start_at}–{s.end_at}｜{route_plan.floor_label(s.floor)} {s.name}（{s.category}）｜建议停留{('1小时' if s.minutes == 60 else str(s.minutes) + '分钟')}" + (f"｜{s.offer}" if s.offer else "") + (f"｜{s.queue_tip}" if getattr(s, "queue_tip", "") else "") for i, s in enumerate(plan)),
            "question_anchors": ["紧凑", "从容", "美食"], "chosen_offer": promo}


# --------------------------------------------------------------------------- 停车与到达
def _parking_plan(ctx, member, now: dt.datetime, weather: dict | None, calendar: dict | None, mall: dict | None = None) -> dict:
    mall = mall or {}
    pp = _person(member)
    level = pp["level"] or "游客"
    raw = str(mall.get("parking_info") or "停车场位于 B1-B3，入口在商场东侧，每小时 6 元")
    base = raw.split("，会员")[0].rstrip("。")
    # 从实际配置拆出口与收费；配置格式变化时宁可多保留原文，不篡改事实。
    fee = "每小时 6 元"
    m = re.search(r"每小时\s*(\d+)\s*元", base)
    if m:
        fee = f"每小时 {m.group(1)} 元"
    enter = base
    for clause in (f"，{fee}", f",{fee}"):
        enter = enter.replace(clause, "")
    enter = enter.strip("，。 ") + "。"
    benefits = member_benefits.benefits_for(level)
    perk = str(benefits.get("parking") or "").strip()
    try:
        acts = ctx.store.mall_activities() or []
    except Exception:
        acts = []
    promo, promo_raw = "", ""
    for a in acts:
        title, content = str(a.get("title") or ""), str(a.get("content") or "")
        if not _activity_applicable(title + " " + content, now):
            continue
        mm = re.search(r"活动期间([^。]+)", content)
        if mm and "停车" in mm.group(1):
            promo = f"「{title}」期间{mm.group(1).strip('，。 ')}"
            promo_raw = title
            break
    # 活动“免费时长延长”是通用权益；对无免费时长的积分卡/游客不强行承诺可叠加。
    # “免费时长延长1小时”只适用于按小时/每月免费时长的卡级；黑金已全年不限次，不再多说延长。
    show_promo = bool(promo and member and "暂无免费停车" not in perk and "不限次" not in perk and "每月享" in perk and "免费停车" in perk)
    rights = perk + (f"；另外，{promo}" if show_promo else "")
    opening = _greet(member, now) + "。"
    ctx_s = _context_sentence(weather, calendar)
    if ctx_s:
        opening += ctx_s + "。"
    opening = opening.replace("。", "，", 1) if opening.endswith("。") and len(opening.split("。")) > 2 else opening
    if pp["is_member"]:
        short_perk = perk.split("；")[0].rstrip("。") if perk else "按您的卡级享对应礼遇"
        pitch = f"🚗 您是{level}会员，停车礼遇我按您的卡级整理好了：{short_perk}。{base}。" + (f"{promo}。" if show_promo else "")
    else:
        pitch = f"🚗 停车不用四处找，先记下这几个关键点：{base}。登录或注册会员后，还能按卡级查看对应的停车礼遇。"
        if promo:
            pitch += f"另外，{promo}，详情可问服务台。"
    question = "您是想先看看停车场怎么走，还是已经停好了，想查这次停车费？"
    chips = [
        {"label": "停车场怎么走", "message": "停车场怎么走"},
        {"label": "查本次停车费", "message": "查本次停车费"},
        {"label": "看收费标准", "message": "停车收费标准和规则是什么"},
    ]
    info = {"type": "info_card", "icon": "P", "eyebrow": "到达小抄", "title": "停车与到达",
            "subtitle": mall.get("name") or "北京时尚购物中心",
            "items": [{"badge": "入", "title": "停车场入口", "text": enter},
                      {"badge": "费", "title": "计时收费", "text": fee},
                      {"badge": "惠", "title": ("您的停车礼遇" if pp["is_member"] else "会员与活动礼遇"), "text": rights or "以现场公示为准"}]}
    facts_view = {"starter": "parking", "person": {"nickname": pp["nickname"], "level": pp["level"], "preferences": pp["tags"][:4]},
                  "time": {"now": now.isoformat(timespec="minutes"), "weekday": "周" + _weekday_cn(now.weekday()),
                           "mall_open": _hours_open(now, str(mall.get("hours") or "10:00-22:00"))[0]},
                  "weather": ({"summary": (weather.get("today") or {}).get("summary"), "cold": bool((weather.get("today") or {}).get("cold"))} if weather and weather.get("fresh") else {"available": False}),
                  "calendar": (_calendar_phrase(calendar) or "无已确认的节日"),
                  "parking": {"location": enter, "fee": fee, "member_level": level if pp["is_member"] else "",
                              "benefit": perk, "promotion": promo if show_promo else "", "profile_personalized": pp["is_member"]}}
    fallback = {"opening": re.sub(r"。{2,}", "。", opening), "pitch": pitch, "question": question}
    return {"starter_id": "parking", "route": "B", "intent": "starter_parking", "state_intent": "parking_rule",
            "copy": fallback, "facts": facts_view, "chips": chips, "media": [("rich", info)], "store_names": [],
            "history_details": f"{enter} {fee}。{rights or perk}", "question_anchors": ["停车场", "停车费"], "chosen_offer": promo_raw}


# --------------------------------------------------------------------------- LLM 文案润色 + 校验 + 回退
_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF]")


def _emoji_count(text: str) -> int:
    """按 emoji 基字符计数（变体选择符/组合符不另算一个），用于“一点小表情”的篇幅护栏。"""
    return len(_EMOJI_RE.findall(str(text or "")))


def _parse_copy(raw: str) -> dict | None:
    t = str(raw or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t)
    try:
        m = re.search(r"\{.*\}", t, flags=re.S)
        if not m:
            return None
        obj = json.loads(m.group(0))
        if not isinstance(obj, dict):
            return None
        out = {k: str(obj.get(k) or "").strip() for k in ("opening", "pitch", "question")}
        return out if all(out.values()) else None
    except Exception:
        return None


def _valid_copy(copy: dict, plan: dict) -> bool:
    text = copy["opening"] + "\n" + copy["pitch"] + "\n" + copy["question"]
    plain = re.sub(r"\s+", "", text)
    if not (55 <= len(plain) <= 330):
        return False
    if not re.search(r"[？?]$", copy["question"]):
        return False
    if len(re.findall(r"[？?]", text)) != 1:
        return False
    # 小表情要“有但不喧宾夺主”：每条首屏 1–3 个；没有或堆成表情包都回退到已配置表情的模板。
    if not (1 <= _emoji_count(text) <= 3):
        return False
    if re.search(r"以下是|综上所述|首先.{0,12}其次|```|<[^>]+>|https?://|第一次来|第一次到访|第一次到店|初次来|首次到访", text):
        return False
    if re.search(r"宝宝椅|儿童座椅|儿童餐|可放婴儿车|免费升杯|全城第一|全网第一|绝对最好", text):
        return False
    facts_txt = json.dumps(plan.get("facts") or {}, ensure_ascii=False) + json.dumps(plan.get("copy") or {}, ensure_ascii=False)
    allowed_nums = set(re.findall(r"\d+(?:\.\d+)?", facts_txt))
    if any(n not in allowed_nums for n in re.findall(r"\d+(?:\.\d+)?", text)):
        return False
    # 真实门店/路线名不能被改写掉；不要让模型凭想象换店。
    if plan["starter_id"] == "dining":
        selected = plan.get("facts", {}).get("selected_store") or {}
        if selected.get("name") and selected["name"] not in text:
            return False
    if plan["starter_id"] == "route":
        names = [s.get("name") for s in (plan.get("facts", {}).get("route", {}).get("stops") or [])]
        if not names or not any(n and n in text for n in names):
            return False
    if plan["starter_id"] == "parking" and not any(k in text for k in ("停车", "停车场", "车位")):
        return False
    wsum = str((plan.get("facts") or {}).get("weather", {}).get("summary") or "")
    if wsum:
        desc = wsum.split("，")[0].replace("晴朗", "晴")
        # 天气是首屏时令关怀：真实可用时必须出现在开场里，不能被模型顺手省掉。
        if not (("℃" in copy["opening"] or "度" in copy["opening"]) and
                (desc[:2] in copy["opening"] or any(k in copy["opening"] for k in ("晴", "阴", "云", "雨", "雪", "雾")))):
            return False
    cal = str((plan.get("facts") or {}).get("calendar") or "")
    if cal and not cal.startswith("无已确认"):
        name = next((n for n in _FESTIVAL_NAMES if n in cal), "")
        if name and name not in copy["opening"]:
            return False
    # 有真实画像的会员：首屏主推/路线/停车文案至少要自然体现一处与本人有关的线索。
    if plan["starter_id"] in ("dining", "route", "parking"):
        p = (plan.get("facts") or {}).get("person") or {}
        prefs = [str(x) for x in (p.get("preferences") or []) if x]
        level = str(p.get("level") or "")
        nick = str(p.get("nickname") or "")
        if p.get("preferences") is not None and (level or prefs) and (prefs or level):
            # 称呼只是礼貌，不算“懂我”；要真的体现卡级/相关偏好/被记住的预算。
            allowed = prefs + ([level] if level else [])
            if plan["starter_id"] == "dining":
                reasons_txt = " ".join(str((plan.get("facts", {}).get("selected_store") or {}).get("evidence_reasons") or []))
                if any(k in reasons_txt for k in ("预算", "不超过")):
                    allowed += ["预算", "不超过", "控制在"]
                if "清淡" in reasons_txt or "轻食" in reasons_txt:
                    allowed += ["清淡", "清爽", "轻食"]
            if not any(tok and tok in text for tok in allowed):
                return False
    # 已过营业时段的首屏必须是“提前记下/明天去”，不能写成正在营业或现在就来。
    if plan.get("facts", {}).get("time", {}).get("dining_status", "").startswith(("今日餐饮已打烊", "餐饮楼层即将收档")):
        if "明天" not in (copy["opening"] + copy["pitch"]) or "明天" not in copy["opening"]:
            return False
    # 热门正餐遇到用餐高峰必须提醒等位并建议提前取号，且不能编造具体等位分钟/桌数。
    reminders = ((plan.get("facts") or {}).get("route") or {}).get("queue_reminders") or []
    if reminders:
        if not ("取号" in text and ("等位" in text or "排队" in text)):
            return False
        if re.search(r"(?:等位|排队)[^，。；]{0,5}\d+\s*(?:分钟|小时|桌)", text):
            return False
    return True


async def _llm_copy(llm, plan: dict) -> tuple[dict | None, dict]:
    """只做文案润色：给模型已选好的事实与草稿，返回通过校验的三段，否则 None。"""
    meta = {"called": False}
    if getattr(llm, "name", "") != "deepseek":
        return None, meta
    prompt = ("【事实包】\n" + json.dumps(plan.get("facts") or {}, ensure_ascii=False, indent=2)
              + "\n\n【小尚拟好的口吻草稿（可改写得更自然，不得新增事实或改变选择）】\n"
              + json.dumps(plan.get("copy") or {}, ensure_ascii=False, indent=2)
              + "\n\n【追问 chips】" + json.dumps([c.get("label") for c in plan.get("chips") or []], ensure_ascii=False)
              + "\n请只返回 JSON：opening/pitch/question。控制 90–190 个汉字，保留草稿的选择与结论。")
    pieces: list[str] = []
    try:
        from app.adapters.llm import capture_llm, summarize_calls
        with capture_llm() as calls:
            async for delta in llm.astream(prompt=prompt, seed="", history=[], system=STARTER_SYSTEM, max_tokens=900):
                pieces.append(delta)
        meta = summarize_calls(calls)
        meta["called"] = True
        copy = _parse_copy("".join(pieces))
        if copy and _valid_copy(copy, plan):
            return copy, meta
        meta["fallback_reason"] = "copy_invalid"
        meta["draft_chars"] = len("".join(pieces))
        meta["parsed"] = bool(copy)
    except Exception as exc:
        meta = {"called": False, "error": type(exc).__name__}
    return None, meta


async def build_reply(ctx, starter_id: str | None, message: str, member: dict | None, llm, *,
                      now: dt.datetime | None = None, weather: dict | None = None,
                      calendar: dict | None = None, use_llm: bool = True, slots: dict | None = None,
                      state: dict | None = None) -> dict | None:
    """产出可直接交给渲染层的完整 Starter 回复；返回 None 时调用方走原链路（安全降级）。"""
    if starter_id not in STARTER_IDS and starter_id not in STARTER_INTERNAL:
        return None
    now = _now(now)
    try:
        mall = ctx.store.mall_info() or {}
    except Exception:
        mall = getattr(ctx, "mall", {}) or {}
    if weather is None or calendar is None:
        auto_w, auto_c = await asyncio.gather(fetch_weather(), fetch_calendar(now))
        weather = auto_w if weather is None else weather
        calendar = auto_c if calendar is None else calendar
    if starter_id == "dining":
        plan = _dining_plan(ctx, member, now, weather, calendar)
    elif starter_id == "route":
        plan = _route_plan(ctx, message, member, now, weather, calendar, slots)
    elif starter_id == "dining_menu":
        plan = _dining_menu_plan(ctx, state, member, now)
    else:
        plan = _parking_plan(ctx, member, now, weather, calendar, mall)
    if not plan:
        return None
    llm_meta = {"called": False}
    copy = dict(plan["copy"])
    source = "fallback"
    if use_llm and starter_id != "dining_menu":
        drafted, llm_meta = await _llm_copy(llm, plan)
        if drafted:
            copy = drafted
            source = "llm"
    plan["copy"] = copy
    plan["copy_source"] = source
    plan["llm"] = llm_meta
    plan["template_version"] = VERSION
    plan["prompt_version"] = VERSION
    plan["context_summary"] = {"weather_fresh": bool((weather or {}).get("fresh")), "calendar_fresh": bool((calendar or {}).get("fresh")),
                               "profile_version": _person(member).get("profile_version")}
    plan["answer"] = copy["opening"] + "\n" + copy["pitch"] + "\n" + copy["question"]
    plan["history_text"] = copy["opening"] + "\n" + copy["pitch"] + "\n" + plan.get("history_details", "") + "\n" + copy["question"]
    return plan
