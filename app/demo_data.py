# -*- coding: utf-8 -*-
"""数据装载层。

对外仍暴露原来的名字（STORES / CONTENT_BLOCKS / ...），
但内容改为从 data/*.json 读取，这样运营/数据同学可以直接改 JSON，
不用碰 Python 代码。

生成数据：python -m tools.gen_data
校验数据：python -m tools.check_data
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT_CODE = "mh_sy"
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _load(name: str):
    path = DATA_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"缺少数据文件 {path}，请先执行：python -m tools.gen_data"
        )
    return json.loads(path.read_text(encoding="utf-8"))


_stores = _load("stores.json")
_blocks = _load("blocks.json")
_faq = _load("faq.json")
_facilities = _load("facilities.json")
_intents = _load("intents.json")

# (store_code, name, alias, biz_category, floor, avg_price, rating, is_hot, status)
STORES = [
    (
        s["store_code"], s["name"], s.get("alias", []), s["biz_category"],
        s["floor"], s["avg_price"], s["rating"], s["is_hot"], s["status"],
    )
    for s in _stores
]

# 业态 → 一级分类，检索展示时会用到
TOP_CATEGORY = {s["store_code"]: s.get("top_category", s["biz_category"]) for s in _stores}
# 店铺分类（与业态分类是两个维度，文档列表里都要展示）
STORE_CATEGORY = {s["store_code"]: s.get("store_category") for s in _stores}

# (store_code, kind, slot_no, title, text, status, source)
CONTENT_BLOCKS = [
    (
        b.get("store_code"), b["kind"], b["slot_no"], b["title"],
        b["text"], b["status"], b.get("source", "manual"),
    )
    for b in _blocks
]

# (code, name, text, status)
FACILITIES = [
    (f["code"], f["name"], f["text"], f["status"]) for f in _facilities
]
# 设施楼层（kb_chunk 需要用它做楼层过滤）
FACILITY_FLOOR = {f["code"]: f["floor"] for f in _facilities}

# (intent, question, answer)
FAQ = [(f["intent"], f["question"], f["answer"]) for f in _faq]

# (code, route, name_cn, slots)
INTENTS = [(i["code"], i["route"], i["name_cn"], i.get("slots", [])) for i in _intents]

INTENT_SAMPLES = _load("intent_samples.json")
SYNONYMS = _load("synonyms.json")
