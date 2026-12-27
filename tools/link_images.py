# -*- coding: utf-8 -*-
"""把切好的店铺图整理到独立文件夹，并挂进数据库。

做的事：
  1. 在项目根目录建《店铺图片》文件夹
  2. 按「店铺编号-店铺名称.jpg」重命名复制过去
  3. 把文件名写进 store.logo_image
  4. 打印对照表，便于人工核对

用法：python -m tools.link_images
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from tools.load_beijing import build

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "beijing" / "images"
DST = ROOT / "店铺图片"

# Windows 文件名非法字符
ILLEGAL = re.compile(r'[\\/:*?"<>|]')


def safe(name: str) -> str:
    name = ILLEGAL.sub("", name).replace("\n", " ").strip()
    name = re.sub(r"\s+", " ", name)
    return name.rstrip(". ")


def main() -> None:
    rows = build()
    DST.mkdir(exist_ok=True)

    copied, missing = [], []
    for r in rows:
        code, name = r["store_code"], r["name"]
        src = SRC / f"{code}.jpg"
        fname = f"{code}-{safe(name)}.jpg"
        if not src.exists():
            missing.append((code, name))
            continue
        shutil.copyfile(src, DST / fname)
        copied.append((code, name, fname))

    # 旧命名的残留文件清掉，避免一个店两张图
    for old in DST.glob("[0-9][0-9][0-9][0-9].jpg"):
        old.unlink()

    print(f"目标文件夹：{DST}")
    print(f"已复制 {len(copied)} 张，缺失 {len(missing)} 张\n")

    print(f"{'编码':<7}{'文件名'}")
    print("-" * 76)
    for code, _name, fname in copied:
        print(f"{code:<7}{fname}")
    if missing:
        print("\n没有图片的店铺（截图未覆盖）：")
        for code, name in missing:
            print(f"  {code}  {name}")

    if "--no-db" in sys.argv:
        return

    # ---------- 写数据库 ----------
    import psycopg

    from app.config import settings

    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE store SET logo_image=%s, updated_at=now() "
                "WHERE project_code=%s AND store_code=%s",
                [(fname, settings.project_code, code) for code, _n, fname in copied],
            )
            cur.execute(
                "SELECT count(*) FROM store WHERE project_code=%s AND logo_image IS NOT NULL",
                [settings.project_code],
            )
            n = cur.fetchone()[0]
    print(f"\n已写入数据库：{n} 家店铺挂上了 logo_image")


if __name__ == "__main__":
    main()
