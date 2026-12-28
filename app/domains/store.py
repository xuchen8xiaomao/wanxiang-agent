# -*- coding: utf-8 -*-
"""① 找店导购域：三个技能。

    store.find_name     —— 找某个品牌/店名在哪（实体直连，最精确）
    store.find_category —— 找某类吃的/某类店（品类过滤）
    store.recommend     —— 要推荐（打分排序，没有明确目标）

子意图在**域内**判断：路由层只知道「找店」还是「找餐厅」，
至于用户是想找具体品牌、找品类、还是让我推荐，由域自己看关键词决定。

依赖数据：store / content_block / kb_chunk
依赖能力：core.retrieval（检索）+ core.nlu（卡片组装）
"""

from __future__ import annotations

import re

from .base import DomainRequest, DomainResult, Skill, register

# ---------------------------------------------------------------- 技能声明
FIND_NAME = Skill(
    name="store.find_name",
    domain="store",
    description="用户点名某个品牌或店铺，回答它在哪一层、怎么走",
    intents=["find_store"],
    slots={"name": "店名（用户原话里直接给出）"},
    tools=["store.match_store_names", "store.chunks_by_store"],
    data=["store", "content_block(kind=basic/profile)"],
    available=True,
    use_llm=False,
    output="cards+text",
    fallback="store_empty",
    notes=["店名是硬证据，命中后不再看向量分", "闭店店铺要明确告知闭店，不能出卡片"],
)

FIND_CATEGORY = Skill(
    name="store.find_category",
    domain="store",
    description="按品类找店（火锅/自助餐/化妆品等），支持楼层与品类过滤",
    intents=["find_dining"],
    slots={"category": "品类", "floor": "楼层"},
    tools=["retrieval.search"],
    data=["content_block", "kb_chunk", "store"],
    available=True,
    use_llm=False,
    output="cards+text",
    fallback="fallback",
    notes=["识别到具体品种时只留该品种", "泛化词（餐厅/好吃的）按餐饮大类收敛"],
)

RECOMMEND = Skill(
    name="store.recommend",
    domain="store",
    description="用户没有明确目标，要我们推荐好吃的/好逛的",
    intents=["store_recommend"],
    slots={"category": "品类", "floor": "楼层"},
    tools=["retrieval.search"],
    data=["content_block", "kb_chunk", "store"],
    available=True,
    use_llm=True,
    output="cards+text",
    fallback="fallback",
    notes=["按评分与热门排序，优先出前 5 家", "不要编造资料里没有的门店"],
)

register([FIND_NAME, FIND_CATEGORY, RECOMMEND])

# ---------------------------------------------------------------- 子意图
# 带预算/设施/口味等细约束的找店，也走 recommend（允许 LLM 在给定卡片内权衡说明），
# 而不是只吐一份确定性名单。
RECOMMEND_HINT = re.compile(
    r"推荐|哪家|哪家好|有什么好吃|值得|必吃|榜单|不知道吃|"
    r"人均|预算|以内|以下|不超过|别超过|最多|不超过|"
    r"婴儿车|童车|儿童座椅|宝宝椅|包间|不辣|忌口|性价比|评分.{0,3}(?:以上|高)|"
    r"带娃|亲子|孩子|小孩|儿童|适合.{0,4}(?:小孩|儿童|孩子|宝宝)|家庭聚餐|"
    r"清淡|不油|热乎|暖胃|一个人|一人食|慢慢聊|坐很久|坐得久|久坐|快一点|甜品|"
    r"预算不多|便宜点|实惠|适合.{0,4}(?:聊天|约会|聚餐|一个人)"
)
LOCATE_HINT = re.compile(r"在哪|几楼|几层|哪层|位置|怎么走|怎么去|哪个门|楼层|导航")


def sub_intent(req: DomainRequest) -> str:
    """域内子意图：brand / category / recommend。"""
    q = req.query or ""
    if req.intent == "find_store":
        # 影院是明确品类：直接用确定性的品类结果回答“有没有/在哪”，不让生成模型把口语错字当成未知地点
        if (req.slots or {}).get("category") in ("影院", "电影院"):
            return "category"
        # 问「在哪/几楼」才是找具体品牌；只说「想买件外套」是想让我挑
        return "brand" if LOCATE_HINT.search(q) else "recommend"
    if RECOMMEND_HINT.search(q) or any(k in (req.slots or {}) for k in ("taste", "temperature", "scene", "price_sensitive", "dietary")):
        return "recommend"
    if req.intent == "find_dining" and (req.slots or {}).get("category") in (None, "", "餐饮", "美食", "餐厅"):
        # 没有明确菜系/品类的开放推荐，不能套固定名单；由域内推荐技能根据约束重排后组织回答
        return "recommend"
    return "category"


