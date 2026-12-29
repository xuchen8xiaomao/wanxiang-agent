-- P0 增长底座：全链路行为事件 + 首访激活记录。
-- 事件只存行为/结果元数据，不复制原始聊天正文与敏感车牌；会话标识保留前端传入的 conversation_id。
CREATE TABLE IF NOT EXISTS growth_event (
    id               bigserial PRIMARY KEY,
    project_code     text NOT NULL,
    event_name       text NOT NULL,
    visitor_id       text NOT NULL DEFAULT '',
    conversation_id  text NOT NULL DEFAULT '',
    member_id        text,
    message_id       bigint,
    intent_code      text NOT NULL DEFAULT '',
    route            text NOT NULL DEFAULT '',
    entry            text NOT NULL DEFAULT '',
    experiment_group text NOT NULL DEFAULT 'default',
    prompt_version   text NOT NULL DEFAULT '',
    value_num        numeric(14,2),
    metadata         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_growth_event_time ON growth_event(project_code, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_growth_event_name ON growth_event(project_code, event_name, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_growth_event_visitor ON growth_event(project_code, visitor_id, created_at);
CREATE INDEX IF NOT EXISTS idx_growth_event_conv ON growth_event(project_code, conversation_id, id);

-- 每位访客只记一次“首访会话内激活”，用于首访激活率与激活漏斗。
CREATE TABLE IF NOT EXISTS growth_activation (
    project_code      text NOT NULL,
    visitor_id        text NOT NULL,
    conversation_id   text NOT NULL,
    member_id         text,
    first_session_id  text NOT NULL DEFAULT '',
    first_question_at timestamptz,
    first_value_at    timestamptz,
    activated_at      timestamptz NOT NULL DEFAULT now(),
    activated_by      text NOT NULL DEFAULT '',
    entry             text NOT NULL DEFAULT '',
    prompt_version    text NOT NULL DEFAULT '',
    PRIMARY KEY (project_code, visitor_id)
);
CREATE INDEX IF NOT EXISTS idx_growth_activation_time ON growth_activation(project_code, activated_at DESC);

COMMENT ON TABLE growth_event IS '增长埋点事件流：session_start/user_message/assistant_reply/card_impression/card_click/action_click/form_*/feedback_* 等；只存元数据不存正文';
COMMENT ON TABLE growth_activation IS '首访激活：首次会话内先获得有效回答，之后发生价值动作（卡片/按钮/表单开始/表单成功/绑牌）或第二个有意义的追问；每位访客仅一行';
COMMENT ON COLUMN growth_activation.activated_by IS '触发激活的事件：card_click/action_click/form_start/form_submit_success/bind_plate_success/followup';
