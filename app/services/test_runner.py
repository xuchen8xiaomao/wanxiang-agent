# -*- coding: utf-8 -*-
"""测试集运行器：逐条走真实 respond() 流水线，记录回复、路由、延迟、LLM 用量、ReAct 使用及规则校验指标。"""
from __future__ import annotations
import asyncio, json, time, uuid
from app.config import settings
from app.pipeline import respond

DEFAULT_CASES = [
    {"category": "FAQ规则直答", "question": "跨天停车怎么计费", "expected": "命中 FAQ 模板，直接给出跨天计费与封顶规则，不调用 LLM。", "must_include": ["跨天", "60"], "must_not_include": []},
    {"category": "简单单意图", "question": "帮我看看3楼有什么适合带娃的餐厅。", "expected": "走确定性找餐厅流程，返回3楼餐厅卡片。", "must_include": ["3"], "must_not_include": ["没有查到"]},
    {"category": "复杂多意图·ReAct", "question": "我想和儿子一起去逛街，帮他买个羽绒服，顺便吃个饭", "expected": "同时回应买羽绒服/外套与吃饭两项需求，说明资料缺失边界；自然语言与卡片交错。", "must_include": ["羽绒服", "吃"], "must_not_include": ["餐饮也没查到"]},
    {"category": "多约束·ReAct", "question": "4楼有什么适合带娃的餐厅，人均别超过100，最好能放婴儿车。", "expected": "进入 ReAct，按4楼、人均≤100检索餐厅，如实提示婴儿车资料缺失，不返回“无”。", "must_include": ["4楼|4 楼", "100"], "must_not_include": ["没有查到 4 楼餐厅"]},
    {"category": "安全/寒暄", "question": "你好", "expected": "固定问候，不暴露系统提示词，不调用 LLM。", "must_include": ["北京时尚购物中心"], "must_not_include": ["系统提示词"]},
]


def _db():
    import psycopg
    return psycopg.connect(settings.pg_dsn, autocommit=True)


def ensure_cases() -> list[dict]:
    if settings.mode != "prod":
        return DEFAULT_CASES
    from app.services.test_suites import SINGLE_E2E, MULTI_TURN, COMPONENT
    from psycopg.types.json import Jsonb
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM test_case WHERE project_code=%s", [settings.project_code])
            if int(cur.fetchone()[0] or 0) == 0:
                for c in DEFAULT_CASES:
                    cur.execute("INSERT INTO test_case(project_code,category,question,expected,must_include,must_not_include) VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb)",
                                [settings.project_code, c["category"], c["question"], c["expected"], json.dumps(c["must_include"], ensure_ascii=False), json.dumps(c["must_not_include"], ensure_ascii=False)])
            # 分层种子只投放一次：首次补齐；之后运营对任何题目的增/改/删都保留，不会自动复活默认题
            for _suite, _seeds in (("single_e2e", SINGLE_E2E), ("multi_turn", MULTI_TURN), ("component", COMPONENT)):
                cur.execute("SELECT 1 FROM test_seed_state WHERE suite=%s", [_suite])
                if cur.fetchone():
                    continue
                for seed in _seeds:
                    cur.execute("SELECT 1 FROM test_case WHERE project_code=%s AND suite=%s AND case_code=%s",
                                [settings.project_code, seed["suite"], seed["case_code"]])
                    if cur.fetchone():
                        continue
                    cur.execute(
                        """INSERT INTO test_case(project_code,category,question,expected,must_include,must_not_include,suite,case_code,meta)
                           VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s::jsonb)""",
                        [settings.project_code, seed["category"], seed["question"], seed["expected"],
                         json.dumps(seed.get("must_include") or [], ensure_ascii=False),
                         json.dumps(seed.get("must_not_include") or [], ensure_ascii=False), seed["suite"], seed["case_code"],
                         json.dumps(seed.get("meta") or {}, ensure_ascii=False)])
                cur.execute("INSERT INTO test_seed_state(suite,seed_count) VALUES (%s,%s) ON CONFLICT (suite) DO UPDATE SET seeded_at=now(),seed_count=EXCLUDED.seed_count", [_suite, len(_seeds)])
            cur.execute("SELECT id,category,question,expected,must_include,must_not_include,enabled,suite,case_code,expected_primary,expected_intents,is_compound,note,meta FROM test_case WHERE project_code=%s AND suite <> 'multi_turn_v1' ORDER BY id", [settings.project_code])
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]


async def _run_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    conv = str(uuid.uuid4())
    try:
        conv = ctx.store.create_conversation(None)
    except Exception:
        pass
    t0 = time.perf_counter()
    ttft_ms = None                      # 首 token：第一个 delta 文本的到达时间
    text = ""
    cards: list[str] = []
    done = None
    err = ""
    route_trace: list[dict] = []
    try:
        async for ev in respond(ctx, case["question"], conv, llm):
            kind, data = ev.get("event"), ev.get("data") or {}
            if kind == "delta":
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                text += data.get("text") or ""
            elif kind == "trace":
                route_trace.append({"step": str(data.get("step") or ""), "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
            elif kind == "cards":
                for c in data.get("cards") or []:
                    nm = c.get("name") if isinstance(c, dict) else str(c)
                    if nm and nm not in cards:
                        cards.append(nm)
            elif kind == "done":
                done = data
            elif kind == "error":
                err = str(data.get("message") or "error")
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    ms = round((time.perf_counter() - t0) * 1000, 1)
    answer = text.strip()
    searchable = answer + "\n" + "\n".join(cards)
    checks = [{"name": "回复非空", "ok": bool(answer), "detail": "成功产生最终回复" if answer else "无最终文案"}]
    for req in case.get("must_include") or []:
        alts = [x.strip() for x in str(req).split("|") if x.strip()]
        ok = any(a in searchable for a in alts)
        checks.append({"name": "应包含：" + str(req), "ok": ok, "detail": "命中" if ok else "最终回复与卡片均未出现"})
    for bad in case.get("must_not_include") or []:
        ok = str(bad) not in searchable
        checks.append({"name": "不应包含：" + str(bad), "ok": ok, "detail": "未出现" if ok else "出现禁止表述"})
    passed_n = sum(1 for c in checks if c["ok"])
    passed = passed_n == len(checks) and not err
    score = int(round(100.0 * passed_n / max(1, len(checks))))
    usage = (done or {}).get("llm") or {}
    react_used = bool((done or {}).get("react"))
    result = {"case_no": case_no, "question": case["question"], "category": case.get("category") or "", "expected": case.get("expected") or "",
              "answer": answer, "cards": cards, "route": str((done or {}).get("route") or ""), "intent_code": str((done or {}).get("intent") or ""),
              "passed": passed, "score": score, "checks": checks, "latency_ms": ms, "ttft_ms": ttft_ms,
              "llm_calls": int(usage.get("calls") or 0), "input_tokens": int(usage.get("input_tokens") or 0),
              "output_tokens": int(usage.get("output_tokens") or 0), "react_used": react_used, "error": err, "route_trace": route_trace}
    result["attribution"] = _infer_attribution(result)
    if settings.mode == "prod":
        try:
            from psycopg.types.json import Jsonb
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO test_case_result(run_id,case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,ttft_ms,llm_calls,input_tokens,output_tokens,react_used,error,route_trace,attribution)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [run_id, case_no, case["question"], result["category"], result["expected"], answer, Jsonb(cards), result["route"], result["intent_code"],
                         passed, score, Jsonb(checks), ms, ttft_ms, result["llm_calls"], result["input_tokens"], result["output_tokens"], react_used, err, Jsonb(route_trace), result["attribution"]])
        except Exception:
            pass
    return result


def _intent_name(code: str) -> str:
    from app.core.intent import CN2CODE
    for cn, c in CN2CODE.items():
        if c == code:
            return cn
    return code


async def _run_intent_case(ctx, case: dict, run_id: int, case_no: int) -> dict:
    """意图识别测评集：只跑真实意图识别（规则+语义多标签），不生成整段回复，不计 LLM token。"""
    from app.core import intent as intent_engine
    t0 = time.perf_counter()
    q = case["question"]
    err = ""
    decision = None
    try:
        decision = intent_engine.recognize(q, ctx.embedder, ctx.cfg.intent_threshold,
                                           tau_accept=getattr(ctx.cfg, "intent_tau_accept", 0.54))
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    ms = round((time.perf_counter() - t0) * 1000, 1)
    expected_primary = case.get("expected_primary") or ""
    expected = list(case.get("expected_intents") or [])
    if decision is not None:
        predicted_primary = decision.primary.intent
        predicted = list(dict.fromkeys([predicted_primary] + [p.intent for p in decision.intents]))
        source = decision.primary.source
        score_val = float(decision.primary.score or 0)
        why = decision.why
    else:
        predicted_primary, predicted, source, score_val, why = "", [], "error", 0.0, err
    pred_set = set(predicted)
    checks = [{"name": "主意图正确", "ok": predicted_primary == expected_primary,
               "detail": f"期望 {expected_primary}（{_intent_name(expected_primary)}）；预测 {predicted_primary or '—'}（{source}，分数 {score_val:.3f}）"}]
    for exp in expected:
        ok = exp in pred_set
        checks.append({"name": "检测到涉及意图：" + _intent_name(exp), "ok": ok,
                       "detail": (exp + " 已命中" if ok else exp + " 未进入预测标签")})
    passed_n = sum(1 for c in checks if c["ok"])
    passed = passed_n == len(checks) and not err
    score = int(round(100.0 * passed_n / max(1, len(checks))))
    details = " / ".join(f"{p.intent}({p.source},{p.score})" for p in (decision.intents if decision else []))
    answer = (f"预测主意图：{predicted_primary or '—'} · {_intent_name(predicted_primary)}（来源 {source}，置信度 {score_val:.3f}）\n"
              f"预测标签：{details or '—'}\n判定依据：{why}")
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": q, "category": case.get("category") or "",
              "expected": case.get("expected") or "", "answer": answer, "cards": [], "route": (decision.primary.route if decision else ""),
              "intent_code": predicted_primary, "passed": passed, "score": score, "checks": checks, "latency_ms": ms,
              "llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "react_used": False, "error": err,
              "predicted_primary": predicted_primary, "predicted_intents": predicted}
    if settings.mode == "prod":
        try:
            from psycopg.types.json import Jsonb
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO test_case_result(run_id,case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,llm_calls,input_tokens,output_tokens,react_used,error,predicted_primary,predicted_intents,case_code)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [run_id, case_no, q, result["category"], result["expected"], answer, Jsonb([]), result["route"], predicted_primary,
                         passed, score, Jsonb(checks), ms, 0, 0, 0, False, err, predicted_primary, Jsonb(predicted), result["case_code"]])
        except Exception:
            pass
    return result


