# -*- coding: utf-8 -*-
"""为已有会员偏好标签生成用户画像知识库的初始档案。

只补充“还没有画像”的会员（ON CONFLICT DO NOTHING），不会覆盖真实会话沉淀的结果。
初始档案来自会员表已有的 tags / tag_evidence（模拟的历史对话结论），
后续每次会话结束由 profile_kb.finalize_conversation 增量更新。

用法：python -m tools.seed_profile_kb
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg

from app.config import settings
from app.data import profile_repo
from app.services import profile_kb

TAG_TEXT = {
    "亲子": ("亲子出行与儿童体验", ["亲子友好餐厅", "周末遛娃"]),
    "轻食": ("轻食、咖啡与甜品", ["轻松的轻食餐饮", "高颜值甜品"]),
    "美食": ("探索各类美食", ["聚餐餐厅", "特色菜系"]),
    "美妆": ("美妆护肤与香水彩妆", ["美妆选购", "新品试用"]),
    "奢侈品": ("高品质奢侈品与腕表珠宝", ["品质购物", "专属礼遇"]),
    "运动": ("运动户外与健康生活", ["运动装备", "户外穿搭"]),
    "数码": ("数码产品与智能设备", ["数码选购", "新品体验"]),
    "服饰": ("日常服饰与穿搭", ["换季选购", "通勤穿搭"]),
}


def build_profile(member: dict) -> dict:
    tags = [t for t in (member.get("tags") or []) if t]
    if not tags:
        return {}
    name = member.get("nickname") or "该会员"
    level = member.get("level") or "会员"
    interest_bits = []
    needs = []
    for t in tags:
        desc, nd = TAG_TEXT.get(t, (t, [t]))
        interest_bits.append(desc)
        needs.extend(nd)
    needs = list(dict.fromkeys(needs))[:6]
    summary = (f"{name}是{level}会员，长期偏好{'、'.join(tags)}。"
               + (f"日常关注{'、'.join(needs[:4])}。" if needs else "")
               + "画像来自历史会员偏好记录，后续会随每次会话结束持续提炼更新。")
    interests = _expand_interests(tags, interest_bits)
    hints = _hints(member, tags)
    return {
        "summary": summary,
        "preferences": tags,
        "interests": interests,
        "preferred_brands": [],
        "needs": needs,
        "service_hints": hints,
    }


def _expand_interests(tags: list[str], interest_bits: list[str]) -> list[str]:
    out = []
    for tag, bit in zip(tags, interest_bits):
        out.append(tag)
        if bit not in out:
            out.append(bit)
    return out[:8]


def _hints(member: dict, tags: list[str]) -> list[str]:
    level = member.get("level") or ""
    out = []
    for t in tags:
        out.extend(profile_kb._TAG_HINTS.get(t, []))
    if level == "黑金卡":
        out.append("推荐时主动提示黑金卡专属客户经理、不限次停车减免与私享活动")
    elif level == "金卡":
        out.append("提示金卡每月 8 小时免费停车与积分 1.2 倍权益")
    elif level == "银卡":
        out.append("提示银卡每月 4 小时免费停车与生日礼")
    elif level == "积分卡":
        out.append("提示消费累计时尚星与积分抵扣规则")
    return list(dict.fromkeys(out))[:8]


def main() -> None:
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT id, nickname, level, points, tags, tag_evidence
                     FROM member WHERE project_code=%s ORDER BY id""",
                [settings.project_code],
            )
            cols = [d.name for d in cur.description]
            members = [dict(zip(cols, r)) for r in cur.fetchall()]
    n = 0
    for m in members:
        data = build_profile(m)
        if not data:
            continue
        profile_repo.upsert_seed_profile(m["id"], data)
        n += 1
        print(f"seed/profile: {m['id']} {m['nickname']} {m['level']} → {'、'.join(data['preferences'])}")
    print(f"已准备初始画像 {n} 位；现有画像总数 {profile_repo.stats()['profiles']}，更新日志 {profile_repo.stats()['updates']} 条")


if __name__ == "__main__":
    main()
