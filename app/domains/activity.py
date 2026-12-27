# -*- coding: utf-8 -*-
"""⑥ 活动营销域：商场活动 / 门店活动 / 领券。"""

from __future__ import annotations

from ._common import answer_from_fused, unavailable
from .base import DomainRequest, DomainResult, Skill, register

MALL = Skill(
    name="activity.mall",
    domain="activity",
    description="商场近期活动、展览、促销，以及活动的时间和地点",
    intents=["activity_info"],
    slots={},
    tools=["retrieval.search"],
    data=["mall_activity", "content_block(kind=activity)"],
    available=True,
    use_llm=True,
    output="cards+text",
    fallback="fallback",
    notes=["活动要带起止时间，过期活动不能推荐", "不要承诺名额与价格"],
)

COUPON = Skill(
    name="activity.coupon",
    domain="activity",
    description="领取优惠券、报名活动",
    intents=["activity_coupon"],
    slots={"member_id": "会员编号"},
    tools=["marketing_api.claim"],
    data=["mall_activity"],
    available=False,          # 营销中台未接入
    use_llm=False,
    output="action",
    fallback="contact",
)

register([MALL, COUPON])


def handle(ctx, req: DomainRequest, fused: list, fill, action=None) -> DomainResult:
    if req.intent == "activity_coupon":
        return unavailable(
            "活动营销域",
            "领券需要在北京时尚购物中心 App 里操作，我这边可以先告诉您有哪些活动。",
            action, req.intent,
        )
    return answer_from_fused(req, fused, fill, "活动营销域", "activity")
