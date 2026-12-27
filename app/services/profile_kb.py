# -*- coding: utf-8 -*-
"""用户画像知识库：在会话结束时总结对话、增量更新画像并落库。

流程：
    结束会话 / 切换用户 → 取该会话绑定会员与对话记录
      → LLM 读取「已有画像 + 本次对话」输出结构化增量画像
      → 校验、合并（保留有效旧信息，新增本次提炼出的偏好/需求/建议）
      → 写 member_profile（当前生效）+ member_profile_update（本次日志）
      → 同步会员正式偏好标签，供路线规划等确定性模块使用

幂等：同一 conversation_id 只沉淀一次；重复调用返回 already=True。
降级：LLM 超时/空返回/JSON 不合法时，用可解释规则从用户原话提炼标签与需求，
      仍会更新画像，不会让“结束会话”失败。

隐私：只处理已登录的模拟会员；游客没有稳定身份，不写入个人画像库。
      提示词只使用对话文本，不额外读取手机号、车牌等敏感字段。
"""

from __future__ import annotations

import json
import re
from datetime import date

from app.adapters.llm import capture_llm, summarize_calls
from app.data import profile_repo
from . import profile as tag_profile
from .route_plan import PREF_MAP

ALLOWED_TAGS = list(PREF_MAP.keys())

_TAG_SYNONYMS: dict[str, list[str]] = {
    "亲子": ["亲子", "儿童", "孩子", "带娃", "母婴", "玩具", "游乐", "遛娃"],
    "轻食": ["轻食", "咖啡", "茶饮", "甜品", "健康餐", "烘焙", "面包"],
    "美食": ["美食", "餐饮", "餐厅", "火锅", "烤肉", "日料", "西餐", "聚餐", "好吃"],
    "美妆": ["美妆", "护肤", "化妆品", "香水", "彩妆", "精华", "面膜"],
    "奢侈品": ["奢侈品", "腕表", "珠宝", "黄金", "大牌", "高端"],
    "运动": ["运动", "户外", "跑步", "球鞋", "健身", "滑雪"],
    "数码": ["数码", "手机", "电脑", "耳机", "相机", "智能设备"],
    "服饰": ["服饰", "服装", "女装", "男装", "鞋包", "外套", "衬衫"],
}

_NEED_RULES: list[tuple[str, list[str]]] = [
    ("停车便利", ["停车", "车位", "停车费", "车牌", "限高"]),
    ("会员权益与优惠", ["会员", "积分", "权益", "优惠券", "折扣", "满减", "生日礼"]),
    ("餐饮推荐", ["吃", "餐厅", "美食", "火锅", "聚餐", "咖啡", "甜品", "日料", "西餐"]),
    ("亲子出行", ["孩子", "带娃", "亲子", "儿童", "宝宝", "乐高", "玩具", "滑冰", "溜冰"]),
    ("美妆选购", ["美妆", "护肤", "化妆品", "香水", "彩妆", "精华"]),
    ("奢侈品选购", ["奢侈品", "腕表", "珠宝", "黄金", "手袋", "大牌"]),
    ("逛场路线规划", ["路线", "规划", "怎么逛", "行程", "攻略", "逛场"]),
    ("到店服务与设施", ["母婴室", "洗手间", "服务台", "寄存", "充电宝", "导航", "轮椅"]),
    ("服饰选购", ["衣服", "服装", "外套", "衬衫", "鞋", "包"]),
    ("数码产品", ["手机", "电脑", "耳机", "相机", "平板", "数码"]),
]

_TAG_HINTS: dict[str, list[str]] = {
    "亲子": ["优先推荐亲子友好门店、儿童体验与亲子活动"],
    "轻食": ["可多推荐咖啡、甜品、轻食等轻松餐饮"],
    "美食": ["餐饮推荐时说明楼层、品类与适合的用餐场景"],
    "美妆": ["美妆咨询时优先推荐匹配肤质/功效的品牌与试用服务"],
    "奢侈品": ["优先推荐高品质品牌，并提示对应卡级的专属礼遇"],
    "运动": ["可推荐运动户外品牌与相关活动"],
    "数码": ["数码咨询时先了解用途与预算，再给具体型号方向"],
    "服饰": ["服饰推荐时结合风格与场景，并提示会员积分权益"],
}

