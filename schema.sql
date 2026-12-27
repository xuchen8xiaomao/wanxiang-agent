-- 北京时尚购物中心智能体 · 数据库结构（PostgreSQL 16+ / pgvector 0.8+）
-- 用法：psql -h 127.0.0.1 -U postgres -d wanxiang -f schema.sql
--
-- 设计要点：
--   1. 事实与派生分离：content_block 是运营编辑对象，kb_chunk 是检索投影
--   2. 三态（待上线/已上线/已下线）在两层各存一份，检索层用 status 过滤
--   3. embedding 与模型名同表记录，换模型时能定位到需要重算的行

CREATE EXTENSION IF NOT EXISTS vector;

-- 中文分词（可选）。官方 pgvector 镜像里没有 zhparser，这里做降级处理：
--   有 zhparser → 建 zhcfg（中文分词）
--   没有        → zhcfg 退化为 COPY = simple，关键词检索改用 pg_trgm 子串匹配
-- pg_trgm 对中文子串匹配足够用，且官方镜像自带。
CREATE EXTENSION IF NOT EXISTS pg_trgm;

DO $$
BEGIN
  BEGIN
    CREATE EXTENSION IF NOT EXISTS zhparser;
  EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'zhparser 不可用，中文关键词检索将走 pg_trgm 子串匹配';
  END;

  IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'zhcfg') THEN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'zhparser') THEN
      CREATE TEXT SEARCH CONFIGURATION zhcfg (PARSER = zhparser);
      ALTER TEXT SEARCH CONFIGURATION zhcfg ADD MAPPING FOR n,v,a,i,e,l WITH simple;
    ELSE
      CREATE TEXT SEARCH CONFIGURATION zhcfg (COPY = simple);
    END IF;
  END IF;
END $$;

-- ---------------------------------------------------------------- 店铺域
CREATE TABLE IF NOT EXISTS store (
    id            bigserial PRIMARY KEY,
    project_code  text NOT NULL,
    store_code    text NOT NULL,
    name          text NOT NULL,
    alias         text[],
    pinyin        text,
    biz_category  text NOT NULL,
    store_category text,                             -- 店铺分类（与业态分类是两个维度）
    floor         int,
    shop_no       text,
    status        smallint NOT NULL DEFAULT 1,      -- 1 营业 / 0 闭店
    avg_price     int,
    rating        numeric(2,1),
    is_hot        boolean DEFAULT false,
    main_products text,                              -- 主推商品（ERP 提供，只读）
    logo_image    text,                              -- 品牌图/店铺缩略图（文件名）
    open_time     date,
    erp_synced_at timestamptz,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_code, store_code)
);
CREATE INDEX IF NOT EXISTS idx_store_filter
    ON store (project_code, biz_category, floor, status);
CREATE INDEX IF NOT EXISTS idx_store_alias ON store USING gin (alias);

-- ---------------------------------------------------------------- 内容域
CREATE TABLE IF NOT EXISTS content_block (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    store_code   text,
    kind         text NOT NULL,                     -- profile/dish/vr/activity/facility/faq
    slot_no      int  NOT NULL DEFAULT 0,           -- 菜品最多 5 套 → 1..5
    title        text,
    body         jsonb NOT NULL DEFAULT '{}',
    status       text NOT NULL DEFAULT 'pending',   -- pending/online/offline
    source       text NOT NULL DEFAULT 'crawl',     -- crawl | manual（人工优先）
    updated_by   text,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_code, store_code, kind, slot_no)
);
CREATE INDEX IF NOT EXISTS idx_block_filter
    ON content_block (project_code, kind, status);

