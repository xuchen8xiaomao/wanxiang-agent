# -*- coding: utf-8 -*-
"""表单型技能：预约 / 开票。

和普通技能的区别：
    不是"查了直接答"，而是「先问清对象 → 看这家店能不能办 → 能办给表单，不能办给路径」。

三类出口（对应 user 提的规则）：
    ① 缺关键信息（哪家店）→ 追问并给候选
    ② 有入口 → 推一个对话内表单（时间/人数）
    ③ 没入口 → 明确说"这家不支持"，给电话/到店路径，不道歉式含糊

表单提交落 service_request 表（工单），后续可接真实预约系统。
"""

from __future__ import annotations

import re

from ..data import service_repo
from .base import DomainRequest, DomainResult, Skill, register

RESERVE = Skill(
    name="service.reserve",
    domain="service",
    description="预约：餐厅订位、VIP 车位、试衣",
    intents=["service_reserve"],
    slots={"store": "店铺", "time": "时间", "pax": "人数"},
    tools=["service_repo.entry_for", "service_repo.create_request"],
    data=["store_service", "service_request"],
    available=False,          # 整体能力未接入，但支持按门店判断
    use_llm=False,
    output="form",
    fallback="contact",
    notes=["先追问门店，再判断该店是否支持在线预约",
           "支持则出表单；不支持则说明原因并给电话"],
)

INVOICE = Skill(
    name="service.invoice",
    domain="service",
    description="开具停车/消费发票",
    intents=["service_invoice"],
    slots={"title": "发票抬头", "tax_no": "税号", "email": "接收邮箱"},
    tools=["service_repo.entry_for", "service_repo.create_request"],
    data=["store_service", "service_request"],
    available=False,
    use_llm=False,
    output="form",
    fallback="invoice_guide",
    notes=["开票需要抬头与税号，表单必填", "提交后进入工单，不即时出票"],
)

register([RESERVE, INVOICE])

# 表单字段定义（前端据此渲染）
FORM_SPECS = {
    "service_reserve": [
        {"name": "time", "label": "到店时间", "type": "text", "placeholder": "如 今晚 19:00", "required": True},
        {"name": "pax", "label": "人数", "type": "number", "placeholder": "如 4", "required": True},
        {"name": "phone", "label": "联系电话", "type": "text", "placeholder": "便于商家确认", "required": False},
    ],
    "service_invoice": [
        {"name": "title", "label": "发票抬头", "type": "text", "placeholder": "公司或个人", "required": True},
        {"name": "tax_no", "label": "税号", "type": "text", "placeholder": "企业抬头必填", "required": False},
        {"name": "email", "label": "接收邮箱", "type": "text", "placeholder": "电子发票发送地址", "required": True},
    ],
    # 停车发票：需要关联车辆/停车订单，与消费发票字段不同
    "service_invoice_parking": [
        {"name": "plate", "label": "车牌号", "type": "text", "placeholder": "如 辽A12345", "required": True},
        {"name": "order_no", "label": "停车订单号", "type": "text", "placeholder": "停车缴费记录/订单号，可在缴费成功页查看", "required": False},
        {"name": "title", "label": "发票抬头", "type": "text", "placeholder": "公司或个人", "required": True},
        {"name": "tax_no", "label": "税号", "type": "text", "placeholder": "企业抬头必填", "required": False},
        {"name": "email", "label": "接收邮箱", "type": "text", "placeholder": "电子发票发送地址", "required": True},
    ],
    "activity_coupon": [
        {"name": "phone", "label": "手机号", "type": "text", "placeholder": "填写接收券码的手机号", "required": True},
    ],
    "after_sale_return": [
        {"name": "order_no", "label": "订单号", "type": "text", "placeholder": "小票或 App 订单号", "required": True},
        {"name": "reason", "label": "退换原因", "type": "text", "placeholder": "如 尺码不合适", "required": False},
    ],
}

# 意图 → (服务类型, 默认回复)
SERVICE_OF = {
    "service_reserve": "reserve",
    "service_invoice": "invoice",
    "activity_coupon": "coupon",
    "after_sale_return": "return",
    "service_navigate": "navigate",
}

