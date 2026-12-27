-- 测试集分组：通用5条功能用例 + 300条意图识别测评集；后者只跑意图识别，不生成整段回复。
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS suite text NOT NULL DEFAULT 'functional';
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS case_code text NOT NULL DEFAULT '';
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS expected_primary text NOT NULL DEFAULT '';
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS expected_intents jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS is_compound boolean NOT NULL DEFAULT false;
ALTER TABLE test_case ADD COLUMN IF NOT EXISTS note text NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_test_case_suite ON test_case(project_code, suite, id);
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS predicted_primary text NOT NULL DEFAULT '';
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS predicted_intents jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS case_code text NOT NULL DEFAULT '';
