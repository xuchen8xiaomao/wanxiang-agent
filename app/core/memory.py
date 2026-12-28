# -*- coding: utf-8 -*-
"""多轮上下文：会话状态、指代补全、滚动摘要压缩。

对应文档 2.1.1 的四条要求：
    - 上下文记忆上限 10 轮
    - 当日重新进入自动恢复历史
    - 游客切登录后保留上下文
    - 登录用户 30 天 / 游客单次会话

设计取舍：
    不指望模型“自己记得”，而是把会话状态显式存下来（conversation.state），
    在**检索之前**把追问补全成完整问题——否则「那它几点关门」检索不到任何门店。
"""

from __future__ import annotations

import json
import re

# ---- 窗口策略 ----
MAX_TURNS = 10        # 超过这个轮数触发压缩
KEEP_TURNS = 4        # 压缩后保留的原文轮数
SUMMARY_MAX = 200     # 摘要字数上限

# 指代词：出现时用上轮实体替换
PRONOUNS = ["这家店", "那家店", "这家", "那家", "该店", "它", "那个", "这个"]

# 极短追问（如「呢」「还有吗」）直接拼接上轮主题
FOLLOWUP_HINT = re.compile(r"呢|还有吗|还有别的|那.*吗|再推荐")
# 修改/否定式追问：「算了还是看4楼吧，人均别超过100，最好能放婴儿车」
# 这类句子通常省略了“餐厅”等主题词，却带着新条件，必须关联上文而不是另起一个意图。
# 也包含“否定上轮人群/约束”的表达：没带娃、不带娃、就我俩、两个人（夫妻俩）等，
# 例如上一轮在问带娃餐厅，这一轮「我今天没带娃，是和老公一起来的」应理解为修正人群，延续找餐厅。
# 否定人群的词同时用于「不继承上轮的人群/设施约束」——不带娃了就不需要婴儿车了。
NEGATE_PEOPLE = re.compile(
    r"没带娃|没带孩子|不带娃|不带孩子|没有小孩|没有孩子|没小孩|孩子没来|不带小孩|没带小孩"
    r"|没和.{0,6}(?:来|一起)|没跟.{0,6}(?:来|一起)|不是和.{0,6}(?:来|一起)?|没有和.{0,6}(?:来|一起)"
    r"|(?:带|带着|带了|带娃|带孩子|带宝宝|带小孩).{0,4}(?:来的?|过来|一起)"
    r"|(?:老公|老婆|对象|爱人|孩子|娃|宝宝|小孩).{0,4}(?:没来|不在|不来|没跟|没和)"
    r"|就我俩|就我们俩|就我们两个|我俩|两个人|两人|是两个人"
)
REVISE_HINT = re.compile(
    r"算了|改成|改为|换成|换一家|换个|不要了|只想看|只看|要不|^那(?:就|看|换|改)|^还是|，还是|,还是"
    r"|" + NEGATE_PEOPLE.pattern
)
MIN_TOPIC_LEN = 4


def empty_state() -> dict:
    return {
        "summary": "",           # 已压缩部分的摘要
        "compressed_turns": 0,   # 前多少轮已经压进 summary
        "turn_count": 0,         # 累计轮数（user+assistant 算一轮）
        "last_intent": "",
        "last_floor": None,
        "last_category": "",
        "last_need": "",          # 上轮场景/人群约束（如 亲子）
        "last_max_price": None,   # 上轮人均预算上限
        "last_amenities": [],     # 上轮设施约束（如 可放婴儿车）
        "last_stores": [],       # 上轮命中的门店名
        "last_topic": "",        # 上轮用户原话（用于短追问补全）
    }


def is_revision(text: str) -> bool:
    """是否在修改上一轮需求（带“算了/还是/改成/换成”等修正语气）。"""
    return bool(REVISE_HINT.search(str(text or "").strip()))


def resolve_query(text: str, state: dict) -> tuple[str, list[str]]:
    """第一阶段：指代消解 + 短追问补全（不涉及意图，在分类之前做）。"""
    notes: list[str] = []
    resolved = text

    # ① 指代消解：「那它几点关门」→「云望精致中式料理几点关门」
    stores = state.get("last_stores") or []
    if stores:
        for p in PRONOUNS:
            if p in resolved:
                resolved = resolved.replace(p, stores[0])
                notes.append(f"指代补全：{p} → {stores[0]}")
                break

    # ② 追问补全：
    #    a) 极短追问「还有吗」「3楼呢」
    #    b) 修改式追问「算了还是看4楼吧，人均别超过100，最好能放婴儿车」
    #       —— 省略了“餐厅”等主题词，但带新条件；必须带上上文主题供意图识别与槽位抽取。
    topic = state.get("last_topic") or ""
    if topic and topic not in resolved:
        revision = is_revision(text)
        short_followup = len(text) <= 8 and bool(FOLLOWUP_HINT.search(text))
        # 长句只有明确的修正/否定语气才算修改式追问，避免把独立新问题挂到上文
        other_followup = bool(re.search(r"那(?:就|看|换|改)|再(?:看看|推荐|换|找)|还有没有", text)) and len(text) <= 42
        if short_followup or revision or other_followup:
            resolved = f"{resolved}（上文在问：{topic}）"
            if revision:
                notes.append(f"修改式追问：承接上文意图与条件，关联上文「{topic}」")
            else:
                notes.append(f"追问补全：关联上文「{topic}」")

    return resolved, notes


