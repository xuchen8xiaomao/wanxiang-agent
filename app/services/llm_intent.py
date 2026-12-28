# -*- coding: utf-8 -*-
"""意图识别第二级：仅对规则+bge-m3 低置信的请求调用 LLM 判定意图。

输出受严格 JSON Schema/枚举校验：域外问题必须返回 in_domain=false，不能强行塞进商城意图。
"""
from __future__ import annotations

import json
from app.adapters.llm import capture_llm, summarize_calls
from app.core import intent as intent_engine
from app.services.output_planner import _extract_json, _clip

INTENT_DEFS: list[tuple[str, str, str]] = [
    ("find_store", "找店铺/门店与娱乐去处", "想买某类商品、找某类门店、挑礼物、改衣/维修等门店推荐；也包括找电影院/影城/看电影等休闲娱乐门店；如买花、买小家电、买衣服、给朋友挑礼物、吃完饭有电影看吗（找影院）。"),
    ("find_dining", "找餐厅/吃饭", "吃什么、餐厅/火锅/咖啡/甜品/轻食等用餐选择；如找家能慢慢聊的、适合小聚的地方。"),
    ("find_facility", "找设施/场所服务", "找卫生间/母婴室/寄存/充电宝/服务台/座位休息、东西丢失或小孩走失等场所设施与服务；如想找地方坐一下、手机快没电了。"),
    ("parking_rule", "停车规则", "停车收费政策、标准、封顶、免费时长、临牌/新能源/残疾人/军警优惠、充电、月卡、包月、能否停过夜、车位满怎么办、停车规则、发票在哪开/怎么开/开票流程等；不询问本人具体待了多久/该交多少。"),
    ("parking_fee", "停车缴费/个人费用", "查询本人车辆当前停车时长、应付/欠缴停车费、缴费、帮我算一下我的停车费、我的车在哪/找车/找我的车；如“我待了挺久了”“我马上要走”“帮我算一下我这边”“我的车在哪”。"),
    ("mall_info", "商场基础信息", "商场营业时间、地址/在什么路、客服电话、wifi、能否带宠物、出入口、会员日等通用商场信息。"),
    ("member_info", "会员规则/权益", "会员等级升降、积分累积/清零/使用、优惠券、会员日、生日礼、亲情卡/家人共用、换手机号/修改资料等会员制度；如“攒的那些会不会清掉”“等级会掉吗”。"),
    ("member_balance", "查询本人积分/余额", "查询本人当前积分余额、券还有多少、余额等个人账户数值；如“我还有多少积分/券”。"),
    ("service_reserve", "预约/订位/留货", "餐厅订位、订座、试衣/留货预约；不含停车位（车位预约是 parking_reserve）。"),
    ("parking_reserve", "车位预约", "预约停车位（普通/VIP），提交车牌与到店时间；如「帮我预约个车位」「我想订个VIP车位」「留个车位给我」。"),
    ("service_invoice", "开具发票", "帮我开发票/申请开票/开具发票的动作（需填抬头税号提交）；不是问“发票在哪开/怎么开”。"),
    ("after_sale_return", "退换货/售后退款", "退换货、退货、退款、能退吗、换货等售后流程。"),
    ("activity_coupon", "领券/活动报名", "领优惠券、抢券、报名活动等动作。"),
    ("service_navigate", "室内导航", "带我去、带我过去、指路、怎么过去、打开导航到某个具体店铺/品牌的动作请求；不是问“服务台/设施在哪/怎么走”。"),
]
_ALLOWED = {c for c, _, _ in INTENT_DEFS}

