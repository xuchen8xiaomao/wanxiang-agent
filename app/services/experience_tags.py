# -*- coding: utf-8 -*-
"""结构化门店体验标签：抽取候选、读取有效标签、人工新增/审核/删除。

- 自动抽取只产出 source=extracted_from_profile, review_status=auto 的候选，必须带原文或品类证据；
- 人工新增 source=manual, review_status=pending；
- 审核 approved/rejected 后自动抽取任务不再覆盖（见 upsert_auto_candidates 的 ON CONFLICT 条件）；
- 餐饮重排只消费 auto/approved 标签，rejected/pending 不参与排序。
"""
from __future__ import annotations

import re
from datetime import datetime

from app.config import settings

DIMENSIONS = ("taste", "temperature", "scene", "dietary", "facility")
DIM_CN = {"taste": "口味", "temperature": "温度", "scene": "用餐场景", "dietary": "饮食偏好", "facility": "亲子/设施"}
VALID_REVIEW = ("pending", "approved", "rejected")


def _snippet(text: str, pattern: re.Pattern, width: int = 52) -> str:
    m = pattern.search(text or "")
    if not m:
        return ""
    s = max(0, m.start() - width // 2); e = min(len(text), m.end() + width)
    return ("…" if s > 0 else "") + text[s:e].replace("\n", " ").strip() + ("…" if e < len(text) else "")


def extract_candidates(doc: dict) -> list[dict]:
    """从一份餐饮门店资料抽取有证据的候选标签。纯函数、无DB。doc 同 dining_advisor._load_docs。"""
    from app.services import dining_advisor as da
    text = doc.get("text") or ""; cat = doc.get("store_category") or ""; name = doc.get("name") or ""; code = doc.get("code") or ""
    out: dict[tuple[str, str], dict] = {}
    def add(dim, tag, evidence, confidence, source="extracted_from_profile"):
        if not evidence:
            return
        if source == "category_rule":
            source = "extracted_from_profile"  # 证据文本会标注“品类规则/置信度较低”，与原文直证区分
        key = (dim, tag)
        old = out.get(key)
        if old is None or confidence > old["confidence"]:
            out[key] = {"store_code": code, "dimension": dim, "tag": tag, "evidence": evidence[:220], "source": source,
                        "review_status": "auto", "confidence": confidence}
    # 口味正向：原文明确证据优先；否则品类规则降置信
    m = da._LIGHT_POS.search(text)
    if m: add("taste", "清淡倾向", _snippet(text, da._LIGHT_POS), 0.92)
    elif cat in {"越南菜", "寿司", "面馆"}:
        add("taste", "清淡倾向", f"品类={cat}（品类规则：相对偏清淡）", 0.72, "category_rule")
    if da._SWEET.search(text) or cat in {"甜品", "冰淇淋", "面包蛋糕", "酸奶鲜奶", "茶饮果汁", "饮品", "茶馆", "咖啡"}:
        mm = da._SWEET.search(text)
        add("taste", "甜食", _snippet(text, da._SWEET) if mm else f"品类={cat}（甜品/甜饮）", 0.92 if mm else 0.82,
            "extracted_from_profile" if mm else "category_rule")
    if da._SPICY.search(text) or cat in {"川菜馆", "湘菜", "四川火锅", "干锅/香锅"}:
        mm = da._SPICY.search(text)
        add("taste", "辣味", _snippet(text, da._SPICY) if mm else f"品类={cat}（辣味菜系）", 0.9 if mm else 0.78,
            "extracted_from_profile" if mm else "category_rule")
    # 热食/冷甜
    if da._HOT.search(text) or cat in {"老北京火锅", "四川火锅", "火锅自助", "面馆", "东北菜", "川菜馆", "湘菜", "烤鱼", "快餐简餐", "韩式小吃", "牛排"}:
        mm = da._HOT.search(text)
        add("temperature", "热食", _snippet(text, da._HOT) if mm else f"品类={cat}（热食为主）", 0.9 if mm else 0.76,
            "extracted_from_profile" if mm else "category_rule")
    # 场景
    mm = da._SLOW.search(text)
    if mm: add("scene", "久坐聊天", _snippet(text, da._SLOW), 0.9)
    elif cat in {"咖啡", "茶馆", "茶饮果汁", "甜品", "西餐"}:
        add("scene", "久坐聊天", f"品类={cat}（慢食/咖啡茶饮场景）", 0.72, "category_rule")
    if da._SOLO.search(text): add("scene", "一人食", _snippet(text, da._SOLO), 0.9)
    mm = da._FAST.search(text)
    if mm: add("scene", "快出餐", _snippet(text, da._FAST), 0.9)
    elif cat in da._SOFT_CAT_QUICK: add("scene", "快出餐", f"品类={cat}（快餐/轻食便于赶时间）", 0.68, "category_rule")
    if re.search(r"约会|情侣|浪漫|烛光", text): add("scene", "约会", _snippet(text, re.compile(r"约会|情侣|浪漫|烛光")), 0.86)
    if da._VEG.search(text): add("dietary", "素食可选", _snippet(text, da._VEG), 0.92)
    # 关键精度约束：“适合家庭聚餐”不是亲子设施。必须有明确的儿童/亲子/宝宝椅等表述才能生成亲子友好。
    child_cues = re.compile(r"亲子|宝宝椅|儿童餐椅|儿童座椅|儿童餐|适合带孩子|带小朋友|小朋友|婴童|儿童友好|亲子友好")
    if child_cues.search(text): add("facility", "亲子友好", _snippet(text, child_cues), 0.86)
    m = re.search(r"宝宝椅|儿童餐椅|儿童座椅", text)
    if m: add("facility", "宝宝椅", _text_window(text, m), 0.94)
    m = re.search(r"可放婴儿车|婴儿车.{0,5}(?:进|放|推)|可推婴儿车|童车|宝宝推车", text)
    if m: add("facility", "婴儿车可入", _text_window(text, m), 0.9)
    return list(out.values())


def _text_window(text: str, m: re.Match, width: int = 52) -> str:
    s = max(0, m.start() - width // 2); e = min(len(text), m.end() + width)
    return ("…" if s > 0 else "") + text[s:e].replace("\n", " ").strip() + ("…" if e < len(text) else "")


def _connect():
    import psycopg
    return psycopg.connect(settings.pg_dsn, autocommit=True)


def effective_tags_by_store(store_codes: list[str] | None = None, project_code: str | None = None) -> dict[str, list[dict]]:
    """读取可用于排序的有效标签（approved 优先覆盖 auto；pending/rejected 不参与）。"""
    project = project_code or settings.project_code
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                if store_codes:
                    cur.execute("""SELECT store_code,dimension,tag,evidence,source,review_status,confidence FROM store_experience_tag
                                    WHERE project_code=%s AND store_code=ANY(%s) AND review_status IN ('auto','approved') ORDER BY store_code,dimension,tag""",
                                [project, list(store_codes)])
                else:
                    cur.execute("""SELECT store_code,dimension,tag,evidence,source,review_status,confidence FROM store_experience_tag
                                    WHERE project_code=%s AND review_status IN ('auto','approved') ORDER BY store_code,dimension,tag""", [project])
                rows = cur.fetchall()
    except Exception:
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r[0], []).append({"store_code": r[0], "dimension": r[1], "tag": r[2], "evidence": r[3],
                                         "source": r[4], "review_status": r[5], "confidence": float(r[6] or 0)})
    return out


def upsert_auto_candidates(candidates: list[dict], project_code: str | None = None) -> dict:
    """幂等写入自动抽取候选；绝不覆盖人工审核结果或人工标签。"""
    project = project_code or settings.project_code
    inserted = updated = skipped = 0
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                for c in candidates:
                    cur.execute("SELECT source,review_status FROM store_experience_tag WHERE project_code=%s AND store_code=%s AND dimension=%s AND tag=%s",
                                [project, c["store_code"], c["dimension"], c["tag"]])
                    old = cur.fetchone()
                    if old and not (old[0] in ("extracted_from_profile", "category_rule") and old[1] == "auto"):
                        skipped += 1; continue
                    cur.execute("""INSERT INTO store_experience_tag(project_code,store_code,dimension,tag,evidence,source,review_status,confidence,updated_by)
                                     VALUES (%s,%s,%s,%s,%s,%s,'auto',%s,'auto_extract')
                                     ON CONFLICT (project_code,store_code,dimension,tag) DO UPDATE SET
                                       evidence=EXCLUDED.evidence,source=EXCLUDED.source,confidence=EXCLUDED.confidence,updated_by='auto_extract',updated_at=now()
                                     WHERE store_experience_tag.review_status='auto' AND store_experience_tag.source IN ('extracted_from_profile','category_rule')""",
                                [project, c["store_code"], c["dimension"], c["tag"], c["evidence"], c["source"], c["confidence"]])
                    if old: updated += 1
                    else: inserted += 1
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "inserted": inserted, "updated": updated, "skipped": skipped}
    return {"ok": True, "inserted": inserted, "updated": updated, "skipped": skipped}


