# -*- coding: utf-8 -*-
"""店铺图片读取（Railway Postgres 回退源）。

本地开发/离线演示：`店铺图片/` 有文件时由 /shopimg 路由直接读磁盘，不依赖本模块。
线上容器：该目录不随公开仓库/镜像发布，路由回退到 shop_image 表按文件名取二进制。
图片体积小（约 4KB–24KB/张）且几乎不变，按文件名缓存少量在进程内即可。
"""
from __future__ import annotations

from functools import lru_cache

from app.config import settings


def _db(connect_timeout: float = 3.0):
    import psycopg

    return psycopg.connect(settings.pg_dsn, autocommit=True, connect_timeout=connect_timeout)


@lru_cache(maxsize=256)
def get_image(filename: str) -> tuple[bytes, str] | None:
    """按精确文件名返回 (原始字节, content_type)；不存在/数据库异常返回 None。"""
    name = str(filename or "")
    if not name or len(name) > 512:
        return None
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT data, content_type FROM shop_image WHERE filename=%s", [name])
                row = cur.fetchone()
        if not row or not row[0]:
            return None
        return bytes(row[0]), (str(row[1] or "").strip() or "image/jpeg")
    except Exception:
        return None


def clear_cache() -> None:
    get_image.cache_clear()


def upsert_images(rows: list[dict]) -> dict:
    """上传工具用：批量幂等写入 [{filename,content_type,size_bytes,sha256,data}]。

    返回 {inserted, updated, unchanged, total}。按 sha256 判断未变化则跳过。
    """
    out = {"inserted": 0, "updated": 0, "unchanged": 0, "total": len(rows)}
    # 上传工具通常从本机走公网代理到 Railway，连接建立比容器内网慢，单独放宽建连超时
    with _db(connect_timeout=20.0) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT filename, sha256 FROM shop_image")
            existing = dict(cur.fetchall())
            for r in rows:
                name = r["filename"]
                if name in existing and existing[name] == r["sha256"]:
                    out["unchanged"] += 1
                    continue
                cur.execute(
                    """INSERT INTO shop_image(filename, content_type, size_bytes, sha256, data, updated_at)
                       VALUES (%s, %s, %s, %s, %s, now())
                       ON CONFLICT (filename) DO UPDATE SET
                         content_type=EXCLUDED.content_type, size_bytes=EXCLUDED.size_bytes,
                         sha256=EXCLUDED.sha256, data=EXCLUDED.data, updated_at=now()""",
                    [name, r["content_type"], int(r["size_bytes"]), r["sha256"], r["data"]],
                )
                if name in existing:
                    out["updated"] += 1
                else:
                    out["inserted"] += 1
    return out
