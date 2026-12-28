# -*- coding: utf-8 -*-
"""配置类知识库：话术库 + 链接配置 + 气泡配置。

文档 2.1.1 要求这三项可在后台维护，而不是写死在代码里：
  · 话术库   —— 兜底/安抚/引导的话术，支持 {mall_name} {phone} 等占位符
  · 链接配置 —— 触发意图 → 跳转链接 → 按钮文案
  · 气泡配置 —— 主标题/副标题/图标（这里先做文案，图标走文件）

用法：
    python -m tools.seed_config --dry
    python -m tools.seed_config
"""

from __future__ import annotations

import sys

import psycopg

from app.config import settings

DDL = """
CREATE TABLE IF NOT EXISTS script (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    key          text NOT NULL,          -- complaint / greeting / fallback / ...
    title        text,                   -- 后台展示用
    content      text NOT NULL,          -- 支持 {mall_name} {phone} 占位
    status       text NOT NULL DEFAULT 'online',
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_code, key)
);

CREATE TABLE IF NOT EXISTS action_link (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    intent       text,                   -- 关联意图，空表示通用
    key          text NOT NULL,          -- bind_plate / pay / member / navigate
    label        text NOT NULL,          -- 按钮文案
    link         text,                   -- 跳转地址（App 内路由或外链）
    sort_no      int  NOT NULL DEFAULT 0,
    status       text NOT NULL DEFAULT 'online',
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS bubble (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    position     text NOT NULL DEFAULT 'home',   -- home / chat / store
    title        text NOT NULL,
    subtitle     text,
    icon         text,
    link         text,
    weight       int  NOT NULL DEFAULT 0,        -- 越大越靠前
    status       text NOT NULL DEFAULT 'online',
    updated_at   timestamptz NOT NULL DEFAULT now()
);
"""

SCRIPTS = [
    ("complaint", "投诉安抚",
     "非常抱歉让您遇到不愉快的体验。您可以直接联系商场服务台，我们会第一时间帮您处理。"),
    ("greeting", "问候语",
     "您好，很高兴陪您逛北京时尚购物中心。想找好吃的、好逛的店，或者要问停车、会员服务，都可以直接告诉我；要是还没想好，也可以说说今天想怎么逛，我帮您一起挑。"),
    ("fallback", "兜底（没查到）",
     "这个我暂时没查到，不好意思。您可以拨打{mall_name}服务台电话 {phone} 问问。"),
    ("store_closed", "店铺已闭店",
     "「{stores}」现在显示是闭店状态。如果您想再确认一下，可以拨打服务台 {phone}。"),
    ("store_empty", "店铺无内容",
     "这家店目前还没录入详细内容，可能是刚开业。您可以拨打服务台 {phone} 问问。"),
    ("need_plate", "需要绑定车牌",
     "需要先确认一下您的车牌。点下方按钮绑定车牌，或者登录会员账号，我就能直接帮您带出来。"),
    ("need_login", "需要登录",
     "这项服务需要登录后才能用，麻烦您先在右上角选一下身份。"),
    ("human_transfer", "转人工",
     "暂时还不能在线转人工，您可以拨打服务台电话 {phone}，或者到一层服务台当面咨询。"),
]

LINKS = [
    # (intent, key, label, link, sort)
    ("parking_fee", "bind_plate", "绑定车牌", "/app/parking/bind", 1),
    ("parking_fee", "pay", "立即缴费", "/app/parking/pay", 2),
    ("member_info", "member", "查看会员权益", "/app/member/benefit", 1),
    ("find_store", "navigate", "去这里", "/app/navigate", 1),
    (None, "service_desk", "联系服务台", "tel:010-8888-6666", 9),
]

BUBBLES = [
    ("home", "时尚星会员日", "每月 8 日消费双倍积分", "star.png", "/app/member", 100),
    ("home", "冬季焕新季", "服饰满 1000 减 150", "winter.png", "/app/activity/winter", 90),
    ("home", "带娃去哪逛", "5 楼亲子楼层导览", "kids.png", "/app/guide/kids", 80),
    ("chat", "试试这样问", "3楼有什么适合带娃的餐厅", None, None, 100),
]


def main() -> None:
    dry = "--dry" in sys.argv
    cfg = settings

    print(f"话术 {len(SCRIPTS)} 条：")
    for k, t, c in SCRIPTS[:4]:
        print(f"  [{k}] {t}: {c[:36]}…")
    print(f"\n链接配置 {len(LINKS)} 条，气泡 {len(BUBBLES)} 条")

    if dry:
        print("\n（--dry，未写入）")
        return

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute("DELETE FROM script WHERE project_code=%s", [cfg.project_code])
            cur.executemany(
                """INSERT INTO script(project_code, key, title, content)
                   VALUES (%s,%s,%s,%s)""",
                [(cfg.project_code, k, t, c) for k, t, c in SCRIPTS],
            )
            cur.execute("DELETE FROM action_link WHERE project_code=%s", [cfg.project_code])
            cur.executemany(
                """INSERT INTO action_link(project_code, intent, key, label, link, sort_no)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                [(cfg.project_code, i, k, l, u, s) for i, k, l, u, s in LINKS],
            )
            cur.execute("DELETE FROM bubble WHERE project_code=%s", [cfg.project_code])
            cur.executemany(
                """INSERT INTO bubble(project_code, position, title, subtitle, icon, link, weight)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                [(cfg.project_code,) + b for b in BUBBLES],
            )
    print(f"\n已写入：话术 {len(SCRIPTS)} 条、链接 {len(LINKS)} 条、气泡 {len(BUBBLES)} 条")


if __name__ == "__main__":
    main()
