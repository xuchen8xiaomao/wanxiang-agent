# -*- coding: utf-8 -*-
"""缴费域：停车缴费支付闭环（事务链路，禁止用大模型算金额）。

    payment.pay —— 对当前车辆应缴停车费发起支付：查费 → 建单 → 支付 → 收据。

和 parking.fee（查费）的区别：
    parking.fee 只算出「应付多少」，payment.pay 才是真正「缴掉这笔钱」。
拆开是因为：数据源相同但副作用不同——支付会改订单状态，必须确定性代码执行。
"""

from __future__ import annotations

from .base import DomainRequest, DomainResult, Skill, register
from ..services import payment

PAY = Skill(
    name="payment.pay",
    domain="payment",
    description="支付停车费：对当前车辆应缴金额发起缴费并返回收据",
    intents=["payment_pay"],
    slots={"plate": "车牌号，可来自会员绑定或会话"},
    tools=["parking.query_fee", "payment.pay_parking"],
    data=["member.plate_no", "member.level"],
    available=True,
    use_llm=False,
    output="cards+text",
    fallback="need_plate",
    notes=["金额必须由后端计算，不允许大模型报数",
           "支付为模拟；真实接入支付网关后替换 services/payment.py"],
)

register([PAY])


def handle_pay(req: DomainRequest, say, action) -> DomainResult:
    """缴费：车牌优先取会话槽位，其次取会员绑定。"""
    plate = (req.slots or {}).get("plate") or (req.member or {}).get("plate_no")
    level = (req.member or {}).get("level")

    if not plate:
        return DomainResult(
            status="no_result",
            reply=say("need_plate",
                      "缴费前需要先确认一下您的车牌。点下方按钮绑定车牌，"
                      "或者登录会员账号，我就能直接帮您带出来。"),
            actions=[action("bind_plate", "绑定车牌", req.intent)],
            trace=["缴费域：缺车牌 → 引导绑定/登录"],
        )

    result = payment.pay_parking(plate, level)
    if not result.get("ok"):
        reason = result.get("reason", "unknown")
        if reason == "invalid_plate":
            return DomainResult(
                status="error",
                reply="车牌号好像格式不太对，麻烦您再核对一下，比如 辽A12345（新能源是 辽A123456）。",
                trace=[f"缴费域：车牌非法（{result.get('plate_no')}）→ 提示重输"],
            )
        return DomainResult(
            status="error",
            reply="抱歉，这次缴费没能成功，您可以稍后再试，或者到服务台人工缴费。",
            actions=[action("contact", "联系服务台", req.intent)],
            trace=[f"缴费域：支付异常（{reason}）→ 兜底"],
        )

    shown_plate = result["plate_no"]
    # 金额为 0：无需缴费，直接告知可出场
    if result.get("already_paid") and float(result.get("payable") or 0) <= 0:
        return DomainResult(
            status="ok",
            reply=f"{shown_plate} 当前没有待缴费用，可以直接出场啦，祝您逛得开心。",
            trace=["缴费域：应付 0 元 → 无需缴费"],
            store_names=[f"停车 {shown_plate}"],
        )

    card = {
        "name": shown_plate,
        "floor": None,
        "category": "停车缴费",
        "avg_price": 0,
        "rating": 0.0,
        "tags": [
            f"实付 {result['payable']:.2f} 元",
            f"减免 {result['discount']:.2f} 元" if result.get("discount") else "无减免",
            "已到账",
        ],
        "snippet": f"订单号 {result['order_no']}",
    }
    reply = (f"{shown_plate} 的停车费 {result['payable']:.2f} 元已经缴好啦"
             f"（订单号 {result['order_no']}），支付已到账，凭订单号就能直接出场，祝您一路顺利。")

    return DomainResult(
        status="ok",
        reply=reply,
        cards=[card],
        actions=[action("query_order", "查看订单", req.intent)],
        trace=[f"缴费域：{shown_plate} 支付成功，订单 {result['order_no']}，"
               f"实付 {result['payable']:.2f} 元"],
        store_names=[f"停车 {shown_plate}"],
    )
