# -*- coding: utf-8 -*-
"""回复自动质检（后台 LLM Judge）：每条助手回复生成后异步判断是否很好响应了问题。

- 每条回复（无论规则模板还是 LLM 生成）完成后，后台异步跑一次 LLM 质检，不阻塞用户。
- 质检不通过 → 自动写入 badcase 复盘库（from_judge=true）。
- 用户点踩 → 直接写入 badcase（from_user=true），与自动质检结果合并到同一条记录。
- 质检本身的模型/token 用量也记录在 badcase 中，便于成本核算。
"""

from __future__ import annotations

import asyncio
import json
import re

from app.adapters.llm import capture_llm, summarize_calls
from app.data import badcase_repo
from app.services import prompt_store

_BG_TASKS: set = set()

SYSTEM = (
    "你是商场智能助手的回复质量质检员。请判断助手回复是否很好地响应了用户问题。\n"
    "评审标准：\n"
    "1. 意图与完整性：是否直接回应了用户的全部明确诉求（包括并列/顺带的多个意图和关键限定条件）；"
    "只答一半、答非所问、漏掉主要诉求（例如用户要买羽绒服却只推荐餐厅）是严重问题。\n"
    "2. 相关性与噪声：是否夹带与问题无关的信息、重复啰嗦、自相矛盾。\n"
    "3. 准确性：只评价回复是否基于其给出的资料、逻辑是否自洽、是否有帮助；不需要你联网核实外部事实，"
    "也不要求你重新回答。\n"
    "4. 简短但准确、模板式 FAQ 回答只要完整切题也算通过；不要仅因没有调用大模型或语气朴素而判不通过；"
    "但语气明显生硬、机械、缺少温度（如冷冰冰罗列、只说「没查到」不给出路）时，可在 issues/suggestion 里给出更亲切的话术方向。"
    "开头针对用户情绪/场景的一句自然共情、问候或结尾的简短关心属于有温度的切题表达，只要不喧宾夺主、不编造事实、不重复啰嗦，不算无关噪声，不要因此扣分；也不要奖励浮夸讨好或过度冗长。\n"
    "5. 用户点踩的回复不一定都不通过，请独立判断。\n"
    "6. 如果提供了前文对话：先理解上文主题和用户本轮是在追问/修改什么，再评审本次回复是否承接了上文意图、有没有答偏。"
    "典型反例：上文在推荐餐厅，用户只说「今天没和老公来、带娃来的」这类补充条件，回复却转去讲母婴室/设施或说查不到餐厅，即使字面看起来相关，也属于没有解决用户问题，应判不通过。\n"
    "只输出合法 JSON，不要 Markdown/代码块/额外解释：\n"
    '{"passed": true/false, "score": 0-100 的整数, '
    '"reason": "一句话结论", "issues": ["具体问题点，每条一句话，最多4条"], '
    '"suggestion": "给编写/优化回复的人的具体建议，一句话"}'
)


def _extract_json(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        d = json.loads(s)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    i = s.find("{")
    if i < 0:
        raise ValueError("no json")
    d, _ = json.JSONDecoder().raw_decode(s[i:])
    if not isinstance(d, dict):
        raise ValueError("not object")
    return d


def _clip(s, n):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…"


async def judge_reply(llm, *, question: str, answer: str, route: str = "",
                      intent_code: str = "", cards: list[str] | None = None,
                      rubric: str = "", history: str = "") -> dict:
    """调用 LLM 质检一条回复。返回 {passed,score,reason,issues,suggestion,usage}。
    history：当前轮之前最近 1-2 轮的对话文本（用于识别多轮主题漂移，避免只看最后一句误判通过）。
    rubric 仅用于离线端到端测评：提供期望涉及的意图名称作为评分参考，不传给生产对话。"""
    card_txt = "、".join(str(x) for x in (cards or [])[:12])
    prompt = (
        (f"【前文对话（仅供理解上下文；评审对象是下面这一次的回复）】\n{_clip(history, 1800)}\n\n" if history else "")
        + f"【用户本轮的话】\n{question}\n\n"
        f"【系统识别的主链路/意图（仅供参考，可能识别错）】\nroute={route or '-'} intent={intent_code or '-'}\n\n"
        f"【助手最终回复】\n{_clip(answer, 4500)}\n\n"
        f"【界面同时展示的卡片/结果名称（属于回复的一部分）】\n{card_txt or '（无）'}\n\n"
        + (f"【离线评测参考（不是用户输入，仅用于判断是否覆盖需求）】\n{rubric}\n\n" if rubric else "")
        + "请输出质检 JSON。"
    )
    text = ""
    with capture_llm() as calls:
        try:
            async for delta in llm.astream(prompt=prompt, seed="", system=prompt_store.get_prompt("quality.judge", SYSTEM) or SYSTEM, max_tokens=2600):
                text += delta
        except Exception:
            text = ""
    usage = summarize_calls(calls)
    if not text.strip():
        return {"ok": False, "error": "empty_or_failed", "usage": usage}
    try:
        data = _extract_json(text)
    except Exception:
        return {"ok": False, "error": "invalid_json", "raw": _clip(text, 300), "usage": usage}
    passed = bool(data.get("passed"))
    try:
        score = max(0, min(100, int(float(data.get("score", 0)))))
    except Exception:
        score = 100 if passed else 0
    if score < 60:
        passed = False
    issues = data.get("issues") or []
    if isinstance(issues, str):
        issues = [issues]
    issues = [str(x).strip() for x in issues if str(x).strip()][:6]
    return {
        "ok": True, "passed": passed, "score": score,
        "reason": str(data.get("reason") or "").strip()[:1000],
        "issues": issues, "suggestion": str(data.get("suggestion") or "").strip()[:1000],
        "usage": usage,
    }


async def auto_review(llm, *, conversation_id: str, message_id: int, question: str,
                      answer: str, route: str = "", intent_code: str = "",
                      cards: list[str] | None = None, history: str = "") -> dict | None:
    """后台任务：LLM 质检并写入 badcase。任何异常都不影响主流程。"""
    try:
        result = await judge_reply(llm, question=question, answer=answer,
                                   route=route, intent_code=intent_code, cards=cards,
                                   history=history)
        if not result.get("ok"):
            return result
        usage = result.get("usage") or {}
        recorded = badcase_repo.record_judge(
            int(message_id), passed=result["passed"], score=result["score"],
            reason=result["reason"], issues=result["issues"],
            suggestion=result["suggestion"], model=usage.get("model") or "",
            input_tokens=usage.get("input_tokens") or 0,
            output_tokens=usage.get("output_tokens") or 0,
            cached_input_tokens=usage.get("cached_input_tokens") or 0,
            usage_source=usage.get("usage_source") or "none",
        )
        result["recorded"] = recorded
        return result
    except Exception as exc:  # 后台质检永不向主流程抛异常
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def schedule_review(llm, **kwargs) -> None:
    """从请求处理协程里安排后台质检任务（不等待结果）。"""
    try:
        task = asyncio.create_task(auto_review(llm, **kwargs))
        _BG_TASKS.add(task)
        task.add_done_callback(lambda t: _BG_TASKS.discard(t))
    except Exception:
        pass
