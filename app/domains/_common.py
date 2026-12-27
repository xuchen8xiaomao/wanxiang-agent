# -*- coding: utf-8 -*-
"""领域层共用逻辑：把检索结果变成 DomainResult。

②③⑤⑥⑧ 这几个域的共同点是「查资料 → 组织语言」，差别只在检索的内容类型。
抽出来避免每个域重复写一遍。
"""

from __future__ import annotations

from .base import DomainRequest, DomainResult


def answer_from_fused(req: DomainRequest, fused: list, fill,
                      label: str, kinds_note: str = "",
                      actions: list | None = None) -> DomainResult:
    """检索结果 → 资料 + 种子文本。"""
    if not fused:
        return DomainResult(
            status="no_result",
            trace=[f"{label}：检索为空（{kinds_note}）"] if kinds_note else [f"{label}：检索为空"],
        )
    snippets = [fill(c.text) for c, _ in fused[:3]]
    return DomainResult(
        status="ok",
        context="\n".join(snippets),
        seed=snippets[0],
        actions=actions or [],
        trace=[f"{label}：命中 {len(snippets)} 条资料"],
    )


def unavailable(label: str, reply: str, action=None,
                intent: str = "") -> DomainResult:
    """能力未接入时的标准返回：说明边界 + 给入口，而不是道歉。"""
    acts = [action("contact", "联系服务台", intent)] if action else []
    return DomainResult(status="capability_missing", reply=reply,
                        actions=acts, trace=[f"{label}：能力未接入 → 给入口"])
