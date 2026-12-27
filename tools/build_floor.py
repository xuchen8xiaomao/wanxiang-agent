# -*- coding: utf-8 -*-
"""处理一楼层的数据：切图 → 编号 → 写库。

用法：
    python -m tools.build_floor L1              # 切图 + 入库
    python -m tools.build_floor L1 --dry        # 只切图不入库

输入：data/beijing/raw_<楼层>.json
      截图放在 <项目根目录>\\店铺信息-大众点评\\<shot>.jpg
输出：<项目根目录>\\店铺图片\\<编码>-<名称>.jpg
      store 表新增/更新记录（含 logo_image）
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from PIL import Image

from tools.extract_images import CX0, THUMB_H, find_bands
from tools.link_images import safe

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "店铺信息-大众点评"
IMGS = ROOT / "店铺图片"
RAW = ROOT / "data" / "beijing"

PREFIX = {"B2": 82, "B1": 81, "L1": 11, "L2": 12, "L3": 13, "L4": 14, "L5": 15, "L6": 16}
FLOOR_NUM = {"B2": -2, "B1": -1, "L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5, "L6": 6}

# 客单价的业态（App 上的 ¥X/人 其实是客单价，按约定留空）
PRICE_DROP_CATEGORIES = {"黄金首饰", "综合珠宝首饰", "奢侈品", "钟表"}
PRICE_DROP_THRESHOLD = 1000

TOP = {
    "奢侈品": "时尚零售", "服装": "时尚零售", "服饰鞋包": "时尚零售", "箱包": "时尚零售",
    "鞋靴": "时尚零售", "黄金首饰": "时尚零售", "珠宝首饰": "时尚零售",
    "综合珠宝首饰": "时尚零售", "钟表": "时尚零售", "化妆品": "时尚零售",
    "数码产品": "时尚零售", "购物": "时尚零售", "超市便利": "超市餐饮",
    "眼镜店": "时尚零售",
    "配饰": "时尚零售", "内衣": "时尚零售", "运动户外": "时尚零售",
    "西服定制": "时尚零售", "翡翠玉石": "时尚零售",
    "儿童服饰": "时尚零售", "杂货礼品": "时尚零售",
    "咖啡": "餐饮美食", "零食": "餐饮美食", "豪华型": "酒店住宿",
    "西餐": "餐饮美食", "特色菜": "餐饮美食",
    "日本料理": "餐饮美食", "东北菜": "餐饮美食", "四川火锅": "餐饮美食",
    "川菜馆": "餐饮美食", "湘菜": "餐饮美食", "火锅自助": "餐饮美食",
    "茶饮果汁": "餐饮美食", "美食": "餐饮美食",
    "自助餐": "餐饮美食", "冰淇淋": "餐饮美食", "海鲜": "餐饮美食",
    "滋补品": "时尚零售", "玩具": "时尚零售", "家用电器": "时尚零售",
    "办公用具": "时尚零售", "更多购物场所": "时尚零售",
    "居家日用": "时尚零售", "古玩字画": "时尚零售",
    "家饰家纺": "时尚零售", "母婴用品": "时尚零售",
    "亲子购物": "时尚零售", "成品家具": "时尚零售",
    "栗子/干果": "餐饮美食", "寿司": "餐饮美食", "越南菜": "餐饮美食",
    "小吃快餐": "餐饮美食", "面馆": "餐饮美食", "其他中餐": "餐饮美食",
    "甜品": "餐饮美食", "茶馆": "餐饮美食", "韩式小吃": "餐饮美食",
    "日式简餐/快餐": "餐饮美食", "干锅/香锅": "餐饮美食",
    "快餐简餐": "餐饮美食", "小吃": "餐饮美食",
    "老北京火锅": "餐饮美食", "烤鱼": "餐饮美食", "粤菜馆": "餐饮美食",
    "牛排": "餐饮美食", "朝韩料理": "餐饮美食", "美食城": "餐饮美食",
    "钟表维修": "生活服务", "物流快递": "生活服务",
    "美发": "生活服务", "医学美容": "生活服务", "停车场": "生活服务",
    "洗衣洗鞋": "生活服务", "更多汽车服务": "生活服务",
    "智能家居": "生活服务",
    "口腔医疗机构": "生活服务", "美甲": "生活服务", "皮肤管理": "生活服务",
    "休闲娱乐": "娱乐休闲", "溜冰/滑雪场馆": "娱乐休闲", "电影院": "娱乐休闲",
}


def crop_floor(floor: str, rows: list[dict]) -> list[dict]:
    """按截图顺序切图，并分配编码。"""
    prefix = PREFIX[floor]
    seq = 0
    by_shot: dict[str, list[dict]] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], []).append(r)

    out = []
    for shot, group in by_shot.items():
        p = SHOTS / f"{shot}.jpg"
        if not p.exists():
            print(f"  ! 缺截图 {p.name}，跳过 {len(group)} 家")
            continue
        img = Image.open(p)
        # 少数是局部截图（没有页头），从 y=0 开始找
        min_top = 0 if any(r.get("min_top") == 0 for r in group) else 420
        bands = find_bands(img, len(group), min_top=min_top)
        if len(bands) != len(group):
            print(f"  ! {shot}: 切出 {len(bands)} 块，预期 {len(group)}，跳过")
            continue
        for (y0, _y1), r in zip(bands, group):
            seq += 1
            code = f"{prefix}{seq:02d}"
            crop = img.crop((CX0, y0, CX0 + THUMB_H, y0 + THUMB_H)).convert("RGB")
            if crop.size != (THUMB_H, THUMB_H):
                canvas = Image.new("RGB", (THUMB_H, THUMB_H), "white")
                canvas.paste(crop, (0, 0))
                crop = canvas
            fname = f"{code}-{safe(r['name'])}.jpg"
            crop.save(IMGS / fname, quality=92)
            out.append({**r, "store_code": code, "logo_image": fname,
                        "floor_num": FLOOR_NUM[floor]})
            print(f"  {code}  {r['name']:<28} ← {shot} y={y0}")
    return out


def to_db(items: list[dict]) -> None:
    import psycopg

    from app.config import settings

    payload = []
    for r in items:
        price = r.get("price")
        if price is not None and (r["cat"] in PRICE_DROP_CATEGORIES or price >= PRICE_DROP_THRESHOLD):
            price = None
        payload.append((
            settings.project_code, r["store_code"], r["name"], r["cat"],
            TOP.get(r["cat"], "其他"), r["floor_num"],
            price or 0, r.get("rating"), r["logo_image"],
        ))

    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO store(project_code, store_code, name, alias, biz_category,
                                     store_category, floor, status, avg_price, rating,
                                     is_hot, logo_image)
                   VALUES (%s,%s,%s,ARRAY[]::text[],%s,%s,%s,1,%s,%s,false,%s)
                   ON CONFLICT (project_code, store_code) DO UPDATE SET
                     name=EXCLUDED.name, biz_category=EXCLUDED.biz_category,
                     store_category=EXCLUDED.store_category, floor=EXCLUDED.floor,
                     avg_price=EXCLUDED.avg_price, rating=EXCLUDED.rating,
                     logo_image=EXCLUDED.logo_image""",
                payload,
            )
    print(f"\n已写入数据库：{len(payload)} 家")


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python -m tools.build_floor L1 [--dry]")
        return
    floor = sys.argv[1]
    path = RAW / f"raw_{floor}.json"
    if not path.exists():
        print(f"缺数据文件：{path}")
        return
    rows = json.loads(path.read_text(encoding="utf-8"))
    IMGS.mkdir(exist_ok=True)

    print(f"{floor}：{len(rows)} 家，开始切图")
    items = crop_floor(floor, rows)
    print(f"\n共切图 {len(items)} 张 → {IMGS}")

    if "--dry" in sys.argv:
        print("（--dry，未入库）")
        return
    to_db(items)


if __name__ == "__main__":
    main()
