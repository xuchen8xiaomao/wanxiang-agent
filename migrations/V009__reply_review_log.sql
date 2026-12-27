-- 自动质检全量审计：每条回复的后台 LLM 质检都记录（通过/不通过都记），
-- 用于统计质检通过率，并把质检这几次 LLM 调用的模型与 token 也纳入成本核算。
CREATE TABLE IF NOT EXISTS reply_review_log (
    id                          bigserial PRIMARY KEY,
    project_code                text        NOT NULL,
    assistant_message_id        bigint      NOT NULL REFERENCES message(id) ON DELETE CASCADE,
    question                    text        NOT NULL DEFAULT '',
    answer                      text        NOT NULL DEFAULT '',
    route                       text,
    intent_code                 text,
    passed                      boolean     NOT NULL,
    score                       integer     NOT NULL DEFAULT 0,
    reason                      text        NOT NULL DEFAULT '',
    issues                      jsonb       NOT NULL DEFAULT '[]'::jsonb,
    suggestion                  text        NOT NULL DEFAULT '',
    model                       text        NOT NULL DEFAULT '',
    input_tokens                integer     NOT NULL DEFAULT 0,
    output_tokens               integer     NOT NULL DEFAULT 0,
    cached_input_tokens         integer     NOT NULL DEFAULT 0,
    usage_source                text        NOT NULL DEFAULT '',
    created_at                  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_review_log_time ON reply_review_log (project_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_review_log_msg ON reply_review_log (assistant_message_id);