SYSTEM = (
    "你是商场会员画像知识库的整理助手。请根据已有画像和本次会话，增量更新用户画像。"
    "\n只输出一个合法 JSON 对象，不要输出 Markdown、代码块、解释文字。\n"
    "原则：\n"
    "1. 只记录用户明确表达或反复体现的偏好、兴趣与需求；不要把助手单方面的推荐当成用户偏好。\n"
    "2. 不猜测年龄、收入、健康状况、家庭关系等敏感信息；只保留与商场服务相关的信息。\n"
    "3. 保留已有画像中未被否定的内容，本次新信息优先；不要照抄整段对话。\n"
    "4. summary 用第三人称写 1-3 句自然语言，简洁、可用于下一次个性化服务。\n"
    "5. preferences 只能从这些标签里选：亲子、轻食、美食、美妆、奢侈品、运动、数码、服饰。\n"
    "6. interests/preferred_brands/needs/service_hints 每项最多 6 条，每条不超过 30 字；"
    "没有就返回空数组，不要编造品牌或需求。"
    "\nJSON 字段：\n"
    '{"summary":"...", "preferences":["..."], "interests":["..."], '
    '"preferred_brands":["..."], "needs":["..."], "service_hints":["..."], '
    '"session_summary":"本次会话的1-2句摘要"}'
)


def _clean_list(value, limit: int = 8, max_len: int = 40) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        if item is None:
            continue
        s = re.sub(r"\s+", " ", str(item)).strip(" \t\r\n-•·，,。；;")
        if not s:
            continue
        if len(s) > max_len:
            s = s[:max_len].rstrip() + "…"
        if s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _union(a: list, b: list, limit: int = 12) -> list:
    out = []
    for x in list(a or []) + list(b or []):
        if x not in out:
            out.append(x)
        if len(out) >= limit:
            break
    return out


def normalize_preferences(values) -> list[str]:
    """把模型给的偏好词归一化到路线可用的固定标签集合。"""
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for raw in values:
        s = str(raw or "").strip()
        if not s:
            continue
        hit = None
        if s in ALLOWED_TAGS:
            hit = s
        else:
            for tag in ALLOWED_TAGS:
                if tag in s or any(k in s for k in _TAG_SYNONYMS.get(tag, [])):
                    hit = tag
                    break
        if hit and hit not in out:
            out.append(hit)
    return out


