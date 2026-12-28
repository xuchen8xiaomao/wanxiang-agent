# -*- coding: utf-8 -*-
"""Prompt 配置：内置默认提示词 + 后台覆盖（prompt_config），未覆盖时使用代码默认值。"""
from __future__ import annotations

from app.config import settings


def _defs() -> list[dict]:
    from app.adapters.llm import SYSTEM_PROMPT
    from app.services import output_planner, reply_review
    from app.agent import runtime as react_runtime
    from app.core import memory
    # 按一次复杂请求的真实执行顺序排列（不是按代码文件顺序）
    return [
        {"key": "react.planner", "order": 1, "name": "ReAct Planner · System Prompt", "stage": "① ReAct 工具规划", "module": "ReAct 运行时 · Planner LLM", "default": react_runtime.REACT_SYSTEM,
         "when": "复杂/模糊阶段：仅当 query 属于复杂多意图、多约束或模糊语义的找店/找餐厅，且通过 ReAct 门禁后进入。在调用任何只读工具之前使用，每一轮规划都会加载；FAQ 直答、停车缴费、简单单意图不会经过这里。",
         "description": "决定下一步调用哪个只读工具、如何根据 Observation 继续，以及何时 finish/clarify；约束模型不得编造资料缺失的商品/设施属性。"},
        {"key": "generation.system", "order": 2, "name": "主回答生成 · System Prompt", "stage": "② 主回答生成", "module": "生成层 / B·C 普通问答或推荐", "default": SYSTEM_PROMPT,
         "when": "主回答阶段：在意图/槽位/检索完成之后、任何回复编排之前。仅当实际执行的子技能允许 LLM（如推荐类 recommend、B/C 知识生成）时加载；多意图或 ReAct 中只生成主意图草稿，普通确定性模板、FAQ 直答不走这里。",
         "description": "主回答的人设与口吻：先根据用户原话、场景、情绪自然接住，再给结论/推荐；兼顾事实边界、多轮一致、隐私与纯文本。多意图时会在此 System 后追加“只负责主意图”的分工指令。"},
        {"key": "output.composer", "order": 3, "name": "回复编排器 · System Prompt", "stage": "③ 回复编排", "module": "输出层 compose_reply · 编排 LLM", "default": output_planner.BLOCK_SYSTEM,
         "when": "输出编排阶段：在主回答草稿/ReAct 最终草稿已经产生之后、发送正文与卡片 blocks 之前。用于把自然语言段落与门店卡片组交错组织成一条完整回复；单意图无卡片的简单回复不会调用。",
         "description": "选择最相关的门店卡片（每组≤3张、总计≤6张）、撰写引出段与收尾段，校验卡片归属并输出有序 blocks。"},
        {"key": "memory.summary", "order": 4, "name": "长对话摘要压缩 · System Prompt", "stage": "④ 长对话滚动摘要", "module": "多轮记忆 · memory.compress", "default": memory.SUMMARY_SYSTEM,
         "when": "落库收尾阶段：本轮消息保存后、发出最终 done 之前。只有累计轮次超过窗口（默认 >10 轮）才同步触发，把最旧的若干轮压成摘要；普通短对话不调用。",
         "description": "保留旧对话中的门店、楼层、品类、约束和未解决问题，生成不超过摘要上限的要点。"},
        {"key": "quality.judge", "order": 5, "name": "后台质检 Judge · System Prompt", "stage": "⑤ 后台自动质检", "module": "回复自动质检 · reply_review", "default": reply_review.SYSTEM,
         "when": "回复完成后的旁路阶段：用户已经收到回复，由后台异步任务调用，不阻塞 SSE 与主回答，也不计入本轮同步 LLM 合计。每条最终回复（FAQ/模板/普通生成/ReAct）都评审一次；结果写 reply_review_log，不通过或低分自动进 Badcase。",
         "description": "判断回复是否完整回应全部明确需求、是否漏答多意图、是否有无关噪声/自相矛盾，输出分数、问题点和修改建议。"},
    ]


def _load() -> dict[str, str]:
    if settings.mode != "prod":
        return dict(_MEM)
    try:
        import psycopg
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT prompt_key, content FROM prompt_config WHERE project_code=%s", [settings.project_code])
                return {r[0]: r[1] for r in cur.fetchall()}
    except Exception:
        return {}


_MEM: dict[str, str] = {}


def list_prompts() -> list[dict]:
    ovs = _load()
    out = []
    for d in _defs():
        ef = ovs.get(d["key"], d["default"])
        out.append({**d, "effective": ef, "overridden": d["key"] in ovs, "length": len(ef), "is_default": ef == d["default"]})
    return out


def get_prompt(key: str, default: str | None = None) -> str:
    return _load().get(key, default if default is not None else "")


def save_prompt(key: str, content: str) -> bool:
    known = {d["key"] for d in _defs()}
    if key not in known or not str(content or "").strip():
        return False
    content = str(content).strip()
    if settings.mode != "prod":
        _MEM[key] = content
        return True
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO prompt_config(project_code, prompt_key, content, updated_at) VALUES (%s,%s,%s,now())
                   ON CONFLICT (project_code, prompt_key) DO UPDATE SET content=EXCLUDED.content, updated_at=now()""",
                [settings.project_code, key, content])
            cur.execute("SELECT coalesce(max(version),0)+1 FROM prompt_override_log WHERE prompt_key=%s", [key])
            ver = cur.fetchone()[0]
            cur.execute("INSERT INTO prompt_override_log(prompt_key,version,content) VALUES (%s,%s,%s)", [key, ver, content])
    return True


def reset_prompt(key: str) -> bool:
    if settings.mode != "prod":
        return _MEM.pop(key, None) is not None
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM prompt_config WHERE project_code=%s AND prompt_key=%s", [settings.project_code, key])
            return cur.rowcount > 0