-- ---------------------------------------------------------------- 索引域
CREATE TABLE IF NOT EXISTS kb_chunk (
    id           bigserial PRIMARY KEY,
    block_id     bigint NOT NULL REFERENCES content_block(id) ON DELETE CASCADE,
    project_code text NOT NULL,
    store_code   text,
    kind         text NOT NULL,
    status       text NOT NULL,
    biz_category text,
    floor        int,
    chunk_text   text NOT NULL,
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', chunk_text)) STORED,
    embedding    vector(1024),
    embed_model  text NOT NULL DEFAULT 'bge-m3',
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_chunk_filter
    ON kb_chunk (project_code, status, kind, biz_category, floor);
CREATE INDEX IF NOT EXISTS idx_chunk_tsv ON kb_chunk USING gin (tsv);
CREATE INDEX IF NOT EXISTS idx_chunk_trgm ON kb_chunk USING gin (chunk_text gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_chunk_vec
    ON kb_chunk USING hnsw (embedding vector_cosine_ops);

-- ---------------------------------------------------------------- 意图域
CREATE TABLE IF NOT EXISTS intent (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL DEFAULT '*',
    code         text NOT NULL,
    route        char(1) NOT NULL,                  -- A/B/C
    name_cn      text NOT NULL,
    slots        jsonb NOT NULL DEFAULT '[]',
    status       smallint NOT NULL DEFAULT 1,
    UNIQUE (project_code, code)
);

CREATE TABLE IF NOT EXISTS intent_sample (
    id          bigserial PRIMARY KEY,
    intent_id   bigint NOT NULL REFERENCES intent(id) ON DELETE CASCADE,
    text        text NOT NULL,
    embedding   vector(1024),
    embed_model text NOT NULL DEFAULT 'bge-m3'
);
CREATE INDEX IF NOT EXISTS idx_sample_vec
    ON intent_sample USING hnsw (embedding vector_cosine_ops);

-- ---------------------------------------------------------------- 会话域
CREATE TABLE IF NOT EXISTS conversation (
    id             uuid PRIMARY KEY,
    project_code   text NOT NULL,
    user_id        text,
    guest_id       text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_active_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversation (user_id, last_active_at DESC);

CREATE TABLE IF NOT EXISTS message (
    id              bigserial PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
    role            text NOT NULL,
    content         text NOT NULL,
    route           char(1),
    intent_code     text,
    feedback        smallint,
    regen_count     smallint DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON message (conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_msg_report ON message (created_at, route, intent_code);

-- ---------------------------------------------------------------- 商场域
-- 文档 2.1.1：商场服务电话、营业时间取自「MIXC 后台商场配置模块」，
-- 所以这些不能写死在代码里，必须落表。
CREATE TABLE IF NOT EXISTS mall (
    project_code   text PRIMARY KEY,
    name           text NOT NULL,
    address        text,
    service_phone  text,                              -- 客服总机
    parking_phone  text,                              -- 停车场专线
    hours          text,                              -- 营业时间
    dining_hours   text,                              -- 餐饮营业时间
    floors         text,                              -- 楼层说明
    entrance       text,                              -- 出入口
    service_desk   text,                              -- 服务台位置
    parking_info   text,                              -- 停车说明
    updated_by     text,
    updated_at     timestamptz NOT NULL DEFAULT now()
);

-- 商场级活动（区别于门店活动）
CREATE TABLE IF NOT EXISTS mall_activity (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    title        text NOT NULL,
    content      text NOT NULL,
    period_start date,
    period_end   date,
    status       text NOT NULL DEFAULT 'pending',     -- 待上线/已上线/已下线
    images       jsonb NOT NULL DEFAULT '[]',
    source       text NOT NULL DEFAULT 'manual',
    updated_by   text,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_mall_act_status
    ON mall_activity (project_code, status);

-- ---------------------------------------------------------------- 审计域
-- 文档 2.1.1「爬虫知识库数据管控」第 4 条：永久留存修改人、修改时间、修改字段、修改内容
CREATE TABLE IF NOT EXISTS audit_log (
    id           bigserial PRIMARY KEY,
    project_code text NOT NULL,
    entity       text NOT NULL,        -- store / content_block
    entity_id    text NOT NULL,        -- 店铺编码 或 内容块ID
    action       text NOT NULL,        -- create / update / status
    field        text,
    old_value    jsonb,
    new_value    jsonb,
    operator     text NOT NULL DEFAULT 'operator',
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_entity
    ON audit_log (project_code, entity, entity_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log (created_at DESC);

-- ---------------------------------------------------------------- 派生索引维护
-- 上线/下线时，内容与索引必须一次事务内同步，否则会出现「后台下架、用户还能搜到」。
CREATE OR REPLACE FUNCTION sync_chunk_status() RETURNS trigger AS $$
BEGIN
    UPDATE kb_chunk SET status = NEW.status, updated_at = now()
     WHERE block_id = NEW.id;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_block_status ON content_block;
CREATE TRIGGER trg_block_status
    AFTER UPDATE OF status ON content_block
    FOR EACH ROW EXECUTE FUNCTION sync_chunk_status();
