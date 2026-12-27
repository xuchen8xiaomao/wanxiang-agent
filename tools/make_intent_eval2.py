# -*- coding: utf-8 -*-
"""生成第二版意图测评集：压低「规则命中」占比。

为什么重造：
    第一版 300 条里 259 条（86%）靠规则命中，分数恒为 1.0，
    阈值对它们毫无影响 —— 拿它校准阈值等于扫空气。

本版目标：
    单意图题尽量写成「不含规则关键词」的口语说法，让语义判断成为主力；
    复合题保留（复合句本来就靠规则拆分）。
    目标规则命中占比 ≤ 40%（第一版 86%）。

用法：
    python -m tools.make_intent_eval2
"""

from __future__ import annotations

import random
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = Path(__file__).resolve().parent.parent / "data" / "意图识别测评集_300_v2.xlsx"
SEED = 20261214

# ---------------------------------------------------------------- 软问法池
# 刻意避开 RULES 里的触发词（在哪/几楼/停车/会员/积分/吃/餐厅/营业时间…）
SOFT = {
    "find_dining": [
        "肚子有点饿了怎么办", "中午凑合一口去哪", "想吃点热乎的", "这层有能填饱肚子的吗",
        "两个人随便吃点", "带爸妈来不知道点啥", "想找个安静点的地方坐着吃饭",
        "晚上想犒劳一下自己", "有没有适合小聚的地方", "想吃点清淡不油的",
        "孩子挑食挑得厉害", "有没有那种能坐很久慢慢聊的", "想尝尝本地口味",
        "最近想吃点带汤的", "哪家的口碑最近不错", "想找家环境好点的",
        "预算不多能吃点啥", "想找个不用排太久队的", "一个人来吃点什么好",
        "想找家能打包带走的", "想吃点有特色的", "下午想找地方坐坐",
        "想给朋友接风", "想吃点甜的心情不好", "能不能帮我挑一家",
        "想找家上菜快一点的",
    ],
    "find_store": [
        "我想给自己添件外套", "家里缺个烧水的东西", "想给对象挑个礼物",
        "想找家能配镜片的", "想买点护肤品", "想给孩子买双鞋",
        "我想看看新出的那款运动鞋", "想找家能试戴的", "想买个小家电",
        "想给爸妈买点保健品", "想挑个喜欢的味道", "想买条裤子配一下",
        "想找家能改衣服的", "想看看有没有新款的", "想买点家里用的",
        "想找人帮我搭一下衣服", "想买个能收纳的东西", "想看看有没有适合上班穿的",
        "想买点文具", "想找家能做皮肤的", "想挑个包", "想给孩子买套绘本",
        "想买点零食带回去", "想添个杯子", "想找家能配钥匙的", "想买点花",
    ],
    "find_facility": [
        "带着宝宝出门有点不方便", "拎的东西太多了", "手机快没电了",
        "老人走累了想找个地方", "我坐着不太舒服", "小孩想上厕所",
        "我推着车不好上楼梯", "想找个地方放一下东西", "东西好像丢了",
        "在外面走着突然下雨了", "想找个地方给水杯接点水", "宝宝要换一下",
        "我腿不太方便", "想找个人问点事", "想找个地方坐会儿",
        "打车回去不太认识路", "想借把伞", "手上的袋子拎不动了",
        "想找个地方躺一下", "需要一间空一点的地方", "小孩跑丢了",
        "我找不到出入口了", "想找个电源", "想找人帮忙抬一下东西",
        "这边有能坐的位置吗", "想找地方处理一下伤口",
    ],
    "parking_rule": [
        "开车来这边会不会很贵", "停久了会不会有优惠", "停一整天划算吗",
        "我这种车能进吗", "车位紧张的时候怎么办", "开电动车来的话方便吗",
        "发票怎么处理", "包月会不会便宜些", "如果停两天怎么算",
        "我有残疾证明有优惠吗", "车被别人挡住了怎么办", "高度有限制吗",
        "晚上进来贵不贵", "能先停后付吗", "停车这方面有什么需要注意的",
        "第一次开车来不太清楚", "临时牌照行不行", "节假日价格一样吗",
        "一小时大概多少", "有充电的位置吗", "会员能便宜吗", "多久之内不用花钱",
        "能停过夜吗", "车多的时候堵不堵", "怎么出去", "发票要报销用",
    ],
    "parking_fee": [
        "我待了挺久了", "帮我看看我这辆", "我这个要不要交钱",
        "我停了三个多小时", "今天一共多少", "我那个还没结",
        "我这还需要补吗", "帮我算一下我这边", "我朋友让我帮他问问",
        "我这辆车今天花了多少", "我马上要走", "我这边还有没有没结清的",
        "我中午进来的", "我这台车是什么情况", "帮我看一眼我的情况",
    ],
    "mall_info": [
        "你们几点开始", "晚上去还来得及吗", "这边能上网吗",
        "可以带小动物进来吗", "找你们怎么联系", "有几个门口",
        "节假日也开吗", "中午去合适吗", "有问题找谁",
        "这边有歇脚的地方吗", "早上早点去行不行", "你们电话多少",
        "这边在什么路", "周末过去人多吗", "平时开得早吗",
    ],
    "member_info": [
        "我的等级怎么才能往上走", "攒的那些会不会清掉", "我这卡有什么好处",
        "家里人能不能共用", "有没有什么券可以领", "过生日有表示吗",
        "我换号了怎么改", "攒的能当钱花吗", "我这算几档",
        "一年要花多少才够", "能不能带人一起享受", "怎么退掉",
        "我的积分怎么查", "等级会掉吗", "老客户有没有额外照顾",
    ],
}