INTRO = {
    "coupon": "可以领停车券的：请在下方表单填写接收券码的手机号并点提交，券码会发到您的手机上；停车券适用于本商场 B1–B3 停车场，离场前在停车缴费页面或出口收费处出示券码核销，具体有效期以券面说明为准。提交后我会告诉您领取结果。",
    "invoice": "开票需要填写发票抬头、税号（企业抬头）和接收邮箱，提交后进入开票申请流程，不会假装已开票成功。",
    "invoice_parking": "可以办停车发票的。您在停车缴费完成后，可从停车缴费成功页的「申请开票」入口在线申请，也可以带缴费凭证到一层服务台办理。需要填写车牌号、停车订单号（缴费记录）、发票抬头、税号（企业抬头）和接收邮箱；提交后进入开票申请流程，不是立即出票。请在下方补充信息，我帮您提交。",
    "reserve": "预约需要填写到店时间、人数和联系电话，提交后由门店确认。",
    "return": "退换需要订单号，填好我帮你提交给对应楼层，2 个工作日内回复。",
    "navigate": "",
}


def handle(ctx, req: DomainRequest, fused: list, fill, action=None,
           stores_hint: list | None = None) -> DomainResult:
    """stores_hint：上游已经从问题里识别出的门店（code, name）列表。"""
    service = SERVICE_OF.get(req.intent, "reserve")
    label = {"reserve": "预约", "invoice": "开票", "coupon": "领券",
             "return": "退换", "navigate": "导航"}[service]

    # ①② 需要门店的服务：预约 / 导航
    if service in ("reserve", "navigate"):
        if not stores_hint:
            cands = [c.name for c, _ in fused[:5]]
            return DomainResult(
                status="no_result",
                reply=("好的，您想" + ("预约" if service == "reserve" else "去") + "哪家？"
                       + ("比如：" + "、".join(cands) + "。" if cands else "")),
                suggestions=cands,
                trace=[f"服务域：缺门店 → 追问（候选 {len(cands)} 家）"],
            )
        code, name = stores_hint[0]
        if service == "navigate":
            # 导航：调室内动线服务，生成从主入口到该店的确定性路线
            from ..services import navigation
            try:
                info = (ctx.store.stores_by_code([code]) or {}).get(code)
                floor = getattr(info, "floor", None)
            except Exception:
                floor = None
            route = navigation.plan_route(code, name, floor or 0)
            reply = navigation.render_route(route)
            return DomainResult(
                status="ok",
                reply=reply,
                actions=[action("navigate", "唤起导航", req.intent)] if action else [],
                trace=[f"服务域：{name}（{navigation.floor_label(floor or 0)}）"
                       f"→ 生成室内动线（模拟，约 {route['minutes']} 分钟）"],
            )
        entry = service_repo.entry_for(code, service)
        if not entry or not entry.get("enabled"):
            return DomainResult(
                status="capability_missing",
                reply=(f"{name} 这家目前不支持在线{label}，"
                       f"可以直接打门店电话或到店前台办理，我帮您转服务台。"),
                actions=[action("contact", "联系服务台", req.intent)] if action else [],
                trace=[f"服务域：{name} 无在线{label}入口 → 转电话/到店"],
            )
        return _form_result(req, req.intent, name,
                            f"{name} 可以在线{label}，填好下面几项我帮您提交。")

    # ③ 不需要门店的服务：开票 / 领券 / 退换，直接给表单
    if service == "invoice":
        _q = str(req.original or req.query or "")
        if re.search(r"停车", _q):
            # 停车发票需要关联车辆与停车缴费订单，不能只给通用开票表单
            return _form_result(req, req.intent, "", INTRO["invoice_parking"],
                                fields=FORM_SPECS["service_invoice_parking"])
        return _form_result(req, req.intent, "", INTRO["invoice"])
    if service == "coupon":
        return _form_result(req, req.intent, "", INTRO["coupon"])
    return _form_result(req, req.intent, "", INTRO[service])



def _form_result(req: DomainRequest, intent: str, store_name: str, reply: str,
                 fields: list | None = None) -> DomainResult:
    fields = fields if fields is not None else FORM_SPECS.get(intent, [])
    return DomainResult(
        status="ok",
        reply=reply,
        form={"intent": intent, "store": store_name, "fields": fields},
        trace=[f"服务域：出{store_name}的{len(fields)}项表单"],
    )
