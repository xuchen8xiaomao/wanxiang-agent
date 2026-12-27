# -*- coding: utf-8 -*-
"""节点测试面板：意图识别节点 + 大模型生成节点。"""

from __future__ import annotations

import io
import time

from fastapi import APIRouter, File, HTTPException, UploadFile
from openpyxl import load_workbook
from pydantic import BaseModel

from app.config import settings
from app.core.intent import analyze, expected_codes

router = APIRouter()

MAX_ROWS = 1000


class LlmIn(BaseModel):
    questions: list[str]
    mode: str = "context"      # context：带检索资料；direct：不给资料
    max_tokens: int = 1200


@router.post("/api/node/llm")
async def run_llm_node(body: LlmIn):
    """大模型节点：逐条生成回答，记录耗时/字数/是否降级/输出校验结果。"""
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")

    from app.adapters.embed import build_embedder
    from app.adapters.embed_cache import wrap
    from app.adapters.llm import build_llm
    from app.core import generation, retrieval
    from app.core.nlu import Ctx, extract_slots
    from app.core.turn_context import TurnContext
    from app.core.intent import recognize
    from app.data.store import build_store
    from app.router import guard

    embedder = wrap(build_embedder(settings))
    store = build_store(settings, embedder)
    # 节点调试对每个问题都新建请求级上下文，重排临时结果不会跨问题/跨请求污染
    llm = build_llm(settings)

    rows = []
    for q in body.questions[:50]:
        ctx = TurnContext(cfg=settings, store=store, embedder=embedder, mall=store.mall_info())
        t0 = time.perf_counter()
        ttft_ms = None                      # 首 token：第一个 delta 到达时间
        d = recognize(q, embedder, settings.intent_threshold)
        slots = extract_slots(q)
        fused, notes, _kw, _best = retrieval.search(
            ctx, q, d.primary.intent, d.primary.route, slots, embedder.encode([q])[0],
            settings.recall_k,
        )

        if body.mode == "context":
            snippets = [c.text for c, _ in fused[:3]]
            context = "\n".join(snippets)
        else:
            snippets, context = [], ""

        prompt = generation.build_prompt(q, context)
        pieces, err = [], ""
        try:
            async for kind, payload in generation.stream(
                llm, prompt, seed="", history=None, max_tokens=body.max_tokens
            ):
                if kind == "delta":
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000)
                    pieces.append(payload)
                else:
                    err = payload
        except Exception as exc:            # 兜底：不让面板整体失败
            err = type(exc).__name__

        answer = "".join(pieces)
        rows.append({
            "question": q,
            "intent": d.primary.intent,
            "route": d.primary.route,
            "context_chunks": len(snippets),
            "answer": answer,
            "chars": len(answer),
            "ms": round((time.perf_counter() - t0) * 1000),
            "ttft_ms": ttft_ms,
            "degraded": bool(err) or not answer,
            "error": err,
            "guard": guard.check_output(answer) or "",
        })

    total = len(rows)
    ttft_vals = [r["ttft_ms"] for r in rows if r["ttft_ms"] is not None]
    return {
        "total": total,
        "mode": body.mode,
        "avg_ms": round(sum(r["ms"] for r in rows) / total) if total else 0,
        "p95_ms": sorted(r["ms"] for r in rows)[int(total * 0.95) - 1] if total else 0,
        "avg_ttft_ms": round(sum(ttft_vals) / len(ttft_vals)) if ttft_vals else 0,
        "degraded": sum(1 for r in rows if r["degraded"]),
        "guarded": sum(1 for r in rows if r["guard"]),
        "avg_chars": round(sum(r["chars"] for r in rows) / total) if total else 0,
        "rows": rows,
    }


@router.post("/api/node/intent")
async def run_intent_eval(file: UploadFile = File(...)):
    if settings.mode != "prod":
        raise HTTPException(400, "当前是 demo 模式")

    raw = await file.read()
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        raise HTTPException(400, f"无法解析 Excel：{exc}")

    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise HTTPException(400, "文件是空的")

    header = [str(c).strip() if c is not None else "" for c in rows[0]]

    def col(name: str, default: str = "") -> int:
        return header.index(name) if name in header else -1

    i_q, i_main = col("问题"), col("主意图")
    i_all, i_multi = col("涉及意图"), col("是否复合")
    if i_q < 0:
        raise HTTPException(400, "找不到「问题」列，请用标准模板")

    from app.adapters.embed import build_embedder
    from app.adapters.embed_cache import wrap

    # 带向量缓存：同一段问题第二次跑几乎零成本
    embedder = wrap(build_embedder(settings))

    cases = []
    for r in rows[1:]:
        if i_q >= 0 and (r[i_q] is None or str(r[i_q]).strip() == ""):
            continue
        q = str(r[i_q]).strip()
        main = str(r[i_main]).strip() if i_main >= 0 and r[i_main] else ""
        allc = str(r[i_all]).strip() if i_all >= 0 and r[i_all] else ""
        multi = (str(r[i_multi]).strip() == "是") if i_multi >= 0 and r[i_multi] else False
        cases.append({"q": q, "main": main, "all": allc, "multi": multi})
        if len(cases) >= MAX_ROWS:
            break

    # 先把所有问题一次性过一遍编码（走缓存）；未命中的会被批量送出
    try:
        embedder.encode([c["q"] for c in cases])
    except Exception:
        pass

    results = []
    n_single_ok = n_single = 0
    n_multi_ok = n_multi = 0
    for c in cases:
        preds = analyze(c["q"], embedder)
        pred_codes = [p["intent"] for p in preds]
        exp = expected_codes(c["all"], c["main"])
        # 多标签覆盖：期望的意图是否全部被预测到
        covered = [e for e in exp if e in pred_codes]
        if c["multi"]:
            n_multi += 1
            ok = len(covered) == len(exp) and len(exp) > 0
            n_multi_ok += ok
            correct = ok
        else:
            n_single += 1
            ok = bool(pred_codes) and pred_codes[0] == (exp[0] if exp else None)
            n_single_ok += ok
            correct = ok
        results.append({
            "q": c["q"],
            "expected": exp,
            "predicted": preds,
            "correct": correct,
            "multi": c["multi"],
            "missed": [e for e in exp if e not in pred_codes],
            "extra": [p for p in pred_codes if p not in exp],
        })

    total = len(results)
    ok_all = sum(1 for r in results if r["correct"])
    bad = [r for r in results if not r["correct"]]

    return {
        "total": total,
        "correct": ok_all,
        "accuracy": round(ok_all / total, 4) if total else 0,
        "single": {"total": n_single, "correct": n_single_ok,
                   "accuracy": round(n_single_ok / n_single, 4) if n_single else 0},
        "multi": {"total": n_multi, "correct": n_multi_ok,
                  "accuracy": round(n_multi_ok / n_multi, 4) if n_multi else 0},
        "badcases": bad[:60],
        "badcase_total": len(bad),
        "samples": results[:20],
        "intent_labels": {
            "find_dining": "找餐厅", "find_store": "找店铺", "find_facility": "找设施",
            "parking_rule": "停车规则", "parking_fee": "停车缴费",
            "mall_info": "商场信息", "member_info": "会员规则",
        },
    }