SYSTEM = (
    "你是商场智能助手的意图识别复核器。第一级规则+bge-m3 对用户问题置信不足，请你直接根据用户原话重新判断意图。\n"
    "只输出一个合法 JSON 对象，不要 Markdown 或解释。格式：\n"
    '{"in_domain": true/false, "primary": "意图code或null", "intents": ["意图code，按主次排序"], '
    '"confidence": 0.0到1.0, "reason": "不超过40字的判断依据", '
    '"need_clarify": true/false, "clarification": "需要澄清时给用户的一句具体追问；否则空字符串"}\n'
    "规则：\n"
    "1. 只允许下列意图 code，primary 必须出现在 intents 中，intents 最多3个且去重；只列用户真正表达的需求，不要加泛泛相关的近邻。\n"
    "2. 多意图判断：用户明确问了多件事时全部保留，primary 取最主要/最先明确请求的那件；顺带/顺便/另外的事项作次意图。"
    "例如“想买花，另外停一整天划算吗”→ primary=find_store，intents=[find_store,parking_rule]。"
    "重要反例：“吃完饭有电影看吗”中的“吃完饭”只是说明时间背景、表示已经吃过饭，不是让助手推荐餐厅，因此 primary=find_store，intents=[find_store]，绝不能加 find_dining；"
    "只有用户明确表达要点餐/找餐厅（如“想吃火锅”“帮我找家餐厅”）时才保留 find_dining。同理“洗完澡想喝咖啡”的“洗完澡”是背景，不是找设施需求。\n"
    "3. 区分易混意图：\n"
    "   - parking_rule 是通用停车收费政策/优惠/规则；parking_fee 是询问本人车辆当前时长/费用/缴费。"
    "“我待了挺久了/我马上要走/帮我算一下我这边”是 parking_fee；“停一整天划算吗/能停过夜吗/节假日价格一样吗/有残疾人优惠吗”是 parking_rule。\n"
    "   - member_info 是会员等级/积分规则/权益/券规则等制度；member_balance 是查本人现有积分/券余额；parking_fee 是查本人停车费。\n"
    "   - mall_info 是营业时间/地址/电话/wifi/宠物等通用信息；具体商品、门店、餐厅、设施优先归 find_store/find_dining/find_facility。\n"
    "   - find_facility 是问设施/场所的位置与服务（“服务台在哪/怎么走”“母婴室在哪”“有寄存吗”）；service_navigate 是“带我去/导航到某个具体店铺”的动作，两者不要混。\n"
    "   - service_reserve 是预约餐厅/门店（订位/订座/试衣）；parking_reserve 是预约停车位（含“车位/VIP车位/停车位”字样）。看到车位、停车位、VIP车位就归 parking_reserve，不要归 service_reserve。\n"
    "4. 容忍口语、错别字、语音识别错误和寒暄铺垫，抓真正业务诉求。能根据常见商场语境唯一判断时应直接处理，不要过度追问：如“我待了挺久了”→parking_fee，“小孩跑丢了”→find_facility紧急求助，“想吃点热乎的”→find_dining。\n"
    "5. 原句缺少关键业务对象、指代不明、或同一句话存在多个同样合理的业务含义，无法安全猜测时，need_clarify=true，并在 clarification 给一句简短、具体、可直接回答的追问（一次只问一个关键点）。例如“一年要花多少才够”可能问会员年费/等级消费门槛，也可能问停车年卡→先确认“您是想了解会员等级每年需要消费多少，还是停车年卡的费用？”；“我朋友让我帮他问问”没有说问什么→追问具体想咨询的业务；“怎么退掉”没有说退什么→追问是退商品、退订会员还是其他服务。\n"
    "6. 若需要澄清：仍按最可能理解填写 primary/intents、confidence 可以较低，供内部审计；但不能把猜测当确定答案。用户原句信息充分时 need_clarify=false、clarification 为空字符串。\n"
    "7. 完全不是商场助手业务（如讲笑话、天气、写诗、闲聊心情、写代码）必须 in_domain=false、primary=null、intents=[]、need_clarify=false，不要硬分类。\n"
    "8. confidence 反映你对 primary+intents 的整体把握；不确定时可低于0.7。\n\n意图定义：\n"
    + "\n".join(f"- {c}｜{name}：{desc}" for c, name, desc in INTENT_DEFS)
)


