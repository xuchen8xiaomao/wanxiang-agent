# -*- coding: utf-8 -*-
"""通用问答 FAQ · 规则直答匹配引擎。

FAQ 不再是一套独立数据：直接复用「通用问答」知识库（content_block.kind='faq'），
在原有「问题 title + 回答模板 text」之上，于 body JSON 里扩展：
  aliases       同义问法，运营在后台通用问答里用“|”分隔维护
  category      分类（停车服务/会员等级/积分规则/…）
  quick         是否作为 C 端首页默认问题（是/否）
  quick_order   首页默认问题排序

命中策略（高精度，宁可不命中交给 RAG+LLM，也不乱答）：
  1. 规范化（全半角、大小写、空白标点、礼貌前缀）后，与标准问题完全一致；
  2. 与某个同义问法完全一致。
直接命中 → 返回知识库里的回答模板（支持 {mall_name}/{phone}/{{parking_phone}} 等占位符），
不向量检索、不调用大模型。未直接命中 → 走原有意图/检索/RAG 流程。
"""

from __future__ import annotations

import re
import unicodedata

_PREFIXES = sorted([
    "你好", "您好", "请问一下", "请问", "想问一下", "我想问一下", "我想问问", "我想问",
    "想问", "麻烦问一下", "麻烦问", "帮我查一下", "帮我查查", "帮我查", "帮我看看",
    "帮我", "我想知道", "想知道", "咨询一下", "咨询", "嗨", "hi", "hello",
], key=len, reverse=True)

_STRIP_CHARS = re.compile(r"[\s，。！？、,.!?;；:：~～…·\-—－_/\\()（）\[\]【】\"“”'‘’]+")


def normalize(text: str | None) -> str:
    """规范化问法：统一全半角/大小写，去掉空白和标点，剥离礼貌前缀。"""
    s = unicodedata.normalize("NFKC", str(text or "")).lower()
    s = _STRIP_CHARS.sub("", s)
    for _ in range(3):
        changed = False
        for p in _PREFIXES:
            if s.startswith(p) and len(s) > len(p):
                s = s[len(p):]
                changed = True
                break
        if not changed:
            break
    return s


def match(query: str, entries: list[dict] | None) -> dict | None:
    """直接命中 FAQ 返回 {entry, matched_by}；否则 None。"""
    q = normalize(query)
    if not q:
        return None
    rows = list(entries or [])
    # 标准问题完全一致优先
    for e in rows:
        if normalize(e.get("title")) == q:
            return {"entry": e, "matched_by": "title"}
    # 同义问法完全一致
    for e in rows:
        for alias in e.get("aliases") or []:
            if normalize(alias) == q:
                return {"entry": e, "matched_by": "alias", "alias": alias}
    return None


def quick_questions(entries: list[dict] | None) -> list[dict]:
    """首页默认问题：来自通用问答知识库中 quick=是 的在线条目，按 quick_order 排序。"""
    rows = [e for e in (entries or []) if str(e.get("quick") or "") == "是"]
    rows.sort(key=lambda e: (int(e.get("quick_order") or 999), int(e.get("id") or 0)))
    return [{"id": e.get("id"), "question": e.get("title") or "",
             "category": e.get("category") or ""} for e in rows if e.get("title")]
