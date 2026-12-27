# -*- coding: utf-8 -*-
"""生成北京时尚购物中心规模的店铺数据（418 家）→ data/stores.json + blocks.json

说明：**这是模拟数据**，仅用于在真实体量下验证系统（分页、筛选、检索、性能）。
      真实 418 家清单到手后，用 Excel 模板导入即可覆盖，代码不用改。

用法：python -m tools.gen_beijing
"""

from __future__ import annotations

import json
import random
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SEED = 2026
TARGET = 418

# 楼层 → 业态构成（模拟典型购物中心落位）
FLOOR_PLAN = {
    -1: [("超市", 3), ("快餐", 12), ("生活服务", 10), ("饮品", 8), ("美发", 4), ("银行", 2)],
    1: [("珠宝钟表", 14), ("化妆品", 16), ("轻奢", 12), ("饮品", 10), ("数码", 6)],
    2: [("女装", 26), ("配饰", 10), ("美妆", 8), ("咖啡", 6), ("甜品", 6)],
    3: [("男装", 18), ("运动", 12), ("童装", 10), ("母婴", 6), ("教育", 6), ("书店", 4)],
    4: [("餐饮", 40), ("家居", 10), ("数码", 8), ("乐园", 4)],
    5: [("餐饮", 38), ("影院", 2), ("娱乐", 6), ("健身", 4)],
    6: [("餐饮", 30), ("健身", 6), ("美容", 8), ("KTV", 2)],
}

# 店铺名生成用的词素
ROOT = {
    "火锅": (["蜀", "渝", "川", "老", "九", "大", "牛", "鼎", "巴", "山"],
             ["大侠", "龙坎", "老灶", "火锅", "码头", "九宫格", "鲜锅", "小馆"]),
    "餐饮": (["新", "味", "食", "家", "尚", "小", "聚", "本"],
             ["厨房", "小馆", "食堂", "餐厅", "味道", "人家", "食府", "烧"]),
    "快餐": (["快", "乐", "米", "面", "香", "好"],
             ["小吃", "快餐", "便当", "米粉", "饺子馆", "粥铺"]),
    "饮品": (["茶", "鲜", "果", "沐", "一", "喜"],
             ["茶铺", "果茶", "鲜榨", "饮品", "奶茶", "柠檬茶"]),
    "咖啡": (["初", "慢", "拾", "山", "北", "半"],
             ["咖啡", "咖啡馆", "手冲", "烘焙"]),
    "甜品": (["甜", "奶", "冰", "蜜"],
             ["甜品", "蛋糕", "冰淇淋", "糖水"]),
    "女装": (["雅", "尚", "悦", "简", "素", "摩"],
             ["女装", "衣橱", "服饰", "风尚", "集合店"]),
    "男装": (["绅", "型", "睿", "极", "尚"],
             ["男装", "休闲", "服饰", "西装定制"]),
    "运动": (["动", "越", "悦", "锐"],
             ["运动", "户外", "跑步", "健身装备"]),
    "童装": (["萌", "童", "小", "乐"],
             ["童装", "童品", "kids", "童趣"]),
    "配饰": (["饰", "银", "金"],
             ["配饰", "首饰", "饰品"]),
    "珠宝钟表": (["周", "金", "瑞", "宝"],
                 ["珠宝", "钟表", "金行", "钻石"]),
    "化妆品": (["兰", "雅", "花", "悦"],
               ["化妆品", "美妆", "护肤"]),
    "轻奢": (["悦", "品", "尚"],
             ["轻奢", "精品", "皮具"]),
    "美妆": (["花", "肌", "颜"],
             ["美妆", "护肤", "彩妆"]),
    "数码": (["智", "米", "华", "果"],
             ["数码", "智能", "手机", "体验店"]),
    "超市": (["鲜", "优", "家"],
             ["超市", "生活超市", "生鲜"]),
    "家居": (["宜", "木", "家"],
             ["家居", "生活馆", "家饰"]),
    "母婴": (["妈", "宝", "萌"],
             ["母婴", "婴童", "宝宝"]),
    "乐园": (["奇", "乐", "童"],
             ["乐园", "儿童乐园", "游乐"]),
    "教育": (["学", "智", "启"],
             ["教育", "少儿英语", "早教"]),
    "书店": (["阅", "书", "知"],
             ["书店", "书房", "书院"]),
    "影院": (["星", "悦", "光"],
             ["影城", "影院", "国际影城"]),
    "娱乐": (["潮", "玩", "酷"],
             ["娱乐", "电玩城", "密室"]),
    "健身": (["力", "型", "超"],
             ["健身", "健身俱乐部", "运动馆"]),
    "美容": (["美", "颜", "焕"],
             ["美容", "养生馆", "SPA"]),
    "美发": (["剪", "艺", "型"],
             ["美发", "造型", "发型"]),
    "生活服务": (["快", "便", "净"],
                 ["洗护", "维修", "照相馆", "快递点"]),
    "银行": (["工", "建", "招"],
             ["银行", "支行"]),
    "KTV": (["唱", "乐"],
            ["KTV", "量贩KTV"]),
}