def skill_of(sub: str) -> Skill:
    return {"brand": FIND_NAME, "recommend": RECOMMEND}.get(sub, FIND_CATEGORY)


# ---------------------------------------------------------------- 执行
def handle(ctx, req: DomainRequest, fused: list, fill, build_cards) -> DomainResult:
    """把检索结果组装成卡片与资料。实体/闭店等判断已在编排层完成。"""
    sub = sub_intent(req)
    sk = skill_of(sub)
    notes = [f"找店域：子意图={sub}（{sk.name}）"]

    if not fused:
        return DomainResult(
            status="no_result",
            reply=fill("抱歉，这个我没查到。您可以拨打{mall_name}服务台电话 {phone} 咨询。"),
            suggestions=["3楼有什么好吃的", "商场有什么活动"],
            trace=notes + ["找店域：检索为空"],
        )

    _advice = getattr(ctx, "dining", None)
    _ranked = getattr(_advice, "ranked", None) or {}
    _generic = bool(getattr(_advice, "generic", False))
    # 有具体体验约束时只展示最匹配的前3家；开放正餐推荐可给5家口碑选择；普通非餐饮找店仍按原逻辑
    cards = build_cards(ctx, fused, limit=(5 if _generic else 3) if _ranked else 5)
    if not cards:
        return DomainResult(status="no_result", reply="", trace=notes + ["找店域：卡片为空"])

    def attribution_line(c) -> str:
        """给生成模型的每条证据都加上明确门店归属，禁止把A店菜品/活动挂到B店。"""
        rating = f"{c.rating:g}分" if getattr(c, "rating", None) else "暂无评分"
        price = f"人均{c.avg_price}元" if getattr(c, "avg_price", None) else "人均未标"
        floor = f"{c.floor}楼" if getattr(c, "floor", None) is not None else "楼层未标"
        snippet = " ".join(str(c.snippet or "").split())[:180]
        return f"【门店：{c.name}｜{c.category or '未分类'}｜{floor}｜{price}｜{rating}】{('资料摘录：' + snippet) if snippet else ''}"

    context = "\n".join(attribution_line(c) for c in cards)
    # 餐饮推荐：把按原文证据/口碑算出的匹配点、未知点交给生成模型，并强制同店归属
    if _ranked:
        _lines = []
        for c in cards:
            info = _ranked.get(c.store_code) or {}
            if not info:
                _lines.append(attribution_line(c))
                continue
            rating = f"{c.rating:g}分" if getattr(c, "rating", None) else "暂无评分"
            price = f"人均{c.avg_price}元" if getattr(c, "avg_price", None) else "人均未标"
            floor = f"{c.floor}楼" if getattr(c, "floor", None) is not None else "楼层未标"
            bits = [f"【门店：{c.name}｜{c.category or '餐饮'}｜{floor}｜{price}｜{rating}】",
                    "推荐依据：" + ("；".join(info.get("matched") or []) or "品类/预算/评分综合匹配")]
            if getattr(c, "snippet", ""):
                bits.append("门店资料：" + " ".join(str(c.snippet).split())[:180])
            if info.get("unknown"):
                bits.append("需注意/不可声称满足：" + "；".join(info["unknown"][:2]))
            _lines.append("；".join(bits))
        context = "以下是本次筛选出的门店，每条资料只属于其标题中标明的门店；不要把一家店的菜品/活动归到另一家店。\n" + "\n".join(_lines)

    def brief(c) -> str:
        bits = [c.name]
        if c.floor:
            bits.append(f"{c.floor} 楼")
        if c.category:
            bits.append(c.category)
        if c.rating:
            bits.append(f"{c.rating} 分")
        if c.avg_price:
            bits.append(f"人均 {c.avg_price} 元")
        return "，".join(bits)

    if sub == "brand":
        seed = f"找到了：{brief(cards[0])}。"
    elif sub == "category" and cards and cards[0].category in ("电影院", "影院"):
        seed = f"有的，{brief(cards[0])}。就在商场内，可以安排看电影；具体场次可向前台或影院确认。"
    else:
        seed = "为您找到 {} 家：\n".format(len(cards)) + "\n".join(
            f"· {brief(c)}" for c in cards[:5])

    notes.append(f"找店域：出卡片 {len(cards)} 张")
    return DomainResult(
        status="ok",
        cards=[c.__dict__ for c in cards],
        context=context,
        seed=seed,
        store_names=[c.name for c in cards],
        trace=notes,
    )
