# -*- coding: utf-8 -*-
"""按店铺属性模拟生成运营内容：店铺介绍（约 150 字）+ 主推商品 + 权益活动。

设计要点：
  1. 用 store_code 做随机种子 → 同一家店每次生成结果一致，可复现
  2. 按「店铺分类 + 业态」选模板和商品池，不同品类说法不同
  3. 生成的内容写进 content_block（profile / activity），
     和人工写的内容走同一张表、同一套三态

用法：
    python -m tools.gen_content --dry     # 只看样例
    python -m tools.gen_content           # 写入并重建索引
"""

from __future__ import annotations

import hashlib
import json
import random
import sys

import psycopg

from app.config import settings

# ---------------------------------------------------------------- 文案池
GOODS = {
    "奢侈品": ["经典手袋与丝巾", "高级成衣与配饰", "羊绒大衣与皮具"],
    "服装": ["当季女装与基础款", "通勤西装与衬衫", "针织与外套"],
    "服饰鞋包": ["成衣、鞋履与包袋", "潮流外套与配饰", "日常通勤穿搭"],
    "鞋靴": ["轻量跑鞋与休闲鞋", "皮质乐福鞋与短靴", "功能户外鞋"],
    "箱包": ["拉杆箱与登机箱", "通勤托特包", "轻量旅行配件"],
    "黄金首饰": ["足金手链与吊坠", "古法金饰与对戒", "投资金条"],
    "珠宝首饰": ["钻石吊坠与耳饰", "彩宝戒指", "轻奢银饰"],
    "综合珠宝首饰": ["黄金与钻石饰品", "对戒与项链", "国潮珠宝"],
    "钟表": ["机械腕表", "运动腕表", "表带与配件"],
    "化妆品": ["精华与面霜", "彩妆口红", "香水与身体护理"],
    "眼镜店": ["近视镜片与镜架", "太阳镜", "隐形眼镜"],
    "数码产品": ["旗舰手机", "无线耳机", "智能手表与平板"],
    "家用电器": ["扫地机与吸尘器", "吹风机与美容仪", "厨房小家电"],
    "内衣": ["家居服与文胸", "保暖内衣", "睡衣套装"],
    "运动户外": ["冲锋衣与羽绒", "跑鞋与速干衣", "户外装备"],
    "儿童服饰": ["童装与外套", "亲子装", "儿童鞋袜"],
    "母婴用品": ["奶粉与纸尿裤", "婴儿推车", "孕产护理"],
    "玩具": ["积木与拼装", "毛绒玩偶", "益智玩具"],
    "超市便利": ["生鲜与日配", "进口零食", "日用百货"],
    "书店音像": ["畅销图书与文创", "儿童绘本", "文具"],
    "居家日用": ["床品与毛巾", "家居收纳", "厨房用品"],
    "家饰家纺": ["餐具与茶具", "家纺四件套", "香氛蜡烛"],
    "成品家具": ["沙发与床具", "实木餐桌", "收纳柜"],
    "智能家居": ["智能灯具", "安防设备", "影音系统"],
    "办公用具": ["钢笔与笔记本", "桌面收纳", "办公礼盒"],
    "杂货礼品": ["文创礼品", "香薰与蜡烛", "生活小物"],
    "滋补品": ["燕窝与花胶", "参茸滋补", "养生茶饮"],
    "零食": ["坚果与肉脯", "进口零食", "糖果巧克力"],
    "栗子/干果": ["现炒栗子", "混合坚果", "果干"],
    "冰淇淋": ["单球冰淇淋", "冰淇淋蛋糕", "季节限定"],
    "甜品": ["奶油蛋糕", "布丁与慕斯", "现烤点心"],
    "面包蛋糕": ["欧包与吐司", "奶油蛋糕", "现烤可颂"],
    "咖啡": ["手冲单品", "拿铁与美式", "咖啡豆"],
    "茶饮果汁": ["鲜果茶", "纯茶与奶茶", "季节限定"],
    "饮品": ["鲜榨果汁", "气泡水", "季节特调"],
    "火锅": ["牛油锅底", "鲜切毛肚", "鸭肠与黄喉"],
    "四川火锅": ["牛油麻辣锅底", "鲜毛肚", "现炸酥肉"],
    "老北京火锅": ["铜锅清汤", "手切鲜羊肉", "麻酱小料"],
    "火锅自助": ["和牛畅吃", "海鲜拼盘", "寿喜锅底"],
    "川菜": ["水煮鱼", "口水鸡", "干煸四季豆"],
    "川菜馆": ["水煮鱼", "回锅肉", "麻婆豆腐"],
    "粤菜": ["烧鹅与叉烧", "老火例汤", "虾饺"],
    "粤菜馆": ["粤式点心", "烧腊拼盘", "靓汤"],
    "湘菜": ["剁椒鱼头", "小炒肉", "擂椒皮蛋"],
    "东北菜": ["锅包肉", "大拌菜", "地三鲜"],
    "日本料理": ["刺身拼盘", "寿司", "天妇罗"],
    "寿司": ["三文鱼寿司", "鳗鱼寿司", "手卷"],
    "牛排": ["M5 西冷", "厚切肉眼", "配菜薯泥"],
    "西餐": ["牛排与意面", "沙拉与浓汤", "手工甜品"],
    "海鲜": ["海胆水饺", "清蒸海鱼", "海鲜拼盘"],
    "烤鱼": ["青椒爽麻烤鱼", "豆豉烤鱼", "配菜拼盘"],
    "面馆": ["招牌牛肉面", "葱油拌面", "卤味小菜"],
    "小吃快餐": ["招牌套餐", "现做主食", "配饮"],
    "小吃": ["招牌小吃", "现做点心", "饮品"],
    "快餐简餐": ["单人套餐", "招牌主食", "小食拼盘"],
    "韩式小吃": ["石锅拌饭", "部队锅", "小菜"],
    "朝韩料理": ["烤五花", "部队锅", "石锅拌饭"],
    "越南菜": ["生牛肉粉", "春卷", "滴漏咖啡"],
    "其他中餐": ["招牌卤味", "家常小炒", "汤品"],
    "干锅/香锅": ["麻辣香锅", "干锅牛蛙", "配菜拼盘"],
    "自助餐": ["自助海鲜", "铁板烧", "甜品台"],
    "特色菜": ["招牌炖菜", "时令小炒", "手工主食"],
    "美食城": ["档口套餐", "现做面食", "地方小吃"],
    "茶馆": ["小罐茶礼盒", "现泡茶饮", "茶点"],
    "电影院": ["IMAX 影厅票", "爆米花套餐", "会员卡"],
    "美发": ["剪发造型", "烫染", "头皮护理"],
    "美甲": ["单色美甲", "猫眼甲", "手部护理"],
    "医学美容": ["光子嫩肤", "水光针", "皮肤检测"],
    "皮肤管理": ["面部深层补水", "清洁护理", "抗初老"],
    "口腔医疗机构": ["口腔检查", "洁牙", "隐形矫正"],
    "洗衣洗鞋": ["鞋包洗护", "干洗", "皮具养护"],
    "更多汽车服务": ["汽车美容", "贴膜", "保养"],
    "停车场": ["停车月卡", "充电车位", "代客泊车"],
    "美容洗车": ["精洗打蜡", "内饰清洁", "镀晶"],
    "充电站/桩": ["快充桩", "慢充桩", "充电会员"],
    "保洁清洗": ["家庭保洁", "开荒保洁", "玻璃清洗"],
    "豪华型": ["客房", "行政酒廊", "自助早餐"],
    "溜冰/滑雪场馆": ["单人畅滑票", "教练课", "护具租赁"],
    "休闲娱乐": ["亲子套票", "主题体验", "会员卡"],
    "物流快递": ["寄件服务", "包裹代收", "冷链配送"],
}

