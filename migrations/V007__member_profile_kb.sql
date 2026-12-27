-- 用户画像知识库：会话结束后基于对话总结、提炼并增量合并的长期画像。
-- member_profile          每位会员当前生效的画像（下一次进入对话时注入提示词）
-- member_profile_update   每次会话结束产生的更新记录（幂等键：conversation_id，可追溯）

CREATE TABLE IF NOT EXISTS member_profile (
    project_code          text        NOT NULL,
    member_id             text        NOT NULL REFERENCES member(id) ON DELETE CASCADE,
    summary               text        NOT NULL DEFAULT '',
    preferences           jsonb       NOT NULL DEFAULT '[]'::jsonb,  -- 路线可用的偏好标签（亲子/美妆/…）
    interests             jsonb       NOT NULL DEFAULT '[]'::jsonb,  -- 更细的兴趣点
    preferred_brands      jsonb       NOT NULL DEFAULT '[]'::jsonb,  -- 用户明确提到的偏好品牌
    needs                 jsonb       NOT NULL DEFAULT '[]'::jsonb,  -- 稳定的需求/场景
    service_hints         jsonb       NOT NULL DEFAULT '[]'::jsonb,  -- 给下一次对话的服务建议
    source_conversations  integer     NOT NULL DEFAULT 0,            -- 已沉淀的会话数
    last_conversation_id  uuid,
    model                 text        NOT NULL DEFAULT '',           -- 最近一次提炼模型/来源
    version               integer     NOT NULL DEFAULT 1,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_code, member_id)
);

CREATE TABLE IF NOT EXISTS member_profile_update (
    id                   bigserial PRIMARY KEY,
    project_code         text        NOT NULL,
    member_id            text        NOT NULL REFERENCES member(id) ON DELETE CASCADE,
    conversation_id      uuid        NOT NULL,                       -- 会话内部 uuid（同 conversation.id）
    session_summary      text        NOT NULL DEFAULT '',            -- 本次会话摘要
    turns                integer     NOT NULL DEFAULT 0,             -- 本次会话用户消息轮数
    profile_snapshot     jsonb       NOT NULL DEFAULT '{}'::jsonb,   -- 更新后的画像快照
    model                text        NOT NULL DEFAULT '',
    created_at           timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_code, conversation_id)
);

CREATE INDEX IF NOT EXISTS idx_profile_update_member
    ON member_profile_update (project_code, member_id, created_at DESC);
