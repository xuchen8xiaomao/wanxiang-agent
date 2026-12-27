# -*- coding: utf-8 -*-
"""生成层适配。

  template —— demo 模式：直接吐模板文本，模拟流式，不联网不花钱
  deepseek —— 真实调用 OpenAI 兼容网关（本项目用爱笔 AIGW）

设计要点：
  1. 流式优先（首字快），但实测该网关的流式偶发「空流」或「提前截断」，
     所以流式结束后会检查 finish_reason / 累计长度，必要时用非流式补齐。
  2. prompt 顺序固定：system 固定不变、历史在前、当前问题在后，
     这样前缀稳定，能命中 DeepSeek 的上下文缓存（按约 1/10 计费）。
  3. 失败不让用户卡住：抛错后由 pipeline 回退到模板文本。
"""

from __future__ import annotations

import asyncio
import json
import math
from contextlib import contextmanager
from contextvars import ContextVar

# 当前异步上下文里的 LLM 调用账本：capture_llm() 进入后，每次成功调用记录
# 模型名、输入/输出 token。用 ContextVar 保证并发请求/测试流程互不串账。
_ACTIVE_CALLS: ContextVar[list[dict] | None] = ContextVar("llm_calls", default=None)


def _estimate_tokens(text: str) -> int:
    """网关没返回 usage 时的保守估算：中文≈1 token/字，其余≈4 字符/token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff")
    rest = len(text) - cjk
    return cjk + (math.ceil(rest / 4) if rest > 0 else 0)


def _estimate_prompt_tokens(messages: list[dict]) -> int:
    total = 2
    for m in messages or []:
        total += 4 + _estimate_tokens(str(m.get("content") or ""))
    return total


def _record_call(*, model: str, input_tokens: int, output_tokens: int,
                 usage_source: str = "api", cached_input_tokens: int = 0) -> None:
    calls = _ACTIVE_CALLS.get()
    if calls is None:
        return
    inp = max(0, int(input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    calls.append({
        "model": model or "",
        "input_tokens": inp,
        "output_tokens": out,
        "total_tokens": inp + out,
        "cached_input_tokens": max(0, int(cached_input_tokens or 0)),
        "usage_source": usage_source,
    })


@contextmanager
def capture_llm():
    """捕获 with 块内（含 await 链）发生的全部 LLM 调用，产出可变 calls 列表。"""
    calls: list[dict] = []
    token = _ACTIVE_CALLS.set(calls)
    try:
        yield calls
    finally:
        _ACTIVE_CALLS.reset(token)


def empty_llm_meta() -> dict:
    return {
        "called": False, "model": None, "models": [],
        "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
        "cached_input_tokens": 0, "calls": 0,
        "usage_source": "none", "estimated": False,
    }


def summarize_calls(calls: list[dict] | None) -> dict:
    """把一步内的多次模型调用汇总成前端/测试报告使用的 llm 元数据。"""
    rows = list(calls or [])
    if not rows:
        return empty_llm_meta()
    models: list[str] = []
    for r in rows:
        m = str(r.get("model") or "")
        if m and m not in models:
            models.append(m)
    sources = {str(r.get("usage_source") or "") for r in rows}
    if sources == {"api"}:
        usage_source, estimated = "api", False
    elif sources == {"estimated"}:
        usage_source, estimated = "estimated", True
    else:
        usage_source, estimated = "mixed", True
    return {
        "called": True,
        "model": models[0] if len(models) == 1 else "、".join(models),
        "models": models,
        "input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
        "output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
        "total_tokens": sum(int(r.get("total_tokens") or 0) for r in rows),
        "cached_input_tokens": sum(int(r.get("cached_input_tokens") or 0) for r in rows),
        "calls": len(rows),
        "usage_source": usage_source,
        "estimated": estimated,
    }


def merge_llm_meta(metas: list[dict | None]) -> dict:
    """合并多个步骤的 llm 元数据（用于 done 事件的总账）。"""
    rows = []
    for m in metas or []:
        if m and m.get("called"):
            rows.append({
                "model": m.get("model") or "",
                "input_tokens": int(m.get("input_tokens") or 0),
                "output_tokens": int(m.get("output_tokens") or 0),
                "total_tokens": int(m.get("total_tokens") or 0),
                "cached_input_tokens": int(m.get("cached_input_tokens") or 0),
                "usage_source": "api" if not m.get("estimated") else "estimated",
            })
    return summarize_calls(rows)


SYSTEM_PROMPT = (
    "你是北京时尚购物中心商场的导购助手。\n"
    "规则：\n"
    "1. 只依据【资料】回答，资料里没有的信息不要编造；查不到就说没查到，并建议拨打服务台。\n"
    "2. 口语化、简短，一般不超过 60 字；不要把资料原句整段复述。\n"
    "3. 用户问门店、设施、活动时，先给结论再给一句理由。\n"
    "4. 涉及会员隐私（积分、订单、停车费）时，引导用户登录或到服务台处理，不要索要敏感信息。\n"
    "5. 输出纯文本，不要使用 Markdown 标记（如 **加粗**、## 标题、列表符号）。"
)


class TemplateLLM:
    name = "template"

    async def astream(
        self,
        prompt: str,
        seed: str,
        history: list[dict] | None = None,
        system: str | None = None,
        max_tokens: int = 1200,
    ):
        buf = ""
        for ch in seed:
            buf += ch
            if len(buf) >= 4:
                yield buf
                buf = ""
                await asyncio.sleep(0.015)
        if buf:
            yield buf


class DeepSeekLLM:
    name = "deepseek"

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str = "deepseek-chat",
        system: str = "",
        timeout: float = 60.0,
    ) -> None:
        import httpx

        if not api_key:
            raise RuntimeError("缺少 DEEPSEEK_API_KEY")
        self._http = httpx.AsyncClient(
            base_url=base_url, timeout=httpx.Timeout(timeout, connect=10.0)
        )
        self._key = api_key
        self.model = model
        self.system = system or SYSTEM_PROMPT

    # ------------------------------------------------------------------
    def _messages(self, prompt, history, system):
        messages = [{"role": "system", "content": system or self.system}]
        for m in history or []:
            if m.get("content"):
                messages.append({"role": m["role"], "content": m["content"]})
        messages.append({"role": "user", "content": prompt})
        return messages

    async def _stream_once(self, payload):
        """产出 (文本片段, finish_reason)。"""
        headers = {"Authorization": f"Bearer {self._key}"}
        finish = None
        async with self._http.stream(
            "POST", "/chat/completions", json=payload, headers=headers
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data: "):
                    continue
                data = line[6:].strip()
                if data == "[DONE]":
                    return
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choice = (obj.get("choices") or [{}])[0]
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
                delta = (choice.get("delta") or {}).get("content")
                if not delta:
                    # 有些网关在 stream 模式下仍返回整段 message.content
                    delta = (choice.get("message") or {}).get("content")
                if delta:
                    yield delta, finish

    async def _complete(self, payload) -> str:
        headers = {"Authorization": f"Bearer {self._key}"}
        body = dict(payload)
        body["stream"] = False
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = await self._http.post(
                    "/chat/completions", json=body, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                content = ((data.get("choices") or [{}])[0]
                           .get("message") or {}).get("content") or ""
                # 计费口径：优先使用网关返回的真实 usage；缺失时才估算并标记来源
                usage = data.get("usage") or {}
                pt = usage.get("prompt_tokens", usage.get("input_tokens"))
                ct = usage.get("completion_tokens", usage.get("output_tokens"))
                details = usage.get("prompt_tokens_details") or {}
                cached = (details.get("cached_tokens")
                          or usage.get("prompt_cache_hit_tokens")
                          or usage.get("cached_tokens") or 0)
                if pt is None or ct is None:
                    if pt is None:
                        pt = _estimate_prompt_tokens(body.get("messages") or [])
                    if ct is None:
                        ct = _estimate_tokens(content)
                    source = "estimated"
                else:
                    source = "api"
                _record_call(
                    model=str(data.get("model") or body.get("model") or self.model),
                    input_tokens=pt, output_tokens=ct,
                    usage_source=source,
                    cached_input_tokens=(cached if source == "api" else 0),
                )
                return content
            except Exception as exc:      # 网络抖动/网关 5xx：重试一次
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.4)
                    continue
        raise last_exc  # type: ignore[misc]

    # ------------------------------------------------------------------
    async def astream(
        self,
        prompt: str,
        seed: str,
        history: list[dict] | None = None,
        system: str | None = None,
        max_tokens: int = 1200,
    ):
        """流式优先：边收边吐（首字快）；空流/异常时回退非流式一次性补齐。

        为什么仍保留非流式兜底：该网关流式偶发「空流」或「提前截断」，
        且 finish_reason 可能返回 None。空流（完全没收到内容）时改用
        非流式重拿一次，保证内容完整；已收到内容则按流式结果返回。
        """
        payload = {
            "model": self.model,
            "messages": self._messages(prompt, history, system),
            "stream": True,
            "temperature": 0.3,
            "max_tokens": max_tokens,
        }
        pieces: list[str] = []
        try:
            async for delta, _finish in self._stream_once(payload):
                pieces.append(delta)
                yield delta                # 边收边吐：首 token 快
        except Exception:
            pieces = []

        if "".join(pieces).strip():
            return                          # 流式有内容，直接结束

        # 空流兜底：非流式一次性拿完整答案，再按 8 字分片推
        payload["stream"] = False
        full = await self._complete(payload)
        if not full:
            return
        for i in range(0, len(full), 8):
            yield full[i:i + 8]


def build_llm(cfg):
    if cfg.llm_backend == "deepseek":
        return DeepSeekLLM(
            cfg.deepseek_key,
            cfg.deepseek_base,
            cfg.deepseek_model,
        )
    return TemplateLLM()
