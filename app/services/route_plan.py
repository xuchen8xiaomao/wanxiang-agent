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


def detect_hours(text: str) -> Optional[float]:
    """识别用户说的时长；没说返回 None（由调用方按当前时段决定）。"""
    for k, v in DURATION_HINT.items():
        if k in text:
            return v
    return None


def detect_prefs(text: str) -> list[str]:
    hits = [p for p in PREF_MAP if p in text]
    return hits


def floor_label(f: int) -> str:
    return f"B{abs(f)}" if f < 0 else f"{f}F"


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
        return True

    def add(s: dict) -> None:
        picked.append(s)
        picked_codes.add(str(s.get("store_code") or s.get("name") or ""))
        brands.add(_brand_key(s.get("name") or ""))
        fine = (s.get("store_category") or "").strip()
        if fine:
            fine_cats.add(fine)
        f = int(s.get("floor") or 0)
        per_floor_count[f] = per_floor_count.get(f, 0) + 1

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

    n = len(picked)
    if n:
        per_stop = max(20, min(80, (total_min - WALK_MINUTES * (n - 1)) // n // 5 * 5))
    else:
        per_stop = 0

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
            minutes=per_stop,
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