STYLE = {
    "时尚零售": ["以简约利落的剪裁为主", "偏向复古优雅的设计语言", "走街头潮流路线",
                 "主打商务通勤风格", "注重功能性与日常实穿"],
    "餐饮美食": ["环境明亮整洁，出餐节奏快", "装修偏中式雅致，适合慢吃",
                 "厨房开放式设计，能看到现做过程", "座位以卡座和小圆桌为主"],
    "生活服务": ["环境安静私密，一对一服务", "设备齐全，流程标准化",
                 "门店位于动线端头，人少不排队"],
    "娱乐休闲": ["场地宽敞，适合家庭出行", "设备较新，安全防护到位"],
    "酒店住宿": ["大堂挑高，配套会议室与宴会厅", "房型以商务与家庭房为主"],
    "其他": ["动线顺畅，进店方便"],
}

SCENE = {
    "时尚零售": ["通勤", "约会", "周末逛街", "送礼物"],
    "餐饮美食": ["朋友聚餐", "家庭聚餐", "一人食", "商务宴请"],
    "生活服务": ["周末护理", "节前打理", "日常保养"],
    "娱乐休闲": ["亲子出行", "朋友聚会", "周末放松"],
    "酒店住宿": ["商务出差", "周末小住"],
    "其他": ["日常消费"],
}

