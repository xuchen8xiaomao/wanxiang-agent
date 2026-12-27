# -*- coding: utf-8 -*-
"""生成 Excel 知识库模板（运营填写用）。

用法：
    python -m tools.make_template              # 从数据库导出当前数据做样例
    python -m tools.make_template --blank      # 只要表头，不带数据

产物：data/templates/知识库_店铺.xlsx
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "templates"

STATUS_MAP = {"online": "已上线", "pending": "待上线", "offline": "已下线"}
SOURCE_MAP = {"manual": "人工", "crawl": "爬虫"}

HEAD_FILL = PatternFill("solid", fgColor="2F5597")
REQ_FILL = PatternFill("solid", fgColor="C00000")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=10)
NOTE_FONT = Font(color="808080", size=9, italic=True)
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

# 每个 sheet：(名称, 说明, 列定义[(列名, 宽度, 必填, 备注)])
SHEETS = [
    (
        "1_店铺基础",
        "只读信息，来自 ERP。运营不要改这几列以外的内容。主推商品可维护。",
        [
            ("商家编码", 12, True, "唯一，如 S001"),
            ("商家名称", 18, True, ""),
            ("别名", 16, False, "多个用 | 分隔"),
            ("拼音", 14, False, "检索用"),
            ("业态分类", 12, True, "火锅/日料/服饰…"),
            ("楼层", 8, True, "数字，B1 填 -1"),
            ("ERP商铺号", 14, False, ""),
            ("店铺状态", 10, True, "营业 / 闭店"),
            ("人均消费", 10, False, "整数，无则留空"),
            ("评分", 8, False, "0-5，一位小数"),
            ("是否网红店", 10, False, "是 / 否"),
            ("开业时间", 12, False, "YYYY-MM-DD"),
            ("主推商品", 22, False, "ERP 提供给运营参考"),
        ],
    ),
    (
        "2_店铺面客",
        "对客展示的店铺介绍。每个模块独立三态；下线后用户搜不到。",
        [
            ("商家编码", 12, True, "必须在「1_店铺基础」里存在"),
            ("模块状态", 10, True, "待上线 / 已上线 / 已下线"),
            ("核心卖点", 24, False, "一句话抓住重点"),
            ("外网店铺描述", 40, True, "对外展示的完整介绍"),
            ("店铺环境图", 24, False, "图片 URL，多个用 | 分隔"),
            ("菜系", 10, False, "餐饮必填：川菜/日料…"),
            ("辣度", 8, False, "1-5，非餐饮留空"),
            ("排名描述", 16, False, "如「区域热门榜第2」"),
            ("适合场景", 18, False, "聚餐|约会|一人食，用 | 分隔"),
            ("就餐人数", 12, False, "如「2-4人」"),
            ("配套设施", 20, False, "儿童座椅|包间|停车，用 | 分隔"),
            ("数据来源", 10, True, "人工 / 爬虫"),
        ],
    ),
    (
        "3_菜品",
        "单店最多 5 套，序号 1-5 不能重复。",
        [
            ("商家编码", 12, True, ""),
            ("序号", 8, True, "1-5"),
            ("菜品名称", 18, True, ""),
            ("售价", 10, False, "数字，单位元"),
            ("推荐理由", 30, True, "为什么推荐它"),
            ("菜品图片", 24, False, "URL"),
            ("模块状态", 10, True, "待上线 / 已上线 / 已下线"),
        ],
    ),
    (
        "4_门店活动",
        "门店当前参与的活动，可单独上下线。",
        [
            ("商家编码", 12, True, ""),
            ("序号", 8, True, "1-5"),
            ("活动名称", 18, False, ""),
            ("活动内容", 40, True, "如「满100减20，周一可用」"),
            ("活动时间", 16, False, "如「2026-01-01 至 2026-02-28」"),
            ("模块状态", 10, True, "待上线 / 已上线 / 已下线"),
        ],
    ),
]


def _load_from_db(project: str):
    import psycopg

    from app.config import settings

    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """select store_code, name, alias, pinyin, biz_category, floor, shop_no,
                          status, avg_price, rating, is_hot, open_time, main_products
                     from store where project_code=%s order by store_code""",
                [project],
            )
            stores = cur.fetchall()
            cur.execute(
                """select store_code, kind, slot_no, status, source, title, body
                     from content_block
                    where project_code=%s and store_code is not null
                    order by store_code, kind, slot_no""",
                [project],
            )
            blocks = cur.fetchall()
    return stores, blocks


def _sheet_store(ws, stores):
    for s in stores:
        (code, name, alias, pinyin, cat, floor, shop_no, status,
         price, rating, hot, open_time, main_products) = s
        ws.append([
            code, name, "|".join(alias or []), pinyin or "", cat, floor, shop_no or "",
            "营业" if status == 1 else "闭店",
            price or None, float(rating) if rating else None,
            "是" if hot else "否",
            open_time.strftime("%Y-%m-%d") if open_time else None,
            main_products or "",
        ])


def _sheet_profile(ws, blocks):
    for store_code, kind, slot, status, source, title, body in blocks:
        if kind != "profile":
            continue
        b = body or {}
        ws.append([
            store_code, STATUS_MAP.get(status, status),
            b.get("sell_point", ""), b.get("outside_desc", "") or b.get("text", ""),
            "|".join(b.get("env_images", [])), b.get("cuisine", ""),
            b.get("spicy_level"), b.get("ranking", ""),
            "|".join(b.get("scenes", [])), b.get("party_size", ""),
            "|".join(b.get("facilities", [])), SOURCE_MAP.get(source, source),
        ])


def _sheet_dish(ws, blocks):
    for store_code, kind, slot, status, source, title, body in blocks:
        if kind != "dish":
            continue
        b = body or {}
        ws.append([
            store_code, slot, b.get("name", "") or title,
            b.get("price"), b.get("recommend", "") or b.get("text", ""),
            "|".join(b.get("images", [])), STATUS_MAP.get(status, status),
        ])


def _sheet_activity(ws, blocks):
    for store_code, kind, slot, status, source, title, body in blocks:
        if kind != "activity":
            continue
        b = body or {}
        ws.append([
            store_code, slot, b.get("name", "") or title,
            b.get("content", "") or b.get("text", ""),
            b.get("period", ""), STATUS_MAP.get(status, status),
        ])


def _style(ws, spec, note: str):
    ws.freeze_panes = "A3"
    # 第 1 行：说明
    ws.cell(row=1, column=1, value=f"说明：{note}").font = NOTE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(spec))
    # 第 2 行：表头
    for i, (name, width, required, hint) in enumerate(spec, start=1):
        c = ws.cell(row=2, column=i, value=name + ("*" if required else ""))
        c.fill = REQ_FILL if required else HEAD_FILL
        c.font = HEAD_FONT
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = BORDER
        ws.column_dimensions[get_column_letter(i)].width = width
        if hint:
            ws.cell(row=2, column=i).comment = None  # 备注放说明区
    ws.row_dimensions[2].height = 22


def _add_validations(ws, spec, n_rows: int):
    """给状态类列加下拉，减少填错。"""
    for i, (name, _w, _r, _h) in enumerate(spec, start=1):
        col = get_column_letter(i)
        if name == "模块状态":
            dv = DataValidation(type="list", formula1='"待上线,已上线,已下线"', allow_blank=False)
            ws.add_data_validation(dv)
            dv.add(f"{col}3:{col}{max(n_rows, 200)}")
        elif name == "数据来源":
            dv = DataValidation(type="list", formula1='"人工,爬虫"', allow_blank=False)
            ws.add_data_validation(dv)
            dv.add(f"{col}3:{col}{max(n_rows, 200)}")
        elif name == "店铺状态":
            dv = DataValidation(type="list", formula1='"营业,闭店"', allow_blank=False)
            ws.add_data_validation(dv)
            dv.add(f"{col}3:{col}{max(n_rows, 200)}")
        elif name == "是否网红店":
            dv = DataValidation(type="list", formula1='"是,否"', allow_blank=True)
            ws.add_data_validation(dv)
            dv.add(f"{col}3:{col}{max(n_rows, 200)}")


def _write_readme(wb):
    ws = wb.create_sheet("0_说明", 0)
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 92
    rows = [
        ("知识库① 店铺知识库 · 填写说明", ""),
        ("", ""),
        ("填表规则", "第 1 行是说明、第 2 行是表头，数据从第 3 行开始。带 * 的列必填。"),
        ("", "不要改 sheet 名、不要加列、不要删列——导入器按列名匹配。"),
        ("", "商家编码必须先在「1_店铺基础」里填写，其他 sheet 引用它。"),
        ("", ""),
        ("三态说明", "待上线：内容已填但不对外展示"),
        ("", "已上线：用户能搜到"),
        ("", "已下线：用户搜不到，但数据保留"),
        ("", ""),
        ("数据来源", "人工：运营自己填的，导入后不会再被爬虫覆盖"),
        ("", "爬虫：从外网抓的，可被下次抓取覆盖（人工改过则转人工）"),
        ("", ""),
        ("常见错误", "菜品序号重复（单店 1-5 唯一）"),
        ("", "商家编码在「1_店铺基础」里不存在"),
        ("", "模块状态填了「上线」而不是「已上线」"),
        ("", ""),
        ("导入命令", "python -m tools.import_excel data/templates/知识库_店铺.xlsx --dry"),
        ("", "去掉 --dry 即真正写入；写入后会自动重建向量索引"),
    ]
    for r, (a, b) in enumerate(rows, start=1):
        ws.cell(row=r, column=1, value=a).font = Font(bold=(r == 1), size=11 if r == 1 else 10)
        ws.cell(row=r, column=2, value=b).font = Font(size=10)
        ws.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws.row_dimensions[1].height = 24


def main() -> None:
    blank = "--blank" in sys.argv
    from app.config import settings

    stores, blocks = ([], []) if blank else _load_from_db(settings.project_code)

    wb = Workbook()
    wb.remove(wb.active)
    _write_readme(wb)

    builders = {
        "1_店铺基础": _sheet_store,
        "2_店铺面客": _sheet_profile,
        "3_菜品": _sheet_dish,
        "4_门店活动": _sheet_activity,
    }
    for name, note, spec in SHEETS:
        ws = wb.create_sheet(name)
        _style(ws, spec, note)
        if not blank:
            builders[name](ws, stores if name == "1_店铺基础" else blocks)
        _add_validations(ws, spec, ws.max_row)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "知识库_店铺.xlsx"
    wb.save(out)
    print(f"已生成：{out}")
    print(f"  sheet：{', '.join(wb.sheetnames)}")
    if blank:
        print("  （空模板，只有表头）")
    else:
        print(f"  样例数据：店铺 {len(stores)} 家 / 内容块 {len(blocks)} 条")
    print(f"\n今天：{date.today()}")


if __name__ == "__main__":
    main()
