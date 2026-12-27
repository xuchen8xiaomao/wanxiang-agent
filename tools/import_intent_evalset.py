# -*- coding: utf-8 -*-
"""把《意图识别测评集_300_v2.xlsx》全部导入测试面板的 intent_eval 测试集。

用法：python -m tools.import_intent_evalset
幂等：每次先删除旧的 intent_eval 再重新导入 300 条；不动 functional 的 5 条功能用例。
"""
from __future__ import annotations
import json
from pathlib import Path
import openpyxl
import psycopg
from app.config import settings
from app.core.intent import CN2CODE

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "意图识别测评集_300_v2.xlsx"


def main() -> None:
    ws = openpyxl.load_workbook(SRC, read_only=True, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    header = list(rows[0])
    idx = {name: i for i, name in enumerate(header)}
    bad_names = set()
    cleaned = []
    for r in rows[1:]:
        code = str(r[idx["编号"]] or "").strip()
        question = str(r[idx["问题"]] or "").strip()
        if not code or not question:
            continue
        primary_cn = str(r[idx["主意图"]] or "").strip()
        involved_cn = [x.strip() for x in str(r[idx["涉及意图"]] or "").split("+") if x.strip()]
        unknown = [x for x in [primary_cn] + involved_cn if x not in CN2CODE]
        if unknown:
            bad_names.update(unknown)
            continue
        primary = CN2CODE[primary_cn]
        intents = list(dict.fromkeys(CN2CODE[x] for x in involved_cn))
        compound = str(r[idx["是否复合"]] or "否").strip() == "是"
        length_tier = str(r[idx["长度档"]] or "").strip()
        typo = str(r[idx["错别字/ASR"]] or "").strip()
        note = str(r[idx["备注"]] or "").strip()
        expected = (f"主意图：{primary_cn}（{primary}）；涉及意图：{' + '.join(involved_cn)}；"
                    f"是否复合：{'是' if compound else '否'}；长度档：{length_tier}"
                    + (f"；错别字/ASR：{typo}" if typo else "")
                    + (f"；备注：{note}" if note else ""))
        cleaned.append((code, primary_cn, question, expected, json.dumps(intents, ensure_ascii=False), compound, typo or note))
    if bad_names:
        raise SystemExit(f"发现未映射的意图中文名：{sorted(bad_names)}")
    if len(cleaned) != 300:
        raise SystemExit(f"导出行数不是300：{len(cleaned)}")
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM test_case WHERE project_code=%s AND suite='intent_eval'", [settings.project_code])
            for code, primary_cn, q, expected, intents_json, compound, note in cleaned:
                cur.execute(
                    """INSERT INTO test_case(project_code, category, question, expected, must_include, must_not_include,
                                              enabled, suite, case_code, expected_primary, expected_intents, is_compound, note)
                       VALUES (%s,%s,%s,%s,'[]'::jsonb,'[]'::jsonb,true,'intent_eval',%s,%s,%s::jsonb,%s,%s)""",
                    [settings.project_code, "意图识别 · " + primary_cn + (" · 复合" if compound else " · 单意图"),
                     q, expected, code, CN2CODE[primary_cn], intents_json, compound, note or ""],
                )
    print(f"已导入 {len(cleaned)} 条意图识别测评用例 → test_case.suite='intent_eval'，来源：{SRC.name}")


if __name__ == "__main__":
    main()