SERVICE = {
    "时尚零售": ["提供一对一试穿与搭配建议", "支持免费改衣", "可预约到店留货"],
    "餐饮美食": ["支持线上取号等位", "提供包间预订", "可备注忌口与口味"],
    "生活服务": ["支持线上预约到店", "提供首次体验咨询"],
    "娱乐休闲": ["支持线上购票", "提供团体优惠"],
    "酒店住宿": ["支持会员价预订", "提供延迟退房"],
    "其他": ["支持会员积分"],
}

ACTIVITY = [
    ("会员日双倍积分", "每月 8 日会员消费双倍积分"),
    ("满减优惠", "满 {n} 减 {m}，每周{weekday}可用"),
    ("新客首单礼", "新客首单立减 {m} 元"),
    ("工作日特惠", "周一至周五工作日享 {d} 折"),
    ("积分兑换", "时尚星积分可兑换指定礼品"),
    ("限时折扣", "指定商品 {d} 折，售完即止"),
    ("满额赠礼", "消费满 {n} 元赠指定礼品一份"),
]

# 与大类相关的补充句（避免服装店出现"吧台出品"这种串味）
EXTRA_BY_CAT = {
    "时尚零售": [
        "店内按主题分区陈列，逛起来比较轻松。",
        "采光充足，试穿与休息区域空间宽敞。",
        "当季新品到店较快，断码可调货。",
        "换季折扣期间性价比更高。",
    ],
    "餐饮美食": [
        "吧台位置能看到出品全过程。",
        "食材每日到店，招牌菜建议早一点来。",
        "出餐速度稳定，午市翻台较快。",
        "周末高峰建议提前线上取号。",
    ],
    "生活服务": [
        "技师均有品牌培训认证。",
        "可提前预约指定服务人员。",
        "门店在动线端头，等待时间较短。",
    ],
    "娱乐休闲": [
        "周末场次较满，建议提前订票。",
        "提供储物柜与休息区。",
    ],
    "酒店住宿": [
        "可开具住宿专票，支持延迟退房。",
    ],
    "超市餐饮": [
        "生鲜与日配每日补货。",
        "支持小程序下单到店自提。",
    ],
}

GENERIC_EXTRA = [
    "收银台支持微信、支付宝和商场会员码。",
    "可现场办理会员并累计时尚星积分。",
    "提供礼品包装与代寄服务。",
    "支持北京时尚购物中心 App 查看营业与排队情况。",
    "节假日客流较多，建议错峰到店。",
]

HOURS = {
    "餐饮美食": "营业时间 10:00-22:30。",
    "时尚零售": "营业时间 10:00-22:00。",
    "生活服务": "营业时间 10:00-21:30。",
    "娱乐休闲": "营业时间 10:00-22:00。",
    "超市餐饮": "营业时间 09:00-22:00。",
}

