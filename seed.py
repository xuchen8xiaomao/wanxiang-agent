# -*- coding: utf-8 -*-
"""把演示数据灌进 PostgreSQL（prod 模式用）。

用法：
    set WX_MODE=prod
    python seed.py            # 建数据
    python seed.py --reset    # 先清空再灌
"""

from __future__ import annotations

import json
import sys

from app import demo_data
from app.config import settings
from app.adapters.embed import build_embedder


def main() -> None:
    from app.data.store import PgStore  # 延迟导入，避免 demo 模式需要 psycopg

    cfg = settings
    embedder = build_embedder(cfg)
    store = PgStore(cfg.pg_dsn, embedder, project=cfg.project_code)
    project = cfg.project_code

    if "--reset" in sys.argv:
        with store._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("TRUNCATE message, conversation, kb_chunk, content_block, "
                            "intent_sample, intent, store RESTART IDENTITY CASCADE")
        print("已清空")

    # ---- 店铺 -------------------------------------------------------
    rows = [
        (project, code, name, alias, cat, demo_data.STORE_CATEGORY.get(code),
         floor, price, rating, hot, status)
        for code, name, alias, cat, floor, price, rating, hot, status in demo_data.STORES
    ]
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO store(project_code, store_code, name, alias, biz_category,
                                     store_category, floor, avg_price, rating, is_hot, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (project_code, store_code) DO UPDATE SET
                     name=EXCLUDED.name, alias=EXCLUDED.alias,
                     biz_category=EXCLUDED.biz_category,
                     store_category=EXCLUDED.store_category,
                     floor=EXCLUDED.floor,
                     avg_price=EXCLUDED.avg_price, rating=EXCLUDED.rating,
                     is_hot=EXCLUDED.is_hot, status=EXCLUDED.status""",
                rows,
            )
    print(f"店铺 {len(rows)} 条")

    # ---- 内容 -------------------------------------------------------
    blocks: list[tuple] = []
    for code, kind, slot, title, text, status, source in demo_data.CONTENT_BLOCKS:
        blocks.append(
            (project, code, kind, slot, title, json.dumps({"text": text}, ensure_ascii=False),
             status, source)
        )
    for fcode, fname, ftext, status in demo_data.FACILITIES:
        blocks.append(
            (project, None, "facility", 0, fcode,
             json.dumps({"text": ftext}, ensure_ascii=False), status, "manual")
        )
    for idx, (intent_code, q, a) in enumerate(demo_data.FAQ, start=1):
        blocks.append(
            (project, None, "faq", idx, q,
             json.dumps({"text": a}, ensure_ascii=False), "online", "manual")
        )

    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                             title, body, status, source)
                   VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s)
                   ON CONFLICT (project_code, store_code, kind, slot_no) DO UPDATE SET
                     title=EXCLUDED.title, body=EXCLUDED.body,
                     status=EXCLUDED.status, source=EXCLUDED.source""",
                blocks,
            )
    print(f"内容块 {len(blocks)} 条")

    # ---- 检索块（派生）----------------------------------------------
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT b.id, b.store_code, b.kind, b.status, b.title, b.body->>'text',
                          s.biz_category, s.floor
                   FROM content_block b
                   LEFT JOIN store s
                     ON s.project_code = b.project_code AND s.store_code = b.store_code
                   ORDER BY b.id"""
            )
            raw = cur.fetchall()
            cur.execute("DELETE FROM kb_chunk")
            texts, meta = [], []
            for block_id, store_code, kind, status, title, body, cat, floor in raw:
                # 统一成「标题：正文」——FAQ 的标题是问题、正文是答案；
                # 设施的标题是"L1-母婴室"这样的编码，正文是说明。
                chunk = f"{title}：{body}"
                if kind == "facility":
                    floor = demo_data.FACILITY_FLOOR.get(title, floor)
                    cat = None
                texts.append(chunk)
                meta.append((block_id, project, store_code, kind, status, cat, floor, chunk))

    vecs = embedder.encode(texts)
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO kb_chunk(block_id, project_code, store_code, kind, status,
                                        biz_category, floor, chunk_text, embedding, embed_model)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,%s)""",
                [m + (f"[{','.join(f'{x:.6f}' for x in v.tolist())}]", embedder.name)
                 for m, v in zip(meta, vecs)],
            )
    print(f"检索块 {len(meta)} 条（维度 {getattr(embedder, 'dim', '?')}）")

    # ---- 意图 + 例句 ------------------------------------------------
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO intent(project_code, code, route, name_cn)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (project_code, code) DO UPDATE SET
                     route=EXCLUDED.route, name_cn=EXCLUDED.name_cn""",
                [(project, code, route, name) for code, route, name, _s in demo_data.INTENTS],
            )
            cur.execute("SELECT code, id FROM intent WHERE project_code = %s", [project])
            id_of = dict(cur.fetchall())

    samples = [(code, ex) for code, exs in demo_data.INTENT_SAMPLES.items() for ex in exs]
    svecs = embedder.encode([s[1] for s in samples])
    with store._connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM intent_sample")
            cur.executemany(
                """INSERT INTO intent_sample(intent_id, text, embedding, embed_model)
                   VALUES (%s,%s,%s::vector,%s)""",
                [(id_of[c], t, f"[{','.join(f'{x:.6f}' for x in v.tolist())}]", embedder.name)
                 for (c, t), v in zip(samples, svecs)],
            )
    print(f"意图 {len(demo_data.INTENTS)} 个 / 例句 {len(samples)} 条")
    print("完成。可以启动：uvicorn app.main:app --port 8000")


if __name__ == "__main__":
    main()
