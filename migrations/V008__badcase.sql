-- Badcase 复盘库：用户点踩 + 后台 LLM 自动质检不通过的回复，统一进入同一个面板。
-- 同一助手消息只有一条 badcase 记录；用户反馈与自动质检结果合并更新（from_user / from_judge）。

CREATE TABLE IF NOT EXISTS badcase (
    id                          bigserial PRIMARY KEY,
    project_code                text        NOT NULL,
    conversation_id             uuid        NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
    assistant_message_id        bigint      NOT NULL UNIQUE REFERENCES message(id) ON DELETE CASCADE,
    question                    text        NOT NULL DEFAULT '',
    answer                      text        NOT NULL DEFAULT '',
    route                       text,
    intent_code                 text,
    from_user                   boolean     NOT NULL DEFAULT false,   -- 用户点踩
    from_judge                  boolean     NOT NULL DEFAULT false,   -- 自动质检不通过
    user_feedback               smallint    NOT NULL DEFAULT 0,      -- 1 赞 / -1 踩 / 0 无
    judge_passed                boolean,
    judge_score                 integer,
    judge_reason                text,
    judge_issues                jsonb       NOT NULL DEFAULT '[]'::jsonb,
    judge_suggestion            text,
    judge_model                 text,
    judge_input_tokens          integer     NOT NULL DEFAULT 0,
    judge_output_tokens         integer     NOT NULL DEFAULT 0,
    judge_cached_input_tokens   integer     NOT NULL DEFAULT 0,
    judge_usage_source          text,
    status                      text        NOT NULL DEFAULT 'open', -- open 待处理 / closed 已处理
    created_at                  timestamptz NOT NULL DEFAULT now(),
    updated_at                  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_badcase_status ON badcase (project_code, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_badcase_conv ON badcase (project_code, conversation_id);
