# -*- coding: utf-8 -*-
"""把本机 `店铺图片/` 的缩略图上传到目标 PostgreSQL 的 shop_image 表（不提交图片到 Git）。

用法（目标由 WX_PG_DSN 决定；不设则用 .env.local 的本地库）：
    $env:WX_PG_DSN = "postgresql://...目标库..."   # 线上 Railway 公网串或用 Railway Console 注入的变量
    python -m tools.upload_shop_images --dry       # 只校验本地文件
    python -m tools.upload_shop_images             # 先执行 migrations/V022__shop_images.sql，再幂等上传

幂等：同名同 SHA-256 跳过；新增插入；内容变化更新。不会删除库里已有但本地已不存在的图片。
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent
IMG_DIR = ROOT / "店铺图片"
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def collect() -> list[dict]:
    if not IMG_DIR.is_dir():
        raise SystemExit(f"图片目录不存在：{IMG_DIR}")
    rows: list[dict] = []
    for p in sorted(IMG_DIR.iterdir(), key=lambda x: x.name):
        if not p.is_file() or p.suffix.lower() not in TYPES:
            continue
        data = p.read_bytes()
        if not data:
            print(f"  跳过空文件：{p.name}")
            continue
        rows.append({"filename": p.name, "content_type": TYPES[p.suffix.lower()],
                     "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "data": data})
    return rows


def main() -> None:
    rows = collect()
    total = sum(r["size_bytes"] for r in rows)
    print(f"本地图片：{len(rows)} 张，合计 {total / 1024 / 1024:.2f} MB，目录：{IMG_DIR}")
    if "--dry" in sys.argv:
        print("dry-run：只校验，不写数据库")
        return
    # 延迟导入：--dry 不需要数据库驱动
    from app.data import shop_image_repo

    try:
        out = shop_image_repo.upsert_images(rows)
    except Exception as exc:
        if "shop_image" in str(exc) and ("does not exist" in str(exc) or "不存在" in str(exc)):
            raise SystemExit("shop_image 表不存在：请先在目标库执行 python -m tools.migrate（含 V022__shop_images.sql）") from exc
        raise SystemExit(f"上传失败：{type(exc).__name__}: {str(exc)[:260]}") from exc
    print(f"上传完成：新增 {out['inserted']}，更新 {out['updated']}，未变化跳过 {out['unchanged']}，本地合计 {out['total']}")
    print(f"目标库当前配置 mode={settings.mode} project={settings.project_code}（未输出连接串）")


if __name__ == "__main__":
    main()