# ---------------------------------------------------------------- 菜品池
DISH_POOL = {
    "火锅": [("鲜毛肚", 68), ("鸭肠", 58), ("黄喉", 55), ("现炸酥肉", 38), ("手打虾滑", 48)],
    "四川火锅": [("牛油锅底", 68), ("鲜切牛肉", 78), ("酥肉", 36), ("苕粉", 18)],
    "老北京火锅": [("手切鲜羊肉", 88), ("铜锅清汤底", 38), ("糖蒜", 12), ("芝麻烧饼", 10)],
    "火锅自助": [("和牛畅吃套餐", 288), ("海鲜拼盘", 168), ("寿喜锅底", 48)],
    "川菜": [("水煮鱼", 88), ("口水鸡", 48), ("干煸四季豆", 32)],
    "川菜馆": [("水煮鱼", 88), ("回锅肉", 58), ("麻婆豆腐", 38)],
    "粤菜": [("烧鹅", 98), ("虾饺", 38), ("老火例汤", 48)],
    "粤菜馆": [("粤式点心拼盘", 78), ("烧腊双拼", 88), ("靓汤", 42)],
    "湘菜": [("剁椒鱼头", 98), ("小炒黄牛肉", 68), ("擂椒皮蛋", 28)],
    "东北菜": [("锅包肉", 68), ("大拌菜", 32), ("地三鲜", 36)],
    "日本料理": [("刺身拼盘", 168), ("天妇罗拼盘", 78), ("鳗鱼饭", 88)],
    "寿司": [("三文鱼寿司", 38), ("鳗鱼手卷", 32), ("玉子烧", 22)],
    "牛排": [("M5 西冷", 268), ("厚切肉眼", 328), ("黑椒牛柳意面", 78)],
    "西餐": [("肋眼牛排", 268), ("奶油蘑菇意面", 68), ("凯撒沙拉", 48)],
    "海鲜": [("海胆水饺", 88), ("清蒸多宝鱼", 158), ("蒜蓉扇贝", 68)],
    "烤鱼": [("青椒爽麻烤鱼", 128), ("豆豉烤鱼", 118), ("配菜三拼", 28)],
    "面馆": [("招牌牛肉面", 32), ("葱油拌面", 22), ("卤蛋", 5)],
    "小吃快餐": [("招牌套餐", 32), ("现做主食", 22), ("配饮", 12)],
    "小吃": [("招牌小吃", 25), ("现做点心", 18), ("饮品", 12)],
    "快餐简餐": [("单人套餐", 38), ("招牌主食", 28), ("小食拼盘", 22)],
    "韩式小吃": [("石锅拌饭", 38), ("部队锅", 78), ("小菜拼盘", 18)],
    "朝韩料理": [("烤五花肉", 78), ("部队锅", 88), ("海鲜饼", 48)],
    "越南菜": [("生牛肉粉", 48), ("越南春卷", 32), ("滴漏咖啡", 28)],
    "其他中餐": [("招牌卤味拼盘", 48), ("家常小炒", 42), ("例汤", 18)],
    "干锅/香锅": [("麻辣香锅", 78), ("干锅牛蛙", 98), ("配菜拼盘", 28)],
    "自助餐": [("自助海鲜", 288), ("铁板烧", 168), ("甜品台", 68)],
    "特色菜": [("招牌炖菜", 88), ("时令小炒", 58), ("手工主食", 28)],
    "美食城": [("档口套餐", 28), ("现做面食", 22), ("地方小吃", 18)],
    "茶馆": [("小罐茶礼盒", 198), ("现泡茶饮", 38), ("茶点拼盘", 58)],
    "咖啡": [("手冲单品", 38), ("拿铁", 32), ("可颂", 22)],
    "茶饮果汁": [("鲜果茶", 22), ("纯茶", 16), ("季节限定", 26)],
    "饮品": [("鲜榨果汁", 24), ("气泡水", 18), ("季节特调", 28)],
    "甜品": [("奶油蛋糕", 48), ("布丁", 22), ("现烤点心", 28)],
    "面包蛋糕": [("欧包", 22), ("奶油蛋糕", 88), ("现烤可颂", 18)],
    "冰淇淋": [("单球冰淇淋", 28), ("冰淇淋蛋糕", 158), ("季节限定", 32)],
    "栗子/干果": [("现炒栗子", 28), ("混合坚果", 58), ("果干", 38)],
    "零食": [("坚果礼盒", 88), ("肉脯", 48), ("进口零食", 38)],
}

