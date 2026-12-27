# -*- coding: utf-8 -*-
"""⑦ 交易服务域：缴费 / 开票 / 预约 / 导航。

本域几乎全部依赖外部系统，所以大部分技能是 available=False，
用来演示「能力缺失」分支：说明边界 + 给入口，而不是道歉。
"""

from __future__ import annotations

from ._common import unavailable
from .base import DomainRequest, DomainResult, Skill, register

INVOICE = Skill(
    name="service.invoice",
    domain="service",
    description="开具停车/消费发票",
    intents=["service_invoice"],
    slots={"order_id": "订单号"},
    tools=["parking_api.invoice"],
    data=["parking_order"],
    available=False,          # 开票系统未接入
    use_llm=False,
    output="action",
    fallback="invoice_guide",
    notes=["只能给入口，不能在对话里生成发票"],
)

RESERVE = Skill(
    name="service.reserve",
    domain="service",
    description="预约：VIP 车位、餐厅订位、试衣",
    intents=["service_reserve"],
    slots={"store": "店铺", "time": "时间"},
    tools=["booking_api.create"],
    data=["store"],
    available=False,          # 预约系统未接入
    use_llm=False,
    output="action",
    fallback="contact",
)

NAVIGATE = Skill(
    name="service.navigate",
    domain="service",
    description="带我去某个店铺（唤起室内导航）",
    intents=["service_navigate"],
    slots={"store": "目标店铺"},
    tools=["navigation.plan_route"],
    data=["store"],
    available=True,           # 已接入：室内动线（模拟）
    use_llm=False,
    output="action",
    fallback="contact",
    notes=["动线为模拟；真实接入室内地图中台后替换 services/navigation.py"],
)

register([INVOICE, RESERVE, NAVIGATE])


def handle(ctx, req: DomainRequest, fused: list, fill, action=None) -> DomainResult:
    label = {"service_invoice": "开票", "service_reserve": "预约",
             "service_navigate": "室内导航"}.get(req.intent, "这项服务")
    return unavailable(
        "交易服务域",
        f"{label}需要在北京时尚购物中心 App 里操作，我这边暂时开通不了，"
        f"可以帮您转到服务台。",
        action, req.intent,
    )
