# -*- coding: utf-8 -*-
"""请求级运行状态。

应用级 Ctx 只保存只读依赖（配置/存储/向量器/LLM）。每次 respond() 创建独立的
TurnContext，所有会随一次请求变化的派生结果只能放这里，避免并发请求互相污染。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field


@dataclass
class DiningAdvice:
    """一次请求内餐饮重排的局部结果，不跨请求共享。"""
    prefs: dict = field(default_factory=dict)
    ranked: dict[str, dict] = field(default_factory=dict)
    generic: bool = False   # 本轮是否为“无具体口味/场景约束”的开放正餐推荐

    def clear(self) -> None:
        self.prefs = {}
        self.ranked = {}
        self.generic = False

    @property
    def active(self) -> bool:
        return bool(self.ranked)


@dataclass
class TurnContext:
    cfg: object
    store: object
    embedder: object
    mall: dict | None = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    started_at: float = field(default_factory=time.perf_counter)
    dining: DiningAdvice = field(default_factory=DiningAdvice)

    @classmethod
    def from_app_ctx(cls, ctx) -> "TurnContext":
        """从应用级共享 Ctx 为单次请求创建隔离上下文；只复制只读引用。"""
        return cls(cfg=ctx.cfg, store=ctx.store, embedder=ctx.embedder, mall=getattr(ctx, "mall", None))
