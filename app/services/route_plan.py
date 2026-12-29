# -*- coding: utf-8 -*-
"""逛商场路线规划。

不做精确动线（那需要室内地图中台接口），只做「去哪几层、逛哪几家、各停留多久」。
算法是确定性的，便于解释和测试；最终话术与时间流程图由 visit_guide 组装。

规则：
  1. 偏好 → 业态映射（会员偏好标签或用户原话）
  2. 按偏好分组轮转选店：每组先选评分最高，避免高分餐厅把名额吃光
  3. 同一品牌 / 同一细分品类优先不重复，同一层最多 2 家
  4. 楼层从下到上排序（给了起点层则从起点向上，再绕回低层）
  5. 时长均分给各站点，单站 25–80 分钟，站点间留步行时间
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

# 偏好 → (一级分类, 二级业态关键词)
PREF_MAP: dict[str, tuple[list[str], list[str]]] = {
    "亲子": (["儿童亲子", "娱乐休闲"], ["儿童", "母婴", "玩具", "游乐", "冰场", "溜冰", "滑雪", "乐园", "亲子"]),
    "轻食": (["餐饮美食"], ["咖啡", "茶饮", "甜品", "面包", "小吃"]),
    "美食": (["餐饮美食"], []),
    "美妆": (["时尚零售", "生活服务"], ["化妆品", "美肤", "美甲", "美发", "护理"]),
    "奢侈品": (["时尚零售"], ["奢侈品", "钟表", "珠宝"]),
    "运动": (["时尚零售"], ["运动", "户外"]),
    "数码": (["时尚零售"], ["数码", "电器", "手机"]),
    "服饰": (["时尚零售"], ["服装", "服饰", "鞋", "包"]),
    # 同行关系/目的型场景：同样走偏好分组轮转，不改变硬约束与楼层动线规则。
    "约会": (["餐饮美食", "娱乐休闲", "时尚零售"], ["西餐", "牛排", "咖啡", "甜品", "影院", "电影", "珠宝", "香水", "香氛"]),
    "聚会": (["餐饮美食", "娱乐休闲"], ["火锅", "烧烤", "烤肉", "自助", "朝韩料理", "西餐", "餐吧", "酒馆", "咖啡", "甜品", "影院", "电影", "休闲娱乐", "溜冰", "滑冰", "KTV", "唱歌"]),
}

# 自然说法 → 规划偏好。chip 发的是规范消息，用户自己打字“带孩子/想买衣服/情侣约会”也能命准。
PREF_SYNONYMS: dict[str, tuple[str, ...]] = {
    "亲子": ("亲子", "带孩子", "带娃", "带小朋友", "儿童"),
    "轻食": ("轻食", "清淡", "沙拉", "健康餐"),
    "美食": ("美食", "吃点好的", "吃顿好的", "好好吃"),
    "美妆": ("美妆", "护肤", "彩妆", "化妆品", "香水"),
    "奢侈品": ("奢侈品", "大牌", "高端购物"),
    "运动": ("运动", "户外", "徒步", "健身"),
    "数码": ("数码", "手机", "电脑", "智能设备"),
    "服饰": ("服饰", "买衣服", "衣服", "穿搭", "服装", "鞋包"),
    "约会": ("约会", "情侣", "另一半", "纪念日"),
    "聚会": ("聚会", "小聚", "聚餐", "朋友聚会", "朋友一起", "闺蜜", "哥们"),
}

# 没提取到偏好、也没有会员画像时的默认组合：吃 + 逛 + 美
DEFAULT_PREFS = ["美食", "服饰", "美妆"]

# 站点间预留的步行/找店时间（分钟）
WALK_MINUTES = 5

DURATION_HINT = {
    "半小时": 0.5, "一小时": 1, "1小时": 1, "两小时": 2, "2小时": 2,
    "三小时": 3, "3小时": 3, "半天": 4, "一下午": 3.5, "下午": 3.5,
    "一上午": 3, "上午": 3, "一天": 8, "全天": 8,
}


@dataclass
class Stop:
    store_code: str
    name: str
    floor: int
    category: str
    rating: float
    is_hot: bool
    minutes: int
    reason: str
    # 以下由 visit_guide 补齐（保留默认值，旧调用方不受影响）
    start_at: str = ""
    end_at: str = ""
    image: str = ""
    intro: str = ""
    offer: str = ""
    matched_prefs: list[str] | None = None
    avg_price: int = 0
    queue_tip: str = ""


def detect_hours(text: str) -> Optional[float]:
    """识别用户说的时长；没说返回 None（由调用方按当前时段决定）。"""
    for k, v in DURATION_HINT.items():
        if k in text:
            return v
    return None


def detect_prefs(text: str) -> list[str]:
    """从明确话语里提取本轮偏好，按 PREF_MAP 顺序去重；不把默认节奏当用户画像。"""
    raw = str(text or "")
    hits: list[str] = []
    for p in PREF_MAP:
        if any(syn in raw for syn in PREF_SYNONYMS.get(p, (p,))):
            hits.append(p)
    return hits


def floor_label(f: int) -> str:
    return f"B{abs(f)}" if f < 0 else f"{f}F"


# 逗留时长：普通零售是“顺路逛一圈”，不是按小时停留；餐饮给足一顿饭的时间。
_DINING_HINTS = ("餐", "饭", "菜", "面馆", "米粉", "米线", "水饺", "饺子", "包子", "小吃", "火锅", "烤肉", "烧烤",
                 "料理", "寿司", "牛排", "西餐", "海鲜", "咖啡", "茶饮", "茶馆", "甜品", "蛋糕", "烘焙", "冰淇淋", "冰淇",
                 "酸奶", "饮品", "美食", "砂锅", "粥", "汤", "鸡排", "炸鸡", "汉堡", "披萨")
_LIGHT_DINING = ("咖啡", "茶饮", "茶馆", "饮品", "甜品", "蛋糕", "烘焙", "面包", "冰淇淋", "冰淇淋", "酸奶", "小吃", "小吃快餐", "零食")
_SERVICE_HINTS = ("美甲", "美睫", "美发", "理发", "美容", "美肤", "护理", "理疗", "按摩", "足疗", "SPA", "造型")
# 体验型业态不是“随便买件衣服”的15分钟：电影一场、滑冰/K歌都需要完整体验时间。
_EXPERIENCE_MINUTES = (("影城", 90), ("影院", 90), ("电影", 90), ("IMAX", 90), ("滑冰", 60), ("溜冰", 60), ("冰场", 60),
                       ("KTV", 60), ("唱歌", 60), ("健身", 60), ("瑜伽", 60), ("游乐", 60), ("乐园", 60), ("手作", 45), ("工坊", 45))
_QUICK_RETAIL = ("便利店", "超市便利", "物流快递", "外卖取餐", "零食", "干果", "服务点", "ATM")


def is_dining_category(category: str, biz_category: str = "") -> bool:
    cat = str(category or "")
    return str(biz_category or "") == "餐饮美食" or any(k in cat for k in _DINING_HINTS)


def visit_minutes(category: str, biz_category: str = "", is_hot: bool = False, rating: float = 0) -> int:
    """单站建议停留：轻餐饮30分钟、正餐45分钟、高分热门正餐60分钟；普通零售15分钟，快取/便利店5分钟。
    目的性服务（美甲/护理等）不是普通零售，保留45分钟，避免给出无法完成的行程。
    """
    cat = str(category or "")
    if is_dining_category(cat, biz_category):
        if any(k in cat for k in _LIGHT_DINING):
            return 30
        return 60 if (is_hot or float(rating or 0) >= 4.7) else 45
    for key, mins in _EXPERIENCE_MINUTES:
        if key in cat:
            return mins
    if any(k in cat for k in _SERVICE_HINTS):
        return 45
    if any(k in cat for k in _QUICK_RETAIL):
        return 5
    return 15


def _clock_minutes(hhmm: str) -> int | None:
    try:
        h, m = str(hhmm).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:
        return None


def meal_queue_tip(stop: Stop, start_at: str | None = None) -> str:
    """热门正餐 + 用餐高峰才可能等位：只给可执行的提前取号建议，不编造具体等位分钟数。"""
    cat = str(stop.category or "")
    if not is_dining_category(cat) or any(k in cat for k in _LIGHT_DINING):
        return ""
    # 当前线上没有足够的真实实时等位数据；用运营热门标记或稳定高分作为“人气较高”的保守信号。
    if not (stop.is_hot or float(stop.rating or 0) >= 4.7):
        return ""
    m = _clock_minutes(start_at or getattr(stop, "start_at", "") or "")
    if m is None:
        return ""
    if 11 * 60 + 30 <= m < 13 * 60 + 30:
        peak = "午餐"
    elif 17 * 60 <= m < 20 * 60 + 30:
        peak = "晚餐"
    else:
        return ""
    return f"{peak}高峰时段人气较旺，可能要等位，建议提前取号"


def _matches(store: dict, prefs: list[str]) -> bool:
    """匹配规则：有二级关键词就按店铺分类精确匹配，否则按业态匹配。

    字段口径（对调后）：
        biz_category   = 业态（概括：餐饮美食 / 时尚零售）
        store_category = 店铺分类（细分：咖啡 / 四川火锅 / 化妆品）
    """
    for p in prefs:
        cats, bizs = PREF_MAP.get(p, ([], []))
        if bizs:
            if any(k in (store.get("store_category") or "") for k in bizs):
                return True
        elif (store.get("biz_category") or "") in cats:
            return True
    return False


def _brand_key(name: str) -> str:
    """同品牌不同门店（如「某某·黑金」「某某·烘焙小镇」）视为一个品牌。"""
    base = (name or "").split("·")[0]
    return "".join(base.lower().split())


def build_plan(
    candidates: list[dict],
    hours: float,
    prefs: list[str],
    start_floor: int | None = None,
    max_stops: int = 6,
) -> list[Stop]:
    """按偏好分组轮转选店，再按楼层排序成行程。"""
    groups: list[list[dict]] = []
    for pref in prefs:
        g = [s for s in candidates if _matches(s, [pref])]
        # 评分优先，其次热门，最后用门店编码保证确定性
        g.sort(key=lambda s: (-(float(s.get("rating") or 0)), not bool(s.get("is_hot")),
                              str(s.get("store_code") or "")))
        if g:
            groups.append(g)
    if not groups:
        groups = [sorted(candidates, key=lambda s: (
            -(float(s.get("rating") or 0)), not bool(s.get("is_hot")),
            str(s.get("store_code") or "")))]

    total_min = int(round(hours * 60))
    pool_size = len({s.get("store_code") for g in groups for s in g})
    n_stops = max(1, min(max_stops, max(1, total_min // 50), pool_size or 1))

    picked: list[dict] = []
    picked_codes: set[str] = set()
    brands: set[str] = set()
    fine_cats: set[str] = set()
    per_floor_count: dict[int, int] = {}
    biz_counts: dict[str, int] = {}

    def can_add(s: dict, strict: bool) -> bool:
        code = str(s.get("store_code") or s.get("name") or "")
        if code in picked_codes:
            return False
        f = int(s.get("floor") or 0)
        if per_floor_count.get(f, 0) >= 2:
            return False
        if strict:
            if _brand_key(s.get("name") or "") in brands:
                return False
            fine = (s.get("store_category") or "").strip()
            if fine and fine in fine_cats:
                return False
            # 先保证逛吃节奏：多偏好/同行场景首轮不连续排两顿餐饮（咖啡甜品也占一顿的胃和时间），
            # 但零售/体验可以继续挑；用户明确“只重点美食”时下一轮非严格模式会自然放宽。
            if (s.get("biz_category") or "").strip() == "餐饮美食" and biz_counts.get("餐饮美食", 0) >= 1:
                return False
        return True

    def add(s: dict) -> None:
        picked.append(s)
        picked_codes.add(str(s.get("store_code") or s.get("name") or ""))
        brands.add(_brand_key(s.get("name") or ""))
        fine = (s.get("store_category") or "").strip()
        if fine:
            fine_cats.add(fine)
        biz = (s.get("biz_category") or "").strip()
        if biz:
            biz_counts[biz] = biz_counts.get(biz, 0) + 1
        f = int(s.get("floor") or 0)
        per_floor_count[f] = per_floor_count.get(f, 0) + 1

    # 只有用户本轮明确“重点美食/轻食”时才允许第二轮放宽为多家餐饮；
    # 约会、朋友聚会或“数码+美食”等组合不把非严格兜底用来再塞一顿正餐。
    allow_more_dining = len(groups) == 1 and any(p in ("美食", "轻食") for p in prefs)
    # 轮转：每轮优先从不同偏好各取一家；第二轮从下一个偏好开始，
    # 避免额外名额永远落回第一个偏好（例如全是餐饮）。
    round_no = 0
    while len(picked) < n_stops:
        progressed = False
        order = [groups[(i + round_no) % len(groups)] for i in range(len(groups))]
        for g in order:
            if len(picked) >= n_stops:
                break
            chosen = None
            for strict in (True, False):
                for s in g:
                    if s in picked:
                        continue
                    if (not strict and not allow_more_dining and (s.get("biz_category") or "").strip() == "餐饮美食"
                            and biz_counts.get("餐饮美食", 0) >= 1):
                        continue
                    if can_add(s, strict):
                        chosen = s
                        break
                if chosen is not None:
                    break
            if chosen is None:
                continue
            add(chosen)
            progressed = True
        if not progressed:
            break
        round_no += 1

    # 行程顺序：楼层由低到高；给了起点层就从起点向上再绕回
    floors = sorted({int(s["floor"]) for s in picked})
    if start_floor is not None and start_floor in floors:
        floors = [f for f in floors if f >= start_floor] + \
                 [f for f in floors if f < start_floor]
    order = {f: i for i, f in enumerate(floors)}
    picked.sort(key=lambda s: (order[int(s["floor"])],
                               -(float(s.get("rating") or 0))))

    stops: list[Stop] = []
    for s in picked:
        matched = [p for p in prefs if _matches(s, [p])]
        reasons = []
        if matched:
            reasons.append("贴合你的" + "、".join(matched) + "偏好")
        if s.get("is_hot"):
            reasons.append("人气高")
        if s.get("rating"):
            reasons.append(f"评分 {s['rating']}")
        stops.append(Stop(
            store_code=str(s.get("store_code") or ""), name=s["name"], floor=int(s["floor"]),
            category=s.get("store_category") or s.get("biz_category") or "",
            rating=float(s.get("rating") or 0), is_hot=bool(s.get("is_hot")),
            minutes=visit_minutes(s.get("store_category") or s.get("biz_category") or "", s.get("biz_category") or "",
                                  bool(s.get("is_hot")), float(s.get("rating") or 0)),
            reason="，".join(reasons) or "顺路可逛",
            matched_prefs=matched,
            avg_price=int(s.get("avg_price") or 0),
        ))
    return stops


def render(plan: list[Stop], hours: float, prefs: list[str]) -> str:
    """确定性文本（模型不可用时的兜底，也是给模型的结构化素材）。"""
    if not plan:
        return "没找到适合的店铺，换个偏好或时间再试试。"
    lines = [f"按 {hours:g} 小时安排，重点：{'、'.join(prefs) or '综合'}。"]
    for i, s in enumerate(plan, 1):
        when = f"{s.start_at}–{s.end_at} " if s.start_at else ""
        lines.append(
            f"{i}. {when}{floor_label(s.floor)} {s.name}（{s.category}）逛约 {s.minutes} 分钟，{s.reason}"
        )
    tip = "楼层由低到高走，上下楼直接坐中庭扶梯，不走回头路。"
    lines.append(tip)
    return "\n".join(lines)


def as_dicts(plan: list[Stop]) -> list[dict]:
    return [asdict(s) for s in plan]
