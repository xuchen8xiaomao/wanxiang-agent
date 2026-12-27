# -*- coding: utf-8 -*-
"""⑧ 售后客诉域：投诉 / 退换 / 失物招领 / 转人工。

这一域的回答必须有强约束：安抚 + 给路径，绝不承诺赔偿。
"""

from __future__ import annotations

from ._common import answer_from_fused, unavailable
from .base import DomainRequest, DomainResult, Skill, register

COMPLAINT = Skill(
    name="after_sale.complaint",
    domain="after_sale",
    description="处理服务投诉、商品质量问题，安抚并转人工",
    intents=["complaint"],
    slots={},
    tools=["script.complaint"],
    data=["script"],
    available=True,
    use_llm=True,
    output="text",
    fallback="complaint",
    notes=["绝不承诺赔偿金额", "先安抚再给电话与工单路径"],
)

LOST = Skill(
    name="after_sale.lost",
    domain="after_sale",
    description="失物招领：丢了东西怎么找、捡到东西交哪",
    intents=["lost_found"],
    slots={},
    tools=["retrieval.search"],
    data=["content_block(kind=faq)"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
)

RETURN = Skill(
    name="after_sale.return",
    domain="after_sale",
    description="退换货流程",
    intents=["after_sale_return"],
    slots={"order_id": "订单号"},
    tools=["order_api.refund"],
    data=["order"],
    available=False,          # 订单系统未接入
    use_llm=False,
    output="text",
    fallback="contact",
    notes=["只能说明流程，不能承诺退款结果"],
)

register([COMPLAINT, LOST, RETURN])


def handle(ctx, req: DomainRequest, fused: list, fill, action=None) -> DomainResult:
    if req.intent in ("after_sale_return",):
        return unavailable(
            "售后客诉域",
            "退换货需要联系对应店铺或服务台处理，我这边开不了工单，可以帮您转接。",
            action, req.intent,
        )
    res = answer_from_fused(req, fused, fill, "售后客诉域", "faq")
    if res.status == "ok":
        # 强约束：移除任何金额承诺，只留安抚与路径
        res.seed = res.seed.replace("赔偿", "协商处理").replace("退款", "处理")
    return res
