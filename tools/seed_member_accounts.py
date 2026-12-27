# -*- coding: utf-8 -*-
"""会员账户：建表 + 造 3 个模拟会员（含 1 个无车牌的游客态）。

设计要点（与 conversation.state 的分工）：
    conversation.state  → 这段对话进行到哪了
    member              → 这个人是谁（等级/积分/车牌/偏好）
    实时数据（停车费）   → 现查现用，不落库

车牌是敏感信息：只在后端用于查停车费，**不进大模型 prompt**。

用法：
    python -m tools.seed_member_accounts --dry
    python -m tools.seed_member_accounts
"""

from __future__ import annotations

import json
import sys

import psycopg

from app.config import settings

DDL = """
CREATE TABLE IF NOT EXISTS member (
    id           text PRIMARY KEY,
    project_code text NOT NULL,
    nickname     text,
    level        text NOT NULL DEFAULT '积分卡',
    points       int  NOT NULL DEFAULT 0,
    plate_no     text,
    phone        text,
    tags         jsonb NOT NULL DEFAULT '[]'::jsonb,
    tag_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_seen_at timestamptz,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE conversation ADD COLUMN IF NOT EXISTS member_id text;
CREATE INDEX IF NOT EXISTS idx_conversation_member ON conversation (project_code, member_id);
"""

MEMBERS = [
    {
        "id": "M1001",
        "nickname": "王女士",
        "level": "金卡",
        "points": 2340,
        "plate_no": "辽A12345",
        "phone": "138****6688",
        "tags": ["亲子", "轻食"],
        "tag_evidence": {"亲子": {"次数": 5, "来源": "对话"}, "轻食": {"次数": 3, "来源": "对话"}},
    },
    {
        "id": "M1002",
        "nickname": "李先生",
        "level": "黑金卡",
        "points": 58200,
        "plate_no": "辽A88888",
        "phone": "139****0001",
        "tags": ["美妆", "奢侈品"],
        "tag_evidence": {"美妆": {"次数": 4, "来源": "对话"}, "奢侈品": {"次数": 2, "来源": "对话"}},
    },
    {
        "id": "M1003",
        "nickname": "张小姐",
        "level": "银卡",
        "points": 860,
        "plate_no": None,          # 没绑车牌 → A 链路应引导绑定
        "phone": "137****2233",
        "tags": [],
        "tag_evidence": {},
    },
    {
        "id": "M1004",
        "nickname": "赵先生",
        "level": "积分卡",
        "points": 120,
        "plate_no": "辽A66666",    # 无免费时长 → 演示「需要自己付一部分」
        "phone": "136****7711",
        "tags": ["数码"],
        "tag_evidence": {"数码": {"次数": 3, "来源": "对话"}},
    },
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    print("会员：")
    for m in MEMBERS:
        plate = m["plate_no"] or "（未绑定）"
        print(f"  {m['id']}  {m['nickname']:<6} {m['level']:<5} {m['points']:>6} 分  "
              f"车牌 {plate:<10} 偏好 {m['tags'] or '无'}")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.executemany(
                """INSERT INTO member(id, project_code, nickname, level, points,
                                      plate_no, phone, tags, tag_evidence, last_seen_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb, now())
                   ON CONFLICT (id) DO UPDATE SET
                     nickname=EXCLUDED.nickname, level=EXCLUDED.level,
                     points=EXCLUDED.points, plate_no=EXCLUDED.plate_no,
                     phone=EXCLUDED.phone, tags=EXCLUDED.tags,
                     tag_evidence=EXCLUDED.tag_evidence, updated_at=now()""",
                [
                    (m["id"], cfg.project_code, m["nickname"], m["level"], m["points"],
                     m["plate_no"], m["phone"],
                     json.dumps(m["tags"], ensure_ascii=False),
                     json.dumps(m["tag_evidence"], ensure_ascii=False))
                    for m in MEMBERS
                ],
            )
            cur.execute("SELECT count(*) FROM member WHERE project_code=%s", [cfg.project_code])
            print(f"\n已写入 {cur.fetchone()[0]} 个会员")


if __name__ == "__main__":
    main()
