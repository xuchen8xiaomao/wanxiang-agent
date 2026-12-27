# -*- coding: utf-8 -*-
"""② 空间设施域：母婴室 / 卫生间 / 寄存 / 充电宝 / 无障碍 / 出入口。"""

from __future__ import annotations

from ._common import answer_from_fused
from .base import DomainRequest, DomainResult, Skill, register

FIND = Skill(
    name="facility.find",
    domain="facility",
    description="找商场内的公共设施：母婴室、卫生间、寄存、充电宝、服务台",
    intents=["find_facility"],
    slots={"floor": "楼层"},
    tools=["retrieval.search"],
    data=["content_block(kind=facility)"],
    available=True,
    use_llm=True,
    output="cards+text",
    fallback="fallback",
    notes=["只查设施类内容，不混入店铺", "有楼层时优先给该楼层设施"],
)

ACCESS = Skill(
    name="facility.access",
    domain="facility",
    description="无障碍相关：轮椅、无障碍电梯、无障碍通道",
    intents=["facility_access"],
    slots={},
    tools=["retrieval.search"],
    data=["content_block(kind=facility)"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
    notes=["无障碍信息优先给具体位置，不要泛泛而谈"],
)

register([FIND, ACCESS])


def handle(ctx, req: DomainRequest, fused: list, fill, build_cards=None) -> DomainResult:
    res = answer_from_fused(req, fused, fill, "空间设施域", "facility")
    if res.status == "ok" and build_cards and fused:
        cards = build_cards(ctx, fused, limit=5)
        res.cards = [c.__dict__ for c in cards]
        res.store_names = [c.name for c in cards]
        res.trace.append(f"空间设施域：出卡片 {len(cards)} 张")
    return res
