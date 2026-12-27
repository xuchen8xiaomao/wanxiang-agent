-- 意图识别两段式测评：记录一级（规则+bge-m3）输出与是否低置信升级到 LLM。
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS stage1_primary text NOT NULL DEFAULT '';
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS stage1_source text NOT NULL DEFAULT '';
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS stage1_score numeric(6,3);
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS llm_escalated boolean NOT NULL DEFAULT false;
ALTER TABLE test_run ADD COLUMN IF NOT EXISTS llm_escalated integer NOT NULL DEFAULT 0;