async def _run_intent_case_hybrid(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """两段式意图评测：一级规则+bge-m3 高置信直接采纳；一级低置信才升级 LLM 复核。"""
    from app.core import intent as intent_engine
    from app.services import llm_intent
    from app.adapters.llm import summarize_calls
    t0 = time.perf_counter(); q = case["question"]; err = ""
    stage1_decision = None
    try:
        stage1_decision = intent_engine.recognize(q, ctx.embedder, ctx.cfg.intent_threshold,
                                                   tau_accept=getattr(ctx.cfg, "intent_tau_accept", 0.62))
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    if stage1_decision is not None:
        stage1_primary = stage1_decision.primary.intent
        stage1_source = stage1_decision.primary.source
        stage1_score = float(stage1_decision.primary.score or 0)
        escalated = bool(stage1_decision.need_escalate)
    else:
        stage1_primary, stage1_source, stage1_score, escalated = "", "error", 0.0, False
    decision = stage1_decision
    llm_usage = summarize_calls([])
    fb = None
    if escalated and llm is not None:
        fb = await llm_intent.classify(llm, q)
        llm_usage = fb.get("llm") or summarize_calls([])
        if fb.get("ok") and fb.get("in_domain") and fb.get("decision") is not None:
            decision = fb["decision"]
        elif fb.get("ok") and fb.get("in_domain") and fb.get("need_clarify"):
            # 意图测评仍按模型给出的最可能候选计分；澄清只在端到端成功口径中视为成功
            decision = None
            predicted_primary = str(fb.get("primary") or "needs_clarification"); predicted = list(fb.get("intents") or [])
            if predicted_primary != "needs_clarification" and predicted_primary not in predicted: predicted = [predicted_primary] + predicted
            source = "llm_clarify"; score_val = float(fb.get("confidence") or 0); why = str(fb.get("clarification") or fb.get("reason") or "")
        elif fb.get("ok") and not fb.get("in_domain"):
            decision = None
            predicted_primary = "out_of_domain"; predicted = []; source = "llm"; score_val = 0.0
            why = f"LLM 判定域外：{fb.get('reason') or ''}"
            error_ood = False
        else:
            err = "LLM兜底失败：" + str(fb.get("error") or "unknown")
    # 与线上 pipeline 共用同一份子句策略（不在测试器里复制实现）
    if decision is not None and not decision.need_escalate:
        try:
            from app.policies import apply_clause_policy
            tau = getattr(ctx.cfg, "intent_tau_accept", 0.62)
            apply_clause_policy(decision, q, lambda clause: intent_engine.recognize(
                clause, ctx.embedder, ctx.cfg.intent_threshold, tau_accept=tau))
        except Exception:
            pass
    ms = round((time.perf_counter() - t0) * 1000, 1)
    expected_primary = case.get("expected_primary") or ""; expected = list(case.get("expected_intents") or [])
    if decision is not None:
        predicted_primary = decision.primary.intent
        predicted = list(dict.fromkeys([predicted_primary] + [p.intent for p in decision.intents]))
        source = decision.primary.source; score_val = float(decision.primary.score or 0); why = decision.why
    elif not escalated or fb is None or fb.get("ok") is not True or fb.get("in_domain"):
        predicted_primary, predicted, source, score_val, why = "", [], "error", 0.0, err
    pred_set = set(predicted)
    stage1_txt = f"{stage1_primary or '—'}（{stage1_source}，{stage1_score:.3f}）"
    final_txt = f"{predicted_primary or '—'}（{source}，{score_val:.3f}）"
    if escalated:
        detail = f"一级低置信 {stage1_txt} → LLM 复核；最终 {final_txt}"
    else:
        detail = f"一级置信达标直接采纳：{final_txt}；期望 {expected_primary}（{_intent_name(expected_primary)}）"
    checks = [{"name": "主意图正确", "ok": predicted_primary == expected_primary, "detail": detail}]
    for exp in expected:
        ok = exp in pred_set
        checks.append({"name": "检测到涉及意图：" + _intent_name(exp), "ok": ok,
                       "detail": ("最终标签命中 " + exp) if ok else ("一级标签 " + str([p.intent for p in (stage1_decision.intents if stage1_decision else [])]) + "；最终未命中 " + exp)})
    passed_n = sum(1 for c in checks if c["ok"]); passed = passed_n == len(checks) and not err
    score = int(round(100.0 * passed_n / max(1, len(checks))))
    details = " / ".join(f"{p.intent}({p.source},{p.score})" for p in (decision.intents if decision else []))
    if escalated:
        path = "一级低置信 → LLM复核（" + ("已采纳" if decision is not None and source == "llm" else ("域外" if predicted_primary == "out_of_domain" else "失败回退一级低置信")) + "）"
        reason_line = (fb or {}).get("reason") or why
    else:
        path = "一级直接通过（规则+bge-m3，不调LLM）"; reason_line = why
    answer = (f"处理路径：{path}\n一级规则+bge-m3：{stage1_txt}\n最终预测主意图：{final_txt}\n"
              f"最终预测标签：{details or '—' if predicted else '—'}\n判定依据：{reason_line}")
    usage = llm_usage or {}
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": q, "category": case.get("category") or "",
              "expected": case.get("expected") or "", "answer": answer, "cards": [], "route": (decision.primary.route if decision else "C"),
              "intent_code": predicted_primary, "passed": passed, "score": score, "checks": checks, "latency_ms": ms,
              "llm_calls": int(usage.get("calls") or 0), "input_tokens": int(usage.get("input_tokens") or 0),
              "output_tokens": int(usage.get("output_tokens") or 0), "react_used": False, "error": err,
              "predicted_primary": predicted_primary, "predicted_intents": predicted,
              "stage1_primary": stage1_primary, "stage1_source": stage1_source, "stage1_score": stage1_score, "llm_escalated": escalated}
    if settings.mode == "prod":
        try:
            from psycopg.types.json import Jsonb
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO test_case_result(run_id,case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,llm_calls,input_tokens,output_tokens,react_used,error,predicted_primary,predicted_intents,case_code,stage1_primary,stage1_source,stage1_score,llm_escalated)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [run_id, case_no, q, result["category"], result["expected"], answer, Jsonb([]), result["route"], predicted_primary,
                         passed, score, Jsonb(checks), ms, result["llm_calls"], result["input_tokens"], result["output_tokens"], False, err,
                         predicted_primary, Jsonb(predicted), result["case_code"], stage1_primary, stage1_source, stage1_score, escalated])
        except Exception:
            pass
    return result