# ---------------------------------------------------------------- 复合题
COMPOUND_PAIRS = [
    ("find_dining", "parking_rule"), ("find_store", "find_facility"),
    ("find_dining", "member_info"), ("parking_rule", "mall_info"),
    ("find_store", "parking_rule"), ("find_facility", "member_info"),
    ("find_dining", "find_facility"), ("parking_fee", "member_info"),
]
CONNECTORS = ["，另外", "，顺便", "，还有个事", "；对了我还想问", "，再问一下"]

CN = {
    "find_dining": "找餐厅", "find_store": "找店铺", "find_facility": "找设施",
    "parking_rule": "停车规则", "parking_fee": "停车缴费", "mall_info": "商场信息",
    "member_info": "会员规则",
}

TYPO = {
    "停车": ["仃车"], "发票": ["发飘"], "会员": ["会园"], "积分": ["纪分"],
    "宝宝": ["保宝"], "宝宝要": ["保宝要"], "洗手间": ["洗手间"],
}
ASR = [("东西", "东喜"), ("位置", "位直"), ("优惠", "忧惠"), ("礼物的", "里物的")]


def typo(text: str, rng: random.Random) -> tuple[str, str]:
    cands = [(a, b) for a, ws in TYPO.items() if a in text for b in ws]
    cands += [(a, b) for a, b in ASR if a in text]
    if not cands:
        for a, b in [("帮我", "邦我"), ("想", "相"), ("没有", "美有")]:
            if a in text:
                cands.append((a, b))
    if not cands:
        return text, ""
    a, b = rng.choice(cands)
    return text.replace(a, b, 1), f"{a}→{b}"


LONG_PREFIX = [
    "刚才我们在聊商场里的事，",
    "接着上面那个话题，",
    "我之前问过一次但记不清了，",
    "这次是带家里人一起过来的，",
]


