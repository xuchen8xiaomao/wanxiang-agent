# -*- coding: utf-8 -*-
"""闲聊兜底：意图未命中、且不违规时，用一句话礼貌收尾。

为什么不让它自由发挥：
    闲聊模型最容易编造商场事实（营业时间、电话、位置），
    所以 prompt 里写死"不回答具体事实、不承诺、不超 40 字"，
    输出再过一道 guard.check_output 校验。

失败降级：模型挂了就用 FALLBACK 固定话术，不阻塞用户。
"""

from __future__ import annotations

from . import guard

SYSTEM = (
    "你是北京时尚购物中心的导购助手。用户这句话是轻松、无害的闲聊或玩笑（不在找店/餐饮/停车/会员等业务范围）。\n"
    "要求：\n"
    "1. 先自然、温暖地回应用户的话题，不要生硬拒绝：如果用户让你讲笑话/逗乐/调侃，先讲一个简短、健康、老少皆宜的笑话（2-3 句即可）；其他闲聊就友好、风趣地接一句。\n"
    "2. 回应后可用一句自然的话告诉用户你还能帮找店、吃饭、停车、会员、商场服务，但不必每次都硬转话题。\n"
    "3. 不编造商场营业时间、电话、地址等具体事实；不承诺优惠、赔偿、预订。\n"
    "4. 不说自己是 AI，不解释能力边界。\n"
    "5. 纯文本，不要 Markdown/列表；一般 40-90 字，笑话可略长；语气亲切自然。\n"
)

FALLBACK = "那我讲个短的：小问去商场买鞋，店员问“您穿多大码？”小问认真地说：“穿得下就行！”您要是想找店、吃饭或停车，我随时都能帮您。"


async def reply(llm, question: str, mall_name: str = "") -> str:
    """返回一句闲聊回复；任何异常都退回固定话术。"""
    prompt = f"【用户的话】\n{question}\n"
    buf: list[str] = []
    try:
        async for delta in llm.astream(
            prompt=prompt, seed=FALLBACK, history=None,
            system=SYSTEM, max_tokens=700,   # 要留足预算：模型带思维链，120 会被吃光只剩空内容
        ):
            buf.append(delta)
    except Exception:
        return FALLBACK

    text = "".join(buf).strip()
    if not text:
        return FALLBACK
    # 输出侧再拦一次：泄露手机号/车牌、承诺性表述
    if guard.check_output(text):
        return FALLBACK
    return text
