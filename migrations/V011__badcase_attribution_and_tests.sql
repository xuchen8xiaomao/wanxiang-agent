-- Badcase 归因（自动初判，可在复盘面板修改）；测试集与指标记录。
ALTER TABLE badcase ADD COLUMN IF NOT EXISTS attribution text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS prompt_config (
    project_code text NOT NULL,
    prompt_key  text NOT NULL,
    display_name text NOT NULL DEFAULT '',
    content      text NOT NULL DEFAULT '',
    description  text NOT NULL DEFAULT '',
    enabled      boolean NOT NULL DEFAULT true,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_code, prompt_key)
);

CREATE TABLE IF NOT EXISTS prompt_override_log (
    prompt_key text NOT NULL,
    version    integer NOT NULL,
    content    text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (prompt_key, version)
);

CREATE TABLE IF NOT EXISTS test_run (
    id          bigserial PRIMARY KEY,
    project_code text NOT NULL,
    name        text NOT NULL DEFAULT '',
    mode        text NOT NULL DEFAULT 'current',
    status      text NOT NULL DEFAULT 'done',
    total       integer NOT NULL DEFAULT 0,
    passed      integer NOT NULL DEFAULT 0,
    failed      integer NOT NULL DEFAULT 0,
    pass_rate   numeric(6,2) NOT NULL DEFAULT 0,
    avg_score   numeric(6,2) NOT NULL DEFAULT 0,
    avg_ms      numeric(10,1) NOT NULL DEFAULT 0,
    total_tokens integer NOT NULL DEFAULT 0,
    llm_calls   integer NOT NULL DEFAULT 0,
    react_runs  integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE TABLE IF NOT EXISTS test_case_result (
    id          bigserial PRIMARY KEY,
    run_id      bigint NOT NULL REFERENCES test_run(id) ON DELETE CASCADE,
    case_no     integer NOT NULL DEFAULT 0,
    question    text NOT NULL,
    category    text NOT NULL DEFAULT '',
    expected    text NOT NULL DEFAULT '',
    answer      text NOT NULL DEFAULT '',
    cards       jsonb NOT NULL DEFAULT '[]'::jsonb,
    route       text NOT NULL DEFAULT '',
    intent_code text NOT NULL DEFAULT '',
    passed      boolean NOT NULL DEFAULT false,
    score       integer NOT NULL DEFAULT 0,
    checks      jsonb NOT NULL DEFAULT '[]'::jsonb,
    latency_ms  numeric(10,1) NOT NULL DEFAULT 0,
    llm_calls   integer NOT NULL DEFAULT 0,
    input_tokens integer NOT NULL DEFAULT 0,
    output_tokens integer NOT NULL DEFAULT 0,
    react_used  boolean NOT NULL DEFAULT false,
    error       text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_test_run_time ON test_run(project_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_test_case_run ON test_case_result(run_id, case_no);

CREATE TABLE IF NOT EXISTS test_case (
    id          bigserial PRIMARY KEY,
    project_code text NOT NULL,
    category    text NOT NULL DEFAULT '',
    question    text NOT NULL,
    expected    text NOT NULL DEFAULT '',
    must_include jsonb NOT NULL DEFAULT '[]'::jsonb,
    must_not_include jsonb NOT NULL DEFAULT '[]'::jsonb,
    enabled     boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_test_case_cat ON test_case(project_code, category, id);
