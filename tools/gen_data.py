# -*- coding: utf-8 -*-
"""生成模拟业务数据 → data/*.json

为什么用生成器而不是手写全量：
  1. 规模化要能调（改 N 就能造到几百家店）
  2. 三态、闭店、无描述等边界情况必须显式覆盖，手写容易漏
  3. 固定随机种子，保证每次生成结果一致，便于回归

数据是**合成的**，结构与真实 ERP/后台一致，但不代表真实商场。
接入真实数据时，只需要把这些 JSON 换成导出结果，代码不用改。

用法：python -m tools.gen_data
"""

from __future__ import annotations

import json
import random
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SEED = 42

# ---------------------------------------------------------------- 品牌池
BRANDS = {
    "餐饮": {
        "火锅": ["蜀大侠", "小龙坎", "楠火锅", "珮姐老火锅", "朱光玉"],
        "川菜": ["眉州东坡", "川味观", "巴国布衣"],
        "日料": ["将太无二", "八重洲食堂", "鮨然", "隐泉日料"],
        "粤菜": ["点都德", "陶陶居", "利苑"],
        "西餐": ["蓝蛙", "王品牛排", "Mammamia"],
        "烧烤": ["很久以前", "丰茂烤串", "炉小哥"],
        "面食": ["和府捞面", "陈香贵", "马记永"],
        "轻食": ["wagas", "新元素"],
    },
    "饮品": {
        "茶饮": ["奈雪的茶", "茶颜悦色", "霸王茶姬", "茶百道"],
        "咖啡": ["星巴克臻选", "Manner", "Seesaw", "瑞幸"],
    },
    "零售": {
        "服饰": ["优衣库", "UR", "ZARA", "太平鸟"],
        "美妆": ["丝芙兰", "屈臣氏", "林清轩"],
        "数码": ["小米之家", "华为体验店", "Apple 授权店"],
        "超市": ["永辉超市", "物美超市"],
    },
    "儿童": {
        "母婴": ["孩子王", "爱婴岛"],
        "乐园": ["亲子时光乐园", "奇乐儿童乐园"],
        "教育": ["美吉姆", "英孚少儿英语"],
    },
    "服务": {
        "美发": ["木北造型", "丝域养发"],
        "健身": ["乐刻运动", "超级猩猩"],
        "银行": ["招商银行网点"],
    },
    "娱乐": {
        "影院": ["万达影城", "CGV影城"],
        "KTV": ["温莎 KTV"],
    },
}

FEATURES = {
    "火锅": ["成都牛油锅底", "鲜切毛肚和鸭肠", "番茄锅底，酸香不辣"],
    "川菜": ["地道川味小炒", "麻辣鲜香，分量足"],
    "日料": ["每日现杀刺身", "omakase 套餐"],
    "粤菜": ["现做点心", "老火靓汤"],
    "西餐": ["现烤牛排", "手工意面"],
    "烧烤": ["现烤羊肉串", "炭火直烤"],
    "面食": ["现熬骨汤面", "手工拉面"],
    "轻食": ["低卡沙拉碗", "现榨果汁"],
    "茶饮": ["鲜果茶和软欧包", "原叶鲜奶茶"],
    "咖啡": ["手冲精品豆", "冷萃和厚乳拿铁"],
    "服饰": ["基础款服饰和联名系列", "当季新款女装"],
    "美妆": ["护肤、彩妆和皮肤测试", "国货彩妆集合"],
    "数码": ["手机与智能家居体验", "数码配件与售后维修"],
    "超市": ["生鲜、日配和进口食品", "日用百货"],
    "母婴": ["奶粉、纸尿裤和童装", "母婴用品与会员服务"],
    "乐园": ["淘气堡、蹦床和沙池", "室内游乐设施"],
    "教育": ["少儿英语课程", "早教亲子课"],
    "美发": ["剪发、烫染和头皮护理"],
    "健身": ["24 小时健身房", "团课和私教"],
    "银行": ["个人业务与对公开户"],
    "影院": ["IMAX 影厅", "杜比全景声厅"],
    "KTV": ["主题包厢和自助餐"],
}

SCENES = {
    "火锅": ["适合朋友聚会和团队聚餐", "适合 4-6 人小聚"],
    "川菜": ["适合家庭聚餐和商务宴请"],
    "日料": ["环境安静，适合商务和约会"],
    "粤菜": ["适合家庭聚餐，圆桌为主"],
    "西餐": ["适合约会和纪念日"],
    "烧烤": ["适合宵夜和啤酒小聚"],
    "面食": ["快餐为主，出餐快"],
    "轻食": ["适合一人食和轻断食"],
    "母婴": ["一站式购齐，店内可办会员"],
    "乐园": ["家长可陪同入场，周末建议预约"],
    "影院": ["提前 20 分钟取票入场"],
}