TOP = {
    "火锅": "餐饮", "餐饮": "餐饮", "快餐": "餐饮", "饮品": "饮品", "咖啡": "饮品",
    "甜品": "餐饮", "女装": "零售", "男装": "零售", "运动": "零售", "童装": "零售",
    "配饰": "零售", "珠宝钟表": "零售", "化妆品": "零售", "轻奢": "零售",
    "美妆": "零售", "数码": "零售", "超市": "零售", "家居": "零售",
    "母婴": "儿童", "乐园": "儿童", "教育": "儿童", "书店": "零售",
    "影院": "娱乐", "娱乐": "娱乐", "KTV": "娱乐",
    "健身": "服务", "美容": "服务", "美发": "服务", "生活服务": "服务",
    "银行": "服务",
}

STORE_CATEGORY = {"餐饮": "餐饮美食", "饮品": "餐饮美食", "零售": "时尚零售",
                  "儿童": "儿童亲子", "娱乐": "娱乐休闲", "服务": "生活服务"}

DESC = {
    "餐饮": ["主打{feat}，环境舒适，适合{scene}。", "以{feat}见长，出餐快，中午人比较多。"],
    "饮品": ["主推{feat}，可堂食可外带。"],
    "零售": ["经营{feat}，支持会员积分与退换货。"],
    "儿童": ["提供{feat}，家长可陪同，周末建议提前预约。"],
    "娱乐": ["{feat}，支持线上购票。"],
    "服务": ["提供{feat}，需提前预约。"],
}
FEAT = {
    "火锅": "牛油锅底和鲜切毛肚", "餐饮": "本地家常菜", "快餐": "现做小吃",
    "饮品": "鲜果茶", "咖啡": "手冲咖啡", "甜品": "现烤蛋糕",
    "女装": "当季女装与基础款", "男装": "商务休闲男装", "运动": "运动鞋服与户外装备",
    "童装": "童装与亲子穿搭", "配饰": "银饰与轻珠宝", "珠宝钟表": "黄金与钻石饰品",
    "化妆品": "国际护肤彩妆", "轻奢": "轻奢皮具与配饰", "美妆": "国货彩妆集合",
    "数码": "手机与智能家居", "超市": "生鲜与进口食品", "家居": "家居软装",
    "母婴": "奶粉纸尿裤与童装", "乐园": "淘气堡与蹦床", "教育": "少儿英语课程",
    "书店": "图书与文创", "影院": "IMAX 影厅", "娱乐": "电玩与密室",
    "KTV": "主题包厢", "健身": "团课与私教", "美容": "皮肤护理",
    "美发": "剪发烫染", "生活服务": "洗护与维修", "银行": "个人与对公业务",
}
SCENE = ["朋友聚餐", "家庭聚餐", "约会", "一人食", "商务宴请", "带娃出行"]
FAMILY = ["店内提供儿童座椅和儿童游乐区，亲子友好。",
          "有宝宝椅和儿童餐具。", "设有亲子座位区。"]


