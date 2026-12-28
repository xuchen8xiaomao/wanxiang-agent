# -*- coding: utf-8 -*-
"""生成层：把「检索到的资料 + 历史」交给大模型，并处理失败降级。

从 pipeline.py 拆出来的原因：生成有三个容易出错的地方（prompt 顺序、历史注入、
失败回退），单独一个文件便于修改和测试。

不变式：
  · prompt 里 system 固定 → 历史 → 当前问题，前缀稳定才能命中上下文缓存
  · 大模型失败必须回退模板，绝不让用户空等
  · 成员敏感信息（车牌）不进 prompt
"""

from __future__ import annotations

import re
from typing import AsyncIterator

from app.core.memory import KEEP_TURNS


def _tone_key(text: str) -> str:
    """只用于判断原话与检索串是否仅标点/空白不同；不改变语义。"""
    return re.sub(r"[\W_]+", "", str(text or ""), flags=re.UNICODE).lower()


def build_prompt(question: str, context: str, user_original: str | None = None) -> str:
    """资料在前、问题在后；人设与规则放在 llm 的 system 消息里。

    user_original 是用户本轮真实原话，专门给模型保留情绪、称呼、客套和场景线索。
    question 是检索/改写后的业务问题（可能已消解指代、去掉“谢谢/你好”）。两者分开后，
    既不让“按资料回答”的事实口径被客套话污染，也不让主回答因只看检索串而冷冰冰。
    未传 user_original 时保持原有两段格式（工具/节点直接调用兼容）。
    """
    q = str(question or "").strip()
    if user_original is None:
        return f"【资料】\n{context}\n\n【用户问题】\n{q}\n"
    orig = str(user_original or "").strip() or q
    parts = [f"【资料】\n{context}", f"【用户本轮原话】\n{orig}"]
    if _tone_key(orig) != _tone_key(q):
        parts.append("【检索用问题（只用于定位资料；回答事实以此为准，开场、称呼、情绪回应以用户原话为准）】\n" + q)
    return "\n\n".join(parts) + "\n"


def member_block(member: dict | None) -> str:
    """会员信息 + 长期用户画像注入块（只放服务相关信息，车牌/手机号不进 prompt）。

    画像来自用户画像知识库 member_profile：每次会话结束时提炼更新，
    下一次该会员进入对话时由 pipeline 加载到 member["profile"] 并在这里注入。
    """
    if not member:
        return ""
    tags = member.get("tags") or []
    line = f"【会员信息】等级 {member.get('level')}，积分 {member.get('points')}"
    if tags:
        line += f"，偏好 {'、'.join(tags)}"
    out = line + "\n"
    profile = member.get("profile") or {}
    if not profile:
        return out
    rows: list[str] = []
    if profile.get("summary"):
        rows.append(f"画像摘要：{profile['summary']}")
    if profile.get("preferences"):
        rows.append("稳定偏好：" + "、".join(str(x) for x in profile["preferences"]))
    if profile.get("interests"):
        rows.append("兴趣点：" + "、".join(str(x) for x in profile["interests"]))
    if profile.get("preferred_brands"):
        rows.append("偏好品牌：" + "、".join(str(x) for x in profile["preferred_brands"]))
    if profile.get("needs"):
        rows.append("常见需求：" + "、".join(str(x) for x in profile["needs"]))
    if profile.get("service_hints"):
        rows.append("服务建议：" + "；".join(str(x) for x in profile["service_hints"]))
    if rows:
        version = profile.get("version")
        out += (f"【用户画像{f' v{version}' if version else ''}】（来自历史会话沉淀，仅作个性化参考）\n"
                + "\n".join(rows) + "\n")
        out += ("画像使用要求：结合画像让推荐、提醒和语气更贴近用户；但不要逐条复述画像，"
                "不要暴露内部标签或做敏感推断；用户当轮明确表达的需求永远优先于历史画像。\n")
    return out


def load_history(ctx, conversation_id: str) -> list[dict]:
    """取最近若干轮原文（异常时返回空，不影响回答）。"""
    try:
        hist = ctx.store.load_history(conversation_id, days=30, limit=KEEP_TURNS * 2)
    except Exception:
        hist = []
    return hist[-KEEP_TURNS * 2:]


async def stream(
    llm,
    prompt: str,
    seed: str,
    history: list[dict] | None = None,
    system: str | None = None,
    max_tokens: int = 1200,
) -> AsyncIterator[tuple[str, str]]:
    """产出 (kind, payload)：kind 为 delta / error。

    失败时不抛异常，而是产出 ("error", 原因)，由调用方决定如何降级。
    """
    pieces: list[str] = []
    try:
        async for delta in llm.astream(
            prompt=prompt, seed=seed, history=history,
            system=system, max_tokens=max_tokens,
        ):
            pieces.append(delta)
            yield "delta", delta
    except Exception as exc:            # noqa: BLE001 - 任何异常都要降级
        yield "error", type(exc).__name__
        if not pieces:
            yield "delta", "稍等，我换个方式回答你："
            for ch in seed:
                yield "delta", ch


def answer_of(seed: str, deltas: list[str]) -> str:
    """拼出最终答案；空回答时用 seed 兜底。"""
    text = "".join(deltas).strip()
    return text or seed
