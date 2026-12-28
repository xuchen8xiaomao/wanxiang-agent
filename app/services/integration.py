# -*- coding: utf-8 -*-
"""系统对接配置：外部系统的虚拟化构建与状态看板。

真实项目里，这些系统分别接对应供应商（高德/百度室内地图、会员中台、
捷顺/ETCP 停车、微信/支付宝/银联支付）；现在统一用 app/services/ 下的
确定性模拟实现，在看板里展示「虚拟接入」状态、对接方式（进程内 / REST / MCP）
与健康自检结果。替换供应商时只需改 services/ 内部实现，本注册表与上层契约不变。
"""

from __future__ import annotations

from app.services import navigation, parking, payment, member_benefits


# ---------------------------------------------------------------- 健康自检
def _probe_navigation() -> dict:
    r = navigation.plan_route("S001", "优超市", -1)
    return {"ok": bool(r.get("ok")), "sample": f"主入口 → 优超市(B1) 约 {r.get('minutes')} 分钟"}


def _probe_member() -> dict:
    b = member_benefits.benefits_for("金卡")
    return {"ok": bool(b), "sample": f"金卡权益：{b.get('parking', '')[:22]}…"}


def _probe_parking() -> dict:
    f = parking.query_fee("辽A12345", None)
    return {"ok": bool(f.get("ok")), "sample": f"辽A12345 标准计费 应付 {f.get('payable', 0):.2f} 元"}


def _probe_payment() -> dict:
    r = payment.pay_parking("辽A12345", None)
    return {"ok": bool(r.get("ok")), "sample": f"缴费闭环：实付 {r.get('payable', 0):.2f} 元（订单 {r.get('order_no', '')}）"}


# ---------------------------------------------------------------- 系统注册表
# status：virtual=虚拟已接入 / real=真实已接入 / off=未接入
SYSTEMS: list[dict] = [
    {
        "key": "navigation", "name": "导航系统", "icon": "航", "status": "virtual",
        "module": "app/services/navigation.py",
        "skills": ["service_navigate"],
        "desc": "室内导航：从主入口或指定楼层，规划到店铺/设施的楼层动线与方向指引（确定性模拟）。",
        "rest": ["POST/GET /api/external/navigation/route"],
        "mcp": ["navigation_route"],
        "probe": _probe_navigation,
    },
    {
        "key": "member", "name": "会员系统", "icon": "会", "status": "virtual",
        "module": "app/services/member_benefits.py",
        "skills": ["member_info", "member_balance"],
        "desc": "会员中台：分卡级权益、停车减免、积分/余额口径，与停车系统联动计算减免。",
        "rest": [],
        "mcp": [],
        "probe": _probe_member,
    },
    {
        "key": "parking", "name": "停车系统", "icon": "停", "status": "virtual",
        "module": "app/services/parking.py",
        "skills": ["parking_fee", "parking_rule", "parking_reserve"],
        "desc": "停车计费：车牌哈希确定性计费、会员减免、车位预约（B1-B3 / VIP）。",
        "rest": ["GET /api/external/parking/fee"],
        "mcp": ["parking_fee"],
        "probe": _probe_parking,
    },
    {
        "key": "payment", "name": "缴费/支付系统", "icon": "缴", "status": "virtual",
        "module": "app/services/payment.py",
        "skills": ["payment_pay"],
        "desc": "停车缴费闭环：下单 → 支付 → 到账 → 退款（内存订单状态机）。",
        "rest": ["POST /api/external/payment/park", "GET /api/external/payment/orders/{no}"],
        "mcp": ["payment_pay_parking", "payment_query_order", "payment_refund"],
        "probe": _probe_payment,
    },
]


def list_systems() -> list[dict]:
    """返回系统列表 + 实时健康自检（probe 结果注入 health 字段）。"""
    out: list[dict] = []
    for s in SYSTEMS:
        d = {k: v for k, v in s.items() if k != "probe"}
        try:
            d["health"] = s["probe"]()
        except Exception as exc:  # 自检失败不让整板挂掉
            d["health"] = {"ok": False, "sample": f"自检异常：{type(exc).__name__}"}
        out.append(d)
    return out
