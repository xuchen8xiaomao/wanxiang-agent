# -*- coding: utf-8 -*-
"""④ 停车域：两个技能。

    parking.fee  —— 查本人车辆停车费（A 链路，禁止用大模型算金额）
    parking.rule —— 回答停车规则（C 链路，检索 FAQ 后由大模型组织）

拆开的依据（四条里任一不同就拆）：
    链路不同 · LLM 策略不同 · 数据源不同 · 外部依赖不同

能力状态：两个都 available=True；异常处理（挪车/满位）暂未建技能，
因为工单系统未接入，路由层会走「能力缺失」分支。
"""

from __future__ import annotations

from .base import DomainRequest, DomainResult, Skill, register
from ..services import parking

# ---------------------------------------------------------------- 技能声明
FEE = Skill(
    name="parking.fee",
    domain="parking",
    description="查询用户本人车辆的停车费，支持会员等级减免",
    intents=["parking_fee"],
    slots={"plate": "车牌号，可来自会员绑定"},
    tools=["parking.query_fee"],
    data=["member.plate_no", "member.level"],
    available=True,
    use_llm=False,
    output="cards+text",
    fallback="need_plate",
    notes=["金额必须由后端计算，不允许大模型报数", "车牌按要求展示完整号码，不做脱敏"],
)

RULE = Skill(
    name="parking.rule",
    domain="parking",
    description="回答停车计费规则、发票、月卡、临牌、限高等政策性问询",
    intents=["parking_rule"],
    slots={},
    tools=[],
    data=["content_block(kind=faq)", "mall.parking_phone"],
    available=True,
    use_llm=True,
    output="text",
    fallback="fallback",
    notes=["只依据 FAQ 回答，不要编造未公示的收费标准"],
)

PARK_RESERVE = Skill(
    name="parking.reserve",
    domain="parking",
    description="预约停车位（普通 / VIP 车位），提交车牌与到店时间",
    intents=["parking_reserve"],
    slots={"plate": "车牌号", "time": "到店时间", "slot_type": "车位类型（普通/VIP）"},
    tools=["parking.query_slot", "service_repo.create_request"],
    data=["mall.parking_info", "service_request"],
    available=True,
    use_llm=False,
    output="form",
    fallback="contact",
    notes=["车位分配确定性模拟，同一车牌+日期+类型返回同一车位", "提交后落工单，由停车系统确认"],
)

register([FEE, RULE, PARK_RESERVE])


# ---------------------------------------------------------------- 执行
def handle_fee(req: DomainRequest, say, action) -> DomainResult:
    """查费：车牌优先取会话槽位，其次取会员绑定。"""
    plate = (req.slots or {}).get("plate") or (req.member or {}).get("plate_no")
    level = (req.member or {}).get("level")

    if not plate:
        return DomainResult(
            status="no_result",
            reply=say("need_plate",
                      "查停车费需要先确认一下您的车牌。点下方按钮输入车牌号，"
                      "或者登录会员账号，我就能直接帮您带出来。"),
            actions=[action("bind_plate", "绑定车牌", req.intent)],
            trace=["停车域：缺车牌 → 引导绑定/登录"],
        )

    fee = parking.query_fee(plate, level)
    shown_plate = plate          # 按用户要求：界面、卡片、轨迹均展示完整车牌
    hours, mins = divmod(fee["duration_min"], 60)

    card = {
        "name": shown_plate,
        "floor": None,
        "category": "停车",
        "avg_price": 0,
        "rating": 0.0,
        "tags": [
            f"已停 {hours} 小时 {mins} 分",
            f"会员减免 {fee['discount']:.0f} 元" if fee["discount"] else "无减免",
        ],
        "snippet": f"应付 {fee['payable']:.2f} 元",
    }

    if fee["discount"]:
        reply = (f"您的车辆（{shown_plate}）已停放 {hours} 小时 {mins} 分，"
                 f"原价 {fee['raw_fee']:.2f} 元，{level}帮您减免了 {fee['discount']:.2f} 元，"
                 f"应付 {fee['payable']:.2f} 元。")
    else:
        reply = (f"您的车辆（{shown_plate}）已停放 {hours} 小时 {mins} 分，"
                 f"应付 {fee['payable']:.2f} 元。")
    reply += "\n需要现在缴吗？回复「缴费」或点下方按钮，我帮您在线支付。"

    return DomainResult(
        status="ok",
        reply=reply,
        cards=[card],
        actions=[action("pay", "立即缴费", req.intent)],
        trace=[f"停车域：调停车接口（车牌 {shown_plate}，会员 {level or '游客'}）"],
        store_names=[f"停车 {shown_plate}"],
    )


def handle_rule(req: DomainRequest, fused: list, fill) -> DomainResult:
    """规则问答：把检索到的 FAQ 片段整理成资料，交给通用生成。"""
    snippets = [fill(c.text) for c, _ in fused[:3]] if fused else []
    if not snippets:
        return DomainResult(
            status="no_result",
            reply=fill("停车规则这块我暂时没查到，不好意思。您可以拨打停车场专线 "
                       "{{parking_phone}} 问问。"),
            trace=["停车域：规则类未检索到 FAQ"],
        )
    return DomainResult(
        status="ok",
        context="\n".join(snippets),
        seed=snippets[0],
        trace=[f"停车域：命中 {len(snippets)} 条停车规则 FAQ"],
    )


def handle_reserve(req: DomainRequest, say, action) -> DomainResult:
    """车位预约：车牌/时间/类型 → 表单，提交后分配车位落工单。"""
    reply = ("停车位可以预约。填好车牌和到店时间，提交后我帮您分配车位"
             "（VIP 车位在 B1 近电梯，普通车位在 B1-B3）。")
    return DomainResult(
        status="ok",
        reply=reply,
        form={
            "intent": req.intent,
            "store": "停车场",
            "fields": [
                {"name": "plate", "label": "车牌号", "type": "text",
                 "placeholder": "如 辽A12345", "required": True},
                {"name": "time", "label": "到店时间", "type": "text",
                 "placeholder": "如 今天 19:00", "required": True},
                {"name": "slot_type", "label": "车位类型", "type": "select",
                 "options": ["普通车位", "VIP 车位"], "placeholder": "普通车位",
                 "required": False},
            ],
        },
        trace=["停车域：车位预约 → 出表单（车牌/时间/类型）"],
    )