def _extract_json(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        data = json.loads(s)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    start = s.find("{")
    if start < 0:
        raise ValueError("模型输出里没有 JSON")
    data, _end = json.JSONDecoder().raw_decode(s[start:])
    if not isinstance(data, dict):
        raise ValueError("模型输出 JSON 不是对象")
    return data


def _transcript(history: list[dict], max_messages: int = 48) -> str:
    lines: list[str] = []
    for m in (history or [])[-max_messages:]:
        content = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()
        if not content:
            continue
        if m.get("role") == "user":
            lines.append("用户：" + content[:360])
        else:
            lines.append("助手：" + content[:160])
    return "\n".join(lines)


def _existing_brief(profile: dict | None, member: dict) -> str:
    p = profile or {}
    data = {
        "name": member.get("nickname") or "",
        "level": member.get("level") or "",
        "summary": p.get("summary") or "",
        "preferences": p.get("preferences") or member.get("tags") or [],
        "interests": p.get("interests") or [],
        "preferred_brands": p.get("preferred_brands") or [],
        "needs": p.get("needs") or [],
        "service_hints": p.get("service_hints") or [],
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def _topics_from_text(text: str) -> list[str]:
    return [name for name, kws in _NEED_RULES if any(k in text for k in kws)]


def fallback_extract(member: dict, existing: dict | None, history: list[dict]) -> dict:
    """LLM 不可用时的可解释降级：只依据用户本人原话，不把助手推荐当偏好。"""
    user_text = "\n".join(str(m.get("content") or "") for m in history if m.get("role") == "user")
    existing = existing or {}
    base_prefs = list(existing.get("preferences") or member.get("tags") or [])
    hits: list[str] = []
    normalized_user = re.sub(r"\s+", "", user_text)
    for tag in ALLOWED_TAGS:
        if any(k in normalized_user for k in _TAG_SYNONYMS.get(tag, [])):
            hits.append(tag)
    prefs = _union(base_prefs, normalize_preferences(hits), 8)
    topics = _topics_from_text(normalized_user)
    existing_needs = list(existing.get("needs") or [])
    needs = _union(existing_needs, topics, 8)
    interests = list(existing.get("interests") or [])
    if not interests:
        for tag in prefs[:4]:
            interests.extend(_TAG_SYNONYMS.get(tag, [tag])[:2])
        interests = _union([], interests, 8)
    hints = list(existing.get("service_hints") or [])
    for tag in prefs:
        hints = _union(hints, _TAG_HINTS.get(tag, []), 10)
    summary = existing.get("summary") or ""
    if not summary:
        who = f"{member.get('nickname') or '该会员'}（{member.get('level') or '会员'}）"
        pref_text = "、".join(prefs) if prefs else "多样化逛场体验"
        need_text = f"，关注{'、'.join(needs[:4])}" if needs else ""
        summary = f"{who}偏好{pref_text}{need_text}。"
    turns = sum(1 for m in history if m.get("role") == "user")
    topic_text = "、".join(topics[:4]) if topics else "商场逛购咨询"
    return {
        "summary": summary,
        "preferences": prefs,
        "interests": interests,
        "preferred_brands": list(existing.get("preferred_brands") or []),
        "needs": needs,
        "service_hints": hints[:10],
        "session_summary": f"本次会话共 {turns} 轮，用户主要关注{topic_text}。",
    }


def merge_profile(existing: dict | None, member: dict, candidate: dict) -> dict:
    """把模型/降级提炼结果与已有画像合并，产出最终要入库的画像。"""
    existing = existing or {}
    base_prefs = list(existing.get("preferences") or member.get("tags") or [])
    prefs = _union(normalize_preferences(base_prefs),
                   normalize_preferences(candidate.get("preferences") or []), 8)
    if not prefs:
        prefs = normalize_preferences(base_prefs)
    summary = re.sub(r"\s+", " ", str(candidate.get("summary") or existing.get("summary") or "")).strip()
    if len(summary) > 600:
        summary = summary[:598] + "…"
    return {
        "summary": summary or f"{member.get('nickname') or '该会员'}是{member.get('level') or '商场'}会员。",
        "preferences": prefs,
        "interests": _union(existing.get("interests") or [], _clean_list(candidate.get("interests"), 8, 30), 12),
        "preferred_brands": _union(existing.get("preferred_brands") or [],
                                   _clean_list(candidate.get("preferred_brands"), 8, 30), 12),
        "needs": _union(existing.get("needs") or [], _clean_list(candidate.get("needs"), 8, 30), 12),
        "service_hints": _union(existing.get("service_hints") or [],
                                _clean_list(candidate.get("service_hints"), 8, 50), 12),
        "session_summary": _clean_list([candidate.get("session_summary") or ""], 1, 500)[0]
                           if candidate.get("session_summary") else "",
    }


async def _summarize(ctx, llm, member: dict, existing: dict | None,
                     history: list[dict]) -> tuple[dict, str, dict]:
    """返回 (提炼结果, 来源模型名, LLM 用量)。异常时静默降级为规则版。"""
    transcript = _transcript(history)
    prompt = (
        "【已有画像】\n" + _existing_brief(existing, member) +
        "\n\n【本次会话】\n" + transcript +
        "\n\n请输出更新后的完整画像 JSON（只输出 JSON 本体）。"
    )
    # 网关偶发空流或输出被截断：最多重试一次；仍不合法就使用可解释规则降级
    all_calls: list[dict] = []
    for attempt in range(2):
        text = ""
        try:
            if llm is not None:
                ask = prompt if attempt == 0 else (
                    prompt + "\n注意：上一次输出不是合法 JSON，这次只输出一个合法 JSON 对象，不要任何解释或代码块。"
                )
                with capture_llm() as attempt_calls:
                    async for delta in llm.astream(
                        prompt=ask, seed="", system=SYSTEM, max_tokens=1200,
                    ):
                        text += delta
                all_calls.extend(attempt_calls)
        except Exception:
            text = ""
        if not text.strip():
            continue
        try:
            data = _extract_json(text)
            merged = merge_profile(existing, member, data)
            if not data.get("session_summary"):
                fb = fallback_extract(member, existing, history)
                data["session_summary"] = fb["session_summary"]
            return {
                "summary": merged["summary"],
                "preferences": merged["preferences"],
                "interests": merged["interests"],
                "preferred_brands": merged["preferred_brands"],
                "needs": merged["needs"],
                "service_hints": merged["service_hints"],
                "session_summary": _clean_list([data.get("session_summary") or ""], 1, 500)[0],
            }, getattr(llm, "name", "llm") or "llm", summarize_calls(all_calls)
        except Exception:
            continue
    return fallback_extract(member, existing, history), "rules-fallback", summarize_calls(all_calls)


async def finalize_conversation(ctx, conversation_id: str | None, llm=None,
                                trigger: str = "manual") -> dict:
    """结束一条会话并沉淀画像（幂等）。返回可直接给接口/前端的结果。"""
    if not conversation_id:
        return {"updated": False, "reason": "no_conversation", "profile": None, "member_id": None}
    member_id = None
    try:
        member_id = ctx.store.conversation_member(conversation_id)
    except Exception:
        member_id = None
    if not member_id:
        return {"updated": False, "reason": "guest", "profile": None, "member_id": None}

    existing = profile_repo.get_profile(member_id)
    if profile_repo.is_finalized(conversation_id):
        return {"updated": False, "already": True, "reason": "already_finalized",
                "member_id": member_id, "profile": existing}
    member = ctx.store.get_member(member_id)
    if not member:
        return {"updated": False, "reason": "member_missing", "profile": existing,
                "member_id": member_id}
    try:
        history = ctx.store.load_history(conversation_id, days=30, limit=200)
    except Exception:
        history = []
    turns = sum(1 for m in history if m.get("role") == "user")
    if turns == 0:
        return {"updated": False, "reason": "empty", "member_id": member_id,
                "profile": existing}

    candidate, model, summary_usage = await _summarize(ctx, llm, member, existing, history)
    final_candidate = merge_profile(existing, member, candidate)
    session_summary = candidate.get("session_summary") or "本次会话已完成咨询。"

    try:
        saved = profile_repo.save_profile_update(
            member_id, conversation_id, profile=final_candidate,
            session_summary=session_summary, turns=turns, model=model,
        )
    except Exception as exc:
        return {"updated": False, "reason": "save_failed", "error": type(exc).__name__,
                "member_id": member_id, "profile": existing}
    if saved.get("already"):
        return {"updated": False, "already": True, "reason": "already_finalized",
                "member_id": member_id, "profile": saved.get("profile")}

    # 正式偏好标签与证据同步（供路线规划等使用；证据可追溯）
    profile = saved.get("profile") or {}
    try:
        ev = dict(member.get("tag_evidence") or {})
        today = date.today().isoformat()
        for tag in profile.get("preferences") or []:
            item = dict(ev.get(tag) or {})
            if not item:
                item = {"次数": tag_profile.PROMOTE_AT, "来源": "会话画像"}
            if not item.get("次数"):
                item["次数"] = 1
            item["最近"] = today
            ev[tag] = item
        ctx.store.update_member_profile(member_id, profile.get("preferences") or [], ev)
    except Exception:
        pass

    out = {
        "updated": True, "already": False, "reason": "updated",
        "member_id": member_id, "member_name": member.get("nickname") or "",
        "turns": turns, "session_summary": session_summary, "model": model,
        "trigger": trigger, "profile": profile,
        "llm": summary_usage,
    }
    return out
