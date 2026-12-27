# -*- coding: utf-8 -*-
"""Embedding 适配层。

三种实现，接口一致，切换只改环境变量：
  hash   —— 离线占位（字符 n-gram 哈希）。只为在无模型环境跑通链路，
            它没有真正的语义能力，检索质量不代表生产效果。
  tei    —— 调用本地 Text Embeddings Inference 服务（生产推荐，见 README）
  local  —— 进程内 sentence-transformers 加载 BAAI/bge-m3（需 torch）
"""

from __future__ import annotations

import hashlib
import numpy as np


def l2_normalize(m: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(m, axis=-1, keepdims=True)
    norm[norm == 0] = 1.0
    return m / norm


class HashEmbedder:
    """离线占位向量。注意：仅用于打通链路，不具备真实语义召回能力。"""

    def __init__(self, dim: int = 1024) -> None:
        self.dim = dim
        self.name = f"hash-{dim}"

    def encode(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for n in (2, 3):
                for i in range(max(0, len(text) - n + 1)):
                    gram = text[i : i + n]
                    digest = hashlib.md5(gram.encode("utf-8")).digest()
                    idx = int.from_bytes(digest[:4], "big") % self.dim
                    out[row, idx] += 1.0
        return l2_normalize(out)


class TeiEmbedder:
    """调用 Text Embeddings Inference 的 OpenAI 兼容接口。

    注意：TEI 有并发许可限制（本机设 --max-concurrent-requests 16），
    实测单批超过 16 条会返回 429 "Model is overloaded"，
    所以这里按 16 一组分批发送。
    """

    BATCH = 16

    def __init__(self, url: str, model: str = "bge-m3", api_key: str = "") -> None:
        import httpx

        # base_url 规范化：兼容「含 /v1」和「不含 /v1」两种写法。
        # 本地 TEI 地址是 http://127.0.0.1:8080（无 /v1）；SiliconFlow 是
        # https://api.siliconflow.cn/v1（已含 /v1）。这里统一去掉末尾 /v1，
        # encode 里固定拼 /v1/embeddings，避免出现 /v1/v1/embeddings。
        url = (url or "").rstrip("/")
        if url.endswith("/v1"):
            url = url[:-3]
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=url, timeout=300.0, headers=headers)
        self.model = model
        self.name = f"tei:{model}"
        self.dim = self._probe_dim()

    def _probe_dim(self) -> int:
        vec = self.encode(["维度探测"])
        return int(vec.shape[1])

    def encode(self, texts: list[str]) -> np.ndarray:
        parts = []
        for i in range(0, len(texts), self.BATCH):
            batch = texts[i:i + self.BATCH]
            resp = self._http.post(
                "/v1/embeddings", json={"model": self.model, "input": batch}
            )
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            parts.append(np.array([d["embedding"] for d in data], dtype=np.float32))
        return l2_normalize(np.vstack(parts))


class LocalEmbedder:
    """进程内加载 bge-m3（需要 torch + sentence-transformers）。

    bge-m3 不需要加 instruction 前缀；向量做 L2 归一化后配合 cosine 使用。
    """

    def __init__(self, model_name: str = "BAAI/bge-m3") -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_name)
        self.model = model_name
        self.name = f"local:{model_name}"
        self.dim = int(self._model.get_sentence_embedding_dimension())

    def encode(self, texts: list[str]) -> np.ndarray:
        vec = self._model.encode(
            texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False
        )
        return np.asarray(vec, dtype=np.float32)


def build_embedder(cfg) -> object:
    if cfg.embed_backend == "tei":
        return TeiEmbedder(cfg.tei_url, cfg.embed_model, cfg.embed_api_key)
    if cfg.embed_backend == "local":
        return LocalEmbedder(cfg.embed_model)
    return HashEmbedder(cfg.embed_dim)
