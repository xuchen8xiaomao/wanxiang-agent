# -*- coding: utf-8 -*-
"""缴费 / 支付（模拟接口）。

真实项目里这里要接支付网关（微信支付 / 支付宝 / 银联）与停车系统（捷顺 / ETCP），
现在用**内存状态机模拟**：创建订单 → 支付 → 到账 → 退款 的完整闭环，
方便演示、测试和对外暴露（REST / MCP）。

注意：
    · 订单状态存于本进程内存（_ORDERS）；REST / MCP 单独起进程时各自维护一份。
    · 金额必须由后端计算（调用 parking.query_fee），不允许大模型报数。
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime

from . import parking

# 内存订单库：order_no -> order
_ORDERS: dict[str, dict] = {}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _order_no(plate_no: str) -> str:
    """订单号：P + 车牌哈希 6 位 + 纳秒时间戳后 12 位，可读且基本唯一。"""
    h = hashlib.md5((plate_no or "").encode()).hexdigest()[:6].upper()
    return f"P{h}{time.time_ns() % 10**12:012d}"


# ---------------------------------------------------------------- 订单状态机
def create_order(plate_no: str, amount: float, subject: str = "停车费",
                 member_level: str | None = None, channel: str = "wechat",
                 order_no: str | None = None) -> dict:
    """创建一笔待支付订单。amount 必须由调用方算好（停车费走 parking.query_fee）。"""
    plate = parking.normalize_plate(plate_no)
    amt = round(float(amount or 0), 2)
    no = order_no or _order_no(plate)
    order = {
        "order_no": no,
        "plate_no": plate,
        "amount": amt,
        "subject": subject,
        "member_level": member_level,
        "channel": channel,
        "status": "created",
        "created_at": _now(),
        "paid_at": None,
        "transaction_no": None,
        "refunded_at": None,
    }
    _ORDERS[no] = order
    return dict(order)


def get_order(order_no: str) -> dict | None:
    o = _ORDERS.get(str(order_no or ""))
    return dict(o) if o else None


def query_order(order_no: str) -> dict:
    o = get_order(order_no)
    if not o:
        return {"ok": False, "reason": "not_found", "order_no": str(order_no or "")}
    return {"ok": True, **o}


def pay_order(order_no: str, channel: str | None = None) -> dict:
    """模拟支付：必然成功。返回支付结果与订单最新状态。"""
    o = _ORDERS.get(str(order_no or ""))
    if not o:
        return {"ok": False, "reason": "not_found", "order_no": str(order_no or "")}
    if o["status"] == "paid":
        return {"ok": True, "already_paid": True, **o}
    if o["status"] == "refunded":
        return {"ok": False, "reason": "refunded", **o}
    o["status"] = "paid"
    o["paid_at"] = _now()
    if channel:
        o["channel"] = channel
    o["transaction_no"] = "TX" + hashlib.md5(o["order_no"].encode()).hexdigest()[:12].upper()
    return {"ok": True, "already_paid": False, **dict(o)}


def refund_order(order_no: str) -> dict:
    """模拟退款：已支付订单可退款，退回到账状态。"""
    o = _ORDERS.get(str(order_no or ""))
    if not o:
        return {"ok": False, "reason": "not_found", "order_no": str(order_no or "")}
    if o["status"] != "paid":
        return {"ok": False, "reason": o["status"], **dict(o)}
    o["status"] = "refunded"
    o["refunded_at"] = _now()
    return {"ok": True, **dict(o)}


# ---------------------------------------------------------------- 停车缴费闭环
def pay_parking(plate_no: str, member_level: str | None = None) -> dict:
    """停车缴费一站式：查费 → 建单 → 支付 → 返回收据。

    车牌缺失 / 金额为 0 / 无此订单 等都返回明确 ok=False + reason，由调用方兜底。
    """
    if not plate_no:
        return {"ok": False, "reason": "no_plate"}
    if not parking.is_valid_plate(plate_no):
        return {"ok": False, "reason": "invalid_plate",
                "plate_no": parking.normalize_plate(plate_no)}

    fee = parking.query_fee(parking.normalize_plate(plate_no), member_level)
    if not fee.get("ok"):
        return {"ok": False, "reason": "fee_error", **fee}

    if fee["payable"] <= 0:
        return {
            "ok": True, "already_paid": True, "payable": 0.0,
            "plate_no": fee["plate_no"], "message": "当前无需缴费",
            **fee,
        }

    order = create_order(
        plate_no=fee["plate_no"], amount=fee["payable"], subject="停车费",
        member_level=member_level,
    )
    paid = pay_order(order["order_no"])
    return {
        "ok": True,
        "plate_no": fee["plate_no"],
        "raw_fee": fee["raw_fee"],
        "discount": fee["discount"],
        "payable": fee["payable"],
        "order_no": order["order_no"],
        "transaction_no": paid.get("transaction_no"),
        "paid_at": paid.get("paid_at"),
        "status": paid.get("status"),
    }
