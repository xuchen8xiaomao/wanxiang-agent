# -*- coding: utf-8 -*-
"""③ 商场信息域：营业时间 / 电话 / 出入口 / 宠物 / wifi。"""

from __future__ import annotations

import re

from ._common import answer_from_fused
from .base import DomainRequest, DomainResult, Skill, register

INFO = Skill(
    name="mall.info",
    domain="mall",
    description="商场基础信息：营业时间、服务台电话、出入口、wifi、能否带宠物",
    intents=["mall_info"],
    slots={},
    tools=["retrieval.search", "store.mall_info"],
    data=["mall", "content_block(kind=faq)"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
    notes=["营业时间必须来自配置，不要编造", "电话要给可直接拨打的格式"],
)

CONFIG = Skill(
    name="mall.config",
    domain="mall",
    description="楼层导览、商场地址等静态配置类信息",
    intents=["mall_floor_guide"],
    slots={"floor": "楼层"},
    tools=["store.mall_info"],
    data=["mall", "store"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
)

register([INFO, CONFIG])


def handle(ctx, req: DomainRequest, fused: list, fill) -> DomainResult:
    _q = str(req.query or "")
    # 到店/交通类问题：把出入口、地铁、公交、停车场等具体片段一并提供给生成层，
    # 不能只给 top3（top3 常被“车位满了/停车场入口” occupy 而漏掉“西门靠近地铁2号线”）。
    if fused and re.search(r"怎么去|怎么来|怎么走|到商场|去商场|来商场|交通|方便|路线|地铁|公交|入口", _q):
        top = list(fused[:3])
        for item in fused[3:]:
            txt = str(getattr(item[0], "text", "") or "")
            if re.search(r"地铁|公交|出入口|西门|东门|南门|北门|停车场入口|网约车", txt) and item not in top:
                top.append(item)
            if len(top) >= 8:
                break
        snippets = [fill(getattr(c, "text", "")) for c, _ in top[:8] if getattr(c, "text", "")]
        if snippets:
            return DomainResult(status="ok", context="\n".join(snippets), seed=snippets[0],
                                trace=[f"商场信息域：到店/交通问法 → 注入 {len(snippets)} 条出入口/地铁/公交资料"])
    res = answer_from_fused(req, fused, fill, "商场信息域", "faq")
    # 命中营业时间类问题时，把配置里的权威值补进去，避免模型自己算
    if res.status == "ok":
        mall = getattr(ctx, "mall", {}) or {}
        hours = mall.get("hours") or mall.get("business_hours")
        if hours and any(k in req.query for k in ("几点", "营业", "开门", "关门")):
            res.context = f"营业时间：{hours}\n" + res.context
            res.seed = f"营业时间是 {hours}。"
            res.trace.append("商场信息域：已注入配置中的营业时间")
    return res
