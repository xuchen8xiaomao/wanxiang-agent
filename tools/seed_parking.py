# -*- coding: utf-8 -*-
"""补充停车知识库（FAQ）。

文档 2.1.1「停车服务场景」要求覆盖：
    跨天计费、临牌停车、车场限流满位、挪车、停车发票、
    特殊车辆免费权益、VIP 车位、车场服务电话、楼层车位分布

文本里可以用 {{parking_phone}} / {{service_phone}} / {{mall_name}} 占位，
回答时会用商场配置里的真实值替换——避免把电话写死在文案里。

用法：
    python -m tools.seed_parking --dry
    python -m tools.seed_parking
"""

from __future__ import annotations

import json
import sys

import psycopg

from app.config import settings

# (问题, 答案)
FAQ: list[tuple[str, str]] = [
    ("停车怎么收费", "停车场每小时 6 元，不足 1 小时按 1 小时计，进场 15 分钟内离场免费。"),
    ("停车一天封顶多少", "连续停放每自然日封顶 60 元，超过 24 小时按新的一天重新计算。"),
    ("跨天停车怎么计费", "跨天按自然日累计计费，每天封顶 60 元。超过 24 小时连续停放会按日重新起算封顶。"),
    ("停车有免费时长吗", "进场 15 分钟内离场免费；会员在免费时长之外还可叠加会员停车减免。"),
    ("临牌车能停吗", "可以，临牌车走人工通道缴费，无法使用无感支付和车牌识别。"),
    ("新能源车有优惠吗", "新能源车在 B1、B2 充电车位充电期间免 2 小时停车费，需在 App 绑定充电订单。"),
    ("军警车免费吗", "执行任务的军车、警车凭证件在服务台登记后免费。"),
    ("残疾人车辆有优惠吗", "持残疾人证的车辆可免费停放 2 小时，超出部分按标准计费，需在出口出示证件。"),
    ("VIP 车位怎么使用", "B1 西侧设有 20 个 VIP 车位，金卡及以上会员可在 App 提前 2 小时预约。"),
    ("车位满了怎么办", "满位时入口会显示提示，可前往商场西侧 200 米的地面临时停车场。"),
    ("车被堵住怎么挪车", "请拨打停车场专线 {{parking_phone}}，告知车牌与所在区域，工作人员会协助联系车主。"),
    ("停车发票怎么开", "在出口缴费屏或在北京时尚购物中心 App 的停车订单里申请电子发票，3 个工作日内开出。"),
    ("电子发票在哪开", "在北京时尚购物中心 App「我的-停车订单」中选择对应记录，点击「开票」即可。"),
    ("停车包月怎么办", "包月分为 300 元/月和 500 元/月两档，需到一层服务台办理，绑定固定车牌。"),
    ("会员停车有减免吗", "金卡及以上会员每月享 8 小时免费停车，银卡 4 小时，超出部分按标准计费。"),
    ("停车能刷会员卡吗", "可以，出场时在缴费屏选择「会员支付」即可扣减会员停车时长并累计积分。"),
    ("停车费怎么付", "支持无感支付、出口扫码支付和 App 内提前缴费三种方式。"),
    ("缴费后多久必须出场", "缴费后请在 15 分钟内出场，超时会重新计时。"),
    ("停车场有多少个车位", "商场停车场共约 1200 个车位，分布在 B1、B2 两层。"),
    ("B1 和 B2 停车有什么区别", "B1 靠近超市与美食广场，车位约 500 个；B2 直通主楼客梯，车位约 700 个，充电位更多。"),
    ("停车场入口在哪", "停车场入口在商场东侧，从青年大街辅路进入，入口限高 2.1 米。"),
    ("停车场限高多少", "入口限高 2.1 米，超过限高的车辆建议停在地面临时停车场。"),
    ("货车能进停车场吗", "货车需提前向服务台报备，限高 2.1 米，卸货区在 B2 东侧，限时停留 30 分钟。"),
    ("充电桩怎么用", "B1、B2 充电车位扫码启用，支持微信与支付宝，充满自动断电，充电期间免 2 小时停车费。"),
    ("停车券怎么使用", "在 App「我的-卡券」中选择停车券，出场缴费时自动抵扣，单次限用 1 张。"),
    ("停车被重复扣费怎么办", "请拨打停车场专线 {{parking_phone}} 并提供订单号，核实后原路退回。"),
    ("停车规则是谁定的", "停车场收费标准由商场制定并公示，如有疑问可拨打 {{service_phone}} 咨询。"),
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    print(f"共 {len(FAQ)} 条停车问答：")
    for q, a in FAQ[:5]:
        print(f"  Q: {q}\n     A: {a[:60]}…")
    print("  …")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            # 只清停车类 FAQ（标题包含停车相关关键词）
            cur.execute(
                """DELETE FROM content_block
                    WHERE project_code=%s AND kind='faq'
                      AND (title LIKE '%%停车%%' OR title LIKE '%%车%%'
                           OR title LIKE '%%车位%%' OR title LIKE '%%收费%%')""",
                [cfg.project_code],
            )
            removed = cur.rowcount
            cur.execute(
                "SELECT coalesce(max(slot_no),0) FROM content_block "
                "WHERE project_code=%s AND kind='faq'",
                [cfg.project_code],
            )
            base = cur.fetchone()[0]
            cur.executemany(
                """INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                             title, body, status, source, updated_by)
                   VALUES (%s,NULL,'faq',%s,%s,%s::jsonb,'online','manual','seed')""",
                [
                    (cfg.project_code, base + i, q,
                     json.dumps({"text": a}, ensure_ascii=False))
                    for i, (q, a) in enumerate(FAQ, start=1)
                ],
            )
    print(f"\n清理旧停车 FAQ {removed} 条，写入 {len(FAQ)} 条")

    from tools.reindex import rebuild

    print("重建检索块…")
    n = rebuild(quiet=True)
    print(f"完成：重建 {n} 条")


if __name__ == "__main__":
    main()
