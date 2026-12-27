# -*- coding: utf-8 -*-
"""数据质量校验。

在灌库之前跑一遍，把「引用断了 / 状态不一致 / 意图没样本」这类问题挡在入库之前。

用法：python -m tools.check_data
退出码 0 = 通过，1 = 有错误。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

errors: list[str] = []
warnings: list[str] = []


def load(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def main() -> int:
    stores = load("stores.json")
    blocks = load("blocks.json")
    faq = load("faq.json")
    facilities = load("facilities.json")
    intents = load("intents.json")
    samples = load("intent_samples.json")

    intent_codes = {i["code"] for i in intents}
    store_codes = {s["store_code"] for s in stores}
    closed = {s["store_code"] for s in stores if s["status"] == 0}

    # ---- 1. 主键唯一 -------------------------------------------------
    dup = [c for c, n in Counter(s["store_code"] for s in stores).items() if n > 1]
    if dup:
        errors.append(f"store_code 重复：{dup}")
    dup_name = [n for n, c in Counter(s["name"] for s in stores).items() if c > 1]
    if dup_name:
        warnings.append(f"店铺名重复（可能造成实体识别歧义）：{dup_name}")

    # ---- 2. 引用完整性 -----------------------------------------------
    orphan = {b["store_code"] for b in blocks if b.get("store_code")} - store_codes
    if orphan:
        errors.append(f"内容块引用了不存在的店铺：{sorted(orphan)}")
    bad_faq = {f["intent"] for f in faq} - intent_codes
    if bad_faq:
        errors.append(f"FAQ 引用了未定义的意图：{sorted(bad_faq)}")
    bad_sample = set(samples) - intent_codes
    if bad_sample:
        errors.append(f"意图例句挂在不存在的意图上：{sorted(bad_sample)}")

    # ---- 3. 三态与闭店一致性 -----------------------------------------
    status_cnt = Counter(b["status"] for b in blocks)
    for st in ("online", "pending", "offline"):
        if status_cnt.get(st, 0) == 0:
            warnings.append(f"没有 {st} 状态的内容块，无法验证三态过滤")

    online_of_closed = [
        b for b in blocks if b.get("store_code") in closed and b["status"] == "online"
        and b["kind"] == "profile"
    ]
    if online_of_closed:
        errors.append(f"闭店店铺仍有「已上线」的介绍：{len(online_of_closed)} 条")

    # ---- 4. 空内容 / 过短 --------------------------------------------
    empty = [b for b in blocks if not str(b.get("text", "")).strip()]
    if empty:
        errors.append(f"内容块正文为空：{len(empty)} 条")
    short = [b for b in blocks if 0 < len(str(b.get("text", ""))) < 10]
    if short:
        warnings.append(f"内容块正文短于 10 字：{len(short)} 条（检索效果会差）")

    # 生成器把列表/None 拼进文本是常见事故，这里显式拦一下
    dirty = [
        b for b in blocks
        if any(tok in b.get("text", "") for tok in ("['", "']", '["', '"]', "None", "{'"))
    ]
    if dirty:
        errors.append(f"正文里混入了程序字面量（列表/None）：{len(dirty)} 条，例：{dirty[0]['text'][:60]}")

    # 同一店铺内不应出现完全相同的正文（说明生成器复用了模板变量）
    seen: dict[tuple, str] = {}
    dup_text = 0
    for b in blocks:
        key = (b.get("store_code"), b.get("kind"), b.get("text"))
        if key in seen and b.get("store_code"):
            dup_text += 1
        seen[key] = b.get("text", "")
    if dup_text:
        warnings.append(f"同店同类内容正文完全重复：{dup_text} 条（检索会退化）")

    # ---- 5. 意图覆盖 --------------------------------------------------
    for i in intents:
        n = len(samples.get(i["code"], []))
        if n < 5:
            warnings.append(f"意图 {i['code']} 只有 {n} 条例句，向量兜底会不准")
    c_route_faq = {f["intent"] for f in faq}
    for i in intents:
        if i["route"] == "C" and i["code"] not in c_route_faq:
            warnings.append(f"C 链路意图 {i['code']} 没有对应 FAQ")

    # ---- 6. 摘要 ------------------------------------------------------
    print("=" * 60)
    print(f"店铺      {len(stores):>4} 家   （营业 {len(stores) - len(closed)} / 闭店 {len(closed)}）")
    print(f"内容块    {len(blocks):>4} 条   {dict(status_cnt)}")
    print(f"FAQ       {len(faq):>4} 条")
    print(f"设施      {len(facilities):>4} 条")
    print(f"意图      {len(intents):>4} 个   例句合计 {sum(len(v) for v in samples.values())} 条")
    print("-" * 60)
    print("按楼层：" + "  ".join(f"{f}F={n}" for f, n in sorted(Counter(s["floor"] for s in stores).items())))
    print("按业态：" + "  ".join(f"{c}={n}" for c, n in Counter(s["biz_category"] for s in stores).most_common()))
    family = sum(1 for b in blocks if any(k in b["text"] for k in ("亲子", "儿童", "宝宝", "小朋友")))
    print(f"含亲子描述的块：{family} 条（用于验证「适合带娃」这类语义查询）")

    print("-" * 60)
    if warnings:
        print(f"警告 {len(warnings)} 条：")
        for w in warnings:
            print(f"  ! {w}")
    if errors:
        print(f"错误 {len(errors)} 条：")
        for e in errors:
            print(f"  x {e}")
        print("\n校验未通过")
        return 1
    print("校验通过" + ("（有警告）" if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
