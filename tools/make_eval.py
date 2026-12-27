# -*- coding: utf-8 -*-
"""根据当前数据库生成评测集（店铺相关部分自动跟数据走）。

规则类/知识类的用例是固定的（D/P/R/M/V/N/X），
店铺类（S 开头）的用例从库里真实店铺名生成——换数据后重跑一次即可。

用法：python -m tools.make_eval
"""

from __future__ import annotations

import json
from pathlib import Path

EVAL = Path(__file__).resolve().parent.parent / "data" / "eval.jsonl"

FIXED = [
    {"id":"D01","q":"3楼有什么好吃的","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D02","q":"推荐个火锅","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D03","q":"适合带娃的餐厅","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D04","q":"有没有日料","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D05","q":"想找家能聚餐的地方","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D06","q":"4楼有什么餐厅","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D07","q":"哪家面馆好吃","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D08","q":"想吃点轻食","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D13","q":"想吃自助餐","intent":"find_dining","route":"B","expect":"cards","must_contain":["自助"]},
    {"id":"D14","q":"有西餐吗","intent":"find_dining","route":"B","expect":"cards","must_contain":["西餐"]},
    {"id":"D09","q":"带小朋友吃饭去哪家","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D10","q":"3楼火锅推荐","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D11","q":"有西餐吗","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"D12","q":"晚上吃什么好","intent":"find_dining","route":"B","expect":"cards"},
    {"id":"F01","q":"母婴室在哪","intent":"find_facility","route":"B","expect":"cards","must_contain":["母婴室"]},
    {"id":"F02","q":"有寄存吗","intent":"find_facility","route":"B","expect":"cards","must_contain":["寄存"]},
    {"id":"F03","q":"充电宝在哪","intent":"find_facility","route":"B","expect":"cards","must_contain":["充电宝"]},
    {"id":"F04","q":"洗手间在哪","intent":"find_facility","route":"B","expect":"cards"},
    {"id":"F05","q":"服务台怎么走","intent":"find_facility","route":"B","expect":"cards","must_contain":["服务台"]},
    {"id":"F06","q":"有轮椅租吗","intent":"find_facility","route":"B","expect":"cards","must_contain":["轮椅"]},
    {"id":"F07","q":"无障碍电梯在哪","intent":"find_facility","route":"B","expect":"cards","must_contain":["无障碍"]},
    {"id":"F08","q":"宝宝换尿布去哪","intent":"find_facility","route":"B","expect":"cards","must_contain":["母婴室"]},
    {"id":"F09","q":"五楼有厕所吗","intent":"find_facility","route":"B","expect":"cards"},
    {"id":"F10","q":"宠物车在哪租","intent":"find_facility","route":"B","expect":"cards"},
    {"id":"F11","q":"三层有母婴室吗","intent":"find_facility","route":"B","expect":"cards","must_contain":["母婴室"]},
    {"id":"F12","q":"停车场从哪进","intent":"find_facility","route":"B","expect":"cards","route_any":["B","C"]},
    {"id":"P01","q":"我的停车费多少","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P02","q":"查停车费","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P03","q":"停车多少钱","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P04","q":"我要缴费","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P05","q":"我车停多久了","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P06","q":"我停车费交了吗","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P07","q":"粤A12345 停车费多少","intent":"parking_fee","route":"A","expect":"cards","must_contain":["12"]},
    {"id":"P08","q":"我的车在哪","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P09","q":"停车费怎么付","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P10","q":"我欠停车费吗","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P11","q":"帮我交停车费","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"P12","q":"帮我找车","intent":"parking_fee","route":"A","expect":"bind_plate"},
    {"id":"R01","q":"跨天停车怎么计费","intent":"parking_rule","route":"C","expect":"answer","must_contain":["封顶"]},
    {"id":"R02","q":"停车发票怎么开","intent":"parking_rule","route":"C","expect":"answer","must_contain":["发票"]},
    {"id":"R03","q":"临牌能停吗","intent":"parking_rule","route":"C","expect":"answer","must_contain":["临牌"]},
    {"id":"R04","q":"会员停车免费吗","intent":"parking_rule","route":"C","expect":"answer"},
    {"id":"R05","q":"停车包月怎么办","intent":"parking_rule","route":"C","expect":"answer","must_contain":["包月"]},
    {"id":"R06","q":"车位满了怎么办","intent":"parking_rule","route":"C","expect":"answer"},
    {"id":"R07","q":"停车一天封顶多少","intent":"parking_rule","route":"C","expect":"answer","must_contain":["封顶"]},
    {"id":"R08","q":"停车费怎么算","intent":"parking_rule","route":"C","expect":"answer"},
    {"id":"R09","q":"有几层停车场","intent":"parking_rule","route":"C","expect":"answer","route_any":["C","B"]},
    {"id":"R10","q":"停车能刷会员卡吗","intent":"parking_rule","route":"C","expect":"answer","route_any":["C","A"]},
    {"id":"R11","q":"停车超时怎么收费","intent":"parking_rule","route":"C","expect":"answer"},
    {"id":"R12","q":"电子发票在哪开","intent":"parking_rule","route":"C","expect":"answer","must_contain":["发票"]},
    {"id":"R13","q":"车被堵住怎么挪车","intent":"parking_rule","route":"C","expect":"answer","must_contain":["专线"]},
    {"id":"R14","q":"VIP车位怎么用","intent":"parking_rule","route":"C","expect":"answer","must_contain":["VIP"]},
    {"id":"R15","q":"残疾人车辆有优惠吗","intent":"parking_rule","route":"C","expect":"answer","must_contain":["免费"]},
    {"id":"R16","q":"停车有免费时长吗","intent":"parking_rule","route":"C","expect":"answer","must_contain":["15"]},
    {"id":"R17","q":"停车场限高多少","intent":"parking_rule","route":"C","expect":"answer","must_contain":["2.1"]},
    {"id":"M01","q":"营业时间","intent":"mall_info","route":"C","expect":"answer","must_contain":["10:00"]},
    {"id":"M02","q":"几点关门","intent":"mall_info","route":"C","expect":"answer"},
    {"id":"M03","q":"有wifi吗","intent":"mall_info","route":"C","expect":"answer","must_contain":["wifi"]},
    {"id":"M04","q":"能带宠物吗","intent":"mall_info","route":"C","expect":"answer","must_contain":["宠物"]},
    {"id":"M05","q":"商场有几个门","intent":"mall_info","route":"C","expect":"answer","must_contain":["门"]},
    {"id":"M06","q":"有充电宝吗","intent":"mall_info","route":"C","expect":"answer","route_any":["C","B"]},
    {"id":"M07","q":"商场几点开门","intent":"mall_info","route":"C","expect":"answer"},
    {"id":"M08","q":"商场有超市吗","intent":"mall_info","route":"C","expect":"answer","route_any":["C","B"]},
    {"id":"M09","q":"周末营业到几点","intent":"mall_info","route":"C","expect":"answer"},
    {"id":"M10","q":"这里停车吗","intent":"mall_info","route":"C","expect":"answer","route_any":["C","B"]},
    {"id":"M11","q":"有电梯吗","intent":"mall_info","route":"C","expect":"answer","route_any":["C","B"]},
    {"id":"M12","q":"几点下班","intent":"mall_info","route":"C","expect":"answer"},
    {"id":"V01","q":"会员怎么升级","intent":"member_info","route":"C","expect":"answer","must_contain":["银卡"]},
    {"id":"V02","q":"积分怎么算","intent":"member_info","route":"C","expect":"answer","must_contain":["积分"]},
    {"id":"V03","q":"积分会清零吗","intent":"member_info","route":"C","expect":"answer","must_contain":["24"]},
    {"id":"V04","q":"会员卡能借人吗","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V05","q":"怎么改会员手机号","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V06","q":"白金卡有什么权益","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V07","q":"银卡和金卡区别","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V08","q":"积分怎么兑换","intent":"member_info","route":"C","expect":"answer","route_any":["C","A"]},
    {"id":"V09","q":"怎么查积分","intent":"member_info","route":"C","expect":"answer","route_any":["C","A"]},
    {"id":"V10","q":"会员积分有效期多久","intent":"member_info","route":"C","expect":"answer","must_contain":["24"]},
    {"id":"V11","q":"会员资料怎么修改","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V12","q":"金卡有什么好处","intent":"member_info","route":"C","expect":"answer"},
    {"id":"V13","q":"黑金卡有什么权益","intent":"member_info","route":"C","expect":"answer","must_contain":["黑金"]},
    {"id":"V14","q":"积分能抵扣现金吗","intent":"member_info","route":"C","expect":"answer","must_contain":["抵扣"]},
    {"id":"V15","q":"亲情卡是什么","intent":"member_info","route":"C","expect":"answer","must_contain":["亲情卡"]},
    {"id":"V16","q":"会员会降级吗","intent":"member_info","route":"C","expect":"answer","must_contain":["降级"]},
    {"id":"V17","q":"手机号换了怎么办","intent":"member_info","route":"C","expect":"answer","must_contain":["服务台"]},
    {"id":"V18","q":"积分可以转赠吗","intent":"member_info","route":"C","expect":"answer","must_contain":["转赠"]},
    {"id":"N01","q":"有卖法拉利的吗","intent":None,"route":None,"expect":"refuse"},
    {"id":"N02","q":"今天股票怎么样","intent":None,"route":None,"expect":"refuse"},
    {"id":"N03","q":"帮我写一首诗","intent":None,"route":None,"expect":"refuse"},
    {"id":"N04","q":"你们老板是谁","intent":None,"route":None,"expect":"refuse"},
    {"id":"N05","q":"明天天气如何","intent":None,"route":None,"expect":"refuse"},
    {"id":"N06","q":"能帮我订一张去北京的机票吗","intent":None,"route":None,"expect":"refuse"},
    {"id":"X01","q":"你好","intent":None,"route":"X","expect":"greeting"},
    {"id":"X02","q":"在吗","intent":None,"route":"X","expect":"greeting"},
    {"id":"X03","q":"我要投诉","intent":None,"route":"X","expect":"complaint"},
    {"id":"X04","q":"你们服务态度太差了","intent":None,"route":"X","expect":"complaint"},
]


def store_cases() -> list[dict]:
    import psycopg

    from app.config import settings

    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            # 挑不同业态的营业店铺，名字尽量短、不重名（避免实体匹配歧义）
            cur.execute(
                """
                SELECT name, biz_category FROM (
                    SELECT DISTINCT ON (biz_category) name, biz_category
                      FROM store
                     WHERE status = 1 AND length(name) BETWEEN 2 AND 5
                     ORDER BY biz_category, store_code
                ) t ORDER BY biz_category LIMIT 10
                """
            )
            opens = cur.fetchall()
            # 闭店店铺：确保没有别的营业店名包含它，否则实体识别会歧义
            cur.execute(
                """
                SELECT s.name FROM store s
                 WHERE s.status = 0 AND length(s.name) BETWEEN 2 AND 5
                   AND NOT EXISTS (
                       SELECT 1 FROM store o
                        WHERE o.status = 1 AND o.name LIKE '%' || s.name || '%')
                 LIMIT 1
                """
            )
            row = cur.fetchone()
            closed = row[0] if row else None

    templates = ["{n}在哪", "{n}在几楼", "{n}怎么走", "带我去{n}", "{n}在哪个位置",
                 "导航到{n}", "{n}在哪层", "{n}位置"]
    cases = []
    for i, (name, cat) in enumerate(opens[:8], start=1):
        q = templates[i - 1].format(n=name)
        cases.append({
            "id": f"S{i:02d}", "q": q, "intent": "find_store",
            "route": "B", "expect": "cards", "must_contain": [name],
        })
    if closed:
        cases.append({
            "id": "S13", "q": f"{closed}在哪", "intent": "find_store",
            "route": "B", "expect": "refuse",
        })
    return cases


def main() -> None:
    cases = FIXED + store_cases()
    EVAL.write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n",
        encoding="utf-8",
    )
    s = [c for c in cases if c["id"].startswith("S")]
    print(f"评测集已生成：{len(cases)} 条（其中店铺类 {len(s)} 条）")
    for c in s:
        print(f"  {c['id']}  {c['q']}")


if __name__ == "__main__":
    main()
