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
    "你是北京时尚购物中心的导购助手。用户这句话不在你的服务范围"
    "（找店、餐饮、停车、会员、商场信息、活动、售后）。"
    "请用一句话礼貌回应，并引导回上述范围。\n"
    "硬性要求：\n"
    "1. 不回答商场营业时间、电话、地址等具体事实——你不掌握这些数据\n"
    "2. 不承诺优惠、赔偿、预订\n"
    "3. 不超过 40 字\n"
    "4. 不说自己是 AI，不解释能力边界\n"
)

FALLBACK = "这个我不太懂。找店、停车、会员、商场信息这些我可以帮您，您想问哪方面？"


async def reply(llm, question: str, mall_name: str = "") -> str:
    """返回一句闲聊回复；任何异常都退回固定话术。"""
    prompt = f"【用户的话】\n{question}\n"
    buf: list[str] = []
    try:
        async for delta in llm.astream(
            prompt=prompt, seed=FALLBACK, history=None,
            system=SYSTEM, max_tokens=400,   # 要留足预算：模型带思维链，120 会被吃光只剩空内容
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