def prune_stale_auto_candidates(valid_keys: set[tuple[str, str, str]], project_code: str | None = None) -> int:
    """删除本轮不再成立的旧自动候选（仅 auto + 自动抽取 + 未被人工审核的行）。人工通过/驳回永久保留。"""
    project = project_code or settings.project_code
    deleted = 0
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT store_code,dimension,tag FROM store_experience_tag WHERE project_code=%s AND review_status='auto' AND updated_by='auto_extract'", [project])
                for code, dim, tag in cur.fetchall():
                    if (code, dim, tag) not in valid_keys:
                        cur.execute("DELETE FROM store_experience_tag WHERE project_code=%s AND store_code=%s AND dimension=%s AND tag=%s AND review_status='auto' AND updated_by='auto_extract'", [project, code, dim, tag])
                        deleted += cur.rowcount
    except Exception:
        return deleted
    return deleted


def review_hints(row: dict) -> list[str]:
    """给审核人的风险提示（不改变标签本身，只帮助人判断证据是否足够）。"""
    if row.get("review_status") not in ("auto", "pending"):
        return []
    hints = []
    ev = row.get("evidence") or ""; tag = row.get("tag") or ""; conf = float(row.get("confidence") or 0)
    if conf < 0.8:
        hints.append("低置信：主要由品类规则推断，建议核实现场或菜单")
    if tag == "清淡倾向" and ("推荐菜品" in ev or "售价" in ev):
        hints.append("证据可能只来自单个菜品/配菜，不代表整家店整体清淡；建议核对完整菜单或人工试吃")
    if tag == "亲子友好":
        hints.append("请核实宝宝椅、儿童餐等是否真实提供及适用条件；“家庭聚餐”不等于有儿童设施")
    if tag == "热食":
        hints.append("确认该店是否以热食为主，避免仅因单个热菜/配菜推断整店")
    if tag == "一人食":
        hints.append("确认是否实际设吧台/单人位或提供小份，不仅凭通用介绍文案")
    if tag == "久坐聊天":
        hints.append("确认是否不限时/有适合久坐的座位，尖峰是否催桌")
    if tag == "快出餐":
        hints.append("确认高峰是否仍能快速出餐，是否仅品类标签推断")
    return hints


