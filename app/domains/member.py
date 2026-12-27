# -*- coding: utf-8 -*-
"""⑤ 会员权益域：等级 / 积分 / 券 / 亲情卡 / 品牌会员对比。

注意：积分余额、券列表这类实时数据需要会员中台接口，当前是模拟数据。
"""

from __future__ import annotations

from ._common import answer_from_fused
from .base import DomainRequest, DomainResult, Skill, register

RULE = Skill(
    name="member.rule",
    domain="member",
    description="会员规则问答：等级怎么升、积分怎么算、会过期吗、亲情卡怎么绑",
    intents=["member_info"],
    slots={"member_id": "会员编号"},
    tools=["retrieval.search"],
    data=["content_block(kind=faq)", "member"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
    notes=["规则类只依据 FAQ，不要自行推断权益", "能查到会员等级时优先结合等级回答"],
)

BALANCE = Skill(
    name="member.balance",
    domain="member",
    description="查询会员本人的积分余额、券包、等级进度",
    intents=["member_balance"],
    slots={"member_id": "会员编号（需登录）"},
    tools=["store.get_member"],
    data=["member"],
    available=True,           # 积分/等级在 member 表里，可直接查
    use_llm=False,
    output="text",
    fallback="member_login",
    notes=["必须登录后查询，不能查他人", "余额类数字不允许模型生成"],
)

BRAND = Skill(
    name="member.brand",
    domain="member",
    description="品牌会员权益对比：某品牌会员和商场会员哪个更划算",
    intents=["member_brand_compare"],
    slots={"brand": "品牌名"},
    tools=["store.brand_benefits"],
    data=["brand_member"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
)

register([RULE, BALANCE, BRAND])


def handle_balance(req: DomainRequest, say, action) -> DomainResult:
    """查询本人积分与等级。没有登录态时引导登录，绝不查他人。"""
    m = req.member or {}
    if not (m.get("id") or m.get("member_id")):
        return DomainResult(
            status="no_result",
            reply=say("member_login", "查积分需要先登录会员账号，登录后我能看到你的等级和余额。"),
            actions=[action("login", "登录会员", req.intent)] if action else [],
            trace=["会员权益域：未登录 → 引导登录"],
        )
    level = m.get("level") or "会员"
    points = m.get("points") or 0
    tags = m.get("tags") or []
    extra = f"，你的偏好是{'、'.join(tags)}" if tags else ""
    return DomainResult(
        status="ok",
        reply=(f"你现在是{level}，积分 {points} 分{extra}。"

               f"积分可以在结算时抵扣，100 时尚星抵 1 元。"),
        trace=[f"会员权益域：查询到 {level} / {points} 分"],
    )


def handle(ctx, req: DomainRequest, fused: list, fill) -> DomainResult:
    res = answer_from_fused(req, fused, fill, "会员权益域", "faq")
    if res.status == "ok" and req.member:
        level = req.member.get("level")
        if level:
            res.context = f"当前会员等级：{level}\n" + res.context
            res.trace.append(f"会员权益域：已注入会员等级 {level}")
    return res
