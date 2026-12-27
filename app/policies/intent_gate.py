# -*- coding: utf-8 -*-
"""意图第二级升级/采用门禁。线上 pipeline 与测试运行器共用，纯函数无副作用。"""
from __future__ import annotations


def llm_intent_enabled(decision, cfg, llm) -> bool:
    """仅一级低置信/冲突/歧义且模型已配置时，才进入第二级 LLM 复核。"""
    return bool(decision is not None and decision.need_escalate
                and getattr(cfg, "llm_intent_fallback", False)
                and getattr(cfg, "llm_backend", "") == "deepseek" and llm is not None)


def should_adopt_llm_result(fb: dict) -> bool:
    """第二级结果只有两种可接管：正常意图决策，或明确的澄清追问。"""
    if not fb or not fb.get("ok") or not fb.get("in_domain"):
        return False
    return fb.get("decision") is not None or bool(fb.get("need_clarify") and fb.get("clarification"))


def resolved_intent_name(fb: dict, fallback: str = "clarify") -> str:
    dec = fb.get("decision")
    if dec is not None:
        return dec.intent
    return str(fb.get("primary") or fallback)


def clarification_reply(fb: dict) -> str | None:
    """歧义时返回给用户的一句具体追问；无需澄清返回 None。"""
    if not fb or not fb.get("need_clarify"):
        return None
    q = str(fb.get("clarification") or "为了更准确地帮您，可以再具体说一下您想办理或咨询的事项吗？")
    return q if q.startswith(("请问", "您", "你")) else "我想先确认一下：" + q
