-- 测试集分层：单轮端到端期望行为/维度、多轮对话脚本、环节专项断言统一放 meta JSONB。
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS meta jsonb NOT NULL DEFAULT '{}'::jsonb;
-- 运行记录保留数据集版本，方便跨版本对比（历史运行默认 legacy）。
ALTER TABLE test_run ADD COLUMN IF NOT EXISTS dataset_version text NOT NULL DEFAULT '';
