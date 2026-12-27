# -*- coding: utf-8 -*-
"""向量缓存：同一段文本只编码一次。

为什么需要：
    TEI（CPU 跑 bge-m3）实测吞吐约 6 条/秒，且并发请求会被拒（429）。
    节点测试面板一次要编码 300 条问题 + 56 条例句，约 50 秒。
    但这些问题在反复测试时不怎么变，缓存后第二次只要几秒。

存储：SQLite 单文件（data/vec_cache.db），key = 模型名 + 文本的 sha1。
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sqlite3

import numpy as np

DB = pathlib.Path(__file__).resolve().parent.parent.parent / "data" / "vec_cache.db"


def _key(model: str, text: str) -> str:
    return hashlib.sha1(f"{model}\x00{text}".encode("utf-8")).hexdigest()


def _conn() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.execute("""CREATE TABLE IF NOT EXISTS vec (
                    k TEXT PRIMARY KEY, dim INTEGER NOT NULL, data BLOB NOT NULL)""")
    return c


class CachedEmbedder:
    """包一层缓存，对外接口与 embedder 一致。"""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.name = getattr(inner, "name", "unknown")
        self.dim = getattr(inner, "dim", None)
        self.hits = 0
        self.misses = 0

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim or 1024), dtype=np.float32)

        out: list[np.ndarray | None] = [None] * len(texts)
        keys = [_key(self.name, t) for t in texts]

        with _conn() as db:
            rows = db.execute(
                f"SELECT k, data FROM vec WHERE k IN ({','.join('?' * len(keys))})", keys
            ).fetchall()
            got = {r[0]: r[1] for r in rows}

            todo_idx = [i for i, k in enumerate(keys) if k not in got]
            self.hits += len(texts) - len(todo_idx)
            self.misses += len(todo_idx)

            for i, k in enumerate(keys):
                if k in got:
                    out[i] = np.frombuffer(got[k], dtype=np.float32)

            if todo_idx:
                fresh = self._inner.encode([texts[i] for i in todo_idx])
                for j, i in enumerate(todo_idx):
                    v = np.asarray(fresh[j], dtype=np.float32)
                    out[i] = v
                    # 异常向量（NaN/Inf）绝不能写入缓存，否则一次推理异常会永久污染该文本
                    if not np.isfinite(v).all():
                        continue
                    db.execute("INSERT OR REPLACE INTO vec(k, dim, data) VALUES (?,?,?)",
                               (keys[i], int(v.shape[0]), v.tobytes()))
                db.commit()

        return np.vstack([o for o in out if o is not None])

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses,
                "cache_size": DB.stat().st_size if DB.exists() else 0}


def wrap(embedder):
    """带缓存地包一层；失败时退回原实现，不影响主流程。"""
    try:
        _conn().close()
        return CachedEmbedder(embedder)
    except Exception:
        return embedder


__all__ = ["CachedEmbedder", "wrap", "DB"]
