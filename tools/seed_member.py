# -*- coding: utf-8 -*-
"""补充会员与积分知识库（FAQ）。

文档 2.1.1「会员信息查询服务」「时尚星积分服务」要求覆盖：
    会员等级、升级 / 保级规则、会员券包、亲情卡、会员资料修改咨询、
    积分余额查询、积分获取、积分有效期、积分兑换

卡级口径按文档「数据报表」里的定义：游客、积分卡、银卡、金卡、白金卡、黑金卡。

用法：
    python -m tools.seed_member --dry
    python -m tools.seed_member
"""

from __future__ import annotations

import json
import sys

import psycopg

from app.config import settings

FAQ: list[tuple[str, str]] = [
    # ---------- 等级体系 ----------
    ("会员等级怎么升",
     "累计消费满 2000 元升银卡，满 8000 元升金卡，满 30000 元升白金卡，"
     "满 100000 元升黑金卡，升级后即时生效。"),
    ("会员有几个等级",
     "共 6 个卡级：游客、积分卡、银卡、金卡、白金卡、黑金卡，"
     "注册即成为积分卡会员。"),
    ("积分卡和银卡有什么区别",
     "积分卡只能累计积分，银卡及以上才有停车减免、专属活动与生日礼，"
     "金卡以上还能预约 VIP 车位。"),
    ("会员会降级吗",
     "按自然年累计消费保级：银卡保级线 2000 元、金卡 8000 元、白金卡 30000 元、"
     "黑金卡 100000 元，未达标次年 1 月 1 日降一级。"),
    ("怎么查自己的会员等级",
     "在北京时尚购物中心 App 首页右上角或个人中心即可看到当前卡级与升级进度。"),
    ("黑金卡有什么权益",
     "黑金卡享全年不限次停车减免、专属客户经理、优先参与品牌私享活动、"
     "生日双倍积分与年度礼遇。"),
    ("白金卡有什么权益",
     "白金卡每月 20 小时免费停车、专属客服通道、生日礼、"
     "以及部分品牌的会员价商品。"),
    ("金卡有什么好处",
     "金卡每月 8 小时免费停车、积分 1.2 倍累计、生日礼与专属活动报名资格。"),
    ("银卡有什么好处",
     "银卡每月 4 小时免费停车、积分 1.1 倍累计，可报名会员专属活动。"),
    # ---------- 积分 ----------
    ("积分怎么获得",
     "消费每满 1 元累计 1 点时尚星，餐饮消费双倍，会员日再翻倍，"
     "参与活动与签到也能获得积分。"),
    ("积分会过期吗",
     "积分有效期为获得之日起 24 个月，过期前 30 天会通过 App 推送提醒。"),
    ("积分怎么兑换",
     "在 App「时尚星-积分商城」中可兑换礼品、停车券与品牌优惠券，"
     "部分档位需到服务台领取实物。"),
    ("积分能抵扣现金吗",
     "可以，100 时尚星抵 1 元，单笔订单最多抵扣订单金额的 30%，"
     "部分品牌与特殊商品不参与。"),
    ("怎么查积分余额",
     "App 首页「我的」里能看到积分余额，会员到店也可在服务台查询。"),
    ("积分明细在哪看",
     "App「我的-时尚星-积分明细」可按月查看获得与扣减记录。"),
    ("积分可以转赠吗",
     "积分仅限本人使用，不支持转赠或合并账户。"),
    ("生日有积分礼吗",
     "生日当月消费积分双倍，银卡以上另有生日礼包，需在 App 内领取。"),
    # ---------- 券包与活动 ----------
    ("会员券包在哪里",
     "App「我的-卡券」里可查看已领取的优惠券，按到期时间排序。"),
    ("券过期了还能用吗",
     "优惠券过期后自动失效，无法恢复，建议在有效期内使用。"),
    ("亲情卡是什么",
     "亲情卡可绑定 1-3 位家人，共享会员等级权益与停车减免时长，"
     "积分仍独立计算，需在 App 内发起绑定并由对方确认。"),
    ("亲情卡怎么绑定",
     "在 App「我的-亲情卡」输入对方手机号发起邀请，对方确认后即绑定成功。"),
    # ---------- 资料与账号 ----------
    ("怎么修改会员资料",
     "在北京时尚购物中心 App「我的-资料设置」里可修改昵称与头像，"
     "手机号与实名信息需到一层服务台办理。"),
    ("手机号换了怎么办",
     "需本人携带身份证到一层服务台办理换绑，换绑后积分与卡级不变。"),
    ("会员卡丢了怎么办",
     "会员卡为电子卡，不涉及补办；如担心账号安全可在 App 内修改密码或联系客服冻结。"),
    ("怎么注销会员账号",
     "在 App「我的-设置-账号安全」提交注销申请，注销后积分与优惠券立即失效，7 个工作日内完成。"),
    ("会员消费记录怎么查",
     "App「我的-订单」可查看近 12 个月消费记录，更早记录需到服务台查询。"),
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    print(f"共 {len(FAQ)} 条会员与积分问答：")
    for q, a in FAQ[:4]:
        print(f"  Q: {q}\n     A: {a[:52]}…")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """DELETE FROM content_block
                    WHERE project_code=%s AND kind='faq'
                      AND (title LIKE '%%会员%%' OR title LIKE '%%积分%%'
                           OR title LIKE '%%卡级%%' OR title LIKE '%%亲情卡%%'
                           OR title LIKE '%%券%%' OR title LIKE '%%时尚星%%')""",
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
    print(f"\n清理旧会员 FAQ {removed} 条，写入 {len(FAQ)} 条")

    from tools.reindex import rebuild

    print("重建检索块…")
    n = rebuild(quiet=True)
    print(f"完成：重建 {n} 条")


if __name__ == "__main__":
    main()