DISH_NOTES = [
    "点单率最高", "回头客必点", "每日限量", "适合两人分食", "招牌推荐",
    "本地客常点", "口味可调", "现点现做",
]


def make_dishes(row: dict, rng: random.Random) -> list[dict]:
    """餐饮店铺生成 1-3 套菜品。"""
    cat = row["biz_category"]
    pool = DISH_POOL.get(cat) or DISH_POOL.get("小吃快餐")
    n = rng.randint(1, min(3, len(pool)))
    picked = rng.sample(pool, k=n)
    out = []
    for name, base_price in picked:
        price = max(5, int(base_price * rng.uniform(0.9, 1.15)))
        note = rng.choice(DISH_NOTES)
        out.append({
            "name": name,
            "price": price,
            "recommend": f"{note}，{rng.choice(['分量足', '口味地道', '出品稳定', '适合拍照'])}",
            "images": [],
            "text": f"{row['name']}的{name}，售价 {price} 元，{note}，{cat}招牌之一。",
        })
    return out

OPEN_HINT = [
    "节假日客流较多，建议错峰到店。",
    "可开具增值税专用发票。",
    "支持北京时尚购物中心 App 在线查看排队情况。",
    "商场会员停车可享减免，具体以车场为准。",
]


def _rng(code: str) -> random.Random:
    seed = int(hashlib.md5(code.encode()).hexdigest()[:8], 16)
    return random.Random(seed)


def _floor_text(floor: int) -> str:
    return f"B{abs(floor)} 层" if floor < 0 else f"{floor} 楼"


def make_profile(row: dict, rng: random.Random) -> dict:
    name, cat, big = row["name"], row["biz_category"], row["store_category"] or "其他"
    goods = rng.choice(GOODS.get(cat, GOODS.get("杂货礼品")))
    style = rng.choice(STYLE.get(big, STYLE["其他"]))
    scenes = SCENE.get(big, SCENE["其他"])
    scene = "、".join(rng.sample(scenes, k=min(2, len(scenes))))
    service = rng.choice(SERVICE.get(big, SERVICE["其他"]))
    floor = _floor_text(row["floor"])
    rating = f"评分 {row['rating']}" if row["rating"] else "新店入驻"
    price = f"人均约 {row['avg_price']} 元，" if row["avg_price"] else ""

    # 主推商品取池里的第一项，主营写整串
    main_product = goods.split("与")[0].split("、")[0]
    sell = rng.choice([
        f"{cat}里的口碑店，主打{main_product}",
        f"{main_product}是它家的招牌",
        f"以{goods}见长",
    ])

    parts = [
        f"「{name}」位于{floor}，主营{goods}。",
        f"{style}，{price}{rating}。",
        f"日常{service}，适合{scene}。",
    ]
    # 按大类补句子，凑到 140 字左右
    pool = EXTRA_BY_CAT.get(big, []) + rng.sample(GENERIC_EXTRA, k=2)
    rng.shuffle(pool)
    for sent in pool:
        if len("".join(parts)) >= 140:
            break
        parts.append(sent)
    parts.append(HOURS.get(big, "营业时间 10:00-22:00。"))

    desc = "".join(parts)
    return {
        "sell_point": sell,
        "outside_desc": desc,
        "main_products": main_product,
        "scenes": [s for s in scene.split("、")],
        "facilities": [],
        "env_images": [],
        "cuisine": cat if big == "餐饮美食" else "",
        "text": f"{name}（{cat}，{floor}）：{desc} 主推：{main_product}。",
    }


