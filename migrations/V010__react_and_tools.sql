-- Tool 配置看板（保存对注册工具的展示名称/描述/应用场景/启用的覆盖）+ ReAct 运行审计。
CREATE TABLE IF NOT EXISTS tool_config (
    project_code text        NOT NULL,
    tool_key     text        NOT NULL,
    display_name text,
    description  text,
    scenario     text,
    enabled      boolean     NOT NULL DEFAULT true,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    updated_by   text        NOT NULL DEFAULT 'admin',
    PRIMARY KEY (project_code, tool_key)
);

CREATE TABLE IF NOT EXISTS react_run (
    id              bigserial PRIMARY KEY,
    project_code    text        NOT NULL,
    conversation_id text        NOT NULL DEFAULT '',
    question        text        NOT NULL DEFAULT '',
    intent_code     text        NOT NULL DEFAULT '',
    route           text        NOT NULL DEFAULT '',
    status          text        NOT NULL DEFAULT '', -- finished / clarify / fallback / error
    steps           integer     NOT NULL DEFAULT 0,
    tool_calls      integer     NOT NULL DEFAULT 0,
    llm_calls       integer     NOT NULL DEFAULT 0,
    input_tokens    integer     NOT NULL DEFAULT 0,
    output_tokens   integer     NOT NULL DEFAULT 0,
    cached_input_tokens integer NOT NULL DEFAULT 0,
    latency_ms      numeric(10,1) NOT NULL DEFAULT 0,
    trace           jsonb       NOT NULL DEFAULT '[]'::jsonb,
    answer          text        NOT NULL DEFAULT '',
    error           text        NOT NULL DEFAULT '',
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_react_run_time ON react_run (project_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_react_run_conv ON react_run (project_code, conversation_id);