# 亲子友好描述，用来验证「适合带娃」这类语义查询
FAMILY_FRIENDLY = [
    "店内提供儿童座椅和儿童游乐区，亲子友好，带小朋友来很方便。",
    "有宝宝椅和儿童餐具，家长可以安心吃饭。",
    "设有亲子座位区，提供儿童菜单。",
]

CATEGORY_PRICE = {
    "火锅": (120, 40), "川菜": (110, 35), "日料": (220, 80), "粤菜": (160, 50),
    "西餐": (180, 60), "烧烤": (100, 30), "面食": (45, 15), "轻食": (60, 20),
    "茶饮": (30, 10), "咖啡": (45, 15), "服饰": (0, 0), "美妆": (0, 0),
    "数码": (0, 0), "超市": (0, 0), "母婴": (0, 0), "乐园": (80, 20),
    "教育": (0, 0), "美发": (0, 0), "健身": (0, 0), "银行": (0, 0),
    "影院": (60, 15), "KTV": (100, 40),
}

FLOORS = {
    "餐饮": [3, 4], "饮品": [1, 2], "零售": [1, 2], "儿童": [5],
    "服务": [6], "娱乐": [6, -1],
}

# 每个餐饮细类的具体菜品，保证同店多道菜不重复
DISHES = {
    "火锅": ["麻辣牛肉锅底", "鲜毛肚", "鸭肠", "脑花", "香菜牛肉丸", "红油抄手"],
    "川菜": ["眉州肘子", "水煮鱼", "干煸四季豆", "夫妻肺片"],
    "日料": ["三文鱼刺身", "鳗鱼饭", "天妇罗拼盘", "茶碗蒸"],
    "粤菜": ["虾饺皇", "烧鹅", "老火例汤", "流沙包"],
    "西餐": ["肋眼牛排", "奶油蘑菇意面", "凯撒沙拉", "烤鸡翅"],
    "烧烤": ["炭火羊肉串", "烤牛油", "烤茄子", "烤生蚝"],
    "面食": ["骨汤拉面", "红烧牛肉面", "葱油拌面"],
    "轻食": ["牛油果沙拉", "低温鸡胸", "羽衣甘蓝汁"],
}

DISH_NOTES = [
    "是店里点单率最高的菜之一",
    "回头客必点",
    "每天限量供应",
    "适合两人分食",
    "口味可调，下单时备注即可",
]


def build_stores() -> list[dict]:
    rng = random.Random(SEED)
    stores: list[dict] = []
    seq = 1
    for top_cat, subs in BRANDS.items():
        for sub_cat, names in subs.items():
            for name in names:
                code = f"S{seq:03d}"
                seq += 1
                low, spread = CATEGORY_PRICE.get(sub_cat, (0, 0))
                price = low + rng.randrange(0, spread + 1, 10) if low else 0
                floor = rng.choice(FLOORS[top_cat])
                stores.append(
                    {
                        "store_code": code,
                        "name": name,
                        "alias": [name.replace("店", "")] if rng.random() < 0.3 else [],
                        "biz_category": sub_cat,
                        "top_category": top_cat,
                        "floor": floor,
                        "avg_price": price,
                        "rating": round(rng.uniform(3.8, 4.9), 1),
                        "is_hot": rng.random() < 0.25,
                        # 92% 正常营业，8% 闭店（验证闭店不应被检索到）
                        "status": 0 if rng.random() < 0.08 else 1,
                    }
                )
    return stores


