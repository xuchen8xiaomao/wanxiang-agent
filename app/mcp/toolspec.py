# -*- coding: utf-8 -*-
"""MCP 工具定义：室内导航 + 停车缴费/支付。

工具清单与 JSON Schema 在这里统一定义，供多处复用：
    · MCP Server（app/mcp/server.py，stdio JSON-RPC）
    · REST API（app/web/external.py，同能力 HTTP 版）
    · 工具目录看板（app/agent/registry.py 展示）
"""

from __future__ import annotations

from app.services import navigation, parking, payment

TOOLS: list[dict] = [
    {
        "name": "navigation_route",
        "description": "规划从商场主入口（或指定楼层）到某家店铺/设施的室内路线，返回逐条方向指引与步行耗时。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_code": {"type": "string", "description": "目标门店编码或设施编码"},
                "target_name": {"type": "string", "description": "目标名称，用于指引文案"},
                "target_floor": {"type": "integer", "description": "目标所在楼层（B1 用 -1 表示）"},
                "start_floor": {"type": "integer", "description": "起点楼层，缺省 1F 主入口"},
                "start_label": {"type": "string", "description": "起点文字描述，缺省「商场主入口」"},
            },
            "required": ["target_code"],
        },
    },
    {
        "name": "parking_fee",
        "description": "按车牌（及会员等级）查询应缴停车费，金额由后端确定性计算。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plate": {"type": "string", "description": "车牌号，如 辽A12345"},
                "member_level": {"type": "string", "description": "会员等级（黑金卡/白金卡/金卡/银卡/积分卡），可选"},
            },
            "required": ["plate"],
        },
    },
    {
        "name": "payment_pay_parking",
        "description": "对指定车牌应缴停车费发起支付：查费 → 建单 → 支付 → 返回收据。会修改订单状态（模拟）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plate": {"type": "string", "description": "车牌号，如 辽A12345"},
                "member_level": {"type": "string", "description": "会员等级，可选"},
            },
            "required": ["plate"],
        },
    },
    {
        "name": "payment_query_order",
        "description": "按订单号查询缴费订单状态（created / paid / refunded）。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_no": {"type": "string", "description": "订单号，如 P1A2B3C4123456"},
            },
            "required": ["order_no"],
        },
    },
    {
        "name": "payment_refund",
        "description": "对已支付订单发起退款（模拟）。会修改订单状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_no": {"type": "string", "description": "订单号"},
            },
            "required": ["order_no"],
        },
    },
]


def call_tool(name: str, arguments: dict | None) -> dict:
    """执行一个 MCP 工具。返回 dict（统一含 ok 字段）；参数错误抛 ValueError。"""
    args = arguments if isinstance(arguments, dict) else {}

    if name == "navigation_route":
        code = str(args.get("target_code") or "").strip()
        if not code:
            raise ValueError("navigation_route 需要 target_code")
        name_ = str(args.get("target_name") or code).strip()
        floor = _as_int(args.get("target_floor"), "target_floor", default=0)
        start_floor = _as_int(args.get("start_floor"), "start_floor", default=None)
        route = navigation.plan_route(
            code, name_, floor, start_floor, args.get("start_label"))
        return {"ok": True, "route": route, "text": navigation.render_route(route)}

    if name == "parking_fee":
        plate = str(args.get("plate") or "").strip()
        if not plate:
            raise ValueError("parking_fee 需要 plate")
        return parking.query_fee(parking.normalize_plate(plate), args.get("member_level"))

    if name == "payment_pay_parking":
        plate = str(args.get("plate") or "").strip()
        if not plate:
            raise ValueError("payment_pay_parking 需要 plate")
        return payment.pay_parking(parking.normalize_plate(plate), args.get("member_level"))

    if name == "payment_query_order":
        order_no = str(args.get("order_no") or "").strip()
        if not order_no:
            raise ValueError("payment_query_order 需要 order_no")
        return payment.query_order(order_no)

    if name == "payment_refund":
        order_no = str(args.get("order_no") or "").strip()
        if not order_no:
            raise ValueError("payment_refund 需要 order_no")
        return payment.refund_order(order_no)

    raise ValueError(f"未知工具：{name}")


def _as_int(v, field: str, default=None):
    if v in (None, ""):
        return default
    try:
        return int(v)
    except Exception:
        raise ValueError(f"{field} 必须是整数")
