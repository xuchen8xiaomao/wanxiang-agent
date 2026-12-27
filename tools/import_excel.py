# -*- coding: utf-8 -*-
"""把 Excel 知识库导入 PostgreSQL。

用法：
    python -m tools.import_excel data/templates/知识库_店铺.xlsx --dry   # 只校验
    python -m tools.import_excel data/templates/知识库_店铺.xlsx         # 校验并写入

流程：读表 → 逐行校验 → 写 store / content_block → 重建 kb_chunk（向量）

设计要点：
  - 结构化字段存 body JSON，检索用文本另存 body.text（由结构化字段拼出来）
  - 全部按业务主键 upsert，可重复导入
  - 校验失败**一条都不写**（避免半成品数据入库）
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

STATUS_IN = {"待上线": "pending", "已上线": "online", "已下线": "offline"}
SOURCE_IN = {"人工": "manual", "爬虫": "crawl"}

KINDS = {
    "2_店铺面客": "profile",
    "3_菜品": "dish",
    "4_门店活动": "activity",
}


class Row:
    def __init__(self, sheet: str, excel_row: int, data: dict):
        self.sheet = sheet
        self.excel_row = excel_row
        self.data = data

    def get(self, name: str):
        v = self.data.get(name)
        return v.strip() if isinstance(v, str) else v


def read_sheet(ws) -> list[Row]:
    """自动定位表头行（含「商家编码」的那一行），数据从表头下一行开始。

    这样既能读标准模板（第 1 行说明、第 2 行表头），
    也能读只有表头的简版 Excel（第 1 行表头）。
    """
    header_row = None
    for r in range(1, min(ws.max_row, 10) + 1):
        vals = [str(c.value or "") for c in ws[r]]
        if any("商家编码" in v for v in vals):
            header_row = r
            break
    if header_row is None:
        return []

    headers = [str(c.value).replace("*", "").strip() if c.value else "" for c in ws[header_row]]
    rows = []
    for r in range(header_row + 1, ws.max_row + 1):
        values = [c.value for c in ws[r]]
        if all(v is None or str(v).strip() == "" for v in values):
            continue
        rows.append(Row(ws.title, r, dict(zip(headers, values))))
    return rows


def split_list(v) -> list[str]:
    if not v:
        return []
    return [x.strip() for x in str(v).replace("｜", "|").split("|") if x.strip()]


def as_int(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        return int(float(str(v)))
    except ValueError:
        return None


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python -m tools.import_excel <文件.xlsx> [--dry]")
        sys.exit(1)
    path = Path(sys.argv[1])
    dry = "--dry" in sys.argv
    if not path.exists():
        print(f"文件不存在：{path}")
        sys.exit(1)

    from app.config import settings

    wb = load_workbook(path, data_only=True)
    errors: list[str] = []

    def err(row: Row, col: str, msg: str) -> None:
        errors.append(f"[{row.sheet} 第{row.excel_row}行] {col}：{msg}")

    # ---------- 1. 店铺基础 ----------
    store_rows = read_sheet(wb["1_店铺基础"]) if "1_店铺基础" in wb.sheetnames else []
    stores = []
    for r in store_rows:
        code = r.get("商家编码")
        name = r.get("商家名称")
        cat = r.get("业态分类")
        floor = as_int(r.get("楼层"))
        status_txt = r.get("店铺状态") or "营业"
        if not code:
            err(r, "商家编码", "必填")
            continue
        if not name:
            err(r, "商家名称", "必填")
        if not cat:
            err(r, "业态分类", "必填")
        if floor is None:
            err(r, "楼层", "必填且必须是数字（B1 填 -1）")
        if status_txt not in ("营业", "闭店"):
            err(r, "店铺状态", f"只能是 营业/闭店，当前「{status_txt}」")
        rating = r.get("评分")
        if rating not in (None, "") and not isinstance(rating, (int, float)):
            try:
                rating = float(str(rating))
            except ValueError:
                err(r, "评分", "必须是数字")
                rating = None
        stores.append({
            "store_code": code, "name": name,
            "alias": split_list(r.get("别名")), "pinyin": r.get("拼音") or None,
            "biz_category": cat, "floor": floor,
            "shop_no": r.get("ERP商铺号") or None,
            "status": 0 if status_txt == "闭店" else 1,
            "avg_price": as_int(r.get("人均消费")) or 0,
            "rating": float(rating) if isinstance(rating, (int, float)) else None,
            "is_hot": (r.get("是否网红店") == "是"),
            "open_time": r.get("开业时间") if isinstance(r.get("开业时间"), datetime) is False else None,
            "main_products": r.get("主推商品") or None,
        })
        if isinstance(r.get("开业时间"), datetime):
            stores[-1]["open_time"] = r.get("开业时间").date().isoformat()
        elif isinstance(r.get("开业时间"), str) and r.get("开业时间"):
            stores[-1]["open_time"] = str(r.get("开业时间"))[:10]

    codes = {s["store_code"] for s in stores}
    top_cat = {}
    for s in stores:
        top_cat[s["store_code"]] = s["biz_category"]

    # ---------- 2. 内容类（面客 / 菜品 / 活动）----------
    blocks = []
    seen_slot: set[tuple] = set()

    def check_store(r: Row, code: str) -> bool:
        if not code:
            err(r, "商家编码", "必填")
            return False
        if code not in codes:
            err(r, "商家编码", f"「{code}」在「1_店铺基础」里不存在")
            return False
        return True

    def status_of(r: Row) -> str | None:
        txt = r.get("模块状态")
        if txt not in STATUS_IN:
            err(r, "模块状态", f"只能是 待上线/已上线/已下线，当前「{txt}」")
            return None
        return STATUS_IN[txt]

    # 面客
    for r in read_sheet(wb["2_店铺面客"]) if "2_店铺面客" in wb.sheetnames else []:
        code = r.get("商家编码")
        if not check_store(r, code):
            continue
        st = status_of(r)
        if st is None:
            continue
        desc = r.get("外网店铺描述")
        if not desc:
            err(r, "外网店铺描述", "必填")
            continue
        body = {
            "sell_point": r.get("核心卖点") or "",
            "outside_desc": desc,
            "env_images": split_list(r.get("店铺环境图")),
            "cuisine": r.get("菜系") or "",
            "spicy_level": as_int(r.get("辣度")),
            "ranking": r.get("排名描述") or "",
            "scenes": split_list(r.get("适合场景")),
            "party_size": r.get("就餐人数") or "",
            "facilities": split_list(r.get("配套设施")),
            "source": r.get("数据来源") or "人工",
        }
        # 检索文本：把能帮上检索的字段都拼进去
        parts = [body["sell_point"], desc]
        if body["cuisine"]:
            parts.append(f"菜系：{body['cuisine']}")
        if body["spicy_level"] is not None:
            parts.append(f"辣度：{body['spicy_level']}")
        if body["scenes"]:
            parts.append("适合场景：" + "、".join(body["scenes"]))
        if body["party_size"]:
            parts.append(f"就餐人数：{body['party_size']}")
        if body["facilities"]:
            parts.append("配套设施：" + "、".join(body["facilities"]))
        body["text"] = "。".join(p for p in parts if p)
        blocks.append({
            "store_code": code, "kind": "profile", "slot_no": 0, "title": "店铺介绍",
            "body": body, "status": st,
            "source": SOURCE_IN.get(r.get("数据来源") or "人工", "manual"),
        })

    # 菜品
    for r in read_sheet(wb["3_菜品"]) if "3_菜品" in wb.sheetnames else []:
        code = r.get("商家编码")
        if not check_store(r, code):
            continue
        st = status_of(r)
        if st is None:
            continue
        slot = as_int(r.get("序号"))
        if slot is None or not 1 <= slot <= 5:
            err(r, "序号", "必须是 1-5 的整数（单店最多 5 套菜品）")
            continue
        if (code, "dish", slot) in seen_slot:
            err(r, "序号", f"店铺 {code} 的菜品序号 {slot} 重复")
            continue
        seen_slot.add((code, "dish", slot))
        name = r.get("菜品名称")
        if not name:
            err(r, "菜品名称", "必填")
            continue
        recommend = r.get("推荐理由") or ""
        price = as_int(r.get("售价"))
        body = {
            "name": name, "price": price, "recommend": recommend,
            "images": split_list(r.get("菜品图片")),
            "text": f"{name}" + (f"，售价 {price} 元" if price else "") + (f"，{recommend}" if recommend else ""),
        }
        blocks.append({
            "store_code": code, "kind": "dish", "slot_no": slot,
            "title": f"推荐菜品{slot}", "body": body, "status": st,
            "source": "manual",
        })

    # 活动
    for r in read_sheet(wb["4_门店活动"]) if "4_门店活动" in wb.sheetnames else []:
        code = r.get("商家编码")
        if not check_store(r, code):
            continue
        st = status_of(r)
        if st is None:
            continue
        slot = as_int(r.get("序号")) or 1
        if not 1 <= slot <= 5:
            err(r, "序号", "必须是 1-5 的整数")
            continue
        content = r.get("活动内容")
        if not content:
            err(r, "活动内容", "必填")
            continue
        name = r.get("活动名称") or "门店活动"
        period = r.get("活动时间") or ""
        body = {
            "name": name, "content": content, "period": period,
            "text": f"{name}：{content}" + (f"（{period}）" if period else ""),
        }
        blocks.append({
            "store_code": code, "kind": "activity", "slot_no": slot,
            "title": "门店活动", "body": body, "status": st, "source": "manual",
        })

    # ---------- 汇总 ----------
    print(f"文件：{path.name}")
    print(f"店铺 {len(stores)} 行 / 面客 {sum(1 for b in blocks if b['kind']=='profile')} 行"
          f" / 菜品 {sum(1 for b in blocks if b['kind']=='dish')} 行"
          f" / 活动 {sum(1 for b in blocks if b['kind']=='activity')} 行")
    if errors:
        print(f"\n发现 {len(errors)} 个问题，未写入任何数据：")
        for e in errors[:40]:
            print("  ×", e)
        if len(errors) > 40:
            print(f"  …… 还有 {len(errors) - 40} 个")
        sys.exit(1)
    print("校验通过")

    if dry:
        print("（--dry 模式，未写入）")
        return

    # ---------- 写库 ----------
    import json

    import psycopg

    project = settings.project_code
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO store(project_code, store_code, name, alias, pinyin,
                                     biz_category, floor, shop_no, status, avg_price,
                                     rating, is_hot, open_time, main_products)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (project_code, store_code) DO UPDATE SET
                     name=EXCLUDED.name, alias=EXCLUDED.alias, pinyin=EXCLUDED.pinyin,
                     biz_category=EXCLUDED.biz_category, floor=EXCLUDED.floor,
                     shop_no=EXCLUDED.shop_no, status=EXCLUDED.status,
                     avg_price=EXCLUDED.avg_price, rating=EXCLUDED.rating,
                     is_hot=EXCLUDED.is_hot, open_time=EXCLUDED.open_time,
                     main_products=EXCLUDED.main_products""",
                [
                    (project, s["store_code"], s["name"], s["alias"], s["pinyin"],
                     s["biz_category"], s["floor"], s["shop_no"], s["status"],
                     s["avg_price"], s["rating"], s["is_hot"], s["open_time"] or None,
                     s["main_products"])
                    for s in stores
                ],
            )
            cur.executemany(
                """INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                             title, body, status, source, updated_by)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
                   ON CONFLICT (project_code, store_code, kind, slot_no) DO UPDATE SET
                     title=EXCLUDED.title, body=EXCLUDED.body,
                     status=EXCLUDED.status, source=EXCLUDED.source,
                     updated_by=EXCLUDED.updated_by, updated_at=now()""",
                [
                    (project, b["store_code"], b["kind"], b["slot_no"], b["title"],
                     json.dumps(b["body"], ensure_ascii=False), b["status"],
                     b["source"], "excel_import")
                    for b in blocks
                ],
            )
    print(f"已写入：店铺 {len(stores)} 行，内容块 {len(blocks)} 行")

    # ---------- 重建向量 ----------
    from tools.reindex import rebuild

    print("重建检索块…")
    n = rebuild(quiet=True)
    print(f"完成：重建 {n} 条检索块")


if __name__ == "__main__":
    main()
