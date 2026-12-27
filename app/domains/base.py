# -*- coding: utf-8 -*-
"""领域层契约。

三层概念区分（避免混用）：
    工具 tool  —— 原子接口，无判断（query_fee / get_points）
    技能 skill —— 一段"怎么把某件事办成"的封装：说明 + 输入输出 + 依赖 + 策略
    域 domain  —— 一组技能的宿主，能判断该用哪个

路由层只认 Skill：按意图找技能、检查 available、然后把 DomainRequest
交给技能的执行函数。领域层内部怎么实现，路由层不关心。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Skill:
    """技能声明。既是路由依据，也是文档来源（tools/gen_skills 会生成 MD）。"""
    name: str                          # 唯一标识，如 parking.fee
    domain: str                        # 所属域，如 parking
    description: str                   # 一句话说明：干什么、什么时候用
    intents: list[str] = field(default_factory=list)   # 触发它的意图码
    slots: dict[str, str] = field(default_factory=dict)  # 需要的槽位及说明
    tools: list[str] = field(default_factory=list)     # 依赖的原子接口
    data: list[str] = field(default_factory=list)      # 依赖的数据表/字段
    available: bool = True             # 外部系统是否就绪（False → 走能力缺失）
    use_llm: bool = False              # 是否允许大模型组织回答
    output: str = "text"               # cards / text / cards+text / action
    fallback: str = ""                 # 办不成时用的话术 key（script 表）
    notes: list[str] = field(default_factory=list)     # 给人和模型看的约束说明


# ---------------------------------------------------------------- 注册表
REGISTRY: dict[str, Skill] = {}

# 已知域模块：首次查询时懒加载，避免 base 反向依赖具体域造成循环导入
_DOMAIN_MODULES = [
    "app.domains.parking", "app.domains.store", "app.domains.facility",
    "app.domains.mall", "app.domains.member", "app.domains.activity",
    "app.domains.service", "app.domains.service_form",
    "app.domains.after_sale", "app.domains.payment",
]
_loaded = False


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    import importlib

    for m in _DOMAIN_MODULES:
        try:
            importlib.import_module(m)
        except Exception:                      # 单个域加载失败不影响其他域
            continue


def register(skills: list[Skill]) -> None:
    for s in skills:
        REGISTRY[s.name] = s


def skills_of(domain: str) -> list[Skill]:
    _ensure_loaded()
    return [s for s in REGISTRY.values() if s.domain == domain]


def find_skill(intent: str) -> Skill | None:
    """按意图找技能：先精确匹配 intents，找不到返回 None（由路由层决定兜底）。"""
    _ensure_loaded()
    for s in REGISTRY.values():
        if intent in s.intents:
            return s
    return None


def capability_of(intent: str) -> bool:
    """能力检查：该意图对应的技能是否可用。未注册也视为不可用。"""
    s = find_skill(intent)
    return bool(s and s.available)


# ---------------------------------------------------------------- 请求/结果
@dataclass
class DomainRequest:
    intent: str
    query: str
    original: str = ""
    conversation_id: str = ""
    slots: dict = field(default_factory=dict)
    state: dict = field(default_factory=dict)
    member: dict | None = None
    vec: object = None
    route: str = "B"
    # 主流程已完成检索时可直接传入证据，Registry 能力不必二次召回；None 表示由能力内部检索
    precomputed_fused: list | None = None


@dataclass
class DomainResult:
    """领域层产出。status 决定路由层怎么收尾。

    ok                正常，直接用 reply/cards
    no_result         域内没查到（要澄清追问）
    capability_missing 能力未接入（给入口，不道歉）
    error             执行异常（降级返回）
    """
    status: str = "ok"
    reply: str = ""
    cards: list = field(default_factory=list)
    actions: list = field(default_factory=list)
    context: str = ""                  # 给大模型的资料片段
    seed: str = ""                     # 模板兜底文本
    llm_prompt: str | None = None
    llm_system: str | None = None
    suggestions: list[str] = field(default_factory=list)
    form: dict | None = None          # 表单型技能：字段定义，供前端渲染
    trace: list[str] = field(default_factory=list)
    store_names: list[str] = field(default_factory=list)


def domain_of(intent: str) -> str:
    return intent.split(".")[0] if "." in intent else intent
