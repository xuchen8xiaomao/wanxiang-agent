# -*- coding: utf-8 -*-
"""北京时尚购物中心店铺数据（从「北京时尚购物中心」App 截图整理）。

编码规则（用户指定）：
    B2 → 82 开头    B1 → 81 开头
    L1 → 11 开头    L2 → 12 开头    L3 → 13 开头
    L4 → 14 开头    L5 → 15 开头    L6 → 16 开头
    （前缀 + 两位流水号）

⚠️ 这批数据来自截图识别，字段有两处需要人工确认：
    1. 业态取的是 App 上的分类（化妆品/钟表/黄金首饰…），不是招商口径
    2. 截图里没有铺位号，shop_no 留空

用法：python -m tools.load_beijing          # 生成 Excel + 打印核对表
      python -m tools.load_beijing --import # 直接进库（确认无误后再用）
"""

from __future__ import annotations

import sys
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "beijing"

# (楼层, 店铺名, 业态, 评分, 人均)
RAW = [
    # ---------------- B2 ----------------
    ("B2", "美车堂", "美容洗车", 4.2, 131),
    ("B2", "特来电充电站", "充电站/桩", None, None),
    ("B2", "逸安启超充站", "充电站/桩", None, None),
    ("B2", "保洁公司", "保洁清洗", None, None),
    ("B2", "特斯拉超级充电站", "充电站/桩", None, None),
    ("B2", "琼瑞阁珠宝", "综合珠宝首饰", None, None),
    # ---------------- B1 ----------------
    ("B1", "法国娇兰精品店 GUERLAIN", "化妆品", 4.1, 750),
    ("B1", "Le Creuset 酷彩", "厨卫洁具", None, None),
    ("B1", "东阳光鲜虫草", "杂货礼品", None, None),
    ("B1", "峨眉山有机茶", "购物", None, None),
    ("B1", "ARMANI", "化妆品", None, None),
    ("B1", "意大利德龙 DeLonghi", "家用电器", None, None),
    ("B1", "三头鹰 CARL MERTENS", "厨卫洁具", None, None),
    ("B1", "Olé精品超市", "超市便利", 4.8, 142),
    ("B1", "法国希思黎 sisley", "化妆品", 3.6, None),
    ("B1", "BOBBIBROWN", "化妆品", 3.8, 578),
    ("B1", "欧舒丹 L'OCCITANE", "化妆品", 3.3, 465),
    ("B1", "博士眼镜·President总统", "眼镜店", 4.7, 2446),
    ("B1", "周生生 Chow Sang Sang", "黄金首饰", 4.8, 6448),
    ("B1", "阿玛尼美妆 ARMANI beauty", "化妆品", 3.5, 432),
    ("B1", "潮宏基", "黄金首饰", 4.4, 3818),
    ("B1", "NARS", "化妆品", 3.4, 501),
    ("B1", "浪琴表 LONGINES", "钟表", 4.8, 16606),
    ("B1", "LANCÔME 兰蔻", "化妆品", 3.3, 589),
    ("B1", "diptyque", "化妆品", 3.6, 648),
    ("B1", "雅诗兰黛 ESTĒE LAUDER", "化妆品", 4.5, 746),
    ("B1", "Kiehl's 科颜氏", "化妆品", 3.6, 581),
    ("B1", "La Prairie", "化妆品", 3.4, None),
    ("B1", "卡西欧 G-SHOCK", "钟表", 4.8, 2518),
    ("B1", "老铺黄金", "奢侈品", 4.8, 21652),
    ("B1", "周大福 CHOW TAI FOOK", "黄金首饰", 4.1, 5392),
    ("B1", "CHANEL 香奈儿", "奢侈品", 3.8, 1299),
    ("B1", "HEFANG Jewelry 何方珠宝", "奢侈品", 4.5, 1386),
    ("B1", "TOM FORD 汤姆福特", "化妆品", 3.7, None),
    ("B1", "西西弗书店", "书店音像", 4.9, 42),
    ("B1", "HELENA RUBINSTEIN", "化妆品", 3.3, 300),
    ("B1", "redline", "综合珠宝首饰", 4.4, 6606),
    ("B1", "TUDOR 帝舵", "钟表", 4.3, None),
    ("B1", "悦润堂", "更多购物场所", 3.5, 63),
    ("B1", "BEAST 野兽派", "花店", 4.8, 535),
    ("B1", "JEMPER 君佩", "黄金首饰", 4.3, None),
    ("B1", "tea'stone", "饮品", 4.1, 55),
    ("B1", "VENCHI 闻绮", "甜品", 4.4, 70),
    ("B1", "八马茶业", "超市便利", 3.9, None),
    ("B1", "祖·玛珑 JO MALONE", "化妆品", 3.9, 813),
    ("B1", "LA MER 海蓝之谜", "化妆品", 3.4, None),
    ("B1", "Blueglass酸奶", "酸奶鲜奶", 4.0, 39),
    ("B1", "崎本的店·黑金", "面包蛋糕", 4.3, 36),
    ("B1", "多宝阁金铺", "黄金首饰", 3.9, None),
    ("B1", "奈雪的茶", "茶饮果汁", 4.3, 23),
    ("B1", "Peet's 皮爷咖啡", "咖啡", 4.4, 37),
]

