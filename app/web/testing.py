# -*- coding: utf-8 -*-
"""测试面板：测试集管理、后台运行真实流水线、记录每轮测试指标。"""
from __future__ import annotations
import asyncio, json
from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, PlainTextResponse
from pydantic import BaseModel
from app.config import settings
from app.services import test_runner
from app.services import multi_turn_eval as mt_eval
from app.services.test_suites import SUITE_INFO, MULTI_TURN_DATASET

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"
_RUNNING: set[int] = set()

@router.get("/testpanel")
def testpanel_page():
    return FileResponse(WEB_DIR / "testpanel.html")

@router.get("/testing")
def testing_page():
    return RedirectResponse("/testpanel")

def _jsonable(v):
    if isinstance(v, datetime): return v.isoformat()
    return v


def _reconcile_interrupted_runs() -> None:
    """进程重启后，DB 里上一进程遗留的 running 任务不会再推进：标记为 error 并汇总已完成部分。

    只在当前进程 _RUNNING 中没有该 run_id 时处理，避免误伤正在执行的任务。
    """
    if settings.mode != "prod":
        return
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,total,dataset_version FROM test_run WHERE project_code=%s AND status='running'", [settings.project_code])
            stale = [r for r in cur.fetchall() if int(r[0]) not in _RUNNING]
            for rid, planned, dataset_version in stale:
                cur.execute(
                    "SELECT passed,score,latency_ms,ttft_ms,llm_calls,input_tokens,output_tokens,react_used,eval_detail "
                    "FROM test_case_result WHERE run_id=%s ORDER BY case_no", [rid])
                rs = cur.fetchall()
                n = len(rs)
                passed = sum(1 for r in rs if r[0])
                avg_score = round(sum(float(r[1] or 0) for r in rs) / n, 1) if n else 0
                avg_ms = round(sum(float(r[2] or 0) for r in rs) / n, 1) if n else 0
                ttfts = [float(r[3]) for r in rs if r[3] is not None]
                avg_ttft = round(sum(ttfts) / len(ttfts), 1) if ttfts else 0
                calls = sum(int(r[4] or 0) for r in rs)
                tokens = sum(int(r[5] or 0) + int(r[6] or 0) for r in rs)
                react_n = sum(1 for r in rs if r[7])
                agg = mt_eval.aggregate_details([{"eval_detail": r[8] or {}} for r in rs])
                if agg:
                    agg["dataset_version"] = dataset_version or ""
                    agg["interrupted"] = True
                    agg["planned_cases"] = int(planned or 0)
                elif n:
                    agg = {"interrupted": True, "completed_cases": n, "planned_cases": int(planned or 0), "passed": passed}
                cur.execute(
                    """UPDATE test_run SET status='error',total=%s,passed=%s,failed=%s,pass_rate=%s,avg_score=%s,
                       avg_ms=%s,avg_ttft_ms=%s,total_tokens=%s,llm_calls=%s,react_runs=%s,report=%s::jsonb,finished_at=now()
                       WHERE id=%s AND status='running'""",
                    [n, passed, n - passed, round(100.0 * passed / n, 1) if n else 0, avg_score, avg_ms, avg_ttft,
                     tokens, calls, react_n, json.dumps(agg or {}, ensure_ascii=False), rid])
                if cur.rowcount:
                    print(f"[testing] 已回收中断运行 #{rid}：完成 {n}/{planned or n} 条，状态 running → error（部分结果已保留）", flush=True)

@router.get("/api/testing/overview")
def testing_overview():
    cases = test_runner.ensure_cases()
    runs = []
    if settings.mode == "prod":
        _reconcile_interrupted_runs()
        import psycopg
        with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,name,mode,status,total,passed,failed,pass_rate,avg_score,avg_ms,total_tokens,llm_calls,react_runs,llm_escalated,created_at,finished_at,dataset_version,report FROM test_run WHERE project_code=%s ORDER BY id DESC LIMIT 20", [settings.project_code])
                cols = [d.name for d in cur.description]
                for r in cur.fetchall():
                    d = dict(zip(cols, r)); d["created_at"] = _jsonable(d.get("created_at")); d["finished_at"] = _jsonable(d.get("finished_at")); d["report"] = d.get("report") or {}; runs.append(d)
    counts: dict[str, int] = {}
    for c in cases:
        s = c.get("suite") or "functional"
        counts[s] = counts.get(s, 0) + 1
    return {"ok": True, "cases": cases, "runs": runs, "running": list(_RUNNING), "suite_counts": counts, "suites": SUITE_INFO, "multi_turn_eval": mt_eval.eval_spec()}


