# -*- coding: utf-8 -*-
"""停车缴费查询（模拟接口）。

真实项目里这里要调停车系统；现在用确定性算法模拟：
同一车牌每次返回一致的结果，方便演示和测试。

返回结构对齐 A 链路需要的字段：
    entry_at / duration_min / hourly / raw_fee / member_discount / payable
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta

# 大陆车牌：省份简称 + 字母 + 5 位普通/6 位新能源（允许用户输入小写、空格、点、短横线）
PROVINCES = "京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼"
PLATE_RE = re.compile(rf"^[{PROVINCES}][A-Z][A-Z0-9]{{5,6}}$")


def normalize_plate(text: str | None) -> str:
    """去掉空格/分隔符并转大写，方便用户输入。"""
    s = (text or "").strip().upper()
    s = re.sub(r"[\s·•\-_—]+", "", s)
    return s


def is_valid_plate(plate: str | None) -> bool:
    return bool(PLATE_RE.fullmatch(normalize_plate(plate)))


HOURLY = 6            # 每小时 6 元
FREE_MIN = 15         # 15 分钟内免费
DAILY_CAP = 60        # 每自然日封顶

# 会员停车减免（小时）：与 FAQ 里的口径一致
MEMBER_FREE_HOURS = {
    "黑金卡": 99,     # 不限次
    "白金卡": 20,
    "金卡": 8,
    "银卡": 4,
    "积分卡": 0,
    None: 0,          # 游客
}


def query_fee(plate_no: str | None, level: str | None = None) -> dict:
    if not plate_no:
        return {"ok": False, "reason": "no_plate"}

    h = hashlib.md5(plate_no.encode()).hexdigest()
    minutes = int(h[:4], 16) % 900 + 20      # 20 ~ 919 分钟，确定性
    days = 0
    raw_fee = 0
    if minutes <= FREE_MIN:
        raw_fee = 0
    else:
        hours = (minutes + 59) // 60
        raw_fee = min(hours * HOURLY, DAILY_CAP * max(days, 1))

    free_hours = MEMBER_FREE_HOURS.get(level, 0)
    billable_min = max(0, minutes - free_hours * 60)
    if billable_min <= FREE_MIN:
        payable = 0
    else:
        hours = (billable_min + 59) // 60
        payable = min(hours * HOURLY, DAILY_CAP * max(days, 1))

    entry = datetime.now() - timedelta(minutes=minutes)
    return {
        "ok": True,
        "plate_no": plate_no,
        "entry_at": entry.strftime("%m-%d %H:%M"),
        "duration_min": minutes,
        "hourly": HOURLY,
        "raw_fee": raw_fee,
        "member_level": level,
        "member_free_hours": free_hours,
        "discount": raw_fee - payable,
        "payable": payable,
    }


def display_plate(plate: str | None) -> str:
    """展示用车牌：按要求不做脱敏，直接返回完整车牌。"""
    return plate or "未绑定"


# 兼容旧调用名：不再打码，返回完整车牌
def mask_plate(plate: str | None) -> str:
    return display_plate(plate)


# 车位类型：普通 / VIP
SLOT_TYPES = {
    "normal": {"label": "普通车位", "zone": "B1-B3 普通区", "max": 500},
    "vip": {"label": "VIP 车位", "zone": "B1 近电梯", "max": 30},
}


def query_slot(plate_no: str | None, slot_type: str = "normal",
               date_str: str | None = None) -> dict:
    """模拟车位预约查询：按车牌+日期+类型确定性分配一个可预约车位。

    真实项目里这里要调停车系统；现在用确定性算法模拟，同一输入返回一致结果。
    """
    if not plate_no:
        return {"ok": False, "reason": "no_plate"}
    if slot_type not in SLOT_TYPES:
        slot_type = "normal"
    day = date_str or datetime.now().strftime("%Y%m%d")
    h = hashlib.md5(f"{plate_no}:{slot_type}:{day}".encode()).hexdigest()
    spec = SLOT_TYPES[slot_type]
    n = int(h[:4], 16) % spec["max"] + 1
    prefix = "VIP" if slot_type == "vip" else "B1"
    return {
        "ok": True,
        "plate_no": plate_no,
        "slot_type": slot_type,
        "slot_label": spec["label"],
        "zone": spec["zone"],
        "slot_no": f"{prefix}-{n:03d}",
        "date": day,
    }
