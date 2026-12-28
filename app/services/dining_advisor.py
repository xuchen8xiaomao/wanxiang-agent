# -*- coding: utf-8 -*-
"""餐饮体验约束重排。

原则：只使用门店资料里已有的原文证据（店铺介绍/主推菜品/活动），不编造属性。
当用户表达“清淡不油/热乎/一人食/久坐聊天/预算不多/想甜”等开放体验需求时：
  1) 从完整餐饮门店目录取回候选（避免向量召回漏掉合适的店）；
  2) 先执行明确的硬约束（楼层、人均上限、明确品类）；
  3) 再按体验证据打分排序；证据缺失的维度不加分也不声称满足；
  4) 输出排序理由，供回复生成只推荐真正匹配的前几家。
"""
from __future__ import annotations

import re

from app.core.nlu import extract_slots
from app.data.store import Chunk

_PREF_KEYS = ("taste", "temperature", "scene", "price_sensitive", "dietary", "party", "amenities", "max_price")
_GENERIC_CATS = {"餐饮", "美食", "餐厅", "吃饭", "吃的", "好吃"}

# 证据词表（匹配门店 profile/basic/dish 原文）
_LIGHT_POS = re.compile(r"清淡|少油|不油腻|少盐|清爽|爽口|清蒸|白灼|时蔬|蔬菜|沙拉|清汤|菌汤|汤面|米粉|米线|粥|越南菜|生牛肉粉|牛肉粉|寿司|刺身|素食|蒸饺|大拌菜|海胆水饺|水饺")
_LIGHT_NEG = re.compile(r"川菜|湘菜|四川火锅|麻辣|香辣|水煮鱼|毛血旺|重油|回锅肉|剁椒|干锅|红油|炸物|炸鸡|炸|烧烤|烤鱼|酸辣|泡椒|烧肉|烤肉|烧腊|烤鳗|蒲烧|烤五花|牛排|西冷|肉眼|羊排|火锅|涮肉|老北京|铁板|麻辣烫|冒菜|东北菜")
_SPICY = re.compile(r"麻辣|香辣|川菜|湘菜|水煮鱼|毛血旺|回锅肉|剁椒|干锅|红油|酸辣|泡椒|四川火锅|烤鱼|冒菜")
_SWEET = re.compile(r"甜品|甜点|蛋糕|奶油|甜甜圈|donut|冰淇淋|雪糕|烘焙|面包|可颂|糖果巧克力|甜汤|酸奶|现烤点心|马卡龙")
_HOT = re.compile(r"火锅|涮肉|铜锅|清汤|汤面|牛肉面|米线|米粉|生煎|炖菜|水煮鱼|烤鱼|石锅拌饭|砂锅|现做面食|现炒|热菜|汤底|粥|蒸饺|大拌菜|回锅肉|剁椒鱼头|烤五花|咖喱|炖|热食|暖胃")
_COLD_OR_SNACK = re.compile(r"冰淇淋|雪糕|冰饮|冷饮|气泡水|甜品|甜点|蛋糕|奶油|甜甜圈|糖果巧克力|零食|面包|烘焙|可颂|酸奶|鲜果茶|茶饮")
_FAST = re.compile(r"出餐节奏快|出餐速度稳定|午市翻台较快|翻台快|快出餐|现做快餐|立等可取")
_SLOW = re.compile(r"适合慢吃|慢吃|慢慢聊|久坐|安静|雅致|沙发|下午茶|茶馆|手冲|休闲聊天|休息小坐")
_SOLO = re.compile(r"一人食|单人套餐|单人份|单人|吧台位置|吧台座位|小圆桌")
_FAMILY = re.compile(r"亲子|宝宝椅|儿童餐椅|儿童座椅|家庭聚餐|带小朋友|儿童餐|适合带孩子")
_VEG = re.compile(r"素食|吃素|全素|蔬食|蔬菜沙拉|素菜")
_AMENITY = {
    "可放婴儿车/童车": r"可放婴儿车|婴儿车.{0,5}(?:进|放|推)|可推婴儿车|童车|宝宝推车",
    "儿童座椅/宝宝椅": r"宝宝椅|儿童餐椅|儿童座椅",
}
_SOFT_CAT_DESSERT = {"甜品", "冰淇淋", "茶饮果汁", "咖啡", "茶馆", "面包蛋糕", "酸奶鲜奶", "饮品", "零食", "糖果巧克力"}
_SOFT_CAT_QUICK = {"小吃快餐", "面馆", "美食城", "快餐简餐", "韩式小吃", "咖啡", "茶饮果汁"}
# 开放问“吃点东西/有什么推荐”时的正餐优先：茶饮、咖啡、甜品、零食、干果等不能占据正餐推荐主位。
# 用户明确说想喝奶茶/想吃甜品/下午茶时走 taste 偏好路径，不受此过滤限制（如“想吃点甜的”）。
_NON_MEAL_CATS = {"甜品", "冰淇淋", "茶饮果汁", "咖啡", "茶馆", "面包蛋糕", "酸奶鲜奶", "饮品", "零食",
                  "糖果巧克力", "栗子/干果"}


