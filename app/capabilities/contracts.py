# -*- coding: utf-8 -*-
"""统一能力契约（第二阶段）。

Capability 描述“系统能办什么”，而不是“模型能聊什么”：
  intent/name/domain/mode/readonly/available/executable/secondary_dispatchable
  + 统一执行签名 executor(ctx, DomainRequest, CapabilityEnv) -> DomainResult

迁移原则：先登记全部意图、把多意图次要执行切到 Registry；主流程仍保留原领域适配，
逐项迁移并用回归证明等价，避免一次性大重写。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from app.domains.base import DomainRequest, DomainResult


@dataclass(frozen=True)
class CapabilityEnv:
    """能力执行所需的请求级回调集合；不持有全局可变状态。"""
    say: Callable = lambda key, default, **kw: default
    action: Callable = lambda *a, **k: {}
    fill: Callable = lambda text, **kw: text
    build_cards: Callable | None = None


@dataclass(frozen=True)
class CapabilitySpec:
    intent: str
    name: str
    domain: str
    mode: str                      # retrieval / faq_rule / deterministic / transaction / guidance / form
    description: str
    readonly: bool = True
    available: bool = True
    executable: bool = True        # 已有统一 executor；False 表示迁移待接入
    secondary_dispatchable: bool = False   # 允许作为多意图次要任务自动执行
    slots: tuple[str, ...] = ()
    # 该能力允许 ReAct 调用的只读工具名；工具白名单由 Registry 投影，不再独立授权
    react_tools: tuple[str, ...] = ()
    executor: Callable | None = field(default=None, compare=False, repr=False)

    def public(self) -> dict:
        return {"intent": self.intent, "name": self.name, "domain": self.domain, "mode": self.mode,
                "description": self.description, "readonly": self.readonly, "available": self.available,
                "executable": self.executable, "secondary_dispatchable": self.secondary_dispatchable,
                "slots": list(self.slots), "react_tools": list(self.react_tools)}


class CapabilityRegistry:
    def __init__(self):
        self._specs: dict[str, CapabilitySpec] = {}

    def register(self, spec: CapabilitySpec) -> None:
        if spec.intent in self._specs:
            raise ValueError(f"duplicate capability intent: {spec.intent}")
        self._specs[spec.intent] = spec

    def get(self, intent: str) -> CapabilitySpec | None:
        return self._specs.get(intent)

    def all(self) -> list[CapabilitySpec]:
        return [self._specs[k] for k in sorted(self._specs)]

    def summary(self) -> dict:
        specs = self.all()
        return {"total": len(specs), "executable": sum(s.executable for s in specs),
                "secondary_dispatchable": sum(s.secondary_dispatchable for s in specs),
                "readonly": sum(s.readonly for s in specs), "react_tools": sorted(self.react_tool_names()),
                "capabilities": [s.public() for s in specs]}

    def react_tool_names(self) -> set[str]:
        """ReAct 工具白名单投影：只有已迁移、可用、只读的能力可授权工具。"""
        out: set[str] = set()
        for s in self._specs.values():
            if s.executable and s.available and s.readonly:
                out.update(s.react_tools)
        return out

    def execute(self, ctx, req: DomainRequest, env: CapabilityEnv | None = None) -> DomainResult:
        """所有已迁移能力的唯一执行入口。参数非法由调用方转为可观测错误；不吞异常。"""
        spec = self.get(req.intent)
        if spec is None:
            return DomainResult(status="unsupported", trace=[f"Capability未注册：{req.intent}"])
        if not spec.executable or spec.executor is None:
            return DomainResult(status="not_migrated", reply="", trace=[f"能力 {req.intent} 尚待迁移到统一执行器"])
        if not spec.available:
            return DomainResult(status="capability_missing", reply="", trace=[f"能力 {req.intent} 当前不可用"])
        return spec.executor(ctx, req, env or CapabilityEnv())
