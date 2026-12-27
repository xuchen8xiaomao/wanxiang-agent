# -*- coding: utf-8 -*-
"""品牌会员权益：建表 + 灌入 20 个主力品牌的政策。

为什么单独建表：
    文档只要求「商场会员等级（银卡/金卡/白金/黑金）」，
    但用户实际会问「星巴克和优衣库的会员权益有什么区别」——
    这是**品牌自己的会员体系**，和商场卡级是两回事，存在 brand_member 表里。

⚠️ 数据为模拟示例，格式与真实政策一致；接入时替换成品牌方提供的政策即可。

用法：
    python -m tools.seed_brand_member --dry
    python -m tools.seed_brand_member
"""

from __future__ import annotations

import sys

import psycopg

from app.config import settings

DDL = """
CREATE TABLE IF NOT EXISTS brand_member (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    store_code   text,
    brand_name   text NOT NULL,
    tier         text NOT NULL DEFAULT '普通会员',
    benefit_type text NOT NULL,        -- 积分 / 折扣 / 生日礼 / 停车 / 专属服务 / 储值
    value_text   text NOT NULL,
    note         text,
    source       text NOT NULL DEFAULT 'manual',
    status       text NOT NULL DEFAULT 'online',
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_brand_member_store
    ON brand_member (project_code, store_code);
CREATE INDEX IF NOT EXISTS idx_brand_member_name
    ON brand_member (project_code, brand_name);
"""

# (店铺编码, 品牌名, 卡级, 权益类型, 内容, 备注)
# 编码必须与 store 表一致——只有库里真实存在的店铺才录，否则「对比」时无法识别实体
BENEFITS: list[tuple] = [
    # ---------- 咖啡茶饮 ----------
    ("1330", "星巴克臻选", "星享俱乐部", "积分", "消费满 50 元得 1 颗星，满 9 颗星赠中杯饮品一杯", "星星有效期 1 年"),
    ("1330", "星巴克臻选", "金星级", "生日礼", "生日当月赠生日饮品一杯", "需提前 30 天注册"),
    ("1330", "星巴克臻选", "金星级", "专属服务", "免费升杯、双份浓缩不加价", "限本店使用"),
    ("8144", "奈雪的茶", "会员", "积分", "消费 1 元积 1 分，500 分可换 1 杯指定饮品", ""),
    ("8144", "奈雪的茶", "会员", "生日礼", "生日当月赠甜品一份", ""),
    ("1627", "喜茶", "会员", "积分", "消费 1 元积 1 分，满 300 分抵 10 元", ""),
    ("1115", "Manner Coffee", "会员", "折扣", "自带杯减 5 元", "每单限一次"),
    ("8136", "tea'stone", "会员", "积分", "消费 1 元积 1 分，可兑换茶点", ""),

    # ---------- 服饰运动 ----------
    ("1101", "Max Mara", "尊享会员", "专属服务", "一对一搭配顾问、免费改衣", "需消费满 5 万"),
    ("1301", "优衣库", "会员", "积分", "消费 1 元积 1 分，会员日双倍", ""),
    ("1301", "优衣库", "会员", "折扣", "会员日部分商品 9 折", "每月 8 日"),
    ("1301", "优衣库", "会员", "专属服务", "免费修改裤长", "限部分款式"),
    ("1520", "NIKE 潮流店", "Nike 会员", "积分", "消费 1 元积 1 分，可兑换限量商品抽签资格", ""),
    ("1520", "NIKE 潮流店", "Nike 会员", "生日礼", "生日月赠优惠券 100 元", ""),
    ("1539", "ARC'TERYX 始祖鸟", "会员", "专属服务", "免费装备养护、终身维修", ""),
    ("1402", "VGRASS", "会员", "折扣", "首单 9 折，会员日 8.5 折", ""),
    ("1311", "ICICLE 之禾", "会员", "专属服务", "免费干洗与熨烫", "限本品牌商品"),
    ("1436", "MEILLEUR MOMENT 麦檬", "会员", "积分", "消费 1 元积 1 分", ""),
    ("1328", "SEITZ 西施", "会员", "折扣", "洗护第二件半价", ""),

    # ---------- 餐饮 ----------
    ("1420", "山缓缓火锅", "会员", "积分", "消费 1 元积 1 分，可兑换菜品", ""),
    ("1417", "奉天小馆·非遗东北菜", "会员", "折扣", "会员价菜品约 9 折", ""),

    # ---------- 美妆零售 ----------
    ("8111", "欧舒丹 L'OCCITANE", "会员", "积分", "消费 1 元积 1 分，可兑换旅行装", ""),
    ("8108", "Olé精品超市", "会员", "折扣", "会员价商品平均低 5%", ""),
    ("8108", "Olé精品超市", "会员", "积分", "消费 1 元积 1 分，可抵现", ""),
    ("8110", "BOBBIBROWN", "会员", "专属服务", "免费妆面设计与试色", ""),

    # ---------- 数码家电 ----------
    ("1532", "Apple 授权专营店", "会员", "专属服务", "免费数据迁移与基础设置", ""),
    ("1534", "华为臻选店", "会员", "专属服务", "免费贴膜、一年两次清洁保养", ""),
    ("1554", "dyson", "会员", "专属服务", "免费除尘保养、滤网清洗", ""),
    ("1512", "追觅 DREAME", "会员", "专属服务", "免费上门调试与耗材折扣", ""),

    # ---------- 儿童亲子 ----------
    ("1511", "乐高授权专卖店", "会员", "积分", "消费 1 元积 1 分，可换限量人仔", ""),
    ("1668", "英氏 YeeHoO", "会员", "折扣", "会员价商品低至 8 折", ""),
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    brands = sorted({b[1] for b in BENEFITS})
    print(f"共 {len(BENEFITS)} 条权益，覆盖 {len(brands)} 个品牌：")
    print("  " + "、".join(brands))

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute("DELETE FROM brand_member WHERE project_code=%s", [cfg.project_code])
            cur.executemany(
                """INSERT INTO brand_member(project_code, store_code, brand_name, tier,
                                            benefit_type, value_text, note, source)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'seed')""",
                [(cfg.project_code,) + b for b in BENEFITS],
            )
            cur.execute(
                "SELECT count(DISTINCT brand_name), count(*) FROM brand_member WHERE project_code=%s",
                [cfg.project_code],
            )
            nb, nr = cur.fetchone()
    print(f"\n已写入：{nb} 个品牌 / {nr} 条权益")


if __name__ == "__main__":
    main()
