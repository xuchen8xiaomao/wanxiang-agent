# -*- coding: utf-8 -*-
"""在终端里浏览数据（不用打开 JSON 文件）。

用法：
    python -m tools.show_data                 # 概览 + 店铺表
    python -m tools.show_data stores          # 全部店铺
    python -m tools.show_data blocks S001     # 指定店铺的内容块
    python -m tools.show_data faq             # 全部 FAQ
    python -m tools.show_data facilities      # 全部设施
    python -m tools.show_data intents         # 意图与例句
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def show_stores() -> None:
    rows = load("stores.json")
    print(f"{'编码':<6}{'名称':<16}{'业态':<6}{'楼层':<6}{'人均':<6}{'评分':<6}{'网红':<5}{'状态'}")
    print("-" * 72)
    for s in rows:
        state = "营业" if s["status"] == 1 else "闭店"
        print(f"{s['store_code']:<6}{s['name']:<16}{s['biz_category']:<6}"
              f"{s['floor']:<6}{s['avg_price']:<6}{s['rating']:<6}"
              f"{'是' if s['is_hot'] else '':<5}{state}")


def show_blocks(store_code: str | None) -> None:
    rows = load("blocks.json")
    if store_code:
        rows = [b for b in rows if b.get("store_code") == store_code]
    if not rows:
        print(f"没有找到 {store_code} 的内容块")
        return
    print(f"{'店铺':<7}{'类型':<9}{'序列':<5}{'状态':<9}{'来源':<8}正文")
    print("-" * 100)
    for b in rows:
        text = b["text"]
        print(f"{str(b.get('store_code')):<7}{b['kind']:<9}{b['slot_no']:<5}"
              f"{b['status']:<9}{b.get('source', ''):<8}{text[:60]}")


def show_faq() -> None:
    rows = load("faq.json")
    print(f"{'意图':<14}问题 / 答案")
    print("-" * 100)
    for f in rows:
        print(f"{f['intent']:<14}{f['question']}")
        print(f"{'':<14}  → {f['answer']}")


def show_facilities() -> None:
    rows = load("facilities.json")
    print(f"{'编码':<14}{'楼层':<6}说明")
    print("-" * 100)
    for f in rows:
        print(f"{f['code']:<14}{f['floor']:<6}{f['text']}")


def show_intents() -> None:
    intents = load("intents.json")
    samples = load("intent_samples.json")
    print(f"{'意图':<16}{'链路':<6}{'中文名':<12}例句")
    print("-" * 108)
    for i in intents:
        exs = samples.get(i["code"], [])
        print(f"{i['code']:<16}{i['route']:<6}{i['name_cn']:<12}"
              + "、".join(exs[:4]) + ("…" if len(exs) > 4 else ""))
        print(f"{'':<34}共 {len(exs)} 条例句")


def overview() -> None:
    stores = load("stores.json")
    blocks = load("blocks.json")
    print(f"数据目录：{DATA_DIR}")
    print(f"店铺 {len(stores)} 家 / 内容块 {len(blocks)} 条 / "
          f"FAQ {len(load('faq.json'))} 条 / 设施 {len(load('facilities.json'))} 个\n")
    print("用法：python -m tools.show_data [stores|blocks|faq|facilities|intents]")
    print("      python -m tools.show_data blocks S001\n")
    show_stores()


def main() -> None:
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "stores":
        show_stores()
    elif what == "blocks":
        show_blocks(sys.argv[2] if len(sys.argv) > 2 else None)
    elif what == "faq":
        show_faq()
    elif what == "facilities":
        show_facilities()
    elif what == "intents":
        show_intents()
    else:
        overview()


if __name__ == "__main__":
    main()
