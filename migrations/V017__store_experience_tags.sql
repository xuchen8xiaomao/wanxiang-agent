-- 第二阶段：门店体验标签从代码内正则提升为可审计数据。
-- 每行是一个门店-维度-标签断言，必须带原文/品类证据与来源、审核状态。
CREATE TABLE IF NOT EXISTS store_experience_tag (
    project_code text NOT NULL DEFAULT 'mh_sy',
    store_code text NOT NULL,
    dimension text NOT NULL CHECK (dimension IN ('taste','temperature','scene','dietary','facility')),
    tag text NOT NULL,
    evidence text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'manual' CHECK (source IN ('manual','extracted_from_profile','imported')),
    review_status text NOT NULL DEFAULT 'pending' CHECK (review_status IN ('auto','pending','approved','rejected')),
    confidence numeric(4,3) NOT NULL DEFAULT 1.000 CHECK (confidence >= 0 AND confidence <= 1),
    updated_by text NOT NULL DEFAULT 'system',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_code, store_code, dimension, tag)
);
CREATE INDEX IF NOT EXISTS idx_experience_tag_store ON store_experience_tag(project_code, store_code);
CREATE INDEX IF NOT EXISTS idx_experience_tag_review ON store_experience_tag(project_code, review_status);

-- 防止更新旧数据时把人工审核状态覆盖：只有仍是 auto 且来源为自动抽取的行才允许自动刷新证据。
-- 人工新增/审核通过/驳回由管理 API 显式维护。
