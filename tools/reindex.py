# -*- coding: utf-8 -*-
"""增量重建检索块（kb_chunk）——日常维护最常用的命令。

为什么需要它：
    内容改在 content_block，但检索用的是 kb_chunk（含向量）。
    改文案后如果不重建，用户搜到的还是旧内容。
    状态（上下线）有触发器自动同步，但**正文和向量不会自动更新**。

用法：
    python -m tools.reindex          # 只重建「新增 / 文本变了 / 状态变了 / 模型变了」的块
    python -m tools.reindex --all    # 全量重算（换 embedding 模型后用）
    python -m tools.reindex --dry    # 只看会重建多少条，不动库
"""

from __future__ import annotations

import sys

from app.config import settings
from app.adapters.embed import build_embedder


def rebuild(full: bool = False, dry: bool = False, quiet: bool = False) -> int:
    """重建检索块，返回重建条数。供 import_excel 等调用。"""
    import psycopg

    cfg = settings
    embedder = build_embedder(cfg)
    model = getattr(embedder, "name", cfg.embed_model)

    # 0) 每家店自动生成一条「基础信息」内容块（kind='basic'）
    #    否则没有运营内容的店铺搜不到，问「X 在哪」会答"没查到"。
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO content_block(project_code, store_code, kind, slot_no,
                                          title, body, status, source, updated_by)
                SELECT s.project_code, s.store_code, 'basic', 0, s.name,
                       jsonb_build_object('text',
                         s.name || '，' || s.store_category
                         || CASE WHEN s.floor < 0 THEN '，B' || abs(s.floor) || '层'
                                 ELSE '，' || s.floor || ' 楼' END
                         || CASE WHEN s.avg_price > 0 THEN '，人均 ' || s.avg_price || ' 元' ELSE '' END
                         || CASE WHEN s.rating IS NOT NULL THEN '，评分 ' || s.rating ELSE '' END),
                       CASE WHEN s.status = 1 THEN 'online' ELSE 'offline' END,
                       'manual', 'system'
                  FROM store s
                 WHERE s.project_code = %s
                   AND NOT EXISTS (
                        SELECT 1 FROM content_block b
                         WHERE b.project_code = s.project_code
                           AND b.store_code = s.store_code AND b.kind = 'basic')
                """,
                [cfg.project_code],
            )
            added = cur.rowcount
    if added and not quiet:
        print(f"已为 {added} 家店铺补齐基础信息块")

    select_sql = """
        SELECT b.id, b.store_code, b.kind, b.status, b.title,
               b.body->>'text' AS body, s.store_category, s.floor,
               b.body->>'floor' AS floor_in_body,
               c.id AS chunk_id, c.chunk_text, c.status AS chunk_status,
               c.embed_model
          FROM content_block b
          LEFT JOIN store s
                 ON s.project_code = b.project_code AND s.store_code = b.store_code
          LEFT JOIN kb_chunk c ON c.block_id = b.id
         WHERE b.project_code = %s
    """

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(select_sql, [cfg.project_code])
            rows = cur.fetchall()

        todo = []
        for (block_id, store_code, kind, status, title, body, cat, floor,
             floor_in_body, chunk_id, chunk_text, chunk_status, chunk_model) in rows:
            if kind == "facility":
                cat = None
                # 设施楼层优先从 body.floor 读（新设施都写在这里），旧数据回退到字典
                try:
                    fb = int(floor_in_body) if floor_in_body not in (None, "") else None
                except (TypeError, ValueError):
                    fb = None
                if fb is not None:
                    floor = fb
                else:
                    from app import demo_data
                    floor = demo_data.FACILITY_FLOOR.get(title, floor)

            text = f"{title}：{body}"

            need = (
                full
                or chunk_id is None
                or chunk_text != text
                or chunk_status != status
                or chunk_model != model
            )
            if need:
                todo.append((block_id, store_code, kind, status, cat, floor, text))

        print(f"模式 {cfg.mode} / 向量模型 {model} / 维度 {getattr(embedder, 'dim', '?')}")
        print(f"内容块共 {len(rows)} 条，需要重建 {len(todo)} 条")
        if dry or not todo:
            if dry:
                if not quiet:
                    for t in todo[:10]:
                        print(f"  - block={t[0]} kind={t[2]} text={t[6][:36]}")
                    if len(todo) > 10:
                        print(f"  …… 还有 {len(todo) - 10} 条")
            return 0

        # 分批：算一批、写一批。这样即使中途超时/中断，已完成的部分也会保留，
        # 下次运行只补剩下的（reindex 本来就是增量的）。
        STEP = 100
        done = 0
        with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                for i in range(0, len(todo), STEP):
                    batch = todo[i:i + STEP]
                    vecs = embedder.encode([t[6] for t in batch])
                    cur.execute(
                        "DELETE FROM kb_chunk WHERE block_id = ANY(%s)",
                        [[t[0] for t in batch]],
                    )
                    cur.executemany(
                        """INSERT INTO kb_chunk(block_id, project_code, store_code, kind, status,
                                                biz_category, floor, chunk_text, embedding, embed_model)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::vector,%s)""",
                        [
                            (t[0], cfg.project_code, t[1], t[2], t[3], t[4], t[5], t[6],
                             f"[{','.join(f'{x:.6f}' for x in v.tolist())}]", model)
                            for t, v in zip(batch, vecs)
                        ],
                    )
                    done += len(batch)
                    if not quiet:
                        print(f"  已重建 {done}/{len(todo)}")
    if not quiet:
        print(f"完成：重建 {done} 条")
    return done


def main() -> None:
    rebuild(full="--all" in sys.argv, dry="--dry" in sys.argv)


if __name__ == "__main__":
    main()
