# -*- coding: utf-8 -*-
"""高优先级安全/无障碍服务剧本。固定服务指引优先于普通商品或门店检索。"""
from __future__ import annotations

import re

_LOST_PERSON = re.compile(r"(?:孩子|小孩|小朋友|宝宝|儿子|女儿|老人|爷爷|奶奶|外婆|外公|家人|朋友|同伴).{0,6}(?:走丢|丢了|不见了|找不到|走失|跑丢|失联)|(?:走失|寻人|找人帮忙找)")
_MEDICAL = re.compile(r"晕倒|晕过去|昏倒|突然不舒服|身体很不舒服|胸口(?:疼|痛|闷)|呼吸困难|喘不上气|流血不止|受伤了|抽搐|癫痫|食物中毒|严重过敏|过敏性休克|肚子疼得厉害|要生了|流产")
_FIRE = re.compile(r"着火|起火了|冒烟|火灾|被困电梯|电梯被困|电梯不动了|困在电梯")
_ROBBERY = re.compile(r"被偷|小偷|抢包|被抢|遭骚扰|被骚扰|被人跟踪")


def emergency_script(text: str, phone: str = "商场服务台") -> dict | None:
    s = text or ""
    if _LOST_PERSON.search(s):
        return {"code": "emergency_lost_person", "step": "紧急服务：人员走失",
                "reply": (f"请先别着急，立即联系您所在楼层的服务台或现场工作人员（服务台电话 {phone}，具体以现场公示为准），说明走失者的姓名、年龄、衣着特征、最后出现的位置和时间。"
                          "工作人员可协助广播寻人并查看公共区域监控；如怀疑走失或存在人身危险，请同时拨打110报警。"
                          "在等待期间，请留一人在最后出现地点附近等候，并留意出入口。")}
    if _MEDICAL.search(s):
        return {"code": "emergency_medical", "step": "紧急服务：医疗求助",
                "reply": (f"请立即拨打120急救电话，并联系身边工作人员或服务台（服务台电话 {phone}，具体以现场公示为准）引导急救人员。"
                          "不要随意搬动伤者；如出现呼吸困难、胸痛、意识不清或严重出血，请保持电话畅通并听从120调度指导。")}
    if _FIRE.search(s):
        return {"code": "emergency_fire_elevator", "step": "紧急服务：消防/电梯困人",
                "reply": ("请保持冷静，立即使用电梯内紧急呼叫按钮或拨打119；火灾时请勿乘坐电梯，沿最近的安全出口疏散，"
                          "注意弯腰低姿、用湿毛巾捂住口鼻；如被困电梯请勿强行扒门，等待专业人员救援，并联系服务台协助。")}
    if _ROBBERY.search(s):
        return {"code": "emergency_safety", "step": "紧急服务：人身财产安全",
                "reply": (f"请优先确保自身安全，尽快前往人多明亮的区域并联系现场工作人员（服务台电话 {phone}，具体以现场公示为准）。"
                          "如财物被盗、遭遇抢劫或骚扰，请及时拨打110，并尽量记住对方特征、时间和地点；在安全前提下保留相关凭据。")}
    return None


_ACCESS = re.compile(r"腿不太方便|腿脚不方便|行动不便|坐轮椅|推着车不好上楼梯|推婴儿车.{0,8}楼梯|婴儿车.{0,8}楼梯|轮椅.{0,6}(?:怎么走|哪里|借)")


def accessibility_guidance(text: str, phone: str = "商场服务台") -> dict | None:
    if not _ACCESS.search(text or ""):
        return None
    return {"code": "facility_access_guide", "step": "无障碍服务指引",
            "reply": (f"行动不便或推婴儿车时，建议优先选择无障碍电梯和坡道，避免走楼梯或扶梯。"
                      f"如需确认离您最近的无障碍电梯位置或借用轮椅，请联系所在楼层工作人员或服务台（{phone}），可请工作人员协助引导。")}