def extract_prefs(text: str) -> dict:
    s = extract_slots(text or "")
    return {k: s[k] for k in _PREF_KEYS if k in s and s[k] not in (None, "", [], False)}


def _load_docs(ctx) -> list[dict]:
    """读取全部在营商户的餐饮资料（含原文）。demo/未知存储降级返回空。"""
    store = ctx.store
    if not hasattr(store, "_connect"):
        return []
    rows = []
    try:
        with store._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT c.block_id,c.store_code,c.kind,c.status,c.biz_category,c.floor,c.chunk_text,
                              s.name,s.store_category,COALESCE(s.avg_price,0),COALESCE(s.rating,0),COALESCE(s.is_hot,false)
                         FROM kb_chunk c JOIN store s
                           ON s.project_code=c.project_code AND s.store_code=c.store_code
                        WHERE c.project_code=%s AND c.status='online' AND s.status=1
                          AND s.biz_category='餐饮美食' AND c.kind IN ('profile','basic','dish','activity')
                        ORDER BY s.store_code,c.kind,c.block_id""", [getattr(ctx.cfg, "project_code", "mh_sy")])
                rows = cur.fetchall()
    except Exception:
        return []
    docs: dict[str, dict] = {}
    for r in rows:
        code = r[1]
        d = docs.setdefault(code, {"code": code, "name": r[7], "store_category": r[8] or "",
                                   "avg_price": int(r[9] or 0), "rating": float(r[10] or 0), "is_hot": bool(r[11]),
                                   "texts": [], "chunk": None})
        txt = r[6] or ""
        if txt and txt not in d["texts"]:
            d["texts"].append(txt)
        if d["chunk"] is None or (r[2] == "profile" and d["chunk"].kind != "profile"):
            d["chunk"] = Chunk(r[0], r[1], r[2], r[3], r[4], r[5], txt)
    for d in docs.values():
        d["text"] = "\n".join(d["texts"])
    # 第二阶段的证据来源：优先读结构化体验标签表。未审核/被驳回的标签不参与；缺表或读取失败时保留原文规则兜底。
    try:
        from app.services.experience_tags import effective_tags_by_store
        tag_map = effective_tags_by_store(list(docs.keys()), getattr(ctx.cfg, "project_code", "mh_sy"))
        for code, d in docs.items():
            d["experience_tags"] = tag_map.get(code, [])
            d["_tags_loaded"] = True
    except Exception:
        pass
    return list(docs.values())


def _score(doc: dict, prefs: dict) -> tuple[float, list[str], list[str]]:
    text = doc["text"]
    cat = doc["store_category"]
    score = 0.0
    matched: list[str] = []
    unknown: list[str] = []
    namecat = doc["name"] + " " + cat
    dessert_like = bool(_SWEET.search(namecat + " " + text[:160]))
    dessert_cat = cat in {"甜品", "冰淇淋", "面包蛋糕", "奶油蛋糕", "酸奶鲜奶", "零食", "糖果巧克力", "茶饮果汁", "饮品", "茶馆", "咖啡"}

    taste = prefs.get("taste") or []
    # 结构化标签优先：_tags_loaded=True 时，正向加分依据数据库有效标签；被运营驳回的标签不再靠原文正则复活。
    # 负向/冲突规则继续用原文特征辅助，直到后续把负向证据也完全数据化。
    structured = bool(doc.get("_tags_loaded"))
    tag_rows = doc.get("experience_tags") or []
    def has_tag(dim: str, tag: str) -> bool:
        return any(t.get("dimension") == dim and t.get("tag") == tag for t in tag_rows)
    if "清淡" in taste or "不辣" in taste:
        if (has_tag("taste", "清淡倾向") if structured else _LIGHT_POS.search(text)):
            score += 4.0; matched.append("结构化标签：清淡倾向（" + ("原文/品类证据" if structured else "原文证据") + "）")
        if cat in {"越南菜", "寿司", "面馆"}:
            score += 1.5; matched.append(f"{cat}品类相对清淡")
        if _LIGHT_NEG.search(text) or cat in {"川菜馆", "湘菜", "四川火锅", "干锅/香锅", "东北菜"}:
            score -= 10.0; unknown.append("口味偏辣/重口/煎烤，与清淡不油不符")
        if dessert_like or dessert_cat:
            score -= 8.0; unknown.append("甜品/饮品/零食不是清淡正餐")
    if "甜" in taste:
        sweet_ok = has_tag("taste", "甜食") if structured else (dessert_like or cat in {"甜品", "冰淇淋", "面包蛋糕", "酸奶鲜奶", "茶饮果汁", "茶馆", "咖啡"})
        if sweet_ok:
            score += 7.0; matched.append("结构化标签：甜食" if structured else "甜品/烘焙/甜饮品类相符")
        else:
            score -= 6.0; unknown.append("不是甜品或甜食")
    if "辣" in taste:
        spicy_ok = has_tag("taste", "辣味") if structured else (_SPICY.search(text) or cat in {"川菜馆", "湘菜", "四川火锅", "干锅/香锅"})
        if spicy_ok:
            score += 4.0; matched.append("结构化标签：辣味" if structured else "有麻辣/香辣菜品")
        else:
            score -= 2.0
    if prefs.get("temperature") == "热食":
        hot_ok = has_tag("temperature", "热食") if structured else (_HOT.search(text) or cat in {"老北京火锅", "四川火锅", "火锅自助", "面馆", "东北菜", "川菜馆", "湘菜", "烤鱼", "快餐简餐", "韩式小吃", "牛排"})
        if hot_ok:
            score += 3.5; matched.append("结构化标签：热食" if structured else "有热食/汤面/锅物等热乎选择")
        if _COLD_OR_SNACK.search(text) or dessert_cat:
            score -= 9.0; unknown.append("偏冷食/甜品/零食，不符合热乎正餐")
        if cat in {"小吃快餐", "面馆", "美食城"}:
            score += 1.0

    scenes = prefs.get("scene") or []
    if "一人食" in scenes:
        solo_ok = has_tag("scene", "一人食") if structured else bool(_SOLO.search(text))
        if solo_ok:
            score += 4.0; matched.append("结构化标签：一人食（资料原文证据）" if structured else "资料有适合一人食/吧台/单人套餐的证据")
        else:
            unknown.append("未查到明确的单人位/小份说明")
        if cat in _SOFT_CAT_QUICK:
            score += 1.2
        if cat in {"日本料理", "寿司", "面馆", "韩式小吃"}:
            score += 0.8
        if dessert_cat:
            score -= 2.0
    if "久坐聊天" in scenes:
        slow_ok = has_tag("scene", "久坐聊天") if structured else bool(_SLOW.search(text) or cat in {"咖啡", "茶馆", "茶饮果汁", "甜品", "西餐"})
        if slow_ok:
            score += 4.0; matched.append("结构化标签：久坐聊天（慢食/咖啡茶饮场景证据）" if structured else "有慢食/咖啡茶饮/久坐聊天场景证据")
        if _FAST.search(text):
            score -= 3.0; unknown.append("资料强调出餐/翻台快，不一定适合久坐")
        if cat in {"小吃快餐", "美食城", "面馆", "快餐简餐"}:
            score -= 2.0
    if "快出餐" in scenes:
        fast_ok = has_tag("scene", "快出餐") if structured else bool(_FAST.search(text) or cat in _SOFT_CAT_QUICK)
        if fast_ok:
            score += 3.0; matched.append("结构化标签：快出餐（出餐/品类证据）" if structured else "出餐快/快餐便于赶时间")
        if _SLOW.search(text):
            score -= 1.5
    if "约会" in scenes:
        date_ok = has_tag("scene", "约会") if structured else bool(re.search(r"约会|情侣|浪漫|烛光|安静|雅致|西餐|日本料理|牛排", text))
        if date_ok:
            score += 2.5; matched.append("结构化标签：约会" if structured else "环境/品类较适合约会")
        if _FAST.search(text) and cat in {"小吃快餐", "美食城"}:
            score -= 1.5

    if prefs.get("price_sensitive"):
        # “能吃点啥/预算不多”默认是正餐；茶饮、咖啡、甜品、零食不能仅因便宜占据推荐位
        if dessert_cat or dessert_like or cat in {"零食", "面包蛋糕"}:
            score -= 8.0; unknown.append("甜饮/甜品/零食不是实惠正餐")
        price = int(doc["avg_price"] or 0)
        if 0 < price <= 30: score += 4.5
        elif 0 < price <= 45: score += 3.5
        elif 0 < price <= 60: score += 2.2
        elif 0 < price <= 80: score += 0.6
        elif price > 100: score -= 3.0
        if price == 0: score -= 1.0  # 缺价格无法判断实惠
    if prefs.get("dietary") and "素食" in (prefs.get("dietary") or []):
        veg_ok = has_tag("dietary", "素食可选") if structured else bool(_VEG.search(text))
        if veg_ok: score += 4.0; matched.append("结构化标签：素食可选" if structured else "资料提到素食/蔬菜沙拉")
        else: score -= 3.0; unknown.append("未查到明确素食选项")
    if prefs.get("party") == "亲子":
        family_ok = has_tag("facility", "亲子友好") if structured else bool(_FAMILY.search(text))
        if family_ok: score += 3.5; matched.append("结构化标签：亲子友好" if structured else "资料提到亲子/宝宝椅/儿童餐")
        else: unknown.append("未查到明确的亲子设施说明，需要到店确认")
    _AMENITY_TAG = {"可放婴儿车/童车": "婴儿车可入", "儿童座椅/宝宝椅": "宝宝椅"}
    for amen in prefs.get("amenities") or []:
        pat = _AMENITY.get(amen); tag_name = _AMENITY_TAG.get(amen, "")
        amenity_ok = has_tag("facility", tag_name) if (structured and tag_name) else bool(pat and re.search(pat, text))
        if pat or tag_name:
            if amenity_ok: score += 4.0; matched.append(f"结构化标签：{tag_name or amen}" if structured else f"原文有{amen}证据")
            else: unknown.append(f"资料未明确{amen}，需向门店确认")
    # 品质只做很小的同分取舍，不压过需求匹配
    score += min(1.0, max(0.0, (float(doc.get("rating") or 0) - 3.5) * 0.35))
    return score, matched, unknown


def _generic_score(doc: dict) -> tuple[float, list[str]]:
    """开放餐饮推荐（没指定菜系/口味）的正餐优先排序：口碑评分为主、热门微加权，不用语义向量碰运气。"""
    rating = float(doc.get("rating") or 0)
    matched: list[str] = []
    if rating >= 4.5:
        matched.append(f"口碑评分较高（{rating:g}分）")
    elif rating > 0:
        matched.append(f"评分{rating:g}分，综合品类推荐")
    else:
        matched.append("综合品类推荐")
    score = rating * 2.0
    if doc.get("is_hot"):
        score += 0.4
        matched.append("热门门店")
    # 有明确人均的成熟门店略优先于资料缺价门店，但不按“越便宜越好”排序
    if int(doc.get("avg_price") or 0) > 0:
        score += 0.1
    return score, matched


def rerank_dining(ctx, intent: str, query: str, slots: dict, fused: list) -> tuple[list, list[str]]:
    """返回重排后的 [(Chunk, score)] 与说明。

    - 有口味/温度/场景/预算体验约束：走原有证据打分重排；
    - 没有任何细条件、只是开放问“吃点东西/有什么推荐”的泛餐饮请求：走正餐优先的通用口碑排序，
      避免原始向量/RRF 把茶饮、冰淇淋、零食推到正餐前面；这不会凭空假设用户口味。
    """
    if intent != "find_dining":
        return fused, []
    # 只读写本次请求的 TurnContext.dining；没有请求级上下文时不写任何共享状态
    advice = getattr(ctx, "dining", None)
    if not hasattr(advice, "clear") or not hasattr(advice, "ranked"):
        return fused, []
    advice.clear()
    prefs = extract_prefs(query)
    # slots 可能来自 ReAct 工具参数，合并调用方识别出的约束（tools 会把原句 prefs 放入 slots）
    for k in _PREF_KEYS:
        if k in slots and slots[k] not in (None, "", [], False):
            prefs[k] = slots[k]
    soft_keys = ("taste", "temperature", "scene", "price_sensitive", "dietary", "party", "amenities")
    has_soft = any(k in prefs for k in soft_keys)
    floor = slots.get("floor")
    cat = slots.get("category") or ""
    maxp = slots.get("max_price")
    generic_open = (not has_soft) and (not cat or cat in _GENERIC_CATS)
    if not has_soft and not generic_open:
        return fused, []
    docs = _load_docs(ctx)
    if not docs:
        return fused, []
    kept = []
    for d in docs:
        if floor is not None and d["chunk"].floor != floor:
            continue
        if has_soft and cat and cat not in _GENERIC_CATS and not any(cat in x for x in (d["store_category"], d["name"], d["text"][:160])):
            continue
        if maxp is not None and not (0 < int(d["avg_price"] or 0) <= int(maxp)):
            continue
        if generic_open:
            # 没点名甜品/饮品/零食时，这些只能做配角，不能占“正餐推荐”前位
            if d.get("store_category") in _NON_MEAL_CATS:
                continue
            sc, matched = _generic_score(d)
            unknown = []
        else:
            sc, matched, unknown = _score(d, prefs)
            # 强负匹配（例如明确要热乎正餐却是冰淇淋，或要清淡却是麻辣火锅）不进入推荐
            if any(re.search(r"不符|不是清淡正餐|偏冷食|不是甜品", u) for u in unknown):
                continue
        d["_score"], d["_matched"], d["_unknown"] = sc, matched, unknown
        kept.append(d)
    kept.sort(key=lambda d: (-d["_score"], -(d["rating"] or 0), d["avg_price"] or 9999))
    if not kept:
        return fused, ["餐饮体验重排：未找到符合体验约束的门店"]
    top = kept[:12]
    out = [(d["chunk"], max(0.01, round(d["_score"], 3))) for d in top]
    summary = []
    if prefs.get("taste"): summary.append("口味=" + "/".join(prefs["taste"]))
    if prefs.get("temperature"): summary.append(prefs["temperature"])
    if prefs.get("scene"): summary.append("场景=" + "/".join(prefs["scene"]))
    if prefs.get("price_sensitive"): summary.append("实惠优先")
    if prefs.get("max_price") is not None: summary.append(f"人均≤{prefs['max_price']}")
    for d in top:
        d["_reason"] = "；".join(d["_matched"][:3]) or "综合品类/预算/评分"
    # 把本轮评分放到请求级 advice，供 store.handle 与生成提示使用；请求结束随 TurnContext 丢弃
    advice.prefs = dict(prefs)
    advice.generic = bool(generic_open)
    advice.ranked = {d["code"]: {"score": d["_score"], "matched": d["_matched"], "unknown": d["_unknown"], "reason": d["_reason"]} for d in top}
    if generic_open:
        return out, [f"餐饮推荐排序：开放推荐→正餐优先，按口碑评分/热门综合 → 前{min(5, len(top))}家（已过滤茶饮/甜品/零食等非正餐）"]
    return out, ["餐饮体验重排：" + "，".join(summary) + f" → 匹配前{min(5,len(top))}家（评分依据门店原文，缺证据项不声称满足）"]
