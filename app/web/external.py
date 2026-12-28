# -*- coding: utf-8 -*-
"""外部服务 REST API：室内导航 + 停车缴费/支付（模拟外部系统）。

把 services/navigation.py 与 services/payment.py 以 HTTP 接口暴露，
供万象智能体或任意客户端直接调用（curl / 前端 / 第三方）。

同一批能力也通过 MCP 暴露：python -m app.mcp.server
此外本路由还提供「MCP Client 桥」：列出 / 调用已配置的外部 MCP 工具。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import navigation, parking, payment
from app.mcp import catalog, toolspec

router = APIRouter(prefix="/api/external", tags=["external"])


# ---------------------------------------------------------------- 导航
class RouteIn(BaseModel):
    target_code: str
    target_name: str = ""
    target_floor: int | None = None
    start_floor: int | None = None
    start_label: str | None = None


@router.post("/navigation/route")
def navigation_route(body: RouteIn):
    code = body.target_code.strip()
    if not code:
        raise HTTPException(400, "target_code 必填")
    route = navigation.plan_route(
        code, body.target_name or code, body.target_floor or 0,
        body.start_floor, body.start_label)
    route["text"] = navigation.render_route(route)
    return route


@router.get("/navigation/route")
def navigation_route_get(target_code: str, target_name: str = "",
                         target_floor: int | None = None,
                         start_floor: int | None = None,
                         start_label: str | None = None):
    code = target_code.strip()
    if not code:
        raise HTTPException(400, "target_code 必填")
    route = navigation.plan_route(
        code, target_name or code, target_floor or 0, start_floor, start_label)
    route["text"] = navigation.render_route(route)
    return route


# ---------------------------------------------------------------- 停车费
@router.get("/parking/fee")
def parking_fee(plate: str, member_level: str | None = None):
    plate = parking.normalize_plate(plate)
    if not parking.is_valid_plate(plate):
        raise HTTPException(400, "车牌格式不正确，请输入如 辽A12345")
    return parking.query_fee(plate, member_level)


# ---------------------------------------------------------------- 缴费/支付
class PayParkingIn(BaseModel):
    plate: str
    member_level: str | None = None


@router.post("/payment/park")
def payment_park(body: PayParkingIn):
    plate = parking.normalize_plate(body.plate)
    if not parking.is_valid_plate(plate):
        raise HTTPException(400, "车牌格式不正确，请输入如 辽A12345")
    return payment.pay_parking(plate, body.member_level)


@router.post("/payment/orders")
def payment_create(body: PayParkingIn):
    """创建一笔待支付订单（金额由后端按车牌计算）。"""
    plate = parking.normalize_plate(body.plate)
    if not parking.is_valid_plate(plate):
        raise HTTPException(400, "车牌格式不正确，请输入如 辽A12345")
    fee = parking.query_fee(plate, body.member_level)
    if not fee.get("ok"):
        return fee
    return payment.create_order(plate, fee["payable"], subject="停车费",
                                member_level=body.member_level)


@router.get("/payment/orders/{order_no}")
def payment_query(order_no: str):
    return payment.query_order(order_no)


@router.post("/payment/orders/{order_no}/pay")
def payment_pay(order_no: str, channel: str | None = None):
    return payment.pay_order(order_no, channel)


@router.post("/payment/orders/{order_no}/refund")
def payment_refund(order_no: str):
    return payment.refund_order(order_no)


# ---------------------------------------------------------------- MCP 桥（Client）
@router.get("/mcp/tools")
def mcp_tools():
    """列出已配置外部 MCP 服务（WX_MCP_SERVERS）提供的工具。"""
    return {"ok": True, "servers": catalog.configured_servers(),
            "tools": catalog.load_external_tools()}


class McpCallIn(BaseModel):
    name: str
    arguments: dict = {}


@router.post("/mcp/call")
def mcp_call(body: McpCallIn):
    """调用某个已配置外部 MCP 服务的工具。"""
    return catalog.call_external_tool(body.name, body.arguments)


# ---------------------------------------------------------------- 能力清单
@router.get("/health")
def external_health():
    return {
        "ok": True,
        "services": ["navigation", "parking", "payment"],
        "mcp_tools": [t["name"] for t in toolspec.TOOLS],
        "mcp_server": "python -m app.mcp.server",
        "configured_mcp_servers": catalog.configured_servers(),
    }


@router.get("/systems")
def systems_list():
    """系统对接配置：导航 / 会员 / 停车 / 缴费 的虚拟化构建与健康状态。"""
    from app.services import integration
    return {"ok": True, "systems": integration.list_systems()}
