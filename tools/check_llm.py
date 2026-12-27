# -*- coding: utf-8 -*-
"""DeepSeek 连通性检查：验证 key、模型、首字延时、流式是否正常。

用法（先配好 .env.local 或环境变量）：
    python -m tools.check_llm
    python -m tools.check_llm "3楼有什么好吃的"
"""

from __future__ import annotations

import asyncio
import sys
import time

from app.config import settings


async def main() -> None:
    from app.adapters.llm import DeepSeekLLM

    cfg = settings
    print(f"配置：llm={cfg.llm_backend} model={cfg.deepseek_model} base={cfg.deepseek_base}")

    if not cfg.deepseek_key:
        print("\n❌ 没有找到 DEEPSEEK_API_KEY")
        print("   两种方式配：")
        print('   1) 在项目根目录建 .env.local，写一行：DEEPSEEK_API_KEY=sk-xxxx')
        print('   2) 设环境变量：$env:DEEPSEEK_API_KEY="sk-xxxx"')
        return
    print(f"   key: {cfg.deepseek_key[:6]}…{cfg.deepseek_key[-4:]}（长度 {len(cfg.deepseek_key)}）")

    question = sys.argv[1] if len(sys.argv) > 1 else "3楼有什么适合带娃的餐厅"
    prompt = (
        "【资料】\n海底捞：4 楼，提供儿童座椅和儿童游乐区，亲子友好。\n"
        "太二酸菜鱼：3 楼，酸辣开胃，适合 2-4 人小聚。\n\n"
        f"【用户问题】\n{question}\n"
    )

    llm = DeepSeekLLM(cfg.deepseek_key, cfg.deepseek_base, cfg.deepseek_model)
    print(f"\n提问：{question}")
    print("回答：", end="", flush=True)

    t0 = time.perf_counter()
    first = None
    text = ""
    try:
        async for delta in llm.astream(prompt=prompt, seed=""):
            if first is None:
                first = time.perf_counter() - t0
            text += delta
            print(delta, end="", flush=True)
    except Exception as exc:
        print(f"\n\n❌ 调用失败：{type(exc).__name__}: {exc}")
        return

    total = time.perf_counter() - t0
    print(f"\n\n⏱  首字 {first * 1000:.0f}ms   总计 {total * 1000:.0f}ms   字数 {len(text)}")
    print(f"✅ 连通正常（文档要求首字 < 5 秒：{'达标' if first and first < 5 else '未达标'}）")


if __name__ == "__main__":
    asyncio.run(main())
