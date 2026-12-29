# -*- coding: utf-8 -*-
"""配置：全部从环境变量读，demo 模式开箱即用。"""

import os
from pathlib import Path

# 从项目根目录的 .env.local 读配置（不覆盖已有的环境变量）。
# 这样 API Key 不用写进代码、也不用每开一个终端就设一次。
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env.local"


def _load_local_env() -> None:
    if not _ENV_FILE.exists():
        return
    for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_local_env()


class Settings:
    """运行配置。

    demo 模式：hash 向量 + 模板回答 + 内存存储，不需要任何外部服务。
    prod 模式：bge-m3（TEI 或本地）+ DeepSeek + PostgreSQL。
    """

    def __init__(self) -> None:
        self.mode = os.getenv("WX_MODE", "demo")                      # demo | prod
        self.project_code = os.getenv("WX_PROJECT", "mh_sy")

        # 向量
        self.embed_backend = os.getenv("WX_EMBED", "hash")            # hash | tei | local
        self.embed_dim = int(os.getenv("WX_EMBED_DIM", "1024"))
        self.embed_model = os.getenv("WX_EMBED_MODEL", "bge-m3")
        self.tei_url = os.getenv("WX_TEI_URL", "http://127.0.0.1:8080").rstrip("/")
        # 云 embedding（OpenAI 兼容，如 SiliconFlow）：tei backend 复用此接口，
        # 把 WX_TEI_URL 指向云地址并填 WX_EMBED_API_KEY 即可，不必自建 TEI。
        self.embed_api_key = os.getenv("WX_EMBED_API_KEY", "")

        # 存储
        self.pg_dsn = os.getenv(
            "WX_PG_DSN", "postgresql://postgres:dev@127.0.0.1:5432/wanxiang"
        )

        # 生成
        self.llm_backend = os.getenv("WX_LLM", "template")            # template | deepseek
        self.deepseek_key = os.getenv("DEEPSEEK_API_KEY", "")
        self.deepseek_base = os.getenv(
            "DEEPSEEK_BASE", "https://api.deepseek.com"
        ).rstrip("/")
        self.deepseek_model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

        # 系统身份闸门：本机运行默认注入「本机管理员」，不再使用用户名/口令。
        # 非本机请求默认拒绝；以后接统一登录时在 auth.resolve_identity 扩展。
        self.local_admin = os.getenv("WX_LOCAL_ADMIN", "1").strip().lower() not in (
            "0", "false", "no", "off",
        )
        # 线上部署访问口令：非本机管理员用它登录（空 = 无法登录后台）。
        self.access_token = os.getenv("WX_ACCESS_TOKEN", "").strip()
        # 公网访问模式（整站当前为演示环境，默认 full）：
        #   full（默认，也可写 1/true/demo）—— 整站免密演示：未登录访客获得「公开演示管理员」身份，
        #        C 端、管理后台、运营看板、知识库/测试面板与全部演示 API 均可直接访问；
        #   c_end（或 c-end/guest/limited）—— 仅 C 端免密：未登录只能访问 C 端白名单，后台仍要口令；
        #   0/false/no/off/closed —— 全站口令门禁，未登录访问任何页面/API 都跳登录或 401。
        raw_public = os.getenv("WX_PUBLIC_EXPERIENCE", "full").strip().lower()
        if raw_public in ("0", "false", "no", "off", "closed"):
            self.public_experience_scope = "closed"
        elif raw_public in ("c_end", "c-end", "guest", "limited"):
            self.public_experience_scope = "c_end"
        else:
            self.public_experience_scope = "full"
        self.public_experience = self.public_experience_scope != "closed"

        # 阈值
        # 这两个数取决于 embedding 模型的分数量纲，换模型必须重新标定。
        # hash 占位向量分布很低，所以默认值分开给；生产用 bge-m3 时按 WX_REL_TH 覆盖。
        # 意图语义阈值。换成 bge-m3 后重新标定：
        # 域内问法 0.66~0.75，域外 0.54~0.63，取 0.66 作分界。
        # 注意：这是在十余条自造样本上拍的，正式应拿标注集重新校准。
        # 生产语义主意图接受阈值。300 条测评集低阈值实验显示：单纯降到 0.62 会误吸
        # “讲笑话/心情不好”等域外问法；需配合域外门禁或 LLM 仲裁后再调整。
        self.intent_threshold = float(os.getenv("WX_INTENT_TH", "0.72"))
        self.intent_tau_accept = float(os.getenv("WX_INTENT_TAU", "0.62"))
        rel = os.getenv("WX_REL_TH")
        # bge-m3 的分数量纲：相关 ≈0.6-0.8，无关 ≈0.35-0.45，实测 0.50 最优
        self.relevance_threshold = float(rel) if rel else (
            0.18 if self.embed_backend == "hash" else 0.50
        )
        self.recall_k = int(os.getenv("WX_RECALL_K", "20"))
        # ReAct 试点：仅复杂/模糊的找店找餐厅链路进入，可随时用环境变量开启（默认关闭以提速；
        # 开启后这类请求会走多步 LLM 调用，实测 13~20s）
        self.react_enabled = os.getenv("WX_REACT_ENABLED", "0").strip().lower() not in ("0", "false", "no", "off")
        self.react_max_tools = max(1, min(int(os.getenv("WX_REACT_MAX_TOOLS", "4")), 6))
        # 规划上下文会随 Observation 累积，试点默认给足到能完成 3–4 步的预算（仍为硬上限）
        self.react_max_tokens = max(800, int(os.getenv("WX_REACT_MAX_TOKENS", "20000")))
        # 两段式意图识别：一级规则+bge-m3 低置信时，第二级交 LLM 复核；域外仍交回安全/闲聊兜底
        self.llm_intent_fallback = os.getenv("WX_INTENT_LLM", "1").strip().lower() not in ("0", "false", "no", "off")

    def describe(self) -> str:
        return (
            f"mode={self.mode} embed={self.embed_backend} "
            f"llm={self.llm_backend} store={'pg' if self.mode == 'prod' else 'memory'}"
        )


settings = Settings()
