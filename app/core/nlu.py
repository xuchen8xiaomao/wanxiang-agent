# -*- coding: utf-8 -*-
"""自然语言处理层：规则常量、槽位抽取、意图分类、融合与精排。

从 pipeline.py 拆出来的目的只有一个：**定位**。
想改「意图怎么识别」「怎么融合排序」，只开这个文件，
不用在 900 行的流程编排里翻。

本模块不含流程控制，只提供纯函数与常量。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from app import demo_data
from app.services.member_benefits import detect_level
from app.services.store_media import enrich_cards

# ---------------------------------------------------------------- 规则分流
# 意图规则的唯一来源在 app/core/intent.py（线上 recognize 与实际路由都用它）。
# 这里不再维护第二份规则表，只做兼容导出：旧代码 `from app.core.nlu import RULES, ROUTE_OF` 仍可用，
# 但改规则只需改 intent.py 一处。
from app.core.intent import RULES, ROUTE_OF  # noqa: E402

NAME_OF = {code: name for code, _route, name, _slots in demo_data.INTENTS}

COMPLAINT = r"投诉|差评|垃圾|骗子|举报|退货|维权|态度差|态度太差|服务差|不满意|吐槽|生气"
GREETING = r"^(你好|您好|hi|hello|在吗|有人吗)[~!！。.\s]*$"

CATEGORY_WORDS = {
    # 娱乐品类放前面：混合问法“吃完饭有电影看吗”的主意图是找影院，不能被泛化词“吃”抢成餐饮品类
    "看电影": "影院", "电影票": "影院", "电影院": "影院", "电影": "影院", "影城": "影院", "影院": "影院", "IMAX": "影院", "影厅": "影院",
    "溜冰": "溜冰/滑雪场馆", "滑冰": "溜冰/滑雪场馆", "健身": "健身", "KTV": "休闲娱乐", "唱歌": "休闲娱乐",
    "火锅": "火锅", "川菜": "川菜", "日料": "日料", "粤菜": "粤菜", "西餐": "西餐",
    "烧烤": "烧烤", "面食": "面食", "面馆": "面食", "轻食": "轻食",
    "餐饮": "餐饮", "餐厅": "餐饮", "吃": "餐饮",
    "饮品": "饮品", "奶茶": "饮品", "茶饮": "饮品", "咖啡": "饮品",
    "儿童": "儿童", "母婴": "儿童", "亲子": "儿童", "乐园": "乐园",
    "零售": "零售", "服装": "服饰", "服饰": "服饰", "数码": "数码",
    "超市": "超市", "影院": "影院", "健身": "健身", "美发": "美发",
}

# 购物细类词 → 店铺细分分类（store.store_category）。与“餐饮”槽位分开存，
# 因为一句话可能同时有「买羽绒服」和「吃个饭」两个品类需求，各自检索时用自己的品类。
SHOP_CATEGORY_WORDS = {
    "羽绒服": "服饰鞋包", "羽绒": "服饰鞋包", "羽绒背心": "服饰鞋包", "外套": "服饰鞋包",
    "大衣": "服饰鞋包", "风衣": "服饰鞋包", "毛衣": "服饰鞋包", "卫衣": "服饰鞋包",
    "衬衫": "服饰鞋包", "连衣裙": "服饰鞋包", "半身裙": "服饰鞋包", "牛仔裤": "服饰鞋包",
    "裤子": "服饰鞋包", "西装": "服饰鞋包", "运动鞋": "服饰鞋包", "球鞋": "服饰鞋包",
    "皮鞋": "服饰鞋包", "靴子": "服饰鞋包", "童装": "服饰鞋包", "背包": "服饰鞋包",
    "手袋": "服饰鞋包", "童鞋": "服饰鞋包", "衣服": "服饰鞋包", "服装": "服饰鞋包",
    "服饰": "服饰鞋包", "鞋子": "服饰鞋包", "包包": "服饰鞋包",
    "化妆品": "化妆品", "护肤品": "化妆品", "护肤": "化妆品", "面霜": "化妆品",
    "精华": "化妆品", "口红": "化妆品", "香水": "化妆品", "彩妆": "化妆品", "面膜": "化妆品",
    "黄金": "黄金首饰", "珠宝": "综合珠宝首饰", "首饰": "综合珠宝首饰", "腕表": "钟表",
    "手表": "钟表", "奢侈品": "奢侈品",
}

# 意图 → 允许检索的内容类型。这是精度最关键的一处：
# 找设施就只能出设施，不能把餐厅混进来。
KIND_HINT = {
    "find_dining": ["basic", "profile", "dish", "activity"],
    "find_store": ["basic", "profile"],
    "find_facility": ["facility"],
    "parking_rule": ["faq"],
    # 商场基础信息除 FAQ 外，出入口/地铁/公交/服务台等常以 facility 形式录入（如「西门靠近地铁2号线」）
    "mall_info": ["faq", "facility"],
    "member_info": ["faq"],
}

# 名称类查询：问的是"某个东西在哪"，精确匹配比语义相似更可靠
NAME_INTENTS = {"find_store", "find_facility"}

# 领域词表：给关键词那一路提供稳定的锚点，弥补口语与书面语的字面差异。
INTENT_TERMS = {
    "parking_rule": ["计费", "收费", "发票", "临牌", "跨天", "封顶", "停车"],
    "mall_info": ["营业时间", "服务台", "充电宝", "寄存", "wifi", "母婴", "失物",
                  "地铁", "公交", "入口", "出入口", "西门", "东门", "南门", "北门", "怎么去", "怎么走", "打车", "停车场"],
    "member_info": ["会员", "积分", "卡级", "银卡", "金卡", "白金", "星卡", "权益", "升级"],
    "find_facility": ["母婴室", "寄存", "充电宝", "电梯", "服务台", "停车场", "卫生间",
                      "轮椅", "无障碍", "尿布", "婴儿车", "宠物车", "失物"],
}

# 提问时要去掉的疑问成分，帮关键词那一路抽出实体（如「蜀大侠在哪」→「蜀大侠」）
QUESTION_NOISE = re.compile(
    r"^(请问|帮我|我想|我要|想找|找家|能不能|可以|有没有)"
    r"|(什么|哪些|怎么|如何|哪个|哪里|在哪|怎么走|怎么去|几楼|几层|哪层|位置|导航|"
    r"推荐|一下|的地方|的店|吗|呢|啊|的|在|？|\?|，|,|。|！|!)[？?，,。！!\s]*$"
)

FLOOR_CN = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
            "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def extract_slots(text: str) -> dict:
    """槽位抽取：有明确模式的一律用规则，比模型又快又准。"""
    slots: dict = {}

    m = re.search(r"(\d+)\s*[楼层Ff]", text)
    if m:
        slots["floor"] = int(m.group(1))
    else:
        m = re.search(r"([一二三四五六七八九十])\s*楼", text)
        if m:
            slots["floor"] = FLOOR_CN[m.group(1)]

    m = re.search(r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼][A-Za-z][0-9A-Za-z]{5}", text)
    if m:
        slots["plate"] = m.group(0).upper()

    for word, cat in CATEGORY_WORDS.items():
        if word in text:
            slots["category"] = cat
            break

    # 购物细类单独存槽位（可能与 category=餐饮 同时存在），供找店意图检索时使用
    for word, cat in SHOP_CATEGORY_WORDS.items():
        if word in text:
            slots["shop_category"] = cat
            break

    if re.search(r"带娃|亲子|孩子|儿童|宝宝|小朋友", text):
        slots["need"] = "亲子"

    # 用餐/到店预算上限：「人均别超过100」「预算150以内」「最多人均80」
    budget_pat = (
        r"(?:人均|预算|花费|价格|价位)[^，。；！？\n]{0,12}?"
        r"(?:别超过|不要超过|不超过|最多|不高于|低于|不到|控制在|≤|<=)\s*(\d+(?:\.\d+)?)"
    )
    m = re.search(budget_pat, text)
    if not m:
        m = re.search(
            r"(?:人均|预算|花费|价格|价位)[^，。；！？\n]{0,12}?(\d+(?:\.\d+)?)\s*(?:元|块)?\s*(?:以内|以下|之内|封顶)",
            text,
        )
    if not m:
        m = re.search(r"(?:预算|人均最多|最多人均|最多花费)\s*(\d+(?:\.\d+)?)\s*(?:元|块)?", text)
    if m:
        try:
            slots["max_price"] = int(float(m.group(1)))
        except Exception:
            pass

    # 场所设施约束：这些是“对餐厅/门店的要求”，不是要找设施本身。
    amenities: list[str] = []
    if re.search(r"放.{0,3}婴儿车|婴儿车.{0,5}(?:进|放|推)|可推婴儿车|童车|宝宝推车|带婴儿车", text):
        amenities.append("可放婴儿车/童车")
        slots.setdefault("need", "亲子")
    if re.search(r"宝宝椅|儿童餐椅|儿童座椅|宝宝座椅", text):
        amenities.append("儿童座椅/宝宝椅")
        slots.setdefault("need", "亲子")
    if amenities:
        slots["amenities"] = amenities

    # ---- 餐饮体验约束：口味、温度、用餐场景、价格敏感度、出餐速度 ---------------- 
    # 只保存用户明确表达的需求；“不辣/清淡/久坐/一人食”等不依赖模型猜测。
    taste: list[str] = []
    if re.search(r"清淡|不油(?:腻)?|少油|清爽|不腻", text):
        taste.append("清淡")
    if re.search(r"不辣|不要辣|免辣|不吃辣", text):
        taste.append("不辣")
    if re.search(r"(?:想吃|来点|要|吃点|喜欢).{0,3}甜|甜的|甜品|蛋糕|冰淇淋|雪糕", text):
        taste.append("甜")
    if re.search(r"重口|麻辣|香辣|想吃辣|辣一点|辣的", text) and "不辣" not in taste and "不要辣" not in text:
        taste.append("辣")
    if taste:
        slots["taste"] = taste
    if re.search(r"热乎|热的|热腾腾|暖胃|暖和|想喝汤|想喝点汤", text):
        slots["temperature"] = "热食"
    scenes: list[str] = []
    if re.search(r"一个人|一人食|一人吃|独自|单人(?:餐|套餐|来)|就我自己", text):
        scenes.append("一人食")
    if re.search(r"坐很久|坐得久|坐久|坐一会儿|坐一下|慢慢聊|久坐|聊很久|能待久|待久一点", text):
        scenes.append("久坐聊天")
    if re.search(r"时间(?:比较|很)?紧|赶时间|快一点|快点|很快|着急|马上就要", text):
        scenes.append("快出餐")
    if re.search(r"约会|两个人|情侣|二人世界", text):
        scenes.append("约会")
    if scenes:
        slots["scene"] = scenes
    if re.search(r"预算不多|预算有限|便宜(?:一点|点)?|实惠|性价比|平价|不要太贵|别太贵|省钱", text):
        slots["price_sensitive"] = True
    if re.search(r"素食|吃素|全素|忌口", text):
        slots["dietary"] = ["素食"] if re.search(r"素食|吃素|全素", text) else ["有忌口"]
    # 家庭/宝宝是同行人群，不是找餐厅或找设施的充分条件
    if re.search(r"带孩子|带小孩|带娃|亲子|宝宝|小朋友|儿童", text):
        slots.setdefault("party", "亲子")
    elif re.search(r"和家人|带家里人|带父母|和家人一起", text):
        slots.setdefault("party", "家庭")

    # 会员等级槽位：用户原话里提到就识别（如「我是黑金卡会员」）。
    # 已登录用户的真实卡级由 pipeline 用账户资料覆盖，不拿自述当账户事实。
    level = detect_level(text)
    if level:
        slots["member_level"] = level

    return slots


def _strip_noise(text: str) -> str:
    """反复剥离疑问成分，直到稳定（「优衣库在几楼」→「优衣库」）。"""
    prev = None
    cur = text.strip()
    for _ in range(4):
        if cur == prev:
            break
        prev = cur
        cur = QUESTION_NOISE.sub("", cur).strip()
    return cur


def expand_terms(text: str, intent: str = "") -> list[str]:
    """关键词扩展：口语词补同义词 + 领域词表 + 去疑问成分抽实体。"""
    terms: list[str] = []

    # ① 去掉疑问成分后的核心串（「蜀大侠在哪」→「蜀大侠」）
    core = _strip_noise(text)
    if len(core) >= 2:
        terms.append(core)

    # ② 原始分段
    terms.extend(t for t in re.split(r"[\s，。？！,?!、]+", text) if len(t) >= 2)

    # ③ 同义词扩展
    for word, syns in demo_data.SYNONYMS.items():
        if word in text:
            terms.extend(syns)

    # ④ 领域词表：意图确定后，补该领域的锚点词
    for term in INTENT_TERMS.get(intent, []):
        if term in text or any(s in text for s in demo_data.SYNONYMS.get(term, [])):
            terms.append(term)

    terms = [t for t in dict.fromkeys(terms) if len(t) >= 2]
    return terms[:12]


def classify(store, text: str, vec: np.ndarray, threshold: float):
    """先规则、后向量。返回 (意图, 链路, 置信度, 依据)。"""
    for pattern, code in RULES:
        if re.search(pattern, text):
            return code, ROUTE_OF[code], 1.0, f"规则命中 {pattern}"

    samples = store.intent_samples()
    if not samples:
        return "mall_info", "C", 0.0, "无样本，落兜底"

    codes = [c for c, _ in samples]
    mat = np.vstack([v for _, v in samples])
    sims = mat @ vec
    best = int(np.argmax(sims))
    score = float(sims[best])
    if score < threshold:
        return "mall_info", "C", score, f"向量最高 {score:.2f} 低于阈值"
    code = codes[best]
    return code, ROUTE_OF[code], score, f"向量最像「{code}」{score:.2f}"


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"\s+", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _dice(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def rerank_by_title(fused: list[tuple], question: str) -> list[tuple]:
    """用「问题 ↔ 条目标题」的字符 bigram 相似度重排。

    为什么需要：FAQ 标题里「会员」「积分」「停车」高度重名，
    只靠关键词命中数和向量分，很容易把「积分卡和银卡区别」排到
    「积分会清零吗」前面。bigram 重合度对中文短句更敏感。
    """
    if not fused:
        return fused
    qb = _bigrams(question)
    max_score = max(s for _c, s in fused) or 1.0

    def sim(chunk) -> float:
        title = chunk.text.split("：")[0]
        # 标题用 Dice 相似度；正文很长，改用「问题被覆盖率」更合理
        title_sim = _dice(qb, _bigrams(title))
        tb = _bigrams(chunk.text)
        cover = len(qb & tb) / len(qb) if qb else 0.0
        return max(title_sim, 0.9 * cover)

    ordered = sorted(
        fused,
        key=lambda cs: 0.6 * sim(cs[0]) + 0.4 * (cs[1] / max_score),
        reverse=True,
    )
    return ordered


def rrf_fuse(rankings, k: int = 60) -> list[tuple]:
    """倒数排名融合。

    rankings 里每项是 (结果列表, 权重)。关键词那一路给更高权重：
    品牌名、业态这类精确词的可信度高于语义相似度。
    """
    scores: dict[int, float] = {}
    by_id: dict[int, object] = {}
    for item in rankings:
        ranking, weight = item if isinstance(item, tuple) else (item, 1.0)
        for rank, (chunk, _score) in enumerate(ranking, start=1):
            by_id[chunk.block_id] = chunk
            scores[chunk.block_id] = scores.get(chunk.block_id, 0.0) + weight / (k + rank)
    ordered = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [(by_id[cid], s) for cid, s in ordered]


@dataclass
class Card:
    store_code: str | None
    name: str
    floor: int | None
    category: str
    avg_price: int
    rating: float
    tags: list[str] = field(default_factory=list)
    snippet: str = ""
    image: str = ""
    intro: str = ""
    offer: str = ""


@dataclass
class Ctx:
    cfg: object
    store: object
    embedder: object
    mall: dict | None = None


B_KINDS = ["profile", "dish", "activity", "facility"]


def _cards_from_chunks(ctx: Ctx, fused: list[tuple], limit: int = 5) -> list[Card]:
    grouped: dict[str, list] = {}
    for chunk, _score in fused:
        key = chunk.store_code or f"facility:{chunk.block_id}"
        grouped.setdefault(key, []).append(chunk)

    cards: list[Card] = []
    for key, chunks in list(grouped.items())[:limit]:
        if key.startswith("facility:"):
            first = chunks[0]
            cards.append(
                Card(
                    store_code=None, name=first.text.split("：")[0],
                    floor=first.floor, category="设施", avg_price=0,
                    rating=0.0, tags=["设施"], snippet=first.text,
                )
            )
            continue
        info = ctx.store.stores_by_code([key]).get(key)
        if info is None:
            continue
        # 卡片上展示「店铺分类」（细分，如自助餐/四川火锅），比业态更有信息量；
        # 拿不到就用业态兜底。
        fine = next((ch.biz_category for ch in chunks if ch.biz_category), "")
        cat_label = fine or info.category
        tags = [cat_label]
        if info.is_hot:
            tags.append("网红")
        if info.rating:
            tags.append(f"{info.rating}分")
        # 卡片给生成模型的摘录要选最能代表这家店的资料：优先店铺介绍/基础信息，不能碰巧由某个菜品
        # 或活动当第一条就把整张卡说成那道菜（后续 context 还会加明确门店标题与归属约束）。
        _kind_rank = {"profile": 0, "basic": 1, "activity": 2, "dish": 3}
        _best = min(enumerate(chunks), key=lambda pair: (_kind_rank.get(getattr(pair[1], "kind", ""), 9), pair[0]))[1]
        cards.append(
            Card(
                store_code=info.code, name=info.name, floor=info.floor,
                category=cat_label, avg_price=info.avg_price,
                rating=info.rating, tags=tags,
                snippet=" ".join(str(_best.text or "").split())[:180],
            )
        )
    # 补齐图片、店铺介绍、门店优惠（失败不影响原有卡片）
    try:
        enrich_cards(ctx.store, cards)
    except Exception:
        pass
    return cards