def build():
    rng = random.Random(SEED)
    used: set[str] = set()
    stores, blocks = [], []
    seq = 1

    plan = []
    for floor, items in FLOOR_PLAN.items():
        for sub, n in items:
            plan.extend([(floor, sub)] * n)

    # 按目标数量裁齐（FLOOR_PLAN 合计约 418）
    plan = plan[:TARGET]
    while len(plan) < TARGET:
        plan.append((rng.choice(list(FLOOR_PLAN)), "餐饮"))

    for floor, sub in plan:
        top = TOP.get(sub, "零售")
        pre, suf = ROOT.get(sub, (["新"], ["店"]))
        name = None
        for _ in range(200):
            cand = rng.choice(pre) + rng.choice(suf)
            # 去掉叠字/拗口的组合（如「鲜鲜榨」「茶茶铺」）
            if any(cand[i] == cand[i + 1] for i in range(len(cand) - 1)):
                continue
            if cand in used:
                continue
            name = cand
            break
        if name is None:
            # 组合用尽：用「同品牌分店」的写法，避免出现「味人家389」这种数字尾巴
            base = rng.choice(pre) + rng.choice(suf)
            k = 2
            while f"{base}（{k}店）" in used:
                k += 1
            name = f"{base}（{k}店）"
        used.add(name)

        price = 0
        if top == "餐饮":
            price = rng.choice([45, 60, 80, 100, 120, 150, 180, 220, 260])
        elif sub in ("饮品", "咖啡", "甜品"):
            price = rng.choice([25, 30, 35, 45, 60])
        elif top in ("儿童", "娱乐", "服务"):
            price = rng.choice([0, 60, 80, 120])

        code = f"S{seq:03d}"
        seq += 1
        stores.append({
            "store_code": code, "name": name,
            "alias": [name.replace("店", "")] if rng.random() < 0.25 else [],
            "biz_category": sub, "top_category": top,
            "store_category": STORE_CATEGORY.get(top, "其他"),
            "floor": floor, "avg_price": price,
            "rating": round(rng.uniform(3.7, 4.9), 1),
            "is_hot": rng.random() < 0.18,
            "status": 0 if rng.random() < 0.06 else 1,
        })

    for s in stores:
        sub, top = s["biz_category"], s["top_category"]
        feat = FEAT.get(sub, "门店服务")
        tmpl = rng.choice(DESC.get(top, ["{feat}。"]))
        text = tmpl.format(feat=feat, scene=rng.choice(SCENE))
        family = rng.choice(FAMILY) if top == "餐饮" and rng.random() < 0.5 else ""

        def st():
            # 闭店店铺的所有模块都不该在线
            if s["status"] == 0:
                return "offline"
            r = rng.random()
            return "online" if r < 0.88 else ("pending" if r < 0.95 else "offline")

        blocks.append({
            "store_code": s["store_code"], "kind": "profile", "slot_no": 0,
            "title": "店铺介绍",
            "text": f"「{s['name']}」{text}{family}",
            "status": "online" if s["status"] == 1 else "offline",
            "source": "manual" if rng.random() < 0.6 else "crawl",
        })

        if top == "餐饮":
            for i in range(1, rng.randint(1, 4) + 1):
                blocks.append({
                    "store_code": s["store_code"], "kind": "dish", "slot_no": i,
                    "title": f"推荐菜品{i}",
                    "text": f"{s['name']}的{feat.split('和')[0]}，售价 {rng.randrange(28, 168, 4)} 元，"
                            f"{rng.choice(['点单率最高', '回头客必点', '每日限量', '适合两人分食'])}。",
                    "status": st(), "source": "manual",
                })

        if rng.random() < 0.28:
            blocks.append({
                "store_code": s["store_code"], "kind": "activity", "slot_no": 1,
                "title": "门店活动",
                "text": f"{s['name']}满{rng.randrange(100, 400, 50)}减{rng.choice([20, 30, 50])}，"
                        f"每周{rng.choice(['一', '三', '五'])}可用。",
                "status": st(), "source": "manual",
            })

    return stores, blocks


def main() -> None:
    stores, blocks = build()
    (DATA_DIR / "stores.json").write_text(
        json.dumps(stores, ensure_ascii=False, indent=2), encoding="utf-8")
    (DATA_DIR / "blocks.json").write_text(
        json.dumps(blocks, ensure_ascii=False, indent=2), encoding="utf-8")

    from collections import Counter

    print(f"店铺 {len(stores)} 家 / 内容块 {len(blocks)} 条")
    print("楼层分布：" + "  ".join(
        f"{'B1' if f == -1 else str(f) + 'F'}={n}"
        for f, n in sorted(Counter(s["floor"] for s in stores).items())))
    print("业态 TOP8：" + "  ".join(
        f"{k}={v}" for k, v in Counter(s["biz_category"] for s in stores).most_common(8)))
    print(f"闭店 {sum(1 for s in stores if s['status'] == 0)} 家")


if __name__ == "__main__":
    main()
