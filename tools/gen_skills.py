# -*- coding: utf-8 -*-
"""从 Skill 声明生成人类可读的 Markdown（docs/skills/*.md）。

为什么不让大家手写 SKILL.md：
    Python 里的声明是**执行用的真相**，手写 MD 迟早和代码不一致。
    这里生成一份，给人看，将来也可以直接喂给大模型做技能选择。

用法：
    python -m tools.gen_skills
"""

from __future__ import annotations

import importlib
import pathlib
import sys

from app.domains.base import REGISTRY, _DOMAIN_MODULES, _ensure_loaded, skills_of

OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "skills"


def main() -> None:
    _ensure_loaded()          # 触发所有域的技能注册

    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.md"):
        old.unlink()

    domains: dict[str, list] = {}
    for s in REGISTRY.values():
        domains.setdefault(s.domain, []).append(s)

    for domain, skills in sorted(domains.items()):
        for s in skills:
            lines = [
                f"# {s.name} — {s.description}",
                "",
                f"- **所属域**：{domain}",
                f"- **触发意图**：{('、'.join(s.intents)) or '—'}",
                f"- **使用大模型**：{'是' if s.use_llm else '否（确定性输出）'}",
                f"- **能力状态**：{"已接入" if s.available else ("未接入（有表单降级：提交后落工单）" if s.output == "form" else "未接入（走能力缺失分支）")}",
                f"- **输出形态**：{s.output}",
                f"- **失败兜底话术**：`{s.fallback}`" if s.fallback else "- **失败兜底话术**：—",
                "",
            ]
            if s.slots:
                lines += ["## 需要槽位", "", "| 槽位 | 说明 |", "|---|---|"]
                lines += [f"| `{k}` | {v} |" for k, v in s.slots.items()]
                lines.append("")
            if s.tools:
                lines += ["## 依赖接口", ""] + [f"- `{t}`" for t in s.tools] + [""]
            if s.data:
                lines += ["## 依赖数据", ""] + [f"- `{d}`" for d in s.data] + [""]
            if s.notes:
                lines += ["## 约束", ""] + [f"- {n}" for n in s.notes] + [""]

            (OUT / f"{s.name}.md").write_text("\n".join(lines), encoding="utf-8")
            print(f"  生成 docs/skills/{s.name}.md")

    # 总览
    idx = ["# 技能清单", "", "> 由 `python -m tools.gen_skills` 从代码生成，勿手改。", "",
           "| 技能 | 域 | 触发意图 | 用 LLM | 可用 |", "|---|---|---|---|---|"]
    for s in sorted(REGISTRY.values(), key=lambda x: x.name):
        idx.append(f"| [`{s.name}`]({s.name}.md) | {s.domain} | "
                   f"{'、'.join(s.intents) or '—'} | {'是' if s.use_llm else '否'} | "
                   f"{'✅' if s.available else '❌'} |")
    (OUT / "README.md").write_text("\n".join(idx) + "\n", encoding="utf-8")

    print(f"\n共 {len(REGISTRY)} 个技能，{len(domains)} 个域")


if __name__ == "__main__":
    sys.exit(main())