def make_activity(row: dict, rng: random.Random) -> dict:
    name, big = row["name"], row["store_category"] or "其他"
    title, tmpl = rng.choice(ACTIVITY)
    n = rng.choice([100, 200, 300, 500, 1000])
    m = rng.choice([10, 20, 30, 50, 100]) if big in ("时尚零售", "生活服务") else rng.choice([10, 20, 30])
    if big == "餐饮美食":
        n = rng.choice([50, 100, 200])
    weekday = rng.choice(["一", "三", "五"])
    d = rng.choice([7, 8, 8.5, 9])
    content = tmpl.format(n=n, m=m, weekday=weekday, d=d)
    period = rng.choice(["长期有效", "即日起至 2026-12-31", "本季度内"])
    return {
        "name": title,
        "content": content,
        "period": period,
        "text": f"{name} 权益活动：{content}（{period}）。",
    }


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT store_code, name, biz_category, store_category, floor,
                          avg_price, rating
                     FROM store WHERE project_code=%s ORDER BY store_code""",
                [cfg.project_code],
            )
            cols = [d.name for d in cur.description]
            stores = [dict(zip(cols, r)) for r in cur.fetchall()]

    rows = []
    for s in stores:
        rng = _rng(s["store_code"])
        prof = make_profile(s, rng)
        act = make_activity(s, rng)
        rows.append((s, "profile", 0, "店铺介绍", prof))
        rows.append((s, "activity", 1, "门店活动", act))
        # 餐饮店铺额外生成 1-3 套菜品（按业态判断，避免 store_category 为空时漏掉）
        if s["biz_category"] in DISH_POOL:
            for slot, dish in enumerate(make_dishes(s, rng), start=1):
                rows.append((s, "dish", slot, f"推荐菜品{slot}", dish))

    n_profile = sum(1 for r in rows if r[1] == "profile")
    n_activity = sum(1 for r in rows if r[1] == "activity")
    n_dish = sum(1 for r in rows if r[1] == "dish")
    print(f"将为 {len(stores)} 家店铺生成 {len(rows)} 条内容"
          f"（介绍 {n_profile} + 活动 {n_activity} + 菜品 {n_dish}）")
    for s, kind, _slot, _title, body in rows[:2]:
        print(f"\n{s['store_code']} {s['name']}  [{kind}]")
        print("  介绍：" + body.get("outside_desc", "")[:150])
        if "main_products" in body:
            print("  主推：" + body["main_products"])
        if "content" in body:
            print("  活动：" + body["content"] + f"（{body['period']}）")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                             title, body, status, source, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,'online','manual','simulator')
                   ON CONFLICT (project_code, store_code, kind, slot_no) DO UPDATE SET
                     title=EXCLUDED.title, body=EXCLUDED.body,
                     status=EXCLUDED.status, source=EXCLUDED.source,
                     updated_by=EXCLUDED.updated_by, updated_at=now()""",
                [
                    (cfg.project_code, s["store_code"], kind, slot, title,
                     json.dumps(body, ensure_ascii=False))
                    for s, kind, slot, title, body in rows
                ],
            )
            # 主推商品同步到 store 表（文档里它也是只读基础信息的一部分）
            cur.executemany(
                "UPDATE store SET main_products=%s WHERE project_code=%s AND store_code=%s",
                [
                    (body.get("main_products"), cfg.project_code, s["store_code"])
                    for s, kind, _sl, _ti, body in rows if kind == "profile"
                ],
            )
    print(f"\n已写入 {len(rows)} 条内容")

    from tools.reindex import rebuild

    print("重建检索块…")
    n = rebuild(quiet=True)
    print(f"完成：重建 {n} 条")


if __name__ == "__main__":
    main()