def build_blocks(stores: list[dict]) -> list[dict]:
    rng = random.Random(SEED + 1)
    blocks: list[dict] = []

    def status() -> str:
        r = rng.random()
        if r < 0.88:
            return "online"
        return "pending" if r < 0.95 else "offline"

    for s in stores:
        name, sub = s["name"], s["biz_category"]
        feature = rng.choice(FEATURES.get(sub, ["门店服务"]))
        scene = rng.choice(SCENES.get(sub, [""]))
        price_txt = f"人均 {s['avg_price']} 元。" if s["avg_price"] else ""
        family = rng.choice(FAMILY_FRIENDLY) if sub in ("火锅", "日料", "粤菜", "西餐") and rng.random() < 0.6 else ""

        parts = [f"「{name}」主打{feature}。"]
        if price_txt:
            parts.append(price_txt)
        if scene:
            parts.append(f"{scene}。")
        if family:
            parts.append(family)
        profile = "".join(parts)

        blocks.append(
            {
                "store_code": s["store_code"], "kind": "profile", "slot_no": 0,
                "title": "店铺介绍", "text": profile,
                "status": "online" if s["status"] == 1 else "offline",
                "source": "manual" if rng.random() < 0.6 else "crawl",
            }
        )

        # 餐饮给 1-5 套菜品，其他业态给 1 条特色
        if s["top_category"] == "餐饮":
            pool = rng.sample(DISHES.get(sub, ["招牌菜"]), k=min(len(DISHES.get(sub, ["招牌菜"])), 5))
            for i, dish in enumerate(pool, start=1):
                note = rng.choice(DISH_NOTES)
                blocks.append(
                    {
                        "store_code": s["store_code"], "kind": "dish", "slot_no": i,
                        "title": f"推荐菜品{i}",
                        "text": f"{name}的{dish}，售价 {rng.randrange(28, 168, 4)} 元，{note}。",
                        "status": status(), "source": "manual",
                    }
                )

        # 约 30% 门店有活动，且部分处于待上线 / 已下线
        if rng.random() < 0.3:
            blocks.append(
                {
                    "store_code": s["store_code"], "kind": "activity", "slot_no": 1,
                    "title": "门店活动",
                    "text": f"{name}满{rng.randrange(100, 400, 50)}减"
                            f"{rng.choice([20, 30, 50])}，每周{rng.choice(['一', '三', '五'])}可用。",
                    "status": status(), "source": "manual",
                }
            )
    return blocks


FACILITIES = [
    ("L1-母婴室", "母婴室", "一层 1 号厅靠近服务台，有尿布台、温奶器、哺乳隔间。", 1),
    ("L2-母婴室", "母婴室", "二层 2 号厅靠近电梯厅，有尿布台和哺乳隔间。", 2),
    ("L3-母婴室", "母婴室", "三层中庭西侧，靠近女卫生间。", 3),
    ("L1-寄存", "行李寄存", "一层服务台提供人工寄存，营业时间内免费，凭小票取件。", 1),
    ("L1-服务台", "服务台", "一层 1 号厅主服务台，提供问询、寄存、轮椅婴儿车租借、失物招领。", 1),
    ("L2-充电宝", "共享充电宝", "二层电梯厅有怪兽充电柜机，支持微信支付宝。", 2),
    ("L3-充电宝", "共享充电宝", "三层中庭有街电柜机。", 3),
    ("B1-停车", "停车场", "停车场在 B1-B3，入口在商场东侧，每小时 6 元，会员可享 2 小时减免。", -1),
    ("B1-电梯", "地下车库电梯", "B1-B3 每层都有直达商场的客梯，靠近 C 区。", -1),
    ("L1-无障碍", "无障碍通道", "一层西门有坡道和无障碍电梯，可直达各楼层。", 1),
    ("L4-卫生间", "卫生间", "四层餐饮区东西两侧各有一处，含无障碍隔间。", 4),
    ("L5-儿童洗手间", "儿童洗手间", "五层儿童区有矮台盆和小马桶，方便小朋友使用。", 5),
    ("L6-影城", "影院入口", "六层东侧，取票机在扶梯口，提前 20 分钟入场。", 6),
    ("L2-宠物车", "宠物推车租借", "二层服务台可租借宠物推车，押金 200 元。", 2),
]

FAQ = [
    ("parking_rule", "跨天停车怎么计费", "跨天按自然日累计计费，每天封顶 60 元。超过 24 小时连续停放会按日重新起算封顶。"),
    ("parking_rule", "停车发票怎么开", "在出口缴费屏或在北京时尚购物中心 App 的停车订单里申请电子发票，3 个工作日内开出。"),
    ("parking_rule", "临牌车能不能停", "可以，临牌车走人工通道缴费，无法使用无感支付和车牌识别。"),
    ("parking_rule", "会员停车有减免吗", "金卡及以上会员每月享 8 小时免费停车，银卡 4 小时，超出部分按标准计费。"),
    ("parking_rule", "停车包月怎么办理", "包月分为 300 元/月和 500 元/月两档，需到一层服务台办理，绑定固定车牌。"),
    ("parking_rule", "车场满位了怎么办", "满位时入口会显示提示，可前往商场西侧 200 米的地面临时停车场。"),
    ("mall_info", "商场营业时间", "商场 10:00-22:00，餐饮 10:00-22:30，超市 9:00-22:00。"),
    ("mall_info", "服务台在哪里", "一层 1 号厅主服务台，提供问询、寄存、轮椅婴儿车租借、失物招领。"),
    ("mall_info", "有充电宝吗", "一层服务台、二层电梯厅、三层中庭都设有共享充电宝柜机。"),
    ("mall_info", "有 wifi 吗", "商场提供免费 wifi，连接「YXWX-Free」，需手机号验证。"),
    ("mall_info", "能带宠物吗", "商场允许小型犬进入公共区域，需使用宠物推车或抱好，餐饮区内不可入内。"),
    ("mall_info", "商场有几个门", "共四个出入口：东门（近停车场）、西门（近地铁）、南门、北门。"),
    ("member_info", "会员等级怎么升", "累计消费满 2000 元升银卡，满 8000 元升金卡，满 30000 元升白金卡。"),
    ("member_info", "积分怎么获得", "消费每满 1 元累计 1 点时尚星，餐饮双倍积分，活动期间以活动规则为准。"),
    ("member_info", "积分会过期吗", "积分有效期为获得之日起 24 个月，过期前 30 天会通过 App 提醒。"),
    ("member_info", "会员卡可以借给别人用吗", "会员权益仅限本人使用，积分和停车减免不可转让。"),
    ("member_info", "怎么修改会员资料", "在北京时尚购物中心 App「我的-资料设置」里修改，手机号和实名信息需到服务台办理。"),
]

