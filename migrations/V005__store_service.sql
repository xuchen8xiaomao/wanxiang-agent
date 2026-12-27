-- 门店级服务开关 + 对话工单
-- 目的：不可用技能不再是"一刀切不可用"，而是按门店判断能否在线办理。

CREATE TABLE IF NOT EXISTS store_service (
    id          bigserial PRIMARY KEY,
    store_code  text        NOT NULL,
    service     text        NOT NULL,   -- reserve / invoice / navigate
    enabled     boolean     NOT NULL DEFAULT false,
    channel     text,                    -- 办理入口：app / phone / on_site
    note        text,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (store_code, service)
);

CREATE INDEX IF NOT EXISTS idx_store_service ON store_service (service, enabled);

COMMENT ON TABLE  store_service IS '门店级服务能力开关：某家店是否支持在线预约/开票/导航';
COMMENT ON COLUMN store_service.service IS '服务类型：reserve 预约 / invoice 开票 / navigate 导航';
COMMENT ON COLUMN store_service.channel IS '办理渠道：app 线上 / phone 电话 / on_site 到店';


-- 对话里提交的表单，落成一条工单
CREATE TABLE IF NOT EXISTS service_request (
    id           bigserial PRIMARY KEY,
    conversation_id text,
    service      text        NOT NULL,
    store_code   text,
    store_name   text,
    payload      jsonb       NOT NULL DEFAULT '{}'::jsonb,
    status       text        NOT NULL DEFAULT 'submitted',  -- submitted / failed
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_service_request_time ON service_request (created_at DESC);

COMMENT ON TABLE service_request IS '对话内表单提交产生的服务工单';
