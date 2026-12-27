-- 意图未命中日志：意图体系迭代的输入。
-- 每周看一次分布，就知道该补哪类意图、哪类说法。
CREATE TABLE IF NOT EXISTS intent_miss_log (
    id               bigserial PRIMARY KEY,
    question         text        NOT NULL,
    top_intent       text,
    top_score        numeric(5,3),
    miss_type        text        NOT NULL,   -- out_of_domain / guard_abuse / guard_privacy ...
    action           text        NOT NULL,   -- chitchat / refuse / continue
    conversation_id  text,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_miss_log_created ON intent_miss_log (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_miss_log_type    ON intent_miss_log (miss_type);

COMMENT ON TABLE  intent_miss_log IS '意图未命中日志，用于迭代意图与话术';
COMMENT ON COLUMN intent_miss_log.miss_type IS '未命中类型：out_of_domain 或 guard_<类别>';
COMMENT ON COLUMN intent_miss_log.action    IS '当时的处理动作：闲聊收尾 / 违规提醒 / 继续检索';
