# -*- coding: utf-8 -*-
"""整理分类口径：业态（概括）与一级分类（细分）。

背景：
    库里两个字段的含义之前是反的——
      store.biz_category   存的是「服装 / 四川火锅 / 化妆品」这类细分（90 个值）
      store.store_category 存的是「时尚零售 / 餐饮美食」这类概括（8 个值，且有 51 个空）

按业务口径应该：
      业态     = 高度概括（时尚零售 / 餐饮美食 / 生活服务 / 娱乐休闲 / 超市餐饮 / 酒店住宿）
      一级分类 = 相对细分（服装 / 化妆品 / 四川火锅 …）

这个脚本做两件事：
    1. 用细分值反推补齐 store_category 的 51 个空值
    2. 把脏值归一（如 "火锅" → "餐饮美食"）

显示层的字段映射在 app/kbreg.py 里调整（业态列指向 store_category）。

用法：
    python -m tools.fix_category --dry
    python -m tools.fix_category
"""

from __future__ import annotations

import sys

import psycopg

from app.config import settings

# 细分业态 → 概括业态
FINE_TO_COARSE: dict[str, str] = {
    # 时尚零售
    "服装": "时尚零售", "服饰鞋包": "时尚零售", "鞋靴": "时尚零售", "箱包": "时尚零售",
    "奢侈品": "时尚零售", "内衣": "时尚零售", "运动户外": "时尚零售", "配饰": "时尚零售",
    "化妆品": "时尚零售", "眼镜店": "时尚零售", "钟表": "时尚零售", "钟表维修": "时尚零售",
    "黄金首饰": "时尚零售", "珠宝首饰": "时尚零售", "综合珠宝首饰": "时尚零售",
    "翡翠玉石": "时尚零售", "古玩字画": "时尚零售", "购物": "时尚零售",
    "更多购物场所": "时尚零售", "西服定制": "时尚零售",
    "数码产品": "时尚零售", "家用电器": "时尚零售", "智能家居": "时尚零售",
    # 餐饮美食
    "咖啡": "餐饮美食", "茶饮果汁": "餐饮美食", "饮品": "餐饮美食", "甜品": "餐饮美食",
    "面包蛋糕": "餐饮美食", "冰淇淋": "餐饮美食", "酸奶鲜奶": "餐饮美食",
    "小吃快餐": "餐饮美食", "小吃": "餐饮美食", "快餐简餐": "餐饮美食",
    "日式简餐/快餐": "餐饮美食", "韩式小吃": "餐饮美食", "面馆": "餐饮美食",
    "日本料理": "餐饮美食", "寿司": "餐饮美食", "西餐": "餐饮美食", "牛排": "餐饮美食",
    "火锅": "餐饮美食", "四川火锅": "餐饮美食", "老北京火锅": "餐饮美食",
    "火锅自助": "餐饮美食", "川菜馆": "餐饮美食", "湘菜": "餐饮美食",
    "粤菜馆": "餐饮美食", "东北菜": "餐饮美食", "越南菜": "餐饮美食",
    "朝韩料理": "餐饮美食", "其他中餐": "餐饮美食", "特色菜": "餐饮美食",
    "烤鱼": "餐饮美食", "干锅/香锅": "餐饮美食", "海鲜": "餐饮美食",
    "自助餐": "餐饮美食", "美食城": "餐饮美食", "茶馆": "餐饮美食",
    "餐饮": "餐饮美食", "美食": "餐饮美食",
    # 超市餐饮
    "超市便利": "超市餐饮", "零食": "超市餐饮", "栗子/干果": "超市餐饮",
    "滋补品": "超市餐饮", "杂货礼品": "超市餐饮", "居家日用": "超市餐饮",
    "花店": "超市餐饮",
    # 生活服务
    "美发": "生活服务", "美甲": "生活服务", "医学美容": "生活服务",
    "皮肤管理": "生活服务", "口腔医疗机构": "生活服务", "洗衣洗鞋": "生活服务",
    "更多汽车服务": "生活服务", "美容洗车": "生活服务", "保洁清洗": "生活服务",
    "物流快递": "生活服务", "充电站/桩": "生活服务", "办公用具": "生活服务",
    # 娱乐休闲
    "溜冰/滑雪场馆": "娱乐休闲", "电影院": "娱乐休闲", "休闲娱乐": "娱乐休闲",
    # 家居（并入时尚零售下面的家居类，保持概括层简单）
    "家饰家纺": "时尚零售", "厨卫洁具": "时尚零售", "成品家具": "时尚零售",
    "书店音像": "时尚零售",
    # 亲子
    "儿童服饰": "儿童亲子", "玩具": "儿童亲子", "母婴用品": "儿童亲子",
    "亲子购物": "儿童亲子",
    # 酒店
    "酒店": "酒店住宿",
}

CLEAN_COARSE = {
    "火锅": "餐饮美食",
    "餐饮": "餐饮美食",
    "美食": "餐饮美食",
    "娱乐": "娱乐休闲",
}


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT store_code, name, biz_category, store_category
                     FROM store WHERE project_code=%s""", [cfg.project_code])
            rows = cur.fetchall()

    to_fill, to_clean, unknown = [], [], set()
    for code, name, biz, coarse in rows:
        if coarse and coarse in CLEAN_COARSE:
            to_clean.append((code, coarse, CLEAN_COARSE[coarse]))
        elif not coarse:
            target = FINE_TO_COARSE.get(biz)
            if target:
                to_fill.append((code, biz, target))
            else:
                unknown.add(biz)

    print(f"店铺 {len(rows)} 家")
    print(f"  需要补空值：{len(to_fill)} 条")
    print(f"  需要归一脏值：{len(to_clean)} 条")
    if unknown:
        print(f"  ⚠ 无法归类的细分业态：{sorted(unknown)}")

    for code, biz, target in to_fill[:5]:
        print(f"    {code} {biz} → {target}")
    for code, old, new in to_clean:
        print(f"    {code} 脏值 {old} → {new}")

    if dry:
        print("\n（--dry，未写入）")
        return

    fixed = 0
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            for code, _biz, target in to_fill:
                cur.execute(
                    "UPDATE store SET store_category=%s WHERE project_code=%s AND store_code=%s",
                    [target, cfg.project_code, code])
                fixed += 1
            for code, _old, new in to_clean:
                cur.execute(
                    "UPDATE store SET store_category=%s WHERE project_code=%s AND store_code=%s",
                    [new, cfg.project_code, code])
                fixed += 1
            cur.execute(
                """SELECT store_category, count(*) FROM store
                    WHERE project_code=%s GROUP BY 1 ORDER BY 2 DESC""",
                [cfg.project_code])
            print("\n整理后的概括业态分布：")
            for cat, n in cur.fetchall():
                print(f"  {cat or '(空)':<10}{n}")
    print(f"\n已更新 {fixed} 条")


if __name__ == "__main__":
    main()
