# -*- coding: utf-8 -*-
"""Badcase 一键 Debug 工作流：

1. 把「待处理（open）」的 Badcase 及其日志归因诊断汇总成可下载的 Markdown 文档，
   落到 docs/badcase_debug/ 下；
2. 同时把每条 Badcase 的原对话纳入测试集（新增 suite = "badcase" 回归集）：
   记录原对话 turns、归因结论和验收 rubric，供测试面板展示与 Rerun；
3. Rerun 时由 test_runner 的 badcase 回归 runner 在原对话上下文中逐轮重放，
   并用独立 Judge 判断原问题是否已修复。

数据关系：
    test_case.meta.badcase_id   —— 关联 badcase.id
    test_case.case_code         —— BC{id:03d}
    test_case.suite             —— "badcase"
    test_case_result.case_code  —— 与 test_case.case_code 对应，便于回查最新 Rerun 结果
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from app.config import settings
from app.data import badcase_repo, trace_repo

DOC_DIR = Path(__file__).resolve().parent.parent.parent / "docs" / "badcase_debug"
SUITE = "badcase"


def case_code_for(badcase_id: int) -> str:
    return f"BC{int(badcase_id):03d}"


def _db():
    import psycopg
    return psycopg.connect(settings.pg_dsn, autocommit=True)


def _clip(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n - 1] + "…"


def _needs_context(q: str) -> bool:
    """当前问题是否依赖上文的追问（修改式/指代/省略式），决定回归脚本要不要带上前几轮。"""
    try:
        from app.core import memory
        if memory.is_revision(q) or any(p in q for p in memory.PRONOUNS) or bool(memory.FOLLOWUP_HINT.search(q)):
            return True
    except Exception:
        pass
    return bool(re.search(r"刚才|之前|上面|那家|这家|它|继续|还有呢|再推荐|换一个|换个", q or ""))


def _turns_from_case(case: dict, limit: int = 10) -> list[dict]:
    """从 badcase 会话记录提取回归脚本的用户输入序列。

    独立问题（如「怎么去商场」「能预约个车位吗」）只重放本轮：同一 conversation 可能被
    测试/演示复用，历史 12 条里常夹带完全不相干的旧轮次，不能无脑整段回放。
    只有修改式/指代式追问才带最近的上文轮次（最多 3 轮）。
    """
    q = str(case.get("question") or "").strip()
    msgs = case.get("conversation") or []
    users: list[str] = []
    for m in msgs:
        if m.get("role") == "user":
            text = str(m.get("content") or "").strip()
            if text and (not users or users[-1] != text):
                users.append(text)
    if _needs_context(q) and users:
        if users[-1] != q:
            users.append(q)
        # 只回看最多 3 轮，且遇到明显独立/不相关的旧问题时可截断
        users = users[-min(3, len(users), limit):]
    else:
        users = [q] if q else users[-1:]
    return [{"user": u, "expected": {"outcome": "answer"}} for u in users]


def _build_rubric(case: dict, diag: dict) -> str:
    d = diag or {}
    parts = []
    why = str(d.get("why_badcase") or "").strip()
    bug = str(d.get("technical_bug") or "").strip()
    sol = str(d.get("solution") or "").strip()
    jr = str(case.get("judge_reason") or "").strip()
    js = str(case.get("judge_suggestion") or "").strip()
    if why:
        parts.append(f"原问题（必须修复）：{why}")
    if jr:
        parts.append(f"原自动质检结论：{jr}")
    if js:
        parts.append(f"原质检建议：{js}")
    if bug:
        parts.append(f"原日志归因指向的技术根因（供参考）：{_clip(bug, 500)}")
    if sol:
        parts.append(f"修复后验收应满足的方向：{_clip(sol, 500)}")
    parts.append("请判断本次重跑是否已经解决了原来的 Badcase 问题：最终回复要围绕用户真实需求、承接多轮上下文与用户修正条件，"
                 "不得复现原错误（如再答非所问、主题漂移、推给服务台/否认有资料、遗漏并列需求、无依据假设或乱列无关卡片）。"
                 "若原问题确属资料缺失，如实说明并给可行替代也算合格。")
    return " ".join(parts)


def _build_expected(case: dict, diag: dict) -> str:
    why = str((diag or {}).get("why_badcase") or "").strip()
    if why:
        return why
    return str(case.get("judge_reason") or "").strip() or "重跑修复原来的 Badcase 问题"


def ensure_testcase_for_badcase(case: dict, diag: dict | None = None) -> int | None:
    """把一条 Badcase 的对话纳入测试集（suite='badcase'），返回 test_case.id。
    已存在同 case_code 则更新 meta/rubric/expected，不重复插入。"""
    if settings.mode != "prod":
        return None
    try:
        trace_repo.ensure_schema()
        d = diag or case.get("diagnosis") or {}
        turns = _turns_from_case(case)
        code = case_code_for(case["id"])
        first_user = turns[0]["user"] if turns else str(case.get("question") or "")
        question = first_user + (f"（共{len(turns)}轮）" if len(turns) > 1 else "")
        why = _build_expected(case, d)
        rubric = _build_rubric(case, d)
        rc = (d.get("root_cause") or {}) if isinstance(d, dict) else {}
        meta = {
            "source": "badcase",
            "badcase_id": int(case["id"]),
            "turns": turns,
            "rubric": rubric,
            "expected_outcome": "answer",
            "topic": "Badcase 回归",
            "ability": "原问题已修复",
            "difficulty": "高",
            "original_question": str(case.get("question") or ""),
            "original_answer": str(case.get("answer") or ""),
            "original_route": case.get("route") or "",
            "original_intent": case.get("intent_code") or "",
            "original_judge_passed": case.get("judge_passed"),
            "original_judge_score": case.get("judge_score"),
            "root_stage": rc.get("stage") or "",
            "root_mechanism": rc.get("mechanism") or "",
            "root_label": rc.get("label") or "",
        }
        category = f"Badcase 回归 · {rc.get('stage') or '质量'}"
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM test_case WHERE project_code=%s AND suite=%s AND case_code=%s",
                            [settings.project_code, SUITE, code])
                row = cur.fetchone()
                if row:
                    cur.execute(
                        """UPDATE test_case SET category=%s, question=%s, expected=%s, meta=%s::jsonb,
                               enabled=true, note=%s WHERE id=%s""",
                        [category, question, why, json.dumps(meta, ensure_ascii=False),
                         f"来源：Badcase #{case['id']}；自动纳入回归集", int(row[0])],
                    )
                    return int(row[0])
                cur.execute(
                    """INSERT INTO test_case(project_code, category, question, expected, must_include, must_not_include,
                           suite, case_code, meta, note)
                       VALUES (%s,%s,%s,%s,'[]'::jsonb,'[]'::jsonb,%s,%s,%s::jsonb,%s) RETURNING id""",
                    [settings.project_code, category, question, why, SUITE, code,
                     json.dumps(meta, ensure_ascii=False), f"来源：Badcase #{case['id']}；自动纳入回归集"],
                )
                return int(cur.fetchone()[0])
    except Exception:
        return None


def build_debug_markdown(cases: list[dict], doc_name: str = "") -> str:
    """把待处理 Badcase 及四点式归因总结成可下载的调试文档（Markdown）。"""
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    lines: list[str] = []
    lines.append("# 万象智能体 · Badcase 待处理 Debug 文档")
    lines.append("")
    lines.append(f"- 生成时间：{now}")
    lines.append(f"- 项目：{settings.project_code}")
    lines.append(f"- 待处理 Badcase 数：{len(cases)}")
    if doc_name:
        lines.append(f"- 文档文件名：{doc_name}")
    lines.append("")
    lines.append("> 使用方式：本文档汇总当前所有待处理 Badcase 的对话、质检结论、日志链路归因（为什么是 badcase / 日志链路分析 / 对应技术 bug / 解决方案）与验收要点。")
    lines.append("> 后台据此定位并修复代码后，回到 Badcase 复盘面板点击 **Rerun** 重跑；这些 Badcase 对话已同步纳入「测试面板 → Badcase 回归」测试集。")
    lines.append("")
    lines.append("## 一、待处理清单")
    lines.append("")
    lines.append("| 编号 | 用户问题（摘要） | 链路/意图 | 质检 | 日志归因根因 | 置信度 | 回归用例 |")
    lines.append("|---|---|---|---|---|---|---|")
    for c in cases:
        d = c.get("diagnosis") or {}
        rc = d.get("root_cause") or {}
        jt = ("通过 " + str(c.get("judge_score"))) if c.get("judge_passed") is True else (
            ("未通过 " + str(c.get("judge_score"))) if c.get("judge_passed") is False else "无/未回填")
        q = _clip(str(c.get("question") or "").replace("\n", " ").replace("|", "｜"), 42)
        lab = _clip(str(rc.get("label") or "（未归因）").replace("\n", " ").replace("|", "｜"), 64)
        lines.append(f"| #{c['id']} | {q} | {c.get('route') or '—'} / {c.get('intent_code') or '—'} | {jt} | {lab} | {rc.get('confidence', '—')} | {case_code_for(c['id'])} |")
    lines.append("")
    lines.append("## 二、逐条 Debug 说明")
    lines.append("")
    for idx, c in enumerate(cases, 1):
        d = c.get("diagnosis") or {}
        rc = d.get("root_cause") or {}
        lines.append(f"### {idx}. Badcase #{c['id']}（回归用例 {case_code_for(c['id'])}）")
        lines.append("")
        src = []
        if c.get("from_user"):
            src.append("用户点踩")
        if c.get("from_judge"):
            src.append("自动质检不通过")
        lines.append(f"- 来源：{' / '.join(src) or '—'} ｜ 主链路：{c.get('route') or '—'} ｜ 主意图：{c.get('intent_code') or '—'} ｜ 时间：{c.get('created_at') or '—'}")
        lines.append(f"- 当前状态：{c.get('status') or 'open'}")
        if c.get("judge_passed") is not None:
            lines.append(f"- 自动质检：passed={c.get('judge_passed')}，score={c.get('judge_score')}；理由：{_clip(c.get('judge_reason'), 300)}")
            if c.get("judge_issues"):
                lines.append("- 质检问题点：")
                for it in c.get("judge_issues") or []:
                    lines.append(f"  - {it}")
            if c.get("judge_suggestion"):
                lines.append(f"- 质检建议：{c.get('judge_suggestion')}")
        else:
            lines.append("- 自动质检：badcase 未包含质检字段（可能为自动质检通过后用户点踩，或质检缺失）；见日志归因/证据。")
        lines.append("")
        lines.append("#### 复现对话（截至该助手回复）")
        lines.append("")
        msgs = c.get("conversation") or []
        if not msgs:
            lines.append(f"- 用户：{c.get('question') or ''}")
            lines.append(f"- 助手：{c.get('answer') or ''}")
        else:
            for m in msgs:
                role = "用户" if m.get("role") == "user" else "助手"
                tag = ""
                if m.get("role") == "assistant":
                    tag = f"（route={m.get('route') or '—'}，intent={m.get('intent_code') or '—'}）"
                if m.get("message_id") == c.get("assistant_message_id"):
                    tag += " ← 本次 Badcase 回复"
                lines.append(f"- **{role}**{tag}：{m.get('content') or ''}")
        lines.append("")
        lines.append("#### 日志归因诊断（四点）")
        if not d:
            lines.append("- （尚未诊断）")
        else:
            lines.append(f"- 归因标签：{d.get('attribution') or rc.get('label') or '—'} ｜ 引擎：{d.get('engine') or '—'} ｜ 生成时间：{d.get('generated_at') or '—'}")
            lines.append("")
            lines.append(f"**1. 为什么是 badcase**：{d.get('why_badcase') or '—'}")
            lines.append("")
            lines.append("**2. 日志链路分析**：")
            lines.append("")
            chain = str(d.get("chain_analysis") or "—")
            for ln in chain.splitlines():
                lines.append("> " + ln if ln.strip() else ">")
            lines.append("")
            lines.append(f"**3. 对应的技术 bug**：{d.get('technical_bug') or '—'}")
            lines.append("")
            lines.append(f"**4. 解决方案**：{d.get('solution') or '—'}")
            others = d.get("findings") or []
            if len(others) > 1:
                lines.append("")
                lines.append("**其他证据发现**：")
                for f in others[1:]:
                    lines.append(f"- [{f.get('stage')}] {f.get('label')}（置信度 {f.get('confidence')}）：{_clip(f.get('detail'), 300)}")
        lines.append("")
        lines.append("#### 回归与验收")
        lines.append("")
        lines.append(f"- 已纳入测试集：`badcase`（Badcase 回归）｜用例编号：`{case_code_for(c['id'])}`")
        lines.append(f"- 验收：Rerun 后用独立 Judge 判断原问题是否已修复（rubric 见测试用例 meta）。")
        if c.get("debug_exported_at"):
            lines.append(f"- 上次导出时间：{c.get('debug_exported_at')}")
        lines.append("")
        lines.append("---")
        lines.append("")
    lines.append("## 三、Debug 后如何验证")
    lines.append("")
    lines.append("1. 根据每条的「日志链路分析」和「对应的技术 bug」修改对应模块（memory / route / prompt / retrieval / knowledge 等）；")
    lines.append("2. 回到 Badcase 复盘面板，点击顶部 **Rerun**（或测试面板 → Badcase 回归 → 运行）；")
    lines.append("3. 查看每条 Badcase 的「上次重跑结果」：新回复、是否通过、Judge 评分与问题点；")
    lines.append("4. 若仍不通过，重新点击「日志归因诊断」查看最新诊断，继续迭代。")
    lines.append("")
    return "\n".join(lines)


async def export_debug_bundle(case_ids: list[int] | None = None) -> dict:
    """一键 Debug：为待处理 Badcase 补齐规则归因 → 纳入测试集 → 生成并保存调试文档。"""
    from app.services import badcase_diagnosis
    trace_repo.ensure_schema()
    all_cases = badcase_repo.list_cases(limit=500)
    if case_ids:
        wanted = {int(x) for x in case_ids}
        selected = [c for c in all_cases if int(c["id"]) in wanted]
    else:
        selected = [c for c in all_cases if (c.get("status") or "open") == "open"]
    if not selected:
        return {"ok": False, "error": "当前没有待处理的 Badcase（status=open）", "count": 0}

    diags: dict[int, dict] = {}
    for c in selected:
        d = c.get("diagnosis")
        if not d:
            d = await badcase_diagnosis.diagnose(c, use_llm=False)
            badcase_repo.save_diagnosis(c["id"], d, d.get("attribution"))
            c["diagnosis"] = d
        diags[c["id"]] = d or {}

    tcid_map: dict[int, int | None] = {}
    for c in selected:
        tcid_map[c["id"]] = ensure_testcase_for_badcase(c, diags.get(c["id"]))

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    doc_name = f"badcase_debug_{ts}.md"
    markdown = build_debug_markdown(selected, doc_name)
    DOC_DIR.mkdir(parents=True, exist_ok=True)
    path = DOC_DIR / doc_name
    path.write_text(markdown, encoding="utf-8")

    ids = [int(c["id"]) for c in selected]
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE badcase SET debug_exported_at=now(), updated_at=now() WHERE project_code=%s AND id=ANY(%s)",
                            [settings.project_code, ids])
    except Exception:
        pass
    return {
        "ok": True,
        "filename": doc_name,
        "path": str(path),
        "markdown": markdown,
        "count": len(selected),
        "case_ids": ids,
        "test_case_ids": [v for v in tcid_map.values() if v],
        "test_case_codes": [case_code_for(i) for i in ids],
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def attach_regression_info(cases: list[dict]) -> None:
    """为 Badcase 列表附加回归测试用例与最近一次 Rerun 新结果（用于面板显示）。"""
    if settings.mode != "prod" or not cases:
        return
    try:
        trace_repo.ensure_schema()
        ids = [int(c["id"]) for c in cases]
        codes = [case_code_for(i) for i in ids]
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id, case_code, enabled, meta FROM test_case
                        WHERE project_code=%s AND suite=%s AND case_code=ANY(%s)""",
                    [settings.project_code, SUITE, codes],
                )
                tc_map: dict[str, dict] = {}
                for tid, code, enabled, meta in cur.fetchall():
                    if isinstance(meta, str):
                        try:
                            meta = json.loads(meta)
                        except Exception:
                            meta = {}
                    bid = (meta or {}).get("badcase_id")
                    tc_map[str(bid or "")] = {"id": int(tid), "case_code": code, "enabled": bool(enabled)}
                # 每个 case_code 的最新一条测试结果
                cur.execute(
                    """SELECT DISTINCT ON (tr.case_code)
                              tr.case_code, tr.run_id, r.name AS run_name, r.status AS run_status,
                              tr.passed, tr.score, tr.answer, tr.checks, tr.route, tr.intent_code,
                              tr.latency_ms, tr.error, tr.created_at
                         FROM test_case_result tr JOIN test_run r ON r.id = tr.run_id
                        WHERE tr.case_code = ANY(%s)
                        ORDER BY tr.case_code, tr.id DESC""",
                    [codes],
                )
                res_map: dict[str, dict] = {}
                for row in cur.fetchall():
                    (code, run_id, run_name, run_status, passed, score, answer, checks, route,
                     intent_code, latency_ms, error, created_at) = row
                    if isinstance(checks, str):
                        try:
                            checks = json.loads(checks)
                        except Exception:
                            checks = []
                    res_map[str(code)] = {
                        "run_id": int(run_id), "run_name": run_name or "", "run_status": run_status or "",
                        "passed": bool(passed), "score": int(score or 0),
                        "answer": _clip(answer, 5000), "checks": checks or [],
                        "route": route or "", "intent_code": intent_code or "",
                        "latency_ms": float(latency_ms or 0), "error": error or "",
                        "created_at": created_at.isoformat() if created_at else None,
                    }
        for c in cases:
            code = case_code_for(c["id"])
            tc = tc_map.get(str(c["id"]))
            latest = res_map.get(code)
            c["regression"] = {
                "case_code": code,
                "test_case_id": (tc or {}).get("id"),
                "in_testset": bool(tc),
                "latest": latest,
            }
    except Exception:
        for c in cases:
            c.setdefault("regression", {"case_code": case_code_for(c["id"]), "test_case_id": None,
                                        "in_testset": False, "latest": None})