def build():
    rng = random.Random(SEED)
    rows, seen = [], set()

    def push(q, cats, multi, note="", tn=""):
        q = q.strip()
        if q in seen:
            return False
        seen.add(q)
        rows.append({"问题": q, "涉及意图": " + ".join(CN[c] for c in cats),
                     "主意图": CN[cats[0]], "是否复合": "是" if multi else "否",
                     "错别字/ASR": tn, "备注": note, "_cats": cats})
        return True

    groups = list(SOFT.keys())
    gi = 0

    def next_group():
        nonlocal gi
        g = groups[gi % len(groups)]
        gi += 1
        return g

    # 单意图 180 条：短 70 / 中 60 / 长 50
    TAIL_LONG = "，另外我时间比较紧，麻烦说得细一点，别太笼统，谢谢啦"
    for target, note in [(70, "短句"), (60, "中句"), (50, "长句")]:
        made, guard = 0, 0
        while made < target and guard < 6000:
            guard += 1
            g = next_group()
            q = rng.choice(SOFT[g])
            if note == "短句":
                if len(q) > 15:            # 短句档必须 ≤15 字
                    continue
            elif note == "中句":
                q = "我想问一下，" + q + "，能说说吗"
                if not (16 <= len(q) <= 50):
                    continue
            else:
                q = LONG_PREFIX[made % len(LONG_PREFIX)] + q + TAIL_LONG
                while len(q) <= 50:
                    q = q + "麻烦尽量说清楚些。"
            tn = ""
            if rng.random() < 0.22:
                q, tn = typo(q, rng)
            if push(q, [g], False, note, tn):
                made += 1

    # 复合 120 条：短 30 / 中 40 / 长 50
    for target, note in [(30, "短句复合"), (40, "中句复合"), (50, "长句复合")]:
        made, guard = 0, 0
        while made < target and guard < 6000:
            guard += 1
            a, b = rng.choice(COMPOUND_PAIRS)
            qa, qb = rng.choice(SOFT[a]), rng.choice(SOFT[b])
            conn = rng.choice(CONNECTORS)
            q = f"{qa}{conn}{qb}"
            if note == "短句复合":
                if len(q) > 15:
                    continue
            elif note == "中句复合":
                if not (16 <= len(q) <= 50):
                    continue
            else:
                q = LONG_PREFIX[made % len(LONG_PREFIX)] + q + TAIL_LONG
                while len(q) <= 50:
                    q = q + "麻烦一起说一下，谢谢。"
            tn = ""
            if rng.random() < 0.18:
                q, tn = typo(q, rng)
            if push(q, [a, b], True, note, tn):
                made += 1

    return rows


def main() -> None:
    from app.adapters.embed import build_embedder
    from app.config import settings
    from app.core.intent import CN2CODE, recognize

    rows = build()
    emb = build_embedder(settings)

    # 用当前引擎跑一遍，标出「规则命中 / 语义 / 低分」，方便看真实占比
    for r in rows:
        d = recognize(r["问题"], emb)
        r["主意图来源"] = d.primary.source
        r["主意图分数"] = round(d.primary.score, 3)
        r["字数"] = len(r["问题"])
        r["长度档"] = "≤15字" if r["字数"] <= 15 else ("16-50字" if r["字数"] <= 50 else ">50字")

    order = {"≤15字": 0, "16-50字": 1, ">50字": 2}
    rows.sort(key=lambda r: (order[r["长度档"]], r["是否复合"]))
    for i, r in enumerate(rows, start=1):
        r["编号"] = f"Q{i:03d}"

    wb = Workbook()
    ws = wb.active
    ws.title = "测评集"
    headers = ["编号", "问题", "字数", "长度档", "主意图", "涉及意图",
               "是否复合", "错别字/ASR", "主意图来源", "主意图分数", "备注"]
    ws.append(headers)
    for r in rows:
        ws.append([r.get(h, "") for h in headers])

    fill = PatternFill("solid", fgColor="1F3864")
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center")
    for i, w in enumerate([7, 66, 6, 10, 12, 20, 9, 16, 12, 10, 14], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:K{ws.max_row}"

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)

    src = Counter(r["主意图来源"] for r in rows)
    print(f"已生成 {OUT}")
    print(f"  总数 {len(rows)}")
    print(f"  规则命中 {src['rule']} 条（{src['rule']/len(rows):.0%}）"
          f"｜语义 {src['semantic']} 条｜低分 {src['low']} 条")
    for k, v in Counter(r["长度档"] for r in rows).items():
        print(f"  长度档 {k}: {v}")
    print(f"  复合 {sum(1 for r in rows if r['是否复合'] == '是')}")
    print(f"  含错别字/ASR {sum(1 for r in rows if r['错别字/ASR'])}")


if __name__ == "__main__":
    main()
