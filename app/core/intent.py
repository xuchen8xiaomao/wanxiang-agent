# -*- coding: utf-8 -*-
"""意图识别（唯一实现）。

以前有两套：
    core/nlu.classify   —— 线上用的：规则命中即返回，向量用库里存的旧向量
    intent_svc.analyze  —— 面板用的：规则+语义合并，多标签

两份逻辑不一致，导致「面板测的不是线上跑的」。现在合并到这里，
pipeline 和节点测试面板都调本模块。

判定顺序：
    1. 规则命中（高精度，直接给 1.0）→ 可命中多个，用于复合意图
    2. 语义相似度（bge-m3 向量 vs 意图例句）→ 补足，最多 3 个标签
输出：按置信度降序的意图列表 + 依据说明
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import numpy as np
import psycopg

from app.config import settings

# 意图中文名 → 编码（面板用中文列名，这里做映射）
CN2CODE = {
    "找餐厅": "find_dining",
    "找店铺": "find_store",
    "找设施": "find_facility",
    "停车规则": "parking_rule",
    "停车缴费": "parking_fee",
    "缴费": "payment_pay",
    "商场信息": "mall_info",
    "会员规则": "member_info",
}

# 规则：顺序即优先级。命中多个时全部保留（复合意图靠这个）
RULES: list[tuple[str, str]] = [
    # 表单型服务：放在最前，避免被「发票」类词抢走
    # 车位预约要先于「预约」，否则"预约车位"会被餐厅预约的"预约"抢先
    (r"车位预约|预约车位|预留车位|留个车位|订个车位|约个车位|VIP车位|预约停车|停车预约|帮我留车位", "parking_reserve"),
    (r"预约|订位|订座|留位", "service_reserve"),
    (r"开发票|要发票|开个发票|开具发票", "service_invoice"),
    (r"退换货?|退货|退款|申请退|要退|想退|能退吗|能退么|换货", "after_sale_return"),
    (r"领券|优惠券怎么|券在哪领|怎么领券|领一张|抢券", "activity_coupon"),
    (r"带我去|带我过去|指个路|怎么过去|导航开一下", "service_navigate"),
    (r"余额|积分还有|积分还剩|还剩多少|多少积分|我有多少分|券还有", "member_balance"),
    (r"计费|收费|停车.{0,6}(怎么算|怎么收)|发票|临牌|跨天|免费停车|会员停车|包月|月卡|封顶|停车规则|"
     r"几层停车|车位满|挪车|堵住|VIP车位|残疾人|军警|新能源|充电免|限高|停车券|"
     r"缴费后|出场|车位有多少|车位分布|免费时长|无感支付", "parking_rule"),
    (r"停车费多少|停车多少钱|停车多少|查停车费|停车费查|停车缴费|"
     r"停多久|停车订单|停车费|我的车|找车", "parking_fee"),
    # 缴费支付：放在停车规则之后，避免「无感支付/缴费后」被误判为支付动作
    (r"支付|付款|买单|结账|扫码付|立即缴|马上缴|现在缴|现在付|帮我缴|我要缴|去缴|缴费", "payment_pay"),
    (r"母婴室|洗手间|卫生间|厕所|寄存|充电宝|轮椅|婴儿车|失物|服务台在哪|服务台怎么走|"
     r"无障碍|宠物车|尿布|网约车|打车|出租车|停车入口|停车场|车库", "find_facility"),
    # 到店交通/路线：问「怎么去商场/怎么来最方便」是商场信息，不是找某个店铺（find_store）。
    # 必须放在下面含「怎么去」的 find_store 规则之前，避免一级规则判成 find_store 后再靠 LLM 兜底摇摆。
    (r"怎么去商场|怎么来商场|怎么到商场|去商场怎么|来商场怎么|到商场怎么|"
     r"怎么去.{0,6}(?:最方便|最方面|方便|方便点)|怎么来.{0,6}(?:最方便|最方面|方便)|"
     r"怎么去商场最|到商场最(?:方便|方面)|去商场.{0,4}(?:路线|交通|方便)|交通.{0,4}(?:去|到|来)商场", "mall_info"),
    # 购物/找商品：和餐饮同为 B 链路，但通常语气更具体（买衣服/羽绒服/逛街）。放在餐饮前，
    # 让“逛街买羽绒服，顺便吃饭”的主意图落在购物，吃饭作为并列第二意图由多意图编排合并。
    (r"逛街|购物|想买|买.{0,8}(羽绒服|外套|大衣|衣服|服装|鞋|靴|包|裙|裤|化妆品|护肤品|香水|口红|首饰|手表|手机|电脑|耳机|玩具|礼物|运动装备)|"
     r"羽绒服|羽绒|外套|大衣|风衣|羽绒背心|毛衣|卫衣|衬衫|连衣裙|半身裙|牛仔裤|运动鞋|球鞋|皮鞋|靴子|童装|连衣裙|"
     r"化妆品|护肤品|面霜|精华|口红|香水|彩妆|面膜|首饰|黄金|珠宝|腕表|手表|"
     # 影院/休闲娱乐也是“找门店/找去处”，归入 B 链路的 find_store；不能只命中“吃”而漏掉电影
     r"看电影|电影票|电影院|电影|影城|影院|IMAX|影厅|演出|KTV|唱歌|溜冰|滑冰|健身", "find_store"),
    # 只保留餐饮动作/品类；孩子、亲子、带娃是人群背景，不是找餐厅的证据（买童装、找母婴室也常出现）
    (r"吃|餐厅|火锅|饭店|饭馆|好吃|美食|聚餐|小聚|面馆|日料|"
     r"西餐|轻食|茶饮|咖啡|甜品|自助|烧烤|川菜|粤菜|烤肉|小吃", "find_dining"),
    (r"在哪|怎么走|怎么去|几楼|几层|哪层|位置|导航|哪个门|从哪|带我去", "find_store"),
    (r"营业时间|几点关|几点开|几点下班|wifi|停车吗|会员日|有几个门|能带宠物", "mall_info"),
    (r"会员|积分|卡级|等级|级别|升级|升卡|保级|降级|权益|星卡|白金|金卡|银卡|黑金|亲情卡|累计消费|消费门槛|成长值|"
     r"抵扣|券包|优惠券|时尚星|生日礼|注销|补办|手机号换了", "member_info"),
]

ROUTE_OF = {
    "find_dining": "B", "find_store": "B", "find_facility": "B",
    "parking_rule": "C", "mall_info": "C", "member_info": "C",
    "parking_fee": "A", "payment_pay": "A",
    "service_reserve": "X", "service_invoice": "X",
    "parking_reserve": "X",
    "activity_coupon": "X", "after_sale_return": "X",
    "service_navigate": "X", "member_balance": "X",
}

_CACHE: dict = {}


def _load(embedder):
    """加载意图例句及其向量（带 5 分钟缓存）。

    prod：从 intent_sample 表读（库里的旧向量不用，重新编码）。
    demo：从 data/intent_samples.json 读（内存模式，不依赖数据库）。

    注意：库里 intent_sample.embedding 是旧的 hash 向量，不能直接用，
    这里每次都用当前 embedder 重新编码，保证和检索用的是同一个模型。
    """
    key = getattr(embedder, "name", "unknown")
    cache = _CACHE.get(key)
    if cache and time.time() - cache[0] < 300:
        return cache[1], cache[2]

    if settings.mode != "prod":
        # demo / 内存模式：例句来自 data/intent_samples.json
        from app import demo_data

        samples: dict = demo_data.INTENT_SAMPLES
        codes, texts = [], []
        for code, examples in samples.items():
            for t in examples:
                codes.append(code)
                texts.append(t)
    else:
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT i.code, s.text
                         FROM intent_sample s JOIN intent i ON i.id = s.intent_id
                        ORDER BY i.code, s.id"""
                )
                rows = cur.fetchall()
        codes = [r[0] for r in rows]
        texts = [r[1] for r in rows]
    vecs = embedder.encode(texts) if texts else np.zeros((0, 1024), dtype=np.float32)
    _CACHE[key] = (time.time(), codes, vecs)
    return codes, vecs


