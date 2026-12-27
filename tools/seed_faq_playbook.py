# -*- coding: utf-8 -*-
"""整理「通用问答」FAQ 集：不另建一套 FAQ，直接在 content_block(kind='faq') 上扩展。

为已有 FAQ 增加（存在 body JSON 中，通用问答知识库后台可直接查看/编辑）：
  aliases       同义问法，用 | 分隔 —— 用于规则直答的精确命中
  category      分类
  quick         是否作为 C 端首页默认问题（是/否）
  quick_order   首页默认问题排序

并补充少量高频新 FAQ（如“母婴室在哪”），修正旧地名残留。
用法：python -m tools.seed_faq_playbook
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg
from psycopg.types.json import Jsonb

from app.config import settings

# 分类（按标题）
CATEGORY: dict[str, str] = {}
for _t in ["商场营业时间", "服务台在哪里", "有充电宝吗", "有 wifi 吗", "能带宠物吗", "商场有几个门"]:
    CATEGORY[_t] = "商场服务"
for _t in ["停车怎么收费", "停车一天封顶多少", "跨天停车怎么计费", "停车有免费时长吗",
           "临牌车能停吗", "新能源车有优惠吗", "军警车免费吗", "残疾人车辆有优惠吗",
           "VIP 车位怎么使用", "车位满了怎么办", "车被堵住怎么挪车", "停车发票怎么开",
           "电子发票在哪开", "停车包月怎么办", "停车费怎么付", "缴费后多久必须出场",
           "停车场有多少个车位", "B1 和 B2 停车有什么区别", "停车场入口在哪",
           "停车场限高多少", "货车能进停车场吗", "充电桩怎么用", "停车被重复扣费怎么办",
           "停车规则是谁定的"]:
    CATEGORY[_t] = "停车服务"
for _t in ["会员等级怎么升", "会员有几个等级", "积分卡和银卡有什么区别", "会员会降级吗",
           "怎么查自己的会员等级", "黑金卡有什么权益", "白金卡有什么权益", "金卡有什么好处",
           "银卡有什么好处"]:
    CATEGORY[_t] = "会员等级"
for _t in ["积分怎么获得", "积分会过期吗", "积分怎么兑换", "积分能抵扣现金吗",
           "怎么查积分余额", "积分明细在哪看", "积分可以转赠吗", "生日有积分礼吗"]:
    CATEGORY[_t] = "积分规则"
for _t in ["会员券包在哪里", "券过期了还能用吗", "亲情卡是什么", "亲情卡怎么绑定"]:
    CATEGORY[_t] = "券包与活动"
for _t in ["怎么修改会员资料", "手机号换了怎么办", "会员卡丢了怎么办", "怎么注销会员账号",
           "会员消费记录怎么查"]:
    CATEGORY[_t] = "账户与资料"
CATEGORY["母婴室在哪"] = "商场服务"

# 同义问法（“|”分隔；引擎会再做全半角/标点/礼貌前缀规范化）
ALIASES: dict[str, str] = {
    "商场营业时间": "营业时间|几点开门|几点关门|几点下班|营业到几点|商场几点关门|商场几点开门|开门时间|关门时间",
    "服务台在哪里": "服务台在哪|总服务台在哪|商场服务台位置|问询处在哪|客服中心在哪",
    "有充电宝吗": "充电宝在哪|哪里可以借充电宝|有共享充电宝吗|充电宝怎么借",
    "有 wifi 吗": "wifi密码是多少|有无线网吗|商场wifi怎么连|免费wifi怎么用",
    "能带宠物吗": "商场可以带宠物吗|带狗能进商场吗|宠物可以进商场吗|能带狗吗",
    "商场有几个门": "商场有几个出入口|商场有哪些门|商场门有哪些|几个门",
    "停车怎么收费": "停车费怎么算|停车收费标准|停车多少钱|停车怎么计费|停车怎么收钱|停车如何收费|停车场怎么收费|停车费标准",
    "停车一天封顶多少": "停车一天多少钱|停车封顶多少钱|停车一天最多多少钱|停车每日封顶|一天停车费上限",
    "跨天停车怎么计费": "跨天停车怎么收费|跨天停车费怎么算|跨夜停车怎么收费|停车跨天怎么算|超过一天停车费怎么算|停车超过24小时怎么收费",
    "停车有免费时长吗": "停车多久免费|停车免费时间|免费停车几分钟|停车前15分钟免费吗|停车免费时长",
    "临牌车能停吗": "临时牌照能停车吗|临牌怎么停车|临牌车怎么缴费",
    "新能源车有优惠吗": "新能源停车优惠|新能源车停车免费吗|绿牌车停车有优惠吗|充电停车免费吗",
    "军警车免费吗": "军车免费吗|警车免费吗|执行任务的警车停车免费吗",
    "残疾人车辆有优惠吗": "残疾人停车优惠|残疾人证停车免费吗|残疾人车辆停车怎么收费",
    "VIP 车位怎么使用": "vip车位怎么预约|vip车位在哪|怎么预约VIP车位|贵宾车位怎么用",
    "车位满了怎么办": "停车场满了怎么办|没车位怎么办|停车场没位置了怎么办|车位满",
    "车被堵住怎么挪车": "车被堵了怎么办|怎么挪车|我的车被堵住了|联系车主挪车",
    "停车发票怎么开": "停车发票怎么弄|怎么开停车发票|停车发票在哪里开|停车票怎么开|开停车发票",
    "电子发票在哪开": "电子发票怎么开|停车电子发票在哪|怎么开电子发票",
    "停车包月怎么办": "停车月卡怎么办理|停车包月多少钱|停车月卡多少钱|怎么办理停车包月",
    "停车费怎么付": "怎么交停车费|停车费怎么支付|停车缴费方式|停车费在哪里交|停车怎么缴费",
    "缴费后多久必须出场": "缴费后多久要出场|交完停车费多久内出场|停车缴费后多久离场",
    "停车场有多少个车位": "停车场有多少车位|停车位有多少个|有多少个停车位|车位数量",
    "B1 和 B2 停车有什么区别": "b1和b2停车场有什么区别|b1b2停车区别|负一楼负二楼停车场区别",
    "停车场入口在哪": "停车场从哪进|停车场怎么进|停车场入口在哪里|车库入口在哪|停车场从哪个门进",
    "停车场限高多少": "停车场限高|停车入口限高|车高多少能进停车场|限高多少|地下停车场限高",
    "货车能进停车场吗": "货车可以停吗|货车能不能进停车场|货车停车",
    "充电桩怎么用": "充电桩怎么用|充电桩在哪|怎么给车充电|停车场充电怎么用",
    "停车被重复扣费怎么办": "停车重复扣费|停车被多扣钱怎么办|停车费重复扣款",
    "停车规则是谁定的": "停车收费标准谁定的|停车费谁定的",
    "会员等级怎么升": "会员怎么升级|如何升级会员卡|怎么成为金卡会员|会员升级条件|怎么升黑金卡",
    "会员有几个等级": "会员卡有几种|会员等级有哪些|卡级有哪几种|会员有哪几个等级",
    "积分卡和银卡有什么区别": "积分卡和银卡区别|银卡和积分卡有什么不同|银卡比积分卡多什么权益",
    "会员会降级吗": "会员会掉级吗|会员保级规则|会员怎么保级",
    "怎么查自己的会员等级": "怎么看自己的会员等级|会员等级在哪里查|我的会员卡级在哪看",
    "黑金卡有什么权益": "黑金卡有什么好处|黑金卡权益|黑金会员有什么待遇",
    "白金卡有什么权益": "白金卡有什么好处|白金卡权益",
    "金卡有什么好处": "金卡有什么权益|金卡权益有哪些",
    "银卡有什么好处": "银卡有什么权益|银卡权益有哪些",
    "积分怎么获得": "积分怎么得|怎么攒积分|消费怎么积分|时尚星怎么获得|怎么获得积分",
    "积分会过期吗": "积分有效期多久|积分什么时候过期|时尚星会清零吗|积分会清零吗",
    "积分怎么兑换": "积分怎么用|积分在哪兑换|时尚星怎么换东西|积分可以兑换什么",
    "积分能抵扣现金吗": "积分怎么抵扣|积分可以当钱用吗|积分能抵钱吗|时尚星怎么抵扣|积分抵现规则",
    "怎么查积分余额": "查积分|我的积分在哪里看|积分余额怎么查|怎么查看积分",
    "积分明细在哪看": "积分明细在哪里看|积分消费记录在哪看|怎么查积分明细",
    "积分可以转赠吗": "积分能转赠吗|积分可以给别人吗|积分能送人吗",
    "生日有积分礼吗": "生日有什么福利|生日礼是什么|生日有礼吗|生日当月有什么优惠",
    "会员券包在哪里": "券包在哪里|我的优惠券在哪里|优惠券在哪看|券包在哪",
    "券过期了还能用吗": "优惠券过期怎么办|券过期了怎么办",
    "亲情卡是什么": "什么是亲情卡|亲情卡有什么用",
    "亲情卡怎么绑定": "亲情卡怎么办理|亲情卡怎么开通",
    "怎么修改会员资料": "怎么改会员资料|会员资料怎么修改|怎么改昵称",
    "手机号换了怎么办": "换手机号了怎么办|手机号怎么换绑",
    "会员卡丢了怎么办": "会员卡丢了|会员卡找不到了怎么办",
    "怎么注销会员账号": "怎么注销会员|会员账号怎么注销",
    "会员消费记录怎么查": "消费记录怎么查|怎么查消费记录|我的订单在哪里看",
    "母婴室在哪": "母婴室在哪里|哪里有母婴室|母婴室在几楼|哺乳室在哪|母婴室位置|母婴室怎么走",
}

QUICK = {"跨天停车怎么计费": "1", "母婴室在哪": "2",
         "商场营业时间": "3", "积分能抵扣现金吗": "4"}

NEW_FAQS: list[dict] = [
    {
        "title": "母婴室在哪",
        "text": ("商场在 L1、L2、L3、L5 设有母婴室：L1 一层 1 号厅靠近服务台，"
                 "配有尿布台、温奶器、哺乳隔间和洗手池；L2 二层 2 号厅靠近电梯厅；"
                 "L3 三层中庭西侧靠近女卫生间；L5 五层儿童区西侧。"
                 "带宝宝出行可以就近选择～"),
    },
]


def main() -> None:
    cfg = settings
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            # 1) 新 FAQ（不存在才插入）
            cur.execute("SELECT coalesce(max(slot_no),0) FROM content_block "
                        "WHERE project_code=%s AND store_code IS NULL AND kind='faq'",
                        [cfg.project_code])
            slot = cur.fetchone()[0] or 0
            inserted = 0
            for item in NEW_FAQS:
                title = item["title"]
                cur.execute("SELECT id FROM content_block WHERE project_code=%s AND store_code IS NULL "
                            "AND kind='faq' AND title=%s", [cfg.project_code, title])
                if cur.fetchone():
                    continue
                slot += 1
                body = {"text": item["text"], "aliases": ALIASES.get(title, ""),
                        "category": CATEGORY.get(title, "通用问答"),
                        "quick": "是" if title in QUICK else "否",
                        "quick_order": QUICK.get(title, "999")}
                cur.execute(
                    "INSERT INTO content_block(project_code, store_code, kind, slot_no, title, body, "
                    "status, source, updated_by) VALUES (%s,NULL,'faq',%s,%s,%s::jsonb,'online','manual','seed_faq')",
                    [cfg.project_code, slot, title, json.dumps(body, ensure_ascii=False)],
                )
                inserted += 1

            # 2) 已有 FAQ：补元数据 + 修正旧地名残留
            cur.execute("SELECT id, title, body FROM content_block WHERE project_code=%s "
                        "AND store_code IS NULL AND kind='faq'", [cfg.project_code])
            updated = 0
            for fid, title, body in cur.fetchall():
                body = dict(body or {})
                text = str(body.get("text") or "")
                text = text.replace("青年大街辅路", "时尚大道辅路").replace("青年大街", "时尚大道")
                body["text"] = text
                body["aliases"] = ALIASES.get(title, body.get("aliases") or "")
                body["category"] = CATEGORY.get(title, body.get("category") or "通用问答")
                body["quick"] = "是" if title in QUICK else "否"
                body["quick_order"] = QUICK.get(title, "999")
                cur.execute("UPDATE content_block SET body=%s::jsonb, updated_at=now() WHERE id=%s",
                            [json.dumps(body, ensure_ascii=False), fid])
                updated += 1
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(*) FILTER (WHERE body->>'quick'='是') "
                        "FROM content_block WHERE project_code=%s AND kind='faq' AND status='online'",
                        [cfg.project_code])
            total, quick_n = cur.fetchone()
    print(f"FAQ 已整理：插入 {inserted} 条，更新 {updated} 条；在线共 {total} 条，首页默认问题 {quick_n} 条")
    print("首页默认 FAQ：跨天停车怎么计费 / 母婴室在哪 / 商场营业时间 / 积分能抵扣现金吗")


if __name__ == "__main__":
    main()