PREFIX = {"B2": 82, "B1": 81, "L1": 11, "L2": 12, "L3": 13, "L4": 14, "L5": 15, "L6": 16}
FLOOR_NUM = {"B2": -2, "B1": -1, "L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5, "L6": 6}

# App 分类 → 一级分类（用于店铺分类字段）
TOP = {
    "化妆品": "时尚零售", "钟表": "时尚零售", "黄金首饰": "时尚零售",
    "奢侈品": "时尚零售", "综合珠宝首饰": "时尚零售", "眼镜店": "时尚零售",
    "厨卫洁具": "家居生活", "家用电器": "家居生活", "杂货礼品": "家居生活",
    "超市便利": "超市餐饮", "购物": "时尚零售", "更多购物场所": "时尚零售",
    "书店音像": "文化娱乐", "花店": "生活服务",
    "饮品": "餐饮美食", "甜品": "餐饮美食", "咖啡": "餐饮美食",
    "茶饮果汁": "餐饮美食", "面包蛋糕": "餐饮美食", "酸奶鲜奶": "餐饮美食",
    "美容洗车": "生活服务", "充电站/桩": "生活服务", "保洁清洗": "生活服务",
}

# 这些业态 App 上的「¥X/人」其实是客单价，不是人均，按约定留空
PRICE_DROP_CATEGORIES = {"黄金首饰", "综合珠宝首饰", "奢侈品", "钟表"}
# 兜底规则：人均超过 1000 元一律视为客单价
PRICE_DROP_THRESHOLD = 1000


def build() -> list[dict]:
    counters: dict[str, int] = {}
    rows = []
    for floor, name, cat, rating, price in RAW:
        counters[floor] = counters.get(floor, 0) + 1
        code = f"{PREFIX[floor]}{counters[floor]:02d}"
        dropped = False
        if price is not None and (cat in PRICE_DROP_CATEGORIES or price >= PRICE_DROP_THRESHOLD):
            price, dropped = None, True
        rows.append({
            "store_code": code, "name": name, "floor_txt": floor,
            "floor": FLOOR_NUM[floor], "biz_category": cat,
            "store_category": TOP.get(cat, "其他"),
            "rating": rating, "avg_price": price or 0,
            "price_dropped": dropped,
        })
    return rows


def to_excel(rows: list[dict]) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "1_店铺基础"
    headers = ["商家编码", "商家名称", "别名", "拼音", "业态分类", "楼层", "ERP商铺号",
               "店铺状态", "人均消费", "评分", "是否网红店", "开业时间", "主推商品"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="2F5597")
    for c in ws[1]:
        c.font = Font(color="FFFFFF", bold=True, size=10)
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center")
    for r in rows:
        ws.append([r["store_code"], r["name"], "", "", r["biz_category"], r["floor"],
                   "", "营业", r["avg_price"] or None, r["rating"], "否", "", ""])
    widths = [12, 30, 14, 12, 14, 8, 14, 10, 10, 8, 10, 12, 20]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "北京时尚购物中心_店铺_B1B2.xlsx"
    wb.save(out)
    return out


def main() -> None:
    rows = build()
    out = to_excel(rows)

    print(f"识别到 {len(rows)} 家门店（B2: {sum(1 for r in rows if r['floor_txt']=='B2')} / "
          f"B1: {sum(1 for r in rows if r['floor_txt']=='B1')}）")
    dropped = [r for r in rows if r["price_dropped"]]
    print(f"人均：{sum(1 for r in rows if r['avg_price'])} 家有值 / "
          f"{sum(1 for r in rows if not r['avg_price'])} 家留空"
          f"（其中 {len(dropped)} 家因珠宝/客单价被清空）")
    if dropped:
        print("  已清空：" + "、".join(r["name"] for r in dropped))
    print(f"已生成：{out}\n")

    print(f"{'编码':<7}{'名称':<28}{'业态':<12}{'评分':<7}{'人均'}")
    print("-" * 72)
    for r in rows:
        rating = f"{r['rating']}" if r["rating"] else "—"
        price = f"{r['avg_price']}" if r["avg_price"] else "—"
        print(f"{r['store_code']:<7}{r['name']:<28}{r['biz_category']:<12}{rating:<7}{price}")

    if "--import" in sys.argv:
        import subprocess
        print("\n开始导入…")
        subprocess.run([sys.executable, "-m", "tools.import_excel", str(out)], check=False)


if __name__ == "__main__":
    main()