@dataclass
class Prediction:
    intent: str
    route: str
    score: float
    source: str          # rule / semantic / low


@dataclass
class Decision:
    """一次意图识别的完整结果。线上和面板拿的是同一个对象。"""
    text: str
    intents: list[Prediction]        # 多标签，按置信度降序
    primary: Prediction              # 第一个（线上默认用它）
    need_escalate: bool = False      # 置信度不足，建议升级大模型
    why: str = ""

    @property
    def route(self) -> str:
        return self.primary.route

    @property
    def intent(self) -> str:
        return self.primary.intent


def recognize(text: str, embedder, threshold: float = 0.66,
              tau_accept: float = 0.62, max_labels: int = 3) -> Decision:
    """意图识别的唯一入口。

    返回 Decision：既有主意图（线上用），也有完整多标签列表（复合意图用）。
    阈值只决定主意图是否可信，不影响多标签列表。
    """
    from app.services.query_preprocess import strip_context, strip_temporal_background
    work_text = strip_context(text)
    # “吃完饭有电影看吗”里的“吃完饭”只是时间背景，不是餐饮需求；规则与语义都用去除该背景后的业务文本
    intent_text = strip_temporal_background(work_text)
    codes, mat = _load(embedder)
    qv = embedder.encode([intent_text])[0]

    sims: dict[str, float] = {}
    if len(mat):
        per = mat @ qv
        for code, s in zip(codes, per.tolist()):
            sims[code] = max(sims.get(code, 0.0), s)

    rule_hits: list[str] = []
    for pat, code in RULES:
        if code not in rule_hits and re.search(pat, intent_text):
            rule_hits.append(code)
        if len(rule_hits) >= max_labels:
            break

    preds: list[Prediction] = [
        Prediction(c, ROUTE_OF.get(c, "C"), 1.0, "rule") for c in rule_hits
    ]
    for code, s in sorted(sims.items(), key=lambda kv: -kv[1]):
        if len(preds) >= max_labels:
            break
        if code in rule_hits or s < tau_accept:
            continue
        preds.append(Prediction(code, ROUTE_OF.get(code, "C"), round(s, 3), "semantic"))

    # 去了完成态背景后已无任何真实餐饮词时，语义层可能仍受原句“饭吃”触发 find_dining；
    # 该候选只是历史背景的残影，必须剔除，避免看似“多意图”并在面板/编排里误带餐饮需求。
    if work_text != intent_text:
        _dining_pat = next((pat for pat, code in RULES if code == "find_dining"), None)
        if _dining_pat and not re.search(_dining_pat, intent_text):
            _without = [p for p in preds if p.intent != "find_dining"]
            if _without:
                preds = _without

    if not preds:
        best = max(sims.items(), key=lambda kv: kv[1]) if sims else ("mall_info", 0.0)
        preds = [Prediction(best[0], ROUTE_OF.get(best[0], "C"), round(best[1], 3), "low")]

    top = preds[0]
    # 主意图是否可信：规则命中可信；语义要看阈值
    sem_ranked = sorted(((c, s) for c, s in sims.items() if s >= tau_accept), key=lambda kv: -kv[1])
    sem_top = sem_ranked[0][0] if sem_ranked else ""
    if top.source == "rule":
        # 规则只给候选与优先级提示。多个规则同时命中、或规则与高置信语义明显冲突时，
        # 标记为需要第二级复核（主意图/主次排序由 LLM 通读原句决定）。
        conflict = bool(sem_top and sem_top != top.intent and sem_ranked[0][1] >= 0.68)
        if len(rule_hits) >= 2:
            need = True
            why = f"命中多个规则候选 {rule_hits} → 需复核主次与主意图"
        elif conflict:
            need = True
            why = f"规则主意图 {top.intent} 与语义首选 {sem_top}（{sem_ranked[0][1]:.2f}）冲突 → 需复核"
        else:
            need = False
            why = f"规则命中 → {top.intent}"
    else:
        # mall_info 是通用兜底类，域外问题（天气/写诗/闲聊）的语义最高分也常落在它上面，
        # 因此对它保留更严格门槛；其余业务意图使用标定后的 threshold。
        effective_threshold = max(threshold, 0.72) if top.intent == "mall_info" else threshold
        if top.score < effective_threshold:
            need = True
            why = f"语义最高 {top.score:.2f} 低于 {top.intent} 阈值 {effective_threshold:.2f}"
            # 不可信时**主意图**换成 mall_info（走通用问答兜底），
            # 但多标签列表保持原样——面板和复合意图分发都需要真实的候选。
            top = Prediction("mall_info", "C", top.score, "low")
        else:
            need = False
            why = f"语义最像 {top.intent}（{top.score:.2f}）"
            # 高分不等于高置信：通用 mall_info 或 top1/top2 差距很小都交 LLM 通读判定
            second_score = sem_ranked[1][1] if len(sem_ranked) > 1 else 0.0
            if top.intent == "mall_info" and top.score < 0.82:
                need = True
                why += f"；通用类置信不足 0.82 → 交 LLM 复核"
            elif len(sem_ranked) > 1 and top.score - second_score < 0.025 and top.score < 0.88:
                need = True
                why += f"；与次候选 {sem_ranked[1][0]}（{second_score:.2f}）差距过小 → 交 LLM 复核"

    # 原句缺少业务对象/指代不明：即使向量偶有高分也不直接执行猜测结果，交 LLM 判断是否需要澄清
    _VAGUE = (
        r"^(?:一年|每年|一年下来|全年)[^，。；]{0,10}(?:要花|需要花|得花|花|消费)[^，。；]{0,5}(?:多少|几[万千]?)(?:才够|才够用|够不够|够吗)?[？?]?$",
        r"^(?:我)?朋友让我帮他问问[。？?！!]*$",
        r"^(?:这个|那个|它)?(?:怎么|咋)(?:退掉|取消|处理掉|弄掉)[。？?！!]*$",
        r"^(?:这个|那个)?(?:还)?(?:需要|要)(?:补|交|付|续)(?:多少|吗)[？?]?$",
    )
    if not need and any(re.search(p, work_text) for p in _VAGUE):  # 歧义看原句，不受时间背景清洗影响
        need = True
        why += "；原句缺少明确业务对象或指代不清 → 交 LLM 判断是否先澄清"

    return Decision(text=text, intents=preds, primary=top,
                    need_escalate=need, why=why)


def analyze(text: str, embedder, tau_accept: float = 0.62) -> list[dict]:
    """兼容面板：只要多标签列表。"""
    d = recognize(text, embedder, tau_accept=tau_accept)
    return [{"intent": p.intent, "route": p.route,
             "score": p.score, "source": p.source} for p in d.intents]


def expected_codes(涉及意图: str, 主意图: str) -> list[str]:
    """面板用：把中文意图列转成编码。"""
    raw = (涉及意图 or "").replace(" ", "")
    parts = [p for p in raw.split("+") if p]
    codes = [CN2CODE[p] for p in parts if p in CN2CODE]
    if not codes:
        c = CN2CODE.get((主意图 or "").strip())
        if c:
            codes = [c]
    return codes