def inherit_slots(text: str, state: dict, intent: str) -> tuple[dict, list[str]]:
    """第二阶段：槽位继承（分类之后做，只有“像追问”才继承）。

    为什么要卡这么严：无脑继承会把「网约车在哪上车」也限定到上一轮的 3 楼，
    结果明明 1 楼有这个点位却查不到。规则是：
      - 句子里有指代词 / 呢 / 还有，或非常短  → 视为追问
      - 且意图与上一轮相同
    两者都满足才继承楼层与业态。
    """
    notes: list[str] = []
    inherited: dict = {}

    is_followup = (
        any(p in text for p in PRONOUNS)
        or bool(FOLLOWUP_HINT.search(text))
        or is_revision(text)
        or bool(re.search(r"那(?:就|看|换|改)|还有没有|再(?:看看|推荐|换|找)", text))
    )
    same_intent = bool(intent) and intent == state.get("last_intent")
    if not (is_followup and same_intent):
        return inherited, notes

    # 楼层：本轮明确说了新楼层就用新的（4楼），没提才沿用上轮
    if not re.search(r"\d+\s*[楼层Ff]|[一二三四五六七八九十]\s*楼|[Bb]\d", text):
        if state.get("last_floor") is not None:
            inherited["floor"] = state["last_floor"]
            notes.append(f"槽位继承：楼层={state['last_floor']}")
    if state.get("last_category") and state["last_category"] not in text:
        inherited["category"] = state["last_category"]
        notes.append(f"槽位继承：品类={state['last_category']}")
    if state.get("last_need") and not NEGATE_PEOPLE.search(text):
        inherited["need"] = state["last_need"]
        notes.append(f"槽位继承：场景/人群={state['last_need']}")
    if state.get("last_max_price") is not None:
        inherited["max_price"] = state["last_max_price"]
        notes.append(f"槽位继承：人均预算≤{state['last_max_price']}元")
    if state.get("last_amenities") and not NEGATE_PEOPLE.search(text):
        inherited["amenities"] = list(state["last_amenities"])
        notes.append("槽位继承：设施约束=" + "、".join(inherited["amenities"]))

    return inherited, notes


def need_compress(state: dict, history_turns: int) -> bool:
    return history_turns + state.get("compressed_turns", 0) > MAX_TURNS


def split_for_compress(messages: list[dict], keep: int = KEEP_TURNS) -> tuple[list[dict], list[dict]]:
    """把历史切成 (要压缩的, 保留原文的)。messages 按时间正序。"""
    cutoff = max(0, len(messages) - keep * 2)   # 每轮 = user + assistant 两条
    return messages[:cutoff], messages[cutoff:]


SUMMARY_SYSTEM = (
    "你是对话摘要助手。把多轮客服对话压缩成简短要点，"
    "只保留用户关心的门店、楼层、品类和未解决的问题。只输出摘要正文。"
)


async def compress(llm, old_summary: str, dropped: list[dict]) -> str:
    """把「已有摘要 + 滑出的对话」压成一段新摘要。"""
    if not dropped:
        return old_summary

    lines = []
    for m in dropped:
        role = "用户" if m.get("role") == "user" else "助手"
        lines.append(f"{role}：{m.get('content', '')[:120]}")
    dialog = "\n".join(lines)

    prompt = (
        "把下面的商场客服对话压缩成一段要点，不超过 150 字。\n"
        "必须保留：用户关注的门店名、楼层、品类、以及用户尚未解决的问题。\n"
        "只输出摘要本身，不要加任何前缀或解释。\n\n"
        + (f"【之前的摘要】\n{old_summary}\n\n" if old_summary else "")
        + f"【新对话】\n{dialog}\n"
    )

    buf = ""
    try:
        from app.services import prompt_store
        _summary_system = prompt_store.get_prompt("memory.summary", SUMMARY_SYSTEM) or SUMMARY_SYSTEM
    except Exception:
        _summary_system = SUMMARY_SYSTEM
    try:
        async for delta in llm.astream(prompt=prompt, seed="", system=_summary_system):
            buf += delta
    except TypeError:
        # 兼容不支持 system 参数的实现
        async for delta in llm.astream(prompt=prompt, seed=""):
            buf += delta
    except Exception:
        buf = ""
    if not buf.strip():
        # 模型不给摘要就退化成截断拼接，不能让状态丢
        buf = (old_summary + " " + " ".join(lines))[:SUMMARY_MAX]
    return buf.strip()[:SUMMARY_MAX] or old_summary


def build_messages(state: dict, recent: list[dict], current: str) -> list[dict]:
    """组装发给模型的消息数组：摘要 → 最近原文 → 当前问题。"""
    msgs: list[dict] = []
    summary = (state.get("summary") or "").strip()
    if summary:
        msgs.append({"role": "user", "content": f"【前文摘要】\n{summary}"})
        msgs.append({"role": "assistant", "content": "好的，我已了解之前聊的内容。"})
    for m in recent:
        msgs.append({"role": m["role"], "content": m["content"]})
    msgs.append({"role": "user", "content": current})
    return msgs
