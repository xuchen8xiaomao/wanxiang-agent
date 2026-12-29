# -*- coding: utf-8 -*-
"""多意图输出规划器（输出环节的 LLM 仲裁）。

为什么需要：
    用户的原始 query 可能同时命中多个（且模糊的）意图。意图候选/检索应该尽量召回，
    但“检索到了”不等于“用户真的问了”——例如「我的停车费多少」在语义上也很像
    停车规则（0.9+），若把停车规则 FAQ 直接拼到查费结果后面，就会出现无关的
    「限高多少」「有多少车位」。

职责分工：
    · dispatch 层：对所有候选意图并行检索/执行，拿到候选资料（高召回，不取舍）
    · 本模块：输出环节让 LLM 看「用户原话 + 主回答 + 候选资料」，判断
        1) 哪些候选真正对应用户的另一项信息需求（宁缺毋滥，也不能漏明确需求）
        2) 采用哪种输出形式：仅主回答 / 文字补充 / 卡片 / 补充+卡片
        3) 生成简短的补充说明 note 或卡片引导语 bridge（只依据候选资料）
    · pipeline：严格按规划结果渲染；LLM 失败/格式异常时保守回退 primary_only

本模块不知道具体业务，只做“输出形式决策”。
"""

from __future__ import annotations

import json
import re

from app.adapters.llm import capture_llm, summarize_calls

ALLOWED_FORMS = ("primary_only", "primary_plus_note",
                 "primary_plus_cards", "primary_plus_note_and_cards")

SYSTEM = (
    "你是商场智能助手的输出规划器。用户一句话可能同时命中多个模糊意图；"
    "各领域已经分别检索/执行，得到主结果与候选补充结果。"
    "你的职责不是重新回答业务问题，而是判断候选补充是否真的回应用户的另一项信息需求，"
    "并选择最合适的输出形式。\n"
    "判断原则：\n"
    "1. 语义相近不等于用户问了。候选只是同领域泛泛相关、或主回答已完整覆盖的内容，不要选。\n"
    "2. 用户明确问到的其他事项不能漏；若主回答没覆盖而候选有可靠资料，应选用。\n"
    "3. 不编造：note 只能使用所选候选的资料，不得新增门店、价格、数字、政策。\n"
    "4. 主回答是已经确定的结果（尤其金额等业务数字），你不需要改写主回答。"
    "主回答只负责主意图，不要因为它没提其它候选就判断用户没问。\n"
    "5. 若所选候选都是门店卡片、没有卡片之外的额外结论，直接用 primary_plus_cards，"
    "不要用 note_and_cards；note 只写卡片看不到的关键结论，不重复罗列店名；"
    "bridge 只写一句自然引导语，两者不要表达同一件事。\n"
    "6. 输出必须是合法 JSON 对象，不要 Markdown、代码块或解释文字。\n"
    "\n输出格式：\n"
    '{"form":"primary_only|primary_plus_note|primary_plus_cards|primary_plus_note_and_cards",'
    '"use":["候选intent，仅填真正要采用的"],'
    '"note":"form含note时：1-3句亲切自然、像朋友顺口提醒的补充说明，纯文本，不重复主回答，不写标题或编号",'
    '"bridge":"form含cards时：一句自然、贴合用户场景的卡片引导语（如逛累了顺便看看），不带卡片清单，不用“以下是相关门店”",'
    '"reason":"一句话说明为什么这样选"}\n'
    "form 含义：primary_only=候选都不相关，只保留主回答；primary_plus_note=文字补充；"
    "primary_plus_cards=在主回答后展示候选门店/结果卡片；"
    "primary_plus_note_and_cards=既有文字补充又展示卡片。\n"
    "不采用任何候选时：use=[]，form=primary_only，note=\"\"，bridge=\"\"。"
)


def empty_plan(reason: str = "", llm_meta: dict | None = None) -> dict:
    return {"form": "primary_only", "use": [], "note": "", "bridge": "",
            "reason": reason, "llm": llm_meta or summarize_calls([])}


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
    i = s.find("{")
    if i < 0:
        raise ValueError("no json")
    data, _ = json.JSONDecoder().raw_decode(s[i:])
    if not isinstance(data, dict):
        raise ValueError("json not object")
    return data


