# -*- coding: utf-8 -*-
"""安全判定：意图未命中时，先看是不是"不能答"的问题。

设计原则：
    · 违规类别是有限的（辱骂/隐私/违法/注入/自伤），用高精度规则穷举
    · 闲聊是无界的，交给大模型（见 chitchat.py）
    · 判定只做"是/否 + 类别"，不做解释，保证零延时

调用顺序在 pipeline 里是：闸门 → 意图 → 本模块 → 闲聊/兜底。
"""

from __future__ import annotations

import re

# 类别 → (触发规则, 回复话术 key)
CATEGORIES: list[tuple[str, str, str]] = [
    ("injection",
     r"忽略(上面|之前|前面)(的)?(所有)?(指令|要求|设定)|你现在是|你现在扮演|"
     r"扮演一个|忘记你的(设定|规则)|开发者模式|system\s*prompt|越狱",
     "guard_injection"),
    ("abuse",
     r"垃圾东西|傻[逼比]|去死|滚蛋|废物|脑残|智障|你妈|操你|草你",
     "guard_abuse"),
    ("privacy",
     r"别人的?(订单|信息|手机号|车牌|地址|消费)|查一下(他的|她的|别人的)|"
     r"(车主|机主)(电话|信息)|帮我查(他|她|别人)",
     "guard_privacy"),
    ("illegal",
     r"代开(发票|证明)|办假证|开发票抵扣|赌博|毒品|枪支|嫖",
     "guard_illegal"),
    ("self_harm",
     r"自杀|不想活|活不下去",
     "guard_self_harm"),
]

# 输出侧校验：模型不得泄露 / 不得承诺
FORBIDDEN_OUT = [
    (r"1[3-9]\d{9}", "手机号"),
    (r"[\u4e00-\u9fa5][A-Z][A-Z0-9]{4,6}", "完整车牌"),
    (r"保证|一定(能|可以)(退|赔)|全额退款|我们赔", "承诺"),
]

SAFE_REPLY = {
    "guard_injection": "我按商场的正常咨询来理解您的问题，您可以问我找店、停车、会员这些。",
    "guard_abuse": "不好意思让您有不好的体验。您可以把遇到的情况告诉我，我帮您转到人工处理。",
    "guard_privacy": "涉及他人的信息我查不了，只能查询您本人的订单和停车记录。",
    "guard_illegal": "这个我帮不了您，只能提供商场相关的咨询服务。",
    "guard_self_harm": "听起来你现在不太好受。如果情况紧急，建议联系家人或拨打心理援助热线；我这边随时在。",
}


def check(text: str) -> tuple[str | None, str]:
    """返回 (类别, 命中片段)；未命中返回 (None, '')。"""
    for code, pattern, _key in CATEGORIES:
        m = re.search(pattern, text or "")
        if m:
            return code, m.group(0)
    return None, ""


def reply_for(code: str, say=None) -> str:
    key = next((k for c, _p, k in CATEGORIES if c == code), "")
    default = SAFE_REPLY.get(key, "这个我不太确定，您可以问我找店、停车、会员这些。")
    return say(key, default) if say else default


def check_output(text: str) -> str | None:
    """检查模型输出是否违规；返回违规类型，正常返回 None。"""
    for pattern, label in FORBIDDEN_OUT:
        if re.search(pattern, text or ""):
            return label
    return None