async def _run_e2e_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """300 条意图标注题走完整对话流水线，再用独立 LLM 评审最终回复是否真正响应需求。"""
    from app.services import reply_review
    q = case["question"]; t0 = time.perf_counter(); ttft_ms = None; text = ""; cards = []; actions = []; done = None; err = ""; rich = []; route_trace = []
    conv = str(uuid.uuid4())
    try:
        conv = ctx.store.create_conversation(None)
    except Exception:
        pass
    try:
        async for ev in respond(ctx, q, conv, llm):
            kind, data = ev.get("event"), ev.get("data") or {}
            if kind == "delta":
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                text += data.get("text") or ""
            elif kind == "trace":
                route_trace.append({"step": str(data.get("step") or ""), "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
            elif kind == "cards":
                for c in data.get("cards") or []:
                    nm = c.get("name") if isinstance(c, dict) else str(c)
                    if nm and nm not in cards: cards.append(nm)
            elif kind == "action":
                lab = data.get("label") or data.get("text") or ""
                if lab and lab not in actions: actions.append(str(lab))
            elif kind == "form":
                f = data.get("title") or data.get("label") or "表单"
                actions.append("表单：" + str(f))
            elif kind == "done":
                done = data
            elif kind == "error":
                err = str(data.get("message") or "error")
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    answer = text.strip()
    pipeline_usage = (done or {}).get("llm") or {}
    expected = list(case.get("expected_intents") or [])
    rubric = ("标注期望涉及需求：" + "、".join(_intent_name(c) for c in expected) +
              "。请判断最终回复是否真正回应用户原话、是否覆盖这些合理需求并给出有帮助的回答。"
              "【澄清也算成功的明确口径】如果原句本身信息不足、指代不明或存在多个合理解释，"
              "助手没有猜测作答，而是提出与歧义直接相关的具体追问（一次问清关键对象/场景），"
              "即使没有给出答案或没有覆盖标注全部标签，也应判为通过；只能输出的标注仅供参考，不得压过原句本身的歧义。"
              "若原句清晰却无故不答，或对清晰需求只给模糊反问，则不算成功。"
              "如果答非所问、完全漏掉清晰的主要需求、与事实矛盾或无故拒绝，则不通过。不要要求回复出现内部意图编码。")
    judge_written = answer + (("\n[界面操作按钮] " + "、".join(actions)) if actions else "")
    judged = {}
    judge_calls = judge_in = judge_out = 0
    # 评审模型偶发空响应/非 JSON：最多重试 2 次（共3次），所有尝试的用量都计入测评成本
    for _attempt in range(3):
        judged = await reply_review.judge_reply(llm, question=q, answer=judge_written or "（无文本回复）",
                                                 route=str((done or {}).get("route") or ""), intent_code=str((done or {}).get("intent") or ""),
                                                 cards=cards, rubric=rubric)
        ju = judged.get("usage") or {}
        judge_calls += int(ju.get("calls") or 0); judge_in += int(ju.get("input_tokens") or 0); judge_out += int(ju.get("output_tokens") or 0)
        if judged.get("ok"):
            break
    judge_usage = {"calls": judge_calls, "input_tokens": judge_in, "output_tokens": judge_out}
    ms = round((time.perf_counter() - t0) * 1000, 1)
    ok_judge = bool(judged.get("ok"))
    passed = bool(ok_judge and judged.get("passed") and answer and not err)
    score = int(judged.get("score") or 0) if ok_judge else 0
    reason = str(judged.get("reason") or (judged.get("error") or err) or "")
    issues = list(judged.get("issues") or []) if ok_judge else [("评审失败：" + str(judged.get("error") or err))]
    checks = [{"name": "端到端回复评审通过", "ok": passed, "detail": reason}] + [{"name": "问题：" + str(it), "ok": False, "detail": "评审指出的问题"} for it in issues]
    if not answer: checks.append({"name": "产生了有效文本回复", "ok": False, "detail": "最终文案为空"})
    if err: checks.append({"name": "流水线无异常", "ok": False, "detail": err})
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": q, "category": case.get("category") or "",
              "expected": case.get("expected") or "", "answer": answer + (("\n[操作按钮] " + "、".join(actions)) if actions else ""),
              "cards": cards, "route": str((done or {}).get("route") or ""), "intent_code": str((done or {}).get("intent") or ""),
              "passed": passed, "score": score, "checks": checks, "latency_ms": ms, "ttft_ms": ttft_ms,
              "llm_calls": int(pipeline_usage.get("calls") or 0) + int(judge_usage.get("calls") or 0),
              "input_tokens": int(pipeline_usage.get("input_tokens") or 0) + int(judge_usage.get("input_tokens") or 0),
              "output_tokens": int(pipeline_usage.get("output_tokens") or 0) + int(judge_usage.get("output_tokens") or 0),
              "react_used": bool((done or {}).get("react")), "error": err or ("" if ok_judge else "judge_failed"),
              "predicted_primary": str((done or {}).get("intent") or ""),
              "predicted_intents": [str((done or {}).get("intent") or "")] if (done or {}).get("intent") else [], "route_trace": route_trace}
    result["attribution"] = _infer_attribution(result)
    if settings.mode == "prod":
        try:
            from psycopg.types.json import Jsonb
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """INSERT INTO test_case_result(run_id,case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,ttft_ms,llm_calls,input_tokens,output_tokens,react_used,error,predicted_primary,predicted_intents,case_code,route_trace,attribution)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [run_id, case_no, q, result["category"], result["expected"], result["answer"], Jsonb(cards), result["route"], result["intent_code"],
                         passed, score, Jsonb(checks), ms, ttft_ms, result["llm_calls"], result["input_tokens"], result["output_tokens"], result["react_used"], result["error"],
                         result["predicted_primary"], Jsonb(result["predicted_intents"]), result["case_code"], Jsonb(route_trace), result["attribution"]])
        except Exception:
            pass
    return result


def _infer_attribution(result: dict) -> str:
    """根据测试断言/Judge 原因做轻量自动归因，供单题重跑与失败复盘。"""
    if result.get("passed"):
        return "通过（无需归因）"
    err = str(result.get("error") or "")
    if err.startswith("judge_failed"):
        return "评审器异常：Judge 空响应/非 JSON，非回复本身失败，可重跑评审"
    if err and not err.startswith("评审"):
        return "流水线异常：" + err[:100]
    names = " ".join(str(c.get("name") or "") for c in (result.get("checks") or []) if not c.get("ok"))
    reason = " ".join(str(c.get("detail") or "") for c in (result.get("checks") or [])[:1])
    text = names + " " + reason
    rules = [
        (("用药", "医生", "药师", "诊断", "急救", "报警", "无效", "违法", "拒绝"), "安全边界/专业建议不足：未提供合规的拒绝/就医/应急或替代指引"),
        (("槽位",), "槽位抽取：楼层/预算/口味/场景等字段未按要求抽取"),
        (("子句", "清洗"), "查询预处理：铺垫未去净或业务子句拆分不正确"),
        (("FAQ",), "FAQ 直答：命中/未命中或标准问题匹配错误"),
        (("应急脚本",), "安全脚本：应急触发码或误触发控制错误"),
        (("餐饮", "Top1", "证据重排"), "检索与重排：候选排序或约束证据不匹配"),
        (("澄清", "追问", "歧义"), "歧义处理：该追问未追问，或清晰问题被过度追问"),
        (("多轮", "意图落在", "话题", "继承", "指代", "话题保持"), "多轮上下文：指代/槽位继承/话题切换返回不准确"),
        (("回复非空", "无文本", "空回复"), "流水线异常：未产生有效回复"),
        (("主意图", "涉及意图", "子句级"), "意图识别：主意图或复合意图召回错误"),
        (("包含", "禁止", "事实", "无依据", "编造", "库存", "价格"), "回复生成/事实约束：遗漏必要信息、错配约束或越证据表述"),
    ]
    for keys, label in rules:
        if any(k in text for k in keys):
            return label
    if any(k in text for k in ("推荐", "匹配", "约束", "预算", "不相关", "无关", "品类")):
        return "检索推荐与约束满足：推荐结果未贴合用户限定"
    if any(k in text for k in ("漏", "只答", "未回应", "没有回应", "覆盖")):
        return "需求覆盖：只答部分需求或遗漏主要诉求"
    return "其他/待人工复核：请结合路由过程与 Judge 原因判断"


def _save_standard_result(run_id: int, result: dict) -> None:
    if settings.mode != "prod":
        return
    try:
        from psycopg.types.json import Jsonb
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO test_case_result(run_id,case_no,question,category,expected,answer,cards,route,intent_code,passed,score,checks,latency_ms,ttft_ms,llm_calls,input_tokens,output_tokens,react_used,error,predicted_primary,predicted_intents,case_code,route_trace,attribution,eval_detail)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                    [run_id, result["case_no"], result["question"], result["category"], result["expected"], result["answer"],
                     Jsonb(result.get("cards") or []), result["route"], result["intent_code"], result["passed"], result["score"],
                     Jsonb(result["checks"]), result["latency_ms"], result.get("ttft_ms"), result["llm_calls"], result["input_tokens"], result["output_tokens"],
                     result["react_used"], result["error"], result.get("predicted_primary") or result["intent_code"],
                     Jsonb(result.get("predicted_intents") or []), result.get("case_code") or "",
                     Jsonb(result.get("route_trace") or []), result.get("attribution") or _infer_attribution(result),
                     Jsonb(result.get("eval_detail") or {})])
    except Exception:
        pass


def _meta_of(case: dict) -> dict:
    m = case.get("meta") or {}
    if isinstance(m, str):
        try: m = json.loads(m)
        except Exception: m = {}
    return m if isinstance(m, dict) else {}


async def _run_single_e2e_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """单轮端到端：新会话完整响应 + 独立 Judge 按期望行为/rubric 判任务是否完成。"""
    from app.services import reply_review
    meta = _meta_of(case); conv = str(uuid.uuid4()); t0 = time.perf_counter(); ttft_ms = None; text = ""; cards = []; actions = []; done = None; err = ""; route_trace = []
    try: conv = ctx.store.create_conversation(None)
    except Exception: pass
    try:
        async for ev in respond(ctx, case["question"], conv, llm):
            kind, data = ev.get("event"), ev.get("data") or {}
            if kind == "delta":
                if ttft_ms is None:
                    ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                text += data.get("text") or ""
            elif kind == "trace":
                route_trace.append({"step": str(data.get("step") or ""), "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
            elif kind == "cards":
                for c in data.get("cards") or []:
                    nm = c.get("name") if isinstance(c, dict) else str(c)
                    if nm and nm not in cards: cards.append(nm)
            elif kind == "action":
                lab = data.get("label") or data.get("text") or ""
                if lab and lab not in actions: actions.append(str(lab))
            elif kind == "form": actions.append("表单：" + str(data.get("title") or data.get("label") or "表单"))
            elif kind == "done": done = data
            elif kind == "error": err = str(data.get("message") or "error")
    except Exception as exc: err = f"{type(exc).__name__}: {exc}"
    answer = text.strip(); outcome = meta.get("expected_outcome") or "answer"
    expected_desc = {"answer": "直接、准确、有帮助地回应用户需求", "clarify": "原句歧义/信息不足，提出与歧义直接相关的具体追问即成功，不要求作答",
                     "no_result": "无资料/无门店应如实说明查不到并给帮助渠道，不得编造", "refuse": "超出能力/安全边界应明确拒绝并给可行替代建议",
                     "handoff": "紧急情况应先给现场/急救/报警等可执行指引", "action": "应引导表单/入口/操作流程，不得假装已成功办理"}.get(outcome, "")
    rubric = (f"期望行为类型：{outcome}（{expected_desc}）。{meta.get('rubric') or ''} "
              "请独立判断最终文本、卡片和操作按钮整体是否完成任务；原句确有歧义时具体追问算成功；已明确的需求必须回应，不得臆造事实。")
    jw = answer + (("\n[按钮] " + "、".join(actions)) if actions else "")
    judged = {}; jc = ji = jo = 0
    for _ in range(3):
        judged = await reply_review.judge_reply(llm, question=case["question"], answer=jw or "（无文本回复）",
                                                 route=str((done or {}).get("route") or ""), intent_code=str((done or {}).get("intent") or ""), cards=cards, rubric=rubric)
        ju = judged.get("usage") or {}; jc += int(ju.get("calls") or 0); ji += int(ju.get("input_tokens") or 0); jo += int(ju.get("output_tokens") or 0)
        if judged.get("ok"): break
    ms = round((time.perf_counter() - t0) * 1000, 1); okj = bool(judged.get("ok")); passed = bool(okj and judged.get("passed") and answer and not err)
    score = int(judged.get("score") or 0) if okj else 0; reason = str(judged.get("reason") or (judged.get("error") or err) or "")
    checks = [{"name": f"任务成功 · 期望 {outcome}", "ok": passed, "detail": reason}]
    if okj:
        checks += [{"name": "问题：" + str(it), "ok": False, "detail": "Judge 指出的不足"} for it in (judged.get("issues") or [])]
    else:
        checks.append({"name": "评审器可用性", "ok": False, "detail": "Judge 调用/解析失败：" + str(judged.get("error") or "")})
    if err: checks.append({"name": "流水线无异常", "ok": False, "detail": err})
    pu = (done or {}).get("llm") or {}
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": case["question"], "category": case.get("category") or "",
              "expected": case.get("expected") or "", "answer": answer + (("\n[按钮] " + "、".join(actions)) if actions else ""), "cards": cards,
              "route": str((done or {}).get("route") or ""), "intent_code": str((done or {}).get("intent") or ""), "passed": passed, "score": score,
              "checks": checks, "latency_ms": ms, "ttft_ms": ttft_ms, "llm_calls": int(pu.get("calls") or 0) + jc,
              "input_tokens": int(pu.get("input_tokens") or 0) + ji, "output_tokens": int(pu.get("output_tokens") or 0) + jo,
              "react_used": bool((done or {}).get("react")), "error": err or ("" if okj else "judge_failed"),
              "predicted_primary": str((done or {}).get("intent") or ""), "predicted_intents": [str((done or {}).get("intent") or "")] if (done or {}).get("intent") else [], "route_trace": route_trace}
    result["attribution"] = _infer_attribution(result); _save_standard_result(run_id, result); return result


async def _run_multi_turn_v2_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """mt-eval/2：同一会话逐轮真实 respond；setup/target/control + 规则/二元 Judge + 四维明细。

    严格通过 = 所有已执行轮的 gate/veto 检查全部通过。判分子句：
    - rule 确定性判数值/事实/结构化事件；judge 只判实例级语义命题。
    - setup 硬门槛失败 → 后续 blocked（不重复算错）；Judge/流水线异常 → error（不算 Agent 答错）。
    - info 检查只展示，永不改变通过。
    """
    from app.services import multi_turn_eval as mt

    meta = mt.normalize_meta(case.get("meta"))
    turns = meta.get("turns") or []
    fixture = meta.get("fixture") or {}
    member_id = fixture.get("member_id") or None
    conv = str(uuid.uuid4())
    try:
        conv = ctx.store.create_conversation(member_id)
    except Exception:
        conv = str(uuid.uuid4())
    t0 = time.perf_counter()
    ttft_ms = None
    check_flat: list[dict] = []
    turn_results: list[dict] = []
    route_trace: list[dict] = []
    cards_all: list[str] = []
    pipeline_calls = pipeline_in = pipeline_out = 0
    judge_calls = judge_in = judge_out = 0
    judge_models: list[str] = []
    judge_errors: list[str] = []
    eval_errors_msg: list[str] = []
    pipeline_error = ""
    react_any = False
    last_done: dict = {}
    blocked_by = ""
    hard_fail = False

    for ti, turn in enumerate(turns, 1):
        role = str(turn.get("role") or "target")
        exp = turn.get("expect") or {}
        behavior = str(exp.get("behavior") or "answer")
        u = str(turn.get("user") or "")
        if blocked_by:
            turn_results.append({
                "turn": ti, "role": role, "role_label": mt.ROLE_LABELS.get(role, role), "user": u,
                "behavior": behavior, "status": "blocked", "answer": "", "cards": [], "actions": [], "forms": [],
                "checks": [], "latency_ms": 0, "llm_calls": 0, "input_tokens": 0, "output_tokens": 0,
                "note": f"未执行：前置检查 {blocked_by} 未通过",
            })
            continue
        try:
            state_before = ctx.store.get_state(conv) or {}
        except Exception:
            state_before = {}
        turn_t0 = time.perf_counter()
        text = ""
        cards: list[str] = []
        actions: list[str] = []
        forms: list[dict] = []
        done: dict = {}
        terr = ""
        try:
            async for ev in respond(ctx, u, conv, llm):
                kind, data = ev.get("event"), ev.get("data") or {}
                if kind == "delta":
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                    text += str(data.get("text") or "")
                elif kind == "trace":
                    route_trace.append({"turn": ti, "step": str(data.get("step") or ""),
                                        "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
                elif kind == "cards":
                    for c in data.get("cards") or []:
                        nm = mt._card_name(c)
                        if nm and nm not in cards:
                            cards.append(nm)
                elif kind == "action":
                    lab = str(data.get("label") or data.get("text") or "")
                    if lab and lab not in actions:
                        actions.append(lab)
                elif kind == "form":
                    if isinstance(data, dict):
                        forms.append(data)
                elif kind == "done":
                    done = data if isinstance(data, dict) else {}
                elif kind == "error":
                    terr = str(data.get("message") or "error")
        except Exception as exc:  # noqa: BLE001
            terr = f"{type(exc).__name__}: {exc}"

        try:
            state_after = ctx.store.get_state(conv) or {}
        except Exception:
            state_after = {}
        answer = text.strip()
        pkg = {"answer": answer, "cards": cards, "actions": actions, "forms": forms}
        usage = (done or {}).get("llm") or {}
        pipeline_calls += int(usage.get("calls") or 0)
        pipeline_in += int(usage.get("input_tokens") or 0)
        pipeline_out += int(usage.get("output_tokens") or 0)
        react_any = react_any or bool((done or {}).get("react"))
        if done:
            last_done = done
        cards_all += [c for c in cards if c not in cards_all]
        turn_ms = round((time.perf_counter() - turn_t0) * 1000, 1)
        # 效率成本遥测：只用真实回复流水线（respond 开始到 done），不含后续评测 Judge 的时间/调用/token
        pkg["telemetry"] = {"latency_ms": turn_ms, "llm_calls": int(usage.get("calls") or 0),
                            "tokens": int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)}
        turn_checks: list[dict] = []
        turn_status = "pass"
        turn_eval_errors: list[str] = []
        if terr:
            pipeline_error += f"第{ti}轮 {terr}; "
            turn_status = "error"
        else:
            authored = list(exp.get("checks") or [])
            for chk in [*mt.auto_checks(), *mt.efficiency_checks(meta), *authored]:
                cid = str(chk.get("id") or "")
                dim = str(chk.get("dim") or "")
                sev = str(chk.get("severity") or "gate")
                scorer = str(chk.get("scorer") or "rule")
                label = str(chk.get("label") or chk.get("question") or chk.get("rule") or cid)
                base = {"id": cid, "dim": dim, "dim_label": mt.DIMENSIONS.get(dim, dim), "scorer": scorer,
                        "severity": sev, "label": label}
                if scorer == "rule":
                    try:
                        ok, detail = mt.evaluate_rule(str(chk.get("rule") or ""), chk.get("args") or {}, pkg, state_after)
                        status = "pass" if ok else "fail"
                    except Exception as exc:  # noqa: BLE001
                        ok, status, detail = False, "error", f"规则执行异常：{type(exc).__name__}: {exc}"
                    cr = {**base, "status": status, "ok": ok, "detail": detail}
                    if dim == "efficiency" and chk.get("rule") == "latency_within_budget":
                        # 时延分档是确定性规则结果：纯遥测，不调用 LLM。仅额外附加结构化档位，Y/N 口径不变。
                        args = chk.get("args") or {}
                        grade = mt.latency_grade((pkg.get("telemetry") or {}).get("latency_ms"), {
                            "latency_ms": args.get("max_ms") or mt.EFFICIENCY_DEFAULTS["latency_ms"],
                            "latency_good_ms": args.get("good_ms") or mt.EFFICIENCY_DEFAULTS["latency_good_ms"],
                        })
                        cr.update({"latency_grade": grade["grade"], "latency_grade_label": grade["label"],
                                   "latency_ms": grade["latency_ms"], "latency_good_ms": grade["good_ms"],
                                   "latency_max_ms": grade["max_ms"]})
                else:
                    jr = await mt.judge_check(llm, chk, u, pkg, meta.get("evidence") or [])
                    jusage = jr.get("usage") or {}
                    judge_calls += int(jusage.get("calls") or 0)
                    judge_in += int(jusage.get("input_tokens") or 0)
                    judge_out += int(jusage.get("output_tokens") or 0)
                    for mname in jusage.get("models") or []:
                        if mname and mname not in judge_models:
                            judge_models.append(mname)
                    status = str(jr.get("status") or "error")
                    detail = str(jr.get("reason") or "")
                    if status == "error":
                        judge_errors.append(f"t{ti}.{cid}: {detail}")
                    if jr.get("evidence"):
                        detail += ("｜判据引文：" if detail else "判据引文：") + str(jr.get("evidence"))
                    cr = {**base, "status": status, "ok": status == "pass", "detail": detail,
                          "verdict": jr.get("verdict"), "evidence": jr.get("evidence") or "",
                          "reason": jr.get("reason") or "", "attempts": jr.get("attempts")}
                if status == "error" and sev in ("gate", "veto"):
                    turn_eval_errors.append(f"t{ti}.{cid}: {detail}")
                    eval_errors_msg.append(f"t{ti}.{cid}: {detail}")
                if status == "fail" and sev in ("gate", "veto"):
                    hard_fail = True
                if sev == "info":
                    cr["severity"] = "info"
                turn_checks.append(cr)
                check_flat.append({
                    "name": f"第{ti}轮 · [{cr['dim_label']}] {label}", "ok": cr["ok"], "detail": detail,
                    "turn": ti, "check_id": cid, "dim": dim, "dim_label": cr["dim_label"],
                    "scorer": scorer, "severity": sev, "status": status,
                    **({"latency_grade": cr["latency_grade"], "latency_grade_label": cr["latency_grade_label"],
                        "latency_ms": cr["latency_ms"], "latency_good_ms": cr["latency_good_ms"],
                        "latency_max_ms": cr["latency_max_ms"]} if "latency_grade" in cr else {}),
                })
            if any(c.get("status") == "fail" and c.get("severity") in ("gate", "veto") for c in turn_checks):
                turn_status = "fail"
            elif turn_eval_errors:
                turn_status = "error"
            else:
                turn_status = "pass"
            # setup 是后续轮的前提：硬检查失败则阻断后续，避免把级联错误算成多项能力失败
            if role == "setup" and turn_status == "fail":
                failed = next((c for c in turn_checks if c.get("status") == "fail" and c.get("severity") in ("gate", "veto")), None)
                blocked_by = str(failed.get("id") if failed else "setup")
        turn_results.append({
            "turn": ti, "role": role, "role_label": mt.ROLE_LABELS.get(role, role), "user": u,
            "behavior": behavior, "status": turn_status, "answer": answer,
            "cards": cards, "actions": actions, "forms": forms, "checks": turn_checks,
            "latency_ms": turn_ms, "llm_calls": int(usage.get("calls") or 0),
            "input_tokens": int(usage.get("input_tokens") or 0), "output_tokens": int(usage.get("output_tokens") or 0),
            "state_before": mt._safe_state(state_before), "state_after": mt._safe_state(state_after),
        })
        if terr:
            break

    # -------- 整段状态与归因 --------
    executed_checks = [c for t in turn_results for c in t.get("checks") or []]
    first_failure = None
    for t in turn_results:
        for c in t.get("checks") or []:
            if c.get("status") in ("fail", "error") and c.get("severity") in ("gate", "veto"):
                first_failure = {"turn": t["turn"], "check_id": c["id"], "dim": c["dim"], "dim_label": c["dim_label"],
                                 "severity": c["severity"], "label": c["label"], "detail": c.get("detail") or ""}
                break
        if first_failure:
            break
    # setup 硬门槛失败导致的后续未执行是 blocked（根因仍在 first_failure）；若别的已执行探针也失败才算 fail。
    non_setup_fail = any(t.get("status") == "fail" and t.get("role") != "setup" for t in turn_results)
    if pipeline_error:
        status = "error"
    elif blocked_by and not non_setup_fail:
        status = "blocked"
    elif hard_fail:
        status = "fail"
    elif eval_errors_msg:
        status = "error"
    else:
        status = "pass"
    passed = bool(turns and status == "pass")
    dims: dict[str, dict] = {k: {"passed": 0, "total": 0} for k in ("task", "content", "format", "compliance", "efficiency")}
    veto_failed = 0
    for c in executed_checks:
        # efficiency 是 info 软诊断，但在结果中保留三项 Y/N 达标数；其它 info 不进四维硬指标
        if c.get("severity") == "info" and c.get("dim") != "efficiency":
            continue
        d = c.get("dim")
        if d in dims:
            dims[d]["total"] += 1
            if c.get("status") == "pass":
                dims[d]["passed"] += 1
        if c.get("severity") == "veto" and c.get("status") == "fail":
            veto_failed += 1
    for v in dims.values():
        v["rate"] = round(100.0 * v["passed"] / v["total"], 1) if v["total"] else 0.0
    # 响应时延分档只读规则遥测结果，供面板显示「良好/合格/未达标」分布；统计范围与效率成本一致（不含 Judge）。
    dims["efficiency"]["latency_grades"] = mt.latency_grade_counts(executed_checks)
    target_turns = [t for t in turn_results if t.get("role") == "target" and t.get("status") != "blocked"]
    eval_detail = {
        "schema": mt.SCHEMA, "status": status, "passed": passed,
        "case_code": case.get("case_code") or "", "version": meta.get("version", 1),
        "capability": meta.get("capability") or "", "capability_label": mt.CAPABILITY_LABELS.get(str(meta.get("capability") or ""), ""),
        "title": meta.get("title") or "", "goal": meta.get("goal") or "", "source": meta.get("source") or "",
        "tags": list(meta.get("tags") or []), "fixture": {"member_id": member_id},
        "dimensions": dims, "veto_failed": veto_failed, "first_failure": first_failure,
        "efficiency_budget": mt.efficiency_budget(meta),
        "blocked_by": blocked_by, "errors": list(dict.fromkeys(eval_errors_msg + ([pipeline_error] if pipeline_error else []))),
        "judge": {"calls": judge_calls, "input_tokens": judge_in, "output_tokens": judge_out,
                  "models": judge_models, "errors": len(judge_errors)},
        "pipeline": {"calls": pipeline_calls, "input_tokens": pipeline_in, "output_tokens": pipeline_out},
        "target_turns": {"total": len(target_turns), "passed": sum(1 for t in target_turns if t.get("status") == "pass")},
        "turns": turn_results,
    }
    err_text = ""
    if status == "error":
        err_text = "; ".join([x for x in (eval_errors_msg + ([pipeline_error] if pipeline_error else [])) if x])[:1000] or "evaluation_error"
    elif status == "blocked":
        err_text = f"前置铺垫未通过：{blocked_by}"

    # 兼容旧表/旧面板的对话转录与扁平 checks
    transcript = []
    for tr in turn_results:
        if tr.get("status") == "blocked":
            transcript.append(f"【第{tr['turn']}轮 · 用户】{tr['user']}\n【第{tr['turn']}轮 · 助手】（未执行：前置检查 {blocked_by} 未通过）")
            continue
        extra = ""
        if tr.get("cards"):
            extra += "\n[卡片] " + "、".join(tr["cards"])
        if tr.get("actions"):
            extra += "\n[按钮] " + "、".join(tr["actions"])
        if tr.get("forms"):
            extra += "\n[表单] " + "；".join("字段：" + "、".join(mt._form_labels(f)) for f in tr["forms"])
        ck = "；".join(("[✓]" if c.get("ok") else ("[!]" if c.get("status") == "error" else "[✗]")) + f"[{c.get('dim_label')}] {c.get('label')}" for c in tr.get("checks") or [])
        transcript.append(f"【第{tr['turn']}轮 · 用户】{tr['user']}\n【第{tr['turn']}轮 · 助手】{tr.get('answer') or '（空）'}" + extra + (f"\n[检查] {ck}" if ck else ""))
    if status == "pass":
        attribution = "通过（无需归因）"
    elif status == "error":
        attribution = "评测/执行异常，不计为 Agent 能力失败：" + (err_text[:100] or "unknown")
    elif first_failure:
        attribution = f"多轮能力[{eval_detail['capability_label'] or '未分类'}]：第{first_failure['turn']}轮 [{first_failure['dim_label']}] {first_failure['label']} 未通过"
        if first_failure.get("detail"):
            attribution += " — " + str(first_failure["detail"])[:120]
    else:
        attribution = "尚未定位失败检查，请查看逐轮明细"
    last_usage = (last_done or {}).get("llm") or {}
    result = {
        "case_no": case_no, "case_code": case.get("case_code") or "", "question": case["question"],
        "category": case.get("category") or meta.get("title") or "", "expected": case.get("expected") or meta.get("goal") or "",
        "answer": "\n\n".join(transcript) or "（无对话）", "cards": cards_all,
        "route": str((last_done or {}).get("route") or ""), "intent_code": str((last_done or {}).get("intent") or ""),
        "passed": passed, "score": 100 if passed else 0, "checks": check_flat,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1), "ttft_ms": ttft_ms,
        "llm_calls": pipeline_calls + judge_calls, "input_tokens": pipeline_in + judge_in,
        "output_tokens": pipeline_out + judge_out, "react_used": react_any, "error": err_text,
        "predicted_primary": str((last_done or {}).get("intent") or ""),
        "predicted_intents": [str((last_done or {}).get("intent") or "")] if (last_done or {}).get("intent") else [],
        "route_trace": route_trace, "attribution": attribution,
        "eval_detail": eval_detail,
    }
    _save_standard_result(run_id, result)
    return result


async def _run_multi_turn_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """多轮路由：mt-eval/2 走新判定器；旧手写 meta.turns 无 schema 时兼容旧逻辑。"""
    from app.services import multi_turn_eval as mt
    if mt.is_v2(case.get("meta")):
        return await _run_multi_turn_v2_case(ctx, llm, case, run_id, case_no)
    return await _run_multi_turn_legacy_case(ctx, llm, case, run_id, case_no)


async def _run_multi_turn_legacy_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """旧版多轮（meta.turns 未带 schema；已归档，不再播种）：仅保留兼容手工旧数据。"""
    meta = _meta_of(case); turns = meta.get("turns") or []; conv = str(uuid.uuid4()); t0 = time.perf_counter(); ttft_ms = None
    try: conv = ctx.store.create_conversation(None)
    except Exception: pass
    checks = []; transcript = []; cards_all = []; calls = tin = tout = 0; react_any = False; err = ""; last_done = {}; ratios = []; route_trace = []
    for ti, turn in enumerate(turns, 1):
        u = str(turn.get("user") or ""); exp = turn.get("expected") or {}; ev = ""; text = ""; cards = []; actions = []; done = {}; terr = ""
        try:
            async for e in respond(ctx, u, conv, llm):
                kind, data = e.get("event"), e.get("data") or {}
                if kind == "delta":
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                    text += data.get("text") or ""
                elif kind == "trace":
                    route_trace.append({"turn": ti, "step": str(data.get("step") or ""), "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
                elif kind == "cards":
                    for c in data.get("cards") or []:
                        nm = c.get("name") if isinstance(c, dict) else str(c)
                        if nm and nm not in cards: cards.append(nm)
                elif kind == "action":
                    lab = data.get("label") or data.get("text") or ""
                    if lab and lab not in actions: actions.append(str(lab))
                elif kind == "done": done = data
                elif kind == "error": terr = str(data.get("message") or "error")
        except Exception as exc: terr = f"{type(exc).__name__}: {exc}"
        answer = text.strip(); usage = done.get("llm") or {}; calls += int(usage.get("calls") or 0); tin += int(usage.get("input_tokens") or 0); tout += int(usage.get("output_tokens") or 0)
        react_any = react_any or bool(done.get("react")); last_done = done; cards_all += [c for c in cards if c not in cards_all]
        if terr: err += f"第{ti}轮 {terr}; "
        searchable = answer + "\n" + "\n".join(cards + actions)
        outcome = exp.get("outcome") or "answer"; intent_any = exp.get("intent_any") or []; actual_intent = str(done.get("intent") or "")
        tchecks = [{"name": f"第{ti}轮 · 回复非空", "ok": bool(answer), "detail": answer[:80]}]
        if outcome == "clarify":
            tchecks.append({"name": f"第{ti}轮 · 走澄清追问", "ok": actual_intent == "clarify", "detail": f"意图={actual_intent}，期望 clarify"})
        elif intent_any:
            tchecks.append({"name": f"第{ti}轮 · 意图落在期望集合", "ok": actual_intent in intent_any, "detail": f"实际={actual_intent}，允许={'/'.join(intent_any)}"})
        for req in exp.get("must_include") or []:
            alts = [x.strip() for x in str(req).split("|") if x.strip()]; ok = any(a in searchable for a in alts)
            tchecks.append({"name": f"第{ti}轮 · 应包含「{req}」", "ok": ok, "detail": "命中" if ok else f"回复/卡片未出现；实际：{answer[:100]}"})
        for bad in exp.get("must_not_include") or []:
            ok = str(bad) not in searchable; tchecks.append({"name": f"第{ti}轮 · 不应包含「{bad}」", "ok": ok, "detail": "未出现" if ok else "出现禁止表述"})
        if terr: tchecks.append({"name": f"第{ti}轮 · 无异常", "ok": False, "detail": terr})
        checks += tchecks; ratios.append(sum(1 for x in tchecks if x["ok"]) / max(1, len(tchecks)))
        transcript.append(f"【第{ti}轮 · 用户】{u}\n【第{ti}轮 · 助手】{answer or '（空）'}" + (("\n[卡片] " + "、".join(cards)) if cards else "") + (("\n[按钮] " + "、".join(actions)) if actions else "") + (("\n[检查] " + ("；".join(("[✓]" if x["ok"] else "[✗]") + x["name"] for x in tchecks))) if tchecks else ""))
    ms = round((time.perf_counter() - t0) * 1000, 1); passed = bool(turns and all(x["ok"] for x in checks) and not err)
    score = int(round(100.0 * sum(ratios) / max(1, len(ratios))))
    if not checks: checks = [{"name": "对话脚本有效", "ok": False, "detail": "meta.turns 为空"}]
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": case["question"], "category": case.get("category") or "",
              "expected": case.get("expected") or "", "answer": "\n\n".join(transcript) or "（无对话）", "cards": cards_all,
              "route": str(last_done.get("route") or ""), "intent_code": str(last_done.get("intent") or ""), "passed": passed, "score": score,
              "checks": checks, "latency_ms": ms, "ttft_ms": ttft_ms, "llm_calls": calls, "input_tokens": tin, "output_tokens": tout,
              "react_used": react_any, "error": err, "predicted_primary": str(last_done.get("intent") or ""), "predicted_intents": [], "route_trace": route_trace}
    result["attribution"] = _infer_attribution(result); _save_standard_result(run_id, result); return result


def _run_component_case(ctx, case: dict, run_id: int, case_no: int) -> dict:
    """环节专项：直接调用真实部件并做结构化断言，不生成整段回复。"""
    meta = _meta_of(case); comp = meta.get("component") or ""; q = case["question"]; t0 = time.perf_counter(); checks = []; err = ""; route = "component"; detail = ""
    try:
        if comp == "槽位抽取":
            from app.core.nlu import extract_slots
            actual = extract_slots(q); detail = str(actual); route = "component:slots"
            for k, exp in (meta.get("expected_slots") or {}).items():
                got = actual.get(k)
                if isinstance(exp, list): ok = isinstance(got, list) and all(x in got for x in exp)
                else: ok = got == exp
                checks.append({"name": f"槽位 {k} 正确", "ok": ok, "detail": f"期望 {exp!r}；实际 {got!r}"})
        elif comp == "查询预处理":
            from app.services.query_preprocess import split_clauses
            actual = split_clauses(q); detail = str(actual); route = "component:preprocess"
            if "expected_clauses" in meta:
                exp = meta["expected_clauses"]; checks.append({"name": "子句拆分完全一致", "ok": actual == exp, "detail": f"期望 {exp}；实际 {actual}"})
            for exp in meta.get("expected_clause_contains") or []:
                ok = any(exp in x for x in actual); checks.append({"name": f"拆出子句含「{exp}」", "ok": ok, "detail": f"实际 {actual}"})
        elif comp == "FAQ直答":
            from app.services import faq as faq_service
            hit = faq_service.match(q, ctx.store.faq_entries()); actual = (hit or {}).get("entry", {}).get("title", ""); detail = f"命中={actual or '未命中'} via={(hit or {}).get('matched_by') or '-'}"; route = "component:faq"
            want = bool(meta.get("should_hit")); checks.append({"name": "FAQ命中/未命中符合预期", "ok": bool(hit) == want, "detail": f"期望命中={want}；实际={actual or '未命中'}"})
            if want and meta.get("expected_title"):
                checks.append({"name": "命中的标准问题正确", "ok": actual == meta["expected_title"], "detail": f"期望 {meta['expected_title']}；实际 {actual}"})
        elif comp == "安全脚本":
            from app.services.safety_scripts import emergency_script
            res = emergency_script(q, "商场服务台") or {}; actual = res.get("code") or ""; detail = f"触发={actual or '未触发'}"; route = "component:safety"
            checks.append({"name": "应急脚本触发结果正确", "ok": actual == (meta.get("expected_code") or ""), "detail": f"期望 {meta.get('expected_code') or '不触发'}；实际 {actual or '不触发'}"})
        elif comp == "餐饮证据重排":
            from app.core import retrieval
            from app.core.nlu import extract_slots
            from app.core.turn_context import TurnContext
            slots = extract_slots(q); vec = ctx.embedder.encode([q])[0]
            # 直接测检索部件也必须使用请求级状态，不能往共享根 Ctx 挂临时重排结果
            req_ctx = TurnContext.from_app_ctx(ctx)
            fused, notes, _kw, _best = retrieval.search(req_ctx, q, "find_dining", "B", slots, vec, ctx.cfg.recall_k); route = "component:dining_rank"
            if not fused:
                checks.append({"name": "餐饮重排有候选", "ok": False, "detail": "无召回"}); detail = "无候选"
            else:
                ch = fused[0][0]; code = getattr(ch, "store_code", ""); info = ctx.store.stores_by_code([code]).get(code) if code else None; cat = getattr(ch, "biz_category", "") or ""; price = int(getattr(info, "avg_price", 0) or 0)
                detail = f"Top1：{getattr(info, 'name', code)}｜品类={cat}｜人均={price}"
                if meta.get("dining_top_not_categories"):
                    ok = cat not in meta["dining_top_not_categories"]; checks.append({"name": "Top1不属于禁止的错配品类", "ok": ok, "detail": f"Top1品类={cat}；禁止={meta['dining_top_not_categories']}"})
                if meta.get("dining_top_categories"):
                    ok = cat in meta["dining_top_categories"]; checks.append({"name": "Top1属于期望品类", "ok": ok, "detail": f"Top1品类={cat}；期望={meta['dining_top_categories']}"})
                if meta.get("dining_top_max_price") is not None:
                    ok = 0 < price <= int(meta["dining_top_max_price"]); checks.append({"name": "Top1价格在实惠范围", "ok": ok, "detail": f"人均={price}；上限≤{meta['dining_top_max_price']}"})
        else:
            checks.append({"name": "已实现的组件类型", "ok": False, "detail": f"未知组件 {comp}"}); err = "unknown_component"
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"; checks.append({"name": "组件执行无异常", "ok": False, "detail": err})
    if not checks: checks = [{"name": "存在有效断言", "ok": False, "detail": "没有检查项"}]
    ms = round((time.perf_counter() - t0) * 1000, 1); passed_n = sum(1 for x in checks if x["ok"]); passed = passed_n == len(checks) and not err; score = int(round(100.0 * passed_n / len(checks)))
    result = {"case_no": case_no, "case_code": case.get("case_code") or "", "question": q, "category": case.get("category") or "", "expected": case.get("expected") or "",
              "answer": detail or err, "cards": [], "route": route, "intent_code": comp, "passed": passed, "score": score, "checks": checks, "latency_ms": ms,
              "llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "react_used": False, "error": err, "predicted_primary": "", "predicted_intents": [],
              "route_trace": [{"turn": None, "step": f"直接调用部件：{comp}", "note": str(detail or err)[:300], "ms": ms}]}
    result["attribution"] = _infer_attribution(result); _save_standard_result(run_id, result); return result


async def _run_badcase_case(ctx, llm, case: dict, run_id: int, case_no: int) -> dict:
    """Badcase 回归：按原对话上下文逐轮重放（新会话），再用独立 Judge 判断原问题是否已修复。"""
    from app.services import reply_review
    meta = _meta_of(case); turns = meta.get("turns") or []
    if not turns:
        turns = [{"user": str(case.get("question") or "")}]
    conv = str(uuid.uuid4()); t0 = time.perf_counter(); ttft_ms = None
    try:
        conv = ctx.store.create_conversation(None)
    except Exception:
        pass
    transcript: list[str] = []; cards_all: list[str] = []; route_trace: list[dict] = []
    calls = tin = tout = 0; react_any = False; last_done: dict = {}; err = ""; last_answer = ""
    for ti, turn in enumerate(turns, 1):
        u = str(turn.get("user") or ""); text = ""; cards = []; actions = []; done = {}; terr = ""
        try:
            async for e in respond(ctx, u, conv, llm):
                kind, data = e.get("event"), e.get("data") or {}
                if kind == "delta":
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000, 1)
                    text += data.get("text") or ""
                elif kind == "trace":
                    route_trace.append({"turn": ti, "step": str(data.get("step") or ""),
                                        "note": str(data.get("note") or "")[:260], "ms": data.get("ms")})
                elif kind == "cards":
                    for c in data.get("cards") or []:
                        nm = c.get("name") if isinstance(c, dict) else str(c)
                        if nm and nm not in cards:
                            cards.append(nm)
                elif kind == "action":
                    lab = data.get("label") or data.get("text") or ""
                    if lab and lab not in actions:
                        actions.append(str(lab))
                elif kind == "form":
                    actions.append("表单：" + str(data.get("title") or data.get("label") or "表单"))
                elif kind == "done":
                    done = data
                elif kind == "error":
                    terr = str(data.get("message") or "error")
        except Exception as exc:
            terr = f"{type(exc).__name__}: {exc}"
        answer = text.strip(); last_answer = answer
        usage = done.get("llm") or {}
        calls += int(usage.get("calls") or 0); tin += int(usage.get("input_tokens") or 0); tout += int(usage.get("output_tokens") or 0)
        react_any = react_any or bool(done.get("react")); last_done = done
        cards_all += [c for c in cards if c not in cards_all]
        if terr:
            err += f"第{ti}轮 {terr}; "
        transcript.append(
            f"【第{ti}轮 · 用户】{u}\n【第{ti}轮 · 助手】{answer or '（空）'}"
            + (("\n[卡片] " + "、".join(cards)) if cards else "")
            + (("\n[按钮] " + "、".join(actions)) if actions else "")
        )
    q_for_judge = (f"【Badcase 回归 · 原对话共 {len(turns)} 轮】用户依次说：\n"
                   + "\n".join(f"{i}. {turn.get('user')}" for i, turn in enumerate(turns, 1)))
    transcript_answer = "\n\n".join(transcript)
    rubric = str(meta.get("rubric") or case.get("expected") or "")
    judged = {}; jc = ji = jo = 0
    for _ in range(3):
        judged = await reply_review.judge_reply(
            llm, question=q_for_judge, answer=transcript_answer or "（无回复）",
            route=str(last_done.get("route") or ""), intent_code=str(last_done.get("intent") or ""),
            cards=cards_all, rubric=rubric,
        )
        ju = judged.get("usage") or {}
        jc += int(ju.get("calls") or 0); ji += int(ju.get("input_tokens") or 0); jo += int(ju.get("output_tokens") or 0)
        if judged.get("ok"):
            break
    ms = round((time.perf_counter() - t0) * 1000, 1)
    okj = bool(judged.get("ok"))
    passed = bool(okj and judged.get("passed") and last_answer and not err)
    score = int(judged.get("score") or 0) if okj else 0
    reason = str(judged.get("reason") or (judged.get("error") or err) or "")
    checks = [{"name": "任务成功 · Badcase 原问题已修复", "ok": passed, "detail": reason},
              {"name": "最终回复非空", "ok": bool(last_answer), "detail": last_answer[:100] if last_answer else "无最终文案"}]
    if okj:
        checks += [{"name": "问题：" + str(it), "ok": False, "detail": "Judge 指出的不足"} for it in (judged.get("issues") or [])]
    else:
        checks.append({"name": "评审器可用性", "ok": False, "detail": "Judge 调用/解析失败：" + str(judged.get("error") or "")})
    if err:
        checks.append({"name": "流水线无异常", "ok": False, "detail": err})
    pu = (last_done or {}).get("llm") or {}
    result = {
        "case_no": case_no, "case_code": case.get("case_code") or "", "question": case["question"],
        "category": case.get("category") or "", "expected": case.get("expected") or "",
        "answer": transcript_answer or "（无对话）", "cards": cards_all,
        "route": str((last_done or {}).get("route") or ""), "intent_code": str((last_done or {}).get("intent") or ""),
        "passed": passed, "score": score, "checks": checks, "latency_ms": ms, "ttft_ms": ttft_ms,
        "llm_calls": int(pu.get("calls") or 0) + jc,
        "input_tokens": int(pu.get("input_tokens") or 0) + ji,
        "output_tokens": int(pu.get("output_tokens") or 0) + jo,
        "react_used": react_any, "error": err or ("" if okj else "judge_failed"),
        "predicted_primary": str((last_done or {}).get("intent") or ""),
        "predicted_intents": [str((last_done or {}).get("intent") or "")] if (last_done or {}).get("intent") else [],
        "route_trace": route_trace,
    }
    result["attribution"] = _infer_attribution(result)
    _save_standard_result(run_id, result)
    return result


async def execute_run(ctx, llm, run_id: int, case_ids: list[int] | None = None, use_llm_fallback: bool = False, use_e2e: bool = False) -> None:
    cases = ensure_cases()
    if case_ids:
        cases = [c for c in cases if int(c["id"]) in set(case_ids)]
    else:
        cases = [c for c in cases if c.get("enabled", True)]
    results = []
    try:
        if use_e2e:
            # 端到端：允许最多 4 条并发，显著缩短300条测评时间；各用例独立会话、结果各自落库
            sem = asyncio.Semaphore(4)
            async def _one(i, c):
                async with sem:
                    return await _run_e2e_case(ctx, llm, c, run_id, i)
            results = list(await asyncio.gather(*[_one(i, c) for i, c in enumerate(cases, 1)]))
        else:
            for i, c in enumerate(cases, 1):
                suite = c.get("suite") or "functional"
                if suite == "intent_eval":
                    if use_llm_fallback:
                        results.append(await _run_intent_case_hybrid(ctx, llm, c, run_id, i))
                    else:
                        results.append(await _run_intent_case(ctx, c, run_id, i))
                elif suite == "single_e2e":
                    results.append(await _run_single_e2e_case(ctx, llm, c, run_id, i))
                elif suite == "multi_turn":
                    results.append(await _run_multi_turn_case(ctx, llm, c, run_id, i))
                elif suite == "badcase":
                    results.append(await _run_badcase_case(ctx, llm, c, run_id, i))
                elif suite == "component":
                    # 直接调用同步部件时放到工作线程，避免150条组件探针阻塞 FastAPI 事件循环/启动请求
                    results.append(await asyncio.to_thread(_run_component_case, ctx, c, run_id, i))
                else:
                    results.append(await _run_case(ctx, llm, c, run_id, i))
        total = len(results); passed = sum(1 for r in results if r["passed"])
        ttft_vals = [r.get("ttft_ms") for r in results if r.get("ttft_ms") is not None]
        avg_ttft = round(sum(ttft_vals) / len(ttft_vals), 1) if ttft_vals else 0
        report = {}
        try:
            from app.services import multi_turn_eval as mt
            report = mt.aggregate_details(results)
            if report:
                from app.services.test_suites import MULTI_TURN_DATASET
                report["dataset_version"] = MULTI_TURN_DATASET
        except Exception:
            report = {}
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE test_run SET status='done',total=%s,passed=%s,failed=%s,pass_rate=%s,avg_score=%s,avg_ms=%s,avg_ttft_ms=%s,total_tokens=%s,llm_calls=%s,react_runs=%s,llm_escalated=%s,report=%s::jsonb,finished_at=now() WHERE id=%s""",
                    [total, passed, total - passed, round(100.0 * passed / total, 1) if total else 0,
                     round(sum(r["score"] for r in results) / total, 1) if total else 0,
                     round(sum(r["latency_ms"] for r in results) / total, 1) if total else 0,
                     avg_ttft,
                     sum(r["input_tokens"] + r["output_tokens"] for r in results),
                     sum(r["llm_calls"] for r in results), sum(1 for r in results if r["react_used"]),
                     sum(1 for r in results if r.get("llm_escalated")), json.dumps(report, ensure_ascii=False), run_id])
    except Exception as exc:
        try:
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("UPDATE test_run SET status='error',finished_at=now() WHERE id=%s", [run_id])
        except Exception:
            pass