def _pred(code: str, conf: float):
    p = intent_engine.Prediction(code, intent_engine.ROUTE_OF.get(code, "C"), round(float(conf), 3), "llm")
    return p


async def classify(llm, text: str) -> dict:
    """调用 LLM 复核。返回 {ok,in_domain,primary,intents,confidence,reason,llm,decision}，不抛异常。"""
    if llm is None:
        return {"ok": False, "error": "no_llm", "llm": summarize_calls([])}
    from app.services.query_preprocess import compact_query
    core = compact_query(text)
    prompt = f"【用户原话（已去除寒暄与语用铺垫，保留业务子句）】\n{core}\n\n请重新判断意图并只输出 JSON。"
    raw = ""
    err = ""
    with capture_llm() as calls:
        try:
            async for delta in llm.astream(prompt=prompt, seed="", system=SYSTEM, max_tokens=500):
                raw += delta
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
    meta = summarize_calls(calls)
    if err or not raw.strip():
        return {"ok": False, "error": err or "empty", "llm": meta}
    try:
        data = _extract_json(raw)
    except Exception:
        return {"ok": False, "error": "invalid_json", "raw": _clip(raw, 300), "llm": meta}
    in_domain = data.get("in_domain")
    if in_domain is None:
        in_domain = bool(data.get("primary") in _ALLOWED)
    if not bool(in_domain):
        return {"ok": True, "in_domain": False, "primary": None, "intents": [], "confidence": 0.0,
                "need_clarify": False, "clarification": "",
                "reason": _clip(data.get("reason") or "域外问题", 160), "llm": meta, "decision": None}
    primary = str(data.get("primary") or "").strip()
    raw_intents = data.get("intents")
    if isinstance(raw_intents, str):
        raw_intents = [raw_intents]
    if not isinstance(raw_intents, (list, tuple)):
        raw_intents = []
    intents: list[str] = []
    if primary in _ALLOWED:
        intents.append(primary)
    for x in raw_intents:
        x = str(x or "").strip()
        if x in _ALLOWED and x not in intents and len(intents) < 3:
            intents.append(x)
    if primary not in _ALLOWED or not intents:
        # 信息不足以归类但模型明确提出需要澄清：这是合法结果，不应判成 JSON/枚举解析失败
        _need = bool(data.get("need_clarify"))
        _clar = _clip(str(data.get("clarification") or "").strip(), 160)
        if _need and _clar:
            return {"ok": True, "in_domain": True, "primary": primary if primary in _ALLOWED else None,
                    "intents": intents, "confidence": 0.0, "need_clarify": True, "clarification": _clar,
                    "reason": _clip(data.get("reason") or "原句信息不足，需要先确认业务对象", 160), "llm": meta, "decision": None}
        return {"ok": False, "error": "invalid_intent_codes", "raw": _clip(raw, 300), "llm": meta}
    if intents[0] != primary:
        # primary 必须在首位；模型若只把它放进列表，仍规范化为第一主意图
        intents = [primary] + [x for x in intents if x != primary]
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 0.8))))
    except Exception:
        conf = 0.8
    preds = [_pred(primary, conf)] + [_pred(c, max(0.0, conf - 0.05 * (i + 1))) for i, c in enumerate(intents[1:], 1)]
    decision = intent_engine.Decision(text=text, intents=preds, primary=preds[0], need_escalate=False,
                                      why=f"LLM兜底复核 → {primary}（置信度 {conf:.2f}）")
    clarify = bool(data.get("need_clarify"))
    question = _clip(str(data.get("clarification") or "").strip(), 160)
    if clarify and not question:
        question = "为了更准确地帮您，可以再具体说一下您想办理或咨询的事项吗？"
    return {"ok": True, "in_domain": True, "primary": primary, "intents": intents, "confidence": round(conf, 3),
            "need_clarify": clarify, "clarification": question if clarify else "",
            "reason": _clip(data.get("reason") or "", 160), "llm": meta, "decision": decision}