INTENTS = [
    ("find_dining", "B", "找餐厅", []),
    ("find_store", "B", "找店铺", []),
    ("find_facility", "B", "找设施", []),
    ("parking_fee", "A", "停车缴费查询", ["plate"]),
    ("parking_rule", "C", "停车规则", []),
    ("mall_info", "C", "商场信息", []),
    ("member_info", "C", "会员规则", []),
]

INTENT_SAMPLES = {
    "find_dining": ["有什么好吃的", "推荐个餐厅", "哪家火锅好吃", "3楼有什么吃的",
                    "适合带娃的餐厅", "想吃饭去哪层", "有没有日料", "找个能聚餐的地方",
                    "晚上吃什么好", "有推荐的面馆吗"],
    "find_store": ["在哪里", "怎么走", "这家店在几楼", "蜀大侠在哪",
                   "优衣库在哪个位置", "怎么去小米之家", "导航到星巴克", "奈雪在几层"],
    "find_facility": ["母婴室在哪", "有寄存吗", "充电宝在哪", "洗手间在哪",
                      "服务台怎么走", "停车从哪个口进", "有轮椅租吗", "无障碍电梯在哪"],
    "parking_fee": ["我的停车费多少", "查停车费", "停车多少钱", "我要缴费",
                    "我车停多久了", "交停车费", "停车费怎么付", "我的车在哪"],
    "parking_rule": ["跨天怎么计费", "停车收费规则", "发票怎么开", "临牌能停吗",
                     "会员停车免费吗", "包月怎么办", "车位满了怎么办", "停车一天封顶多少"],
    "mall_info": ["营业时间", "服务台在哪", "有wifi吗", "几点关门",
                  "能带宠物吗", "商场有几个门", "停车从哪进"],
    "member_info": ["会员怎么升级", "卡级规则", "积分怎么算", "积分会清零吗",
                    "会员卡能借人吗", "怎么改会员手机号", "白金卡有什么权益"],
}

SYNONYMS = {
    "带娃": ["亲子", "儿童", "宝宝", "小朋友", "孩子", "儿童座椅", "游乐"],
    "孩子": ["儿童", "亲子", "小朋友"],
    "火锅": ["牛油", "锅底", "毛肚", "川锅"],
    "好吃": ["招牌", "推荐", "主打", "点单率"],
    "吃饭": ["餐饮", "餐厅", "小聚", "聚餐"],
    "停车": ["停车场", "计费", "车位"],
    "母婴": ["母婴室", "哺乳", "尿布"],
    "积分": ["时尚星", "积分明细"],
    "会员": ["卡级", "银卡", "金卡", "白金"],
}


def main() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    stores = build_stores()
    blocks = build_blocks(stores)

    faq = [
        {"intent": intent, "question": q, "answer": a, "status": "online"}
        for intent, q, a in FAQ
    ]
    facilities = [
        {"code": code, "name": name, "text": text, "floor": floor, "status": "online"}
        for code, name, text, floor in FACILITIES
    ]

    out = {
        "stores.json": stores,
        "blocks.json": blocks,
        "faq.json": faq,
        "facilities.json": facilities,
        "intents.json": [
            {"code": c, "route": r, "name_cn": n, "slots": s} for c, r, n, s in INTENTS
        ],
        "intent_samples.json": INTENT_SAMPLES,
        "synonyms.json": SYNONYMS,
    }
    for filename, payload in out.items():
        path = DATA_DIR / filename
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        count = len(payload) if isinstance(payload, list) else len(payload)
        print(f"  {filename:<22} {count:>4} 条")

    print(f"\n生成完成 → {DATA_DIR}")
    print(f"  店铺 {len(stores)} 家 / 内容块 {len(blocks)} 条 / FAQ {len(faq)} 条 / "
          f"设施 {len(facilities)} 条")


if __name__ == "__main__":
    main()