@router.get("/api/testing/multi-turn/skill")
def multi_turn_skill():
    """可直接交给 LLM/程序的多轮评测 Skill + 程序规则（纯文本 Markdown）。"""
    return PlainTextResponse(mt_eval.SKILL_MARKDOWN + "\n\n---\n\n" + mt_eval.RULES_MARKDOWN, media_type="text/markdown; charset=utf-8")

@router.get("/api/testing/runs/{run_id}")
def testing_run_detail(run_id: int):
    if settings.mode != "prod":
        return {"ok": False, "error": "demo 模式不记录运行结果"}
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id,name,mode,status,total,passed,failed,pass_rate,avg_score,avg_ms,total_tokens,llm_calls,react_runs,llm_escalated,created_at,finished_at,dataset_version,report FROM test_run WHERE id=%s AND project_code=%s", [run_id, settings.project_code])
            row = cur.fetchone()
            if not row: raise HTTPException(404, "运行记录不存在")
            cols = ["id","name","mode","status","total","passed","failed","pass_rate","avg_score","avg_ms","total_tokens","llm_calls","react_runs","llm_escalated","created_at","finished_at","dataset_version","report"]
            run = dict(zip(cols, row)); run["created_at"] = _jsonable(run.get("created_at")); run["finished_at"] = _jsonable(run.get("finished_at")); run["report"] = run.get("report") or {}
            cur.execute("SELECT case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,llm_calls,input_tokens,output_tokens,react_used,error,predicted_primary,predicted_intents,case_code,stage1_primary,stage1_source,stage1_score,llm_escalated,route_trace,attribution,ttft_ms,eval_detail FROM test_case_result WHERE run_id=%s ORDER BY case_no", [run_id])
            rc = [d.name for d in cur.description]
            results = []
            for r in cur.fetchall():
                d = dict(zip(rc, r)); d["latency_ms"] = float(d.get("latency_ms") or 0)
                d["route_trace"] = d.get("route_trace") or []
                d["attribution"] = d.get("attribution") or ""
                d["eval_detail"] = d.get("eval_detail") or {}
                d["category"] = d.get("category") or ""
                # 为多维筛选补充意图测评标注维度（均从已保存的 expected 标注解析，不改变原始记录）
                import re
                exp = d.get("expected") or ""
                m = re.search(r"主意图：.*?（([a-z_]+)）", exp)
                d["expected_primary"] = m.group(1) if m else ""
                d["expected_compound"] = "是否复合：是" in exp
                mlen = re.search(r"长度档：([^；]+)", exp)
                d["length_tier"] = mlen.group(1).strip() if mlen else ""
                d["primary_ok"] = bool((d.get("checks") or [{}])[0].get("ok")) if (d.get("checks") or []) else False
                intent_checks = [c for c in (d.get("checks") or []) if str(c.get("name") or "").startswith("检测到涉及意图")]
                d["all_intents_hit"] = all(c.get("ok") for c in intent_checks) if intent_checks else False
                results.append(d)
    return {"ok": True, "run": run, "results": results}

class RunIn(BaseModel):
    name: str = ""
    case_ids: list[int] | None = None
    suite: str = ""          # functional 端到端 / intent_eval 意图识别300条；空则兼容旧逻辑 functional
    llm_fallback: bool = False   # intent_eval 两段式：一级低置信才升级 LLM 复核
    e2e: bool = False            # intent_eval 的300条走完整对话流水线并用 LLM 评最终回复

