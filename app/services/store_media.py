# -*- coding: utf-8 -*-
"""店铺展示信息清洗：图片地址、简短介绍、到店优惠。

数据来源与后台知识库一致：
  · 图片 store.logo_image → /shopimg/<文件名>
  · 介绍 kb_chunk(kind=profile)
  · 优惠 kb_chunk(kind=activity)，没有时退回 brand_member
这里只做清洗与截断，不生成任何资料里没有的价格或优惠。
"""

from __future__ import annotations

import re
from urllib.parse import quote


def image_url(logo_image: str | None) -> str:
    """把数据库里的图片文件名转成浏览器可访问的地址。"""
    name = (logo_image or "").strip()
    if not name:
        return ""
    if name.startswith(("http://", "https://", "/")):
        return name
    # 文件名含中文、空格、单引号，交给前端 img.src 前先编码
    return "/shopimg/" + quote(name)


def brief_intro(profile_text: str | None, name: str = "", limit: int = 74) -> str:
    """从店铺介绍里取开头两句，去掉模板前缀，便于放进卡片。"""
    text = (profile_text or "").strip()
    if not text:
        return ""
    text = re.sub(r"^店铺介绍[：:]\s*", "", text)
    if name:
        text = text.replace("「" + name + "」", "").replace("“" + name + "”", "")
        if text.startswith(name):
            end = text.find("）")
            if end != -1:
                text = text[end + 1:]
            else:
                text = re.sub(r"^" + re.escape(name) + r"[：:]\s*", "", text)
    text = text.lstrip("：:，, ")
    # 按句号断句，最多保留开头两句，保证卡片只占两三行
    sentences = [s.strip() for s in re.split(r"(?<=。)", text) if s.strip()]
    out = ""
    for sentence in sentences[:2]:
        if out and len(out) + len(sentence) > limit:
            break
        out += sentence
    if len(out) > limit + 8:
        out = out[:limit].rstrip("，、；; ") + "…"
    return out.strip()


def clean_offer(activity_text: str | None, name: str = "") -> str:
    """把门店活动 chunk 清洗成一句可直接展示的优惠文案。"""
    text = (activity_text or "").strip()
    if not text:
        return ""
    text = re.sub(r"^门店活动[：:]\s*", "", text)
    if name:
        text = re.sub(r"^" + re.escape(name) + r"\s*", "", text)
    text = re.sub(r"^权益活动[：:]\s*", "", text)
    text = text.strip().strip("。")
    # 太长的活动说明截断，保留核心优惠与有效期
    if len(text) > 72:
        text = text[:70].rstrip("，、；; ") + "…"
    return text


def offer_from_benefit(row: dict | None) -> str:
    """brand_member 行 → 一行优惠兜底。"""
    if not row:
        return ""
    value = (row.get("value_text") or "").strip()
    if not value:
        return ""
    kind = (row.get("benefit_type") or "").strip()
    return f"{kind}：{value}" if kind else value


def enrich_cards(store, cards: list) -> None:
    """给 _cards_from_chunks 生成的店铺 Card 补图片/介绍/优惠（原地修改）。"""
    codes = [c.store_code for c in cards if getattr(c, "store_code", None)]
    if not codes:
        return
    details: dict = {}
    benefits: dict[str, list[dict]] = {}
    try:
        if hasattr(store, "store_plan_details"):
            details = store.store_plan_details(codes) or {}
    except Exception:
        details = {}
    try:
        if hasattr(store, "brand_benefits"):
            for row in store.brand_benefits(codes) or []:
                benefits.setdefault(row.get("store_code") or "", []).append(row)
    except Exception:
        benefits = {}
    for card in cards:
        code = getattr(card, "store_code", None)
        if not code:
            continue
        d = details.get(code) or {}
        if d:
            card.image = image_url(d.get("logo_image"))
            intro = brief_intro(d.get("profile"), card.name)
            if intro:
                card.intro = intro
            offer = clean_offer(d.get("activity"), card.name)
            if not offer:
                rows = benefits.get(code) or []
                offer = offer_from_benefit(rows[0] if rows else None)
            card.offer = offer