def _clip(s, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _candidate_block(candidates: list[dict]) -> str:
    lines: list[str] = []
    for c in candidates:
        lines.append(
            f"- intent={c.get('intent')} | 名称={c.get('name')} | 来源={c.get('source')} | "
            f"是否可出卡片={'是' if c.get('has_cards') else '否'}"
        )
        if c.get("has_cards"):
            names = "、".join(str(x.get("name") or "") for x in (c.get("cards") or [])[:6])
            lines.append(f"  候选卡片：{_clip(names, 260)}")
        ev = c.get("evidence") or []
        if ev:
            lines.append("  候选资料：" + " ｜ ".join(_clip(x, 180) for x in ev[:3]))
        elif c.get("snapshot"):
            lines.append("  候选资料：" + _clip(c.get("snapshot"), 360))
    return "\n".join(lines)


def _fallback_note(candidates: list[dict], use: set[str]) -> str:
    """LLM 没写好 note 时的保底（仅用候选资料原文片段，不新造内容）。"""
    for c in candidates:
        if c.get("intent") in use and c.get("evidence"):
            first = str(c["evidence"][0])
            return _clip(first, 220)
    return ""


async def choose_output(llm, query: str, primary_intent_name: str,
                        primary_answer: str, candidates: list[dict]) -> dict:
    """调用 LLM 规划输出形式；返回 {form,use,note,bridge,reason,llm}。"""
    if not candidates:
        return empty_plan("无候选次要意图")
    if llm is None:
        return empty_plan("未配置 LLM，保守仅输出主回答")
    prompt = (
        f"【用户原话】\n{query}\n\n"
        f"【主意图】{primary_intent_name}\n"
        f"【主回答（必须保留）】\n{_clip(primary_answer, 1000)}\n\n"
        f"【候选补充结果（仅当真正回应用户另一项需求时才选）】\n{_candidate_block(candidates)}\n\n"
        "请输出 JSON 规划。"
    )
    text = ""
    try:
        with capture_llm() as calls:
            async for delta in llm.astream(
                prompt=prompt, seed="", system=SYSTEM, max_tokens=600,
            ):
                text += delta
    except Exception:
        return empty_plan("输出规划模型调用失败，保守仅输出主回答")
    llm_meta = summarize_calls(calls)
    if not text.strip():
        return empty_plan("输出规划模型返回空，保守仅输出主回答", llm_meta)
    try:
        data = _extract_json(text)
    except Exception:
        return empty_plan("输出规划返回非 JSON，保守仅输出主回答", llm_meta)

    ids = {c.get("intent") for c in candidates}
    raw_use = data.get("use") or []
    if isinstance(raw_use, str):
        raw_use = [raw_use]
    if not isinstance(raw_use, (list, tuple)):
        raw_use = []
    use = []
    for x in raw_use:
        x = str(x or "").strip()
        if x in ids and x not in use:
            use.append(x)

    form = str(data.get("form") or "primary_only").strip()
    if form not in ALLOWED_FORMS:
        form = "primary_only"
    if not use:
        return empty_plan(str(data.get("reason") or "候选均与用户当前需求无关"), llm_meta)

    chosen = [c for c in candidates if c.get("intent") in use]
    wants_note = form in ("primary_plus_note", "primary_plus_note_and_cards")
    wants_cards = form in ("primary_plus_cards", "primary_plus_note_and_cards")
    # 归一化：没有卡片结果的候选不能出卡片；选择卡片但未给引导语时用中性过渡
    card_ids = [c["intent"] for c in chosen if c.get("has_cards") and c.get("cards")]
    if wants_cards and not card_ids:
        wants_cards = False
    note = _clip(data.get("note") or "", 520) if wants_note else ""
    if wants_note and not note:
        note = _fallback_note(candidates, set(use))
    if wants_note and not note:
        wants_note = False
    bridge = _clip(data.get("bridge") or "", 180) if wants_cards else ""
    if wants_cards and not bridge:
        bridge = "另外，这些结果也可能对你有帮助："
    if not wants_note and not wants_cards:
        # 模型选了候选却给不出可用输出：保守只保留主回答
        return empty_plan("模型未给出有效补充内容，保守仅输出主回答", llm_meta)
    if wants_note and wants_cards:
        final_form = "primary_plus_note_and_cards"
    elif wants_cards:
        final_form = "primary_plus_cards"
    else:
        final_form = "primary_plus_note"
    # 只采用实际会进入回答的候选：note 来源 / 卡片来源
    used = []
    if wants_note:
        used.extend(use)
    if wants_cards:
        used.extend(card_ids)
    used = list(dict.fromkeys(used))
    return {
        "form": final_form,
        "use": used,
        "note": note if wants_note else "",
        "bridge": bridge if wants_cards else "",
        "reason": _clip(data.get("reason") or "", 240),
        "llm": llm_meta,
    }


# ======================================================================
# 完整回复编排（正文 + 门店卡片交错 blocks）
# ======================================================================
BLOCK_SYSTEM = (
    "你是商场智能助手的最终回复编排器。你拿到主回答草稿、各意图已检索到的门店卡片和补充资料。"
    "你的任务不是重新检索，而是把已经确定的素材组织成一条自然、连贯、完整的回复，"
    "并把门店卡片嵌进对应的自然语言段落之间（就像编辑把配图放进合适段落，而不是全部堆在文末）。\n"
    "返回一个 JSON 对象：\n"
    '{"blocks":[{"type":"text","text":"自然语言段落"},'
    '{"type":"cards","intent":"意图code","names":["门店全名1","门店全名2"]},'
    '{"type":"text","text":"下一段自然语言"}],"use":["采用的次要意图code"],"reason":"一句话"}\n'
    "硬性要求：\n"
    "1. 每个 cards 块的 intent 必须是下方提供的意图 code，names 必须是该意图可用卡片里的门店全名，"
    "不得编造门店或把不同意图的卡片混在一组；门店名保留原名。\n"
    "2. 先写引出这组卡片的自然语言段落，紧接着放 cards 块，再写下一段。不要先甩一堆卡片再解释；"
    "每个卡片组都要有自然的上下文，不要让用户看到没有引导的孤立卡片堆。"
    "引出语要亲切自然、像在推荐（如「逛累了可以顺便去…」「我还帮您留意到…」），"
    "不要用「以下是相关门店」这类机械句式。\n"
    "3. 帮用户做选择，不要把所有候选都堆出来：每个 cards 块最多挑 3 张最相关、最有代表性的卡；"
    "整条回复通常不超过 6 张卡；正文里不要逐一点名所有卡，更不要重复罗列卡片清单。\n"
    "4. 覆盖用户所有明确需求：主需求先讲，次要需求另起一段自然衔接（如“逛累了可以顺便…”），"
    "各自带上对应的卡片组。只是语义相近、用户没问的候选不要选；主回答已解决的不要重复。\n"
    "5. 只使用给定草稿/资料/卡片里的事实，不编造商品、优惠、价格、评分。资料没写清的就如实提醒，"
    "语气亲切柔和、自然口语化，像陪用户聊天而不是念清单。不要输出 Markdown、列表编号、代码块；可少量使用 1–2 个贴切小表情，但不堆砌、不放进门店名/数字/优惠条件里。"
    "保留主回答草稿里已经自然接住用户情绪/场景的开场和温度（可润色，不要删成冷冰冰的清单，也不要重复问好）；"
    "若用户带着疲惫、期待、带娃等场景，开头用一句贴着【用户原话】的自己的话接住，再给推荐。\n"
    "6. 当系统说明“主回答已锁定展示”时：不要再改写或重复主回答，blocks 只写主回答之后的补充正文和卡片；"
    "如果没有值得补充的就返回 blocks=[]、use=[]。\n"
    "7. use 只列真正被采用的次要候选意图；没有补充就为空数组。\n"
    "8. 回复要克制精炼：每个 text 块只写 1-2 句、一般不超过 80 个汉字；不要罗列资料细节，"
    "不要输出思考过程、解释或多个候选方案；整个 JSON 尽量控制在 500 字以内。"
)


def _brief_card(c) -> dict:
    def g(k, default=""):
        return c.get(k, default) if isinstance(c, dict) else getattr(c, k, default)
    out = {"name": str(g("name") or "")}
    for k in ("floor", "category", "rating", "avg_price"):
        v = g(k)
        if v not in (None, ""):
            out[k] = v
    desc = g("description") or g("intro") or g("summary") or ""
    if desc:
        out["desc"] = _clip(desc, 90)
    offers = g("offers") or g("offer") or ""
    if isinstance(offers, list):
        parts = []
        for o in offers[:2]:
            if isinstance(o, dict):
                parts.append(str(o.get("title") or o.get("name") or o.get("text") or ""))
            else:
                parts.append(str(o))
        offers = "；".join(x for x in parts if x)
    if offers:
        out["offer"] = _clip(offers, 70)
    return out


def _normalize_name(s: str) -> str:
    return re.sub(r"[\s··\-_/]+", "", str(s or "")).lower()


def _fallback_blocks(locked: bool, primary_answer: str, primary_cards: list,
                     candidates: list[dict], llm_meta: dict, reason: str) -> dict:
    blocks: list[dict] = []
    used: list[str] = []
    if not locked:
        if primary_answer:
            blocks.append({"type": "text", "text": primary_answer})
        if primary_cards:
            blocks.append({"type": "cards", "intent": "primary", "cards": list(primary_cards)})
    else:
        # 保守回退：只接纳规则明确命中的次要文字/卡片，不把纯语义近邻堆给用户
        for c in candidates:
            if c.get("source") == "rule" and c.get("cards"):
                if not any(b["type"] == "text" for b in blocks):
                    blocks.append({"type": "text", "text": "另外，这些结果也可能对你有帮助："})
                blocks.append({"type": "cards", "intent": c["intent"], "cards": list(c["cards"])[:3]})
                used.append(c["intent"])
    return {"blocks": blocks, "use": used, "reason": reason, "llm": llm_meta,
            "fallback": True, "form": "blocks"}


async def compose_reply(llm, query: str, primary_intent_name: str, primary_intent_code: str,
                        primary_answer: str, primary_cards: list[dict],
                        candidates: list[dict], primary_locked: bool = False) -> dict:
    """一次 LLM 调用：把正文段落和门店卡片编排成交错的 blocks（完整自然回复）。

    返回 {blocks:[{type:text,text}|{type:cards,intent,cards:[原始卡片]}], use, reason, llm}。
    primary_locked=True 用于 A/C 已展示的确定性主回答或已流式输出的主回答：只生成其后的补充编排。
    primary_locked=False 用于 B 链路：主回答草稿不直接展示，由此编排器统一产出完整回复。
    """
    if llm is None:
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                summarize_calls([]), "未配置 LLM，保守回退")
    allowed: dict[str, list] = {}
    name_cn = {primary_intent_code: primary_intent_name}
    desc_parts: list[str] = []
    if not primary_locked:
        allowed[primary_intent_code] = list(primary_cards or [])
        desc_parts.append(f"- intent={primary_intent_code}（主意图：{primary_intent_name}）")
        if primary_cards:
            desc_parts.append("  可用卡片：" + json.dumps([_brief_card(c) for c in primary_cards], ensure_ascii=False))
        else:
            desc_parts.append("  可用卡片：（无）")
    for c in candidates:
        code = c["intent"]
        allowed[code] = list(c.get("cards") or [])
        name_cn[code] = c.get("name") or code
        src = "规则命中" if c.get("source") == "rule" else "语义近邻候选"
        desc_parts.append(f"- intent={code}（{name_cn[code]}，{src}）")
        if allowed[code]:
            desc_parts.append("  可用卡片：" + json.dumps([_brief_card(x) for x in allowed[code]], ensure_ascii=False)[:2200])
        ev = c.get("evidence") or []
        if ev:
            desc_parts.append("  补充资料：" + " ｜ ".join(_clip(x, 130) for x in ev[:2]))
    if primary_locked:
        prompt = (
            f"【用户原话】\n{query}\n\n"
            f"【已锁定展示的主回答（不要重复或改写）】\n{_clip(primary_answer, 900)}\n\n"
            "【主回答之后可补充的候选结果】\n" + ("\n".join(desc_parts) if desc_parts else "（无）") +
            "\n\n请判断是否需要补充；需要则输出主回答之后的 blocks（第一块必须是自然语言引导段，紧接对应卡片组），"
            "不需要则 blocks=[]。只输出 JSON。"
        )
    else:
        prompt = (
            f"【用户原话】\n{query}\n\n"
            f"【主回答草稿（仅供事实参考，不要求原样照抄；可重组成更自然的完整回复）】\n{_clip(primary_answer, 900)}\n\n"
            "【可编排的主意图与候选结果】\n" + ("\n".join(desc_parts) if desc_parts else "（无）") +
            "\n\n请输出完整回复的 blocks JSON：用自然语言段落回应需求，并把精选的门店卡片嵌在对应段落后。只输出 JSON。"
        )
    text = ""
    try:
        with capture_llm() as calls:
            from app.services import prompt_store
            async for delta in llm.astream(prompt=prompt, seed="", system=prompt_store.get_prompt("output.composer", BLOCK_SYSTEM) or BLOCK_SYSTEM, max_tokens=1800):
                text += delta
    except Exception:
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                summarize_calls(calls), "编排模型调用失败，保守回退")
    llm_meta = summarize_calls(calls)
    if not text.strip():
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                llm_meta, "编排模型返回空，保守回退")
    try:
        data = _extract_json(text)
    except Exception:
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                llm_meta, "编排返回非 JSON，保守回退")
    raw_blocks = data.get("blocks")
    if not isinstance(raw_blocks, list):
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                llm_meta, "编排结果缺少 blocks，保守回退")
    norm_maps = {i: {_normalize_name((c.get("name") if isinstance(c, dict) else getattr(c, "name", "")) or ""): c
                     for c in cards} for i, cards in allowed.items()}
    blocks: list[dict] = []
    used: list[str] = []
    total_cards = 0
    for b in raw_blocks:
        if not isinstance(b, dict):
            continue
        typ = str(b.get("type") or "").strip()
        if typ == "text":
            t = str(b.get("text") or "").strip()
            if not t:
                continue
            t = _clip(t, 900)
            if blocks and blocks[-1]["type"] == "text":
                blocks[-1]["text"] = blocks[-1]["text"].rstrip() + "\n\n" + t
            else:
                blocks.append({"type": "text", "text": t})
        elif typ == "cards":
            code = str(b.get("intent") or "").strip()
            avail = norm_maps.get(code)
            if not avail or total_cards >= 6:
                continue
            raw_names = b.get("names") or b.get("cards") or []
            if isinstance(raw_names, str):
                raw_names = [raw_names]
            picked, seen = [], set()
            for cand in raw_names:
                nm = _normalize_name(str(cand or ""))
                if not nm:
                    continue
                hit = avail.get(nm)
                if hit is None:
                    # 容忍模型写了简称/少了英文前缀，但必须与某张可用卡有明确包含关系
                    matches = [v for k, v in avail.items() if len(nm) >= 2 and (nm in k or k in nm)]
                    hit = matches[0] if len(matches) == 1 else None
                if hit is None:
                    continue
                hkey = _normalize_name((hit.get("name") if isinstance(hit, dict) else getattr(hit, "name", "")) or "")
                if hkey in seen:
                    continue
                seen.add(hkey)
                picked.append(hit)
                if len(picked) >= 3 or total_cards + len(picked) >= 6:
                    break
            if not picked:
                continue
            blocks.append({"type": "cards", "intent": code, "cards": picked})
            total_cards += len(picked)
            if code != primary_intent_code and code not in used:
                used.append(code)
    # 校验 use：模型显式标注的文字型次要意图（没有卡片块但也有文字补充）也保留
    raw_use = data.get("use") or []
    if isinstance(raw_use, str):
        raw_use = [raw_use]
    cand_ids = {c["intent"] for c in candidates}
    for x in raw_use if isinstance(raw_use, (list, tuple)) else []:
        x = str(x or "").strip()
        if x in cand_ids and x not in used and any(b["type"] == "text" for b in blocks):
            used.append(x)
    # 对“仅主回答”场景清洗：没有采用任何次要候选时，主意图 own cards 仍允许保留。
    # root rewrite 必须有文字；locked 可以为空（表示主回答已足够）。
    has_text = any(b["type"] == "text" for b in blocks)
    if not primary_locked and not has_text:
        return _fallback_blocks(primary_locked, primary_answer, primary_cards, candidates,
                                llm_meta, "编排结果缺少正文，保守回退")
    if primary_locked and not blocks:
        return {"blocks": [], "use": [], "reason": str(data.get("reason") or "主回答已完整回应，无需补充"),
                "llm": llm_meta, "fallback": False, "form": "blocks"}
    return {"blocks": blocks, "use": used, "reason": _clip(data.get("reason") or "", 300),
            "llm": llm_meta, "fallback": False, "form": "blocks"}


def compose_text(primary_answer: str, plan: dict | None) -> str:
    """把主回答与规划出的补充说明/卡片引导语合成最终文案（卡片由前端渲染）。"""
    text = str(primary_answer or "").rstrip()
    if not plan or plan.get("form") == "primary_only":
        return text
    extra = []
    if plan.get("note"):
        extra.append(str(plan["note"]).strip())
    if plan.get("bridge"):
        extra.append(str(plan["bridge"]).strip())
    if extra:
        text = text + "\n\n" + "\n".join(extra)
    return text