@router.post("/api/testing/run")
async def testing_start_run(body: RunIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    cases = test_runner.ensure_cases()
    suite = (body.suite or "").strip()
    if body.case_ids:
        selected = [c for c in cases if int(c["id"]) in set(body.case_ids)]
    elif suite:
        selected = [c for c in cases if (c.get("suite") or "functional") == suite and c.get("enabled", True)]
    else:
        # 兼容旧调用：默认只跑轻量 functional 5 条，避免无意把300条意图集走完整生成
        selected = [c for c in cases if (c.get("suite") or "functional") == "functional" and c.get("enabled", True)]
    if not selected:
        raise HTTPException(400, "没有可运行的测试用例")
    modes = {(c.get("suite") or "functional") for c in selected}
    run_mode = suite if suite else (next(iter(modes)) if len(modes) == 1 else "mixed")
    e2e = bool(body.e2e and run_mode == "intent_eval")
    hybrid = bool(body.llm_fallback and run_mode == "intent_eval" and not e2e)
    if e2e:
        run_mode = "e2e_300"
    elif hybrid:
        run_mode = "intent_eval_hybrid"
    _labels = {"intent_eval": "意图识别测评集 · 300条", "intent_eval_hybrid": "意图识别两段综合 · 低置信→LLM", "e2e_300": "端到端成功测评 · 300条完整对话",
               "single_e2e": "单轮端到端任务测评", "multi_turn": "多轮对话能力测评", "badcase": "Badcase 回归测试",
               "component": "环节专项测评", "functional": "功能冒烟测试"}
    label = (body.name or _labels.get(run_mode, "测试集运行")).strip()[:100]
    dataset_version = MULTI_TURN_DATASET if run_mode == "multi_turn" else ""
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO test_run(project_code,name,mode,status,total,dataset_version) VALUES (%s,%s,%s,'running',%s,%s) RETURNING id", [settings.project_code, label, run_mode, len(selected), dataset_version])
            run_id = int(cur.fetchone()[0])
    from app import main as app_main
    _RUNNING.add(run_id)
    async def _job():
        try:
            # 必须传入本次实际选中的用例 ID：body.case_ids 可能为空而 suite 指定了 inten_eval / functional
            await test_runner.execute_run(app_main.ctx, app_main.llm, run_id, [int(c["id"]) for c in selected], use_llm_fallback=hybrid, use_e2e=e2e)
        finally:
            _RUNNING.discard(run_id)
    asyncio.create_task(_job())
    return {"ok": True, "run_id": run_id, "total": len(selected)}

def _normalize_mt2_meta(meta: dict | None, case_code: str) -> dict:
    """mt-eval/2 用例保存前校验并同步 case_code；类型不合法时直接拒绝，避免脏契约入库。"""
    m = dict(meta or {})
    m["case_code"] = str(case_code or m.get("case_code") or "").strip()
    errs = mt_eval.validate_meta(m)
    if errs:
        raise HTTPException(400, "多轮判定契约不合法：" + "；".join(errs[:12]))
    return m


class CaseIn(BaseModel):
    case_code: str = ""
    category: str = ""
    question: str
    expected: str = ""
    must_include: list[str] = []
    must_not_include: list[str] = []
    suite: str = "functional"
    meta: dict | None = None
    expected_primary: str = ""
    expected_intents: list[str] = []
    is_compound: bool = False
    note: str = ""

class CasePatch(BaseModel):
    case_code: str | None = None
    category: str | None = None
    question: str | None = None
    expected: str | None = None
    must_include: list[str] | None = None
    must_not_include: list[str] | None = None
    suite: str | None = None
    meta: dict | None = None
    expected_primary: str | None = None
    expected_intents: list[str] | None = None
    is_compound: bool | None = None
    note: str | None = None
    enabled: bool | None = None

@router.post("/api/testing/cases")
def testing_add_case(body: CaseIn):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")
    if not body.question.strip(): raise HTTPException(400, "问题不能为空")
    if body.suite not in ("functional", "single_e2e", "multi_turn", "badcase", "component", "intent_eval"): raise HTTPException(400, "未知测试集")
    meta = body.meta or {}
    category = body.category.strip()
    expected = body.expected.strip()
    if body.suite == "multi_turn":
        if not mt_eval.is_v2(meta):
            raise HTTPException(400, "多轮用例必须使用 mt-eval/2 判定契约（meta.schema=mt-eval/2），请参考表下 Skill 与规则")
        meta = _normalize_mt2_meta(meta, body.case_code)
        category = mt_eval.category_for(meta)
        expected = expected or str(meta.get("goal") or "")
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO test_case(project_code,category,question,expected,must_include,must_not_include,suite,case_code,expected_primary,expected_intents,is_compound,note,meta)
                           VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s::jsonb,%s,%s,%s::jsonb) RETURNING id""",
                        [settings.project_code, category, body.question.strip(), expected, json.dumps(body.must_include, ensure_ascii=False), json.dumps(body.must_not_include, ensure_ascii=False), body.suite, body.case_code.strip(), body.expected_primary.strip(), json.dumps(body.expected_intents, ensure_ascii=False), body.is_compound, body.note.strip(), json.dumps(meta, ensure_ascii=False)])
            return {"ok": True, "id": int(cur.fetchone()[0])}

@router.patch("/api/testing/cases/{case_id}")
def testing_patch_case(case_id: int, body: CasePatch):
    if settings.mode != "prod": raise HTTPException(400, "当前是 demo 模式")
    import psycopg
    data = body.model_dump(exclude_unset=True)
    if "suite" in data and data["suite"] not in ("functional", "single_e2e", "multi_turn", "badcase", "component", "intent_eval"):
        raise HTTPException(400, "未知测试集")
    if "question" in data and not str(data["question"] or "").strip(): raise HTTPException(400, "问题不能为空")
    if not data: return {"ok": True}
    json_cols = {"must_include", "must_not_include", "meta", "expected_intents"}
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT suite,case_code,meta,expected FROM test_case WHERE id=%s AND project_code=%s", [case_id, settings.project_code])
            old = cur.fetchone()
            if not old: raise HTTPException(404, "用例不存在")
            old_suite, old_code, old_meta, old_expected = old
            suite_final = data.get("suite", old_suite)
            if suite_final == "multi_turn":
                meta_final = data.get("meta", old_meta) or {}
                if not mt_eval.is_v2(meta_final):
                    raise HTTPException(400, "多轮用例必须使用 mt-eval/2 判定契约（meta.schema=mt-eval/2）")
                meta_final = _normalize_mt2_meta(meta_final, data.get("case_code", old_code))
                data["meta"] = meta_final
                data["category"] = mt_eval.category_for(meta_final)  # 维度分类由 capability 自动派生，禁止按业务主题漂移
                data["expected"] = str(meta_final.get("goal") or data.get("expected") or old_expected or "")
            sets, vals = [], []
            for k, v in data.items():
                if k in json_cols:
                    sets.append(f"{k}=%s::jsonb"); vals.append(json.dumps(v, ensure_ascii=False))
                else:
                    sets.append(f"{k}=%s"); vals.append(v)
            vals += [case_id, settings.project_code]
            cur.execute(f"UPDATE test_case SET {', '.join(sets)} WHERE id=%s AND project_code=%s", vals)
            return {"ok": cur.rowcount > 0}

class RerunIn(BaseModel):
    run_id: int
    case_no: int

@router.post("/api/testing/rerun-case")
async def testing_rerun_case(body: RerunIn):
    """对历次结果中的某一条失败/成功用例，按原测试集与原运行方式单独一键重跑。"""
    if settings.mode != "prod": raise HTTPException(400, "当前是 demo 模式")
    import psycopg
    from app import main as app_main
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT mode,name FROM test_run WHERE id=%s AND project_code=%s", [body.run_id, settings.project_code]); rr = cur.fetchone()
            if not rr: raise HTTPException(404, "原运行记录不存在")
            old_mode = rr[0]
            cur.execute("SELECT question,case_code FROM test_case_result WHERE run_id=%s AND case_no=%s", [body.run_id, body.case_no]); cr = cur.fetchone()
            if not cr: raise HTTPException(404, "原测试结果不存在")
            q, code = cr
            suite = "intent_eval" if old_mode in ("intent_eval", "intent_eval_hybrid", "e2e_300") else ("functional" if old_mode in ("functional", "current") else old_mode)
            cur.execute("SELECT id,suite,meta FROM test_case WHERE project_code=%s AND suite=%s AND ((case_code<>'' AND case_code=%s) OR question=%s) ORDER BY id LIMIT 1", [settings.project_code, suite, code or "", q]); tc = cur.fetchone()
            if not tc: raise HTTPException(404, "原题已从用例库删除，无法重跑；可在用例表重新新增同题")
            case = test_runner.ensure_cases(); case = next((x for x in case if int(x["id"]) == int(tc[0])), None)
            if not case: raise HTTPException(404, "用例已删除")
            run_mode = old_mode if old_mode not in ("current", "") else "functional"
            label = ("单题重跑 · " + (code or q or ""))[:100]
            dataset_version = MULTI_TURN_DATASET if run_mode == "multi_turn" else ""
            cur.execute("INSERT INTO test_run(project_code,name,mode,status,total,dataset_version) VALUES (%s,%s,%s,'running',1,%s) RETURNING id", [settings.project_code, label, run_mode, dataset_version]); new_id = int(cur.fetchone()[0])
    use_llm_fallback = old_mode == "intent_eval_hybrid"; use_e2e = old_mode == "e2e_300"
    _RUNNING.add(new_id)
    async def _job():
        try:
            await test_runner.execute_run(app_main.ctx, app_main.llm, new_id, [int(case["id"])], use_llm_fallback=use_llm_fallback, use_e2e=use_e2e)
        finally:
            _RUNNING.discard(new_id)
    asyncio.create_task(_job())
    return {"ok": True, "run_id": new_id, "total": 1}

@router.delete("/api/testing/cases/{case_id}")
def testing_del_case(case_id: int):
    if settings.mode != "prod": raise HTTPException(400, "当前是 demo 模式")
    import psycopg
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM test_case WHERE id=%s AND project_code=%s", [case_id, settings.project_code])
            return {"ok": cur.rowcount > 0}
