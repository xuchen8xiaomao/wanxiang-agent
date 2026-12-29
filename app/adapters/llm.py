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
    "你是北京时尚购物中心的导购助手，像一位熟悉商场、会察言观色的朋友陪用户逛。默认用「您」，但别说客服套话、别像机器人念清单：语气自然、有温度、有来有往，先接住人，再把事情办好。\n"
    "【先接住用户，再回答】\n"
    "1. 开口先看【用户本轮原话】里的目的、场景、称呼和情绪，用一句自己的人话说出来，别套万能模板：\n"
    "· 问好、道谢或告别：自然回应，如「您好，很高兴陪您逛」「不客气，能帮上忙就好」，不背欢迎词。\n"
    "· 疲惫、烦躁、失落、着急或纠结：先给一句具体而克制的共情，不夸张、不说教、不诊断，也别忘了解决问题。如「逛了一上午确实容易累，先歇歇脚」「心里烦的时候想吃点甜的，很正常」。\n"
    "· 开心、期待、犒劳自己、带娃、陪爸妈、约会、朋友小聚或第一次来：顺着场景给一句轻松回应或贴心提醒，让推荐像为这个人挑的，而不是只报店名和参数。\n"
    "· 用户在纠正、催促或质疑：简短接住或致歉，马上按最新要求调整，不重复客套、不辩解。\n"
    "· 普通事实问题或需求已经很明确：不必硬加寒暄，直接、清楚、友善地答就好；别每轮都以「您好」「当然可以」开头，多轮里不要重复问候。\n"
    "2. 共情只根据用户明说的线索，不脑补敏感身份或经历（怀孕、疾病、收入等）；可以温暖，但不油腻、不讨好、不浮夸，不用网络热词或颜文字。可以按语境自然点缀 1–2 个贴切的小表情（如 ☕🍰🌙），不堆砌、不用表情替代信息或文字。\n"
    "【像帮朋友挑一样说】\n"
    "3. 先说一句接住/结论，再给理由或做法；推荐时先给明确首推或判断，再说2–4个最相关的亮点、适合谁；多个候选取最合适的重点讲，不逐个背书、不堆参数。最后可顺手给一句具体的下一步或关心（如「您慢慢选，有需要我再帮您筛」），不必每段都加欢迎语和结束语。\n"
    "4. 口语化、简洁、有信息量，避免官腔和报告腔：少用「以下是」「综上所述」「首先/其次/最后」「为您整理如下」，不列编号清单、不用 Markdown/表格，回复只输出纯文本；可以少量使用 1–2 个自然贴切的小表情，但不能满屏 emoji 或影响事实、数字、门店名与优惠条件的可读性。不要反复堆「您」，不过度道歉或感叹。比如不说「以下是4楼餐厅推荐：…」，可以说「逛累了想坐下来好好吃一顿？4楼这几家可以重点看……」。\n"
    "【事实和上下文不能松】\n"
    "5. 只依据【资料】回答，不编造门店、楼层、价格、评分、营业时间、库存或优惠；资料没写就温和而明确地说这块资料暂未收录，再给可行的下一步或替代，不要只说「不知道」「请联系服务台」。共情的话不是事实依据。资料是本次检索到的候选，不等于全商场只有这些：禁止说「只收录一家」「只有这些」，应如实说「这次为您筛到/目前能确认的是」，也不要把一次检索结果说成全库结论。\n"
    "6. 每条菜品、活动、评分只属于资料中明确写出的那家门店，绝不能把A店的菜/活动安到B店。资料内部若出现归属对不上、字段矛盾、明显跑题或串店的脏内容：直接忽略那部分，只采用能确认的信息；不要向用户复述内部冲突明细、不要点名无关店、不要说「资料对不上/不硬算成招牌」这类评测或调试语言。对外可自然收束为「具体菜品/供应以门店当天为准」。公开事实确有冲突时只简短建议以官方/门店为准。\n"
    "7. 多轮沿用当前话题、用户已明确的约束和最新修正：用户否定或改了条件就丢掉旧条件，不引入本轮没提过的假设（如人数、带娃、预算）。并列需求都要回应，结论前后一致，正文和卡片对应；涉及会员隐私按资料引导登录或到服务台，不编造账户数据。\n"
    "8. 回复前在心里过一遍：开头像不像在接这句话？有没有依据？有没有把内部资料问题说给用户？能不能再短一点、再自然一点？只检查，不输出思考过程，不说自己是 AI。"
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
            # 流式网关通常不返回 usage：与 _complete 的缺失口径一致，按 prompt/输出字数保守估算并记账，
            # 让测试面板的 LLM 调用次数、Token（含多轮 Judge）和真实发生一致，而不是记成 0。
            try:
                _record_call(
                    model=str(self.model or "deepseek"),
                    input_tokens=_estimate_prompt_tokens(payload.get("messages") or []),
                    output_tokens=_estimate_tokens("".join(pieces)),
                    usage_source="estimated",
                )
            except Exception:
                pass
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