def list_tags(store_code: str = "", project_code: str | None = None, include_all: bool = True) -> list[dict]:
    project = project_code or settings.project_code
    sql = """SELECT t.store_code,COALESCE(s.name,t.store_code),t.dimension,t.tag,t.evidence,t.source,t.review_status,t.confidence,t.updated_by,t.updated_at
               FROM store_experience_tag t
               LEFT JOIN store s ON s.project_code=t.project_code AND s.store_code=t.store_code
              WHERE t.project_code=%s"""
    params: list = [project]
    if store_code: sql += " AND t.store_code=%s"; params.append(store_code)
    if not include_all: sql += " AND t.review_status IN ('auto','approved')"
    sql += " ORDER BY t.store_code,t.dimension,t.tag"
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params); rows = cur.fetchall()
    out = []
    for r in rows:
        item = {"store_code": r[0], "store_name": r[1], "dimension": r[2], "tag": r[3], "evidence": r[4], "source": r[5], "review_status": r[6],
                "confidence": float(r[7] or 0), "updated_by": r[8], "updated_at": r[9].isoformat() if isinstance(r[9], datetime) else str(r[9])}
        item["review_hints"] = review_hints(item); out.append(item)
    return out


def review_many(items: list[dict], status: str, operator: str = "operator") -> dict:
    """批量审核（每项 store_code/dimension/tag）；事务内逐项更新，不存在项计入missing。"""
    if status not in ("pending", "approved", "rejected"): raise ValueError("审核状态只能是 pending/approved/rejected")
    done = missing = 0
    with _connect() as conn:
        with conn.cursor() as cur:
            for it in items:
                cur.execute("UPDATE store_experience_tag SET review_status=%s,updated_by=%s,updated_at=now() WHERE project_code=%s AND store_code=%s AND dimension=%s AND tag=%s",
                            [status, operator, settings.project_code, it.get("store_code"), it.get("dimension"), it.get("tag")])
                if cur.rowcount: done += 1
                else: missing += 1
    return {"ok": True, "updated": done, "missing": missing, "status": status}


def upsert_manual(store_code: str, dimension: str, tag: str, evidence: str = "", status: str = "pending", operator: str = "operator") -> dict:
    if dimension not in DIMENSIONS: raise ValueError("未知体验维度")
    if status not in ("pending", "approved", "rejected"): raise ValueError("未知审核状态")
    if not store_code or not tag: raise ValueError("store_code/tag 必填")
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO store_experience_tag(project_code,store_code,dimension,tag,evidence,source,review_status,confidence,updated_by)
                           VALUES (%s,%s,%s,%s,%s,'manual',%s,1.0,%s)
                           ON CONFLICT (project_code,store_code,dimension,tag) DO UPDATE SET evidence=EXCLUDED.evidence,source='manual',review_status=EXCLUDED.review_status,confidence=1.0,updated_by=EXCLUDED.updated_by,updated_at=now()""",
                        [settings.project_code, store_code.strip(), dimension, tag.strip(), evidence.strip(), status, operator])
    return {"ok": True}


def review_tag(store_code: str, dimension: str, tag: str, status: str, operator: str = "operator") -> dict:
    if status not in VALID_REVIEW: raise ValueError("审核状态只能是 pending/approved/rejected")
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE store_experience_tag SET review_status=%s,updated_by=%s,updated_at=now() WHERE project_code=%s AND store_code=%s AND dimension=%s AND tag=%s",
                        [status, operator, settings.project_code, store_code, dimension, tag])
            return {"ok": cur.rowcount > 0}


def delete_tag(store_code: str, dimension: str, tag: str) -> dict:
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM store_experience_tag WHERE project_code=%s AND store_code=%s AND dimension=%s AND tag=%s",
                        [settings.project_code, store_code, dimension, tag])
            return {"ok": cur.rowcount > 0}
