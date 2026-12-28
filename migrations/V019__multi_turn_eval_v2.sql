-- 多轮对话评测升级 mt-eval/2：结构化判定明细 + 整轮多维报告；旧模板题/旧运行归档保留。
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS eval_detail jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE test_run ADD COLUMN IF NOT EXISTS report jsonb NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN test_case_result.eval_detail IS 'mt-eval/2 逐轮明细：角色/可见输出/检查(维度·规则/Judge·严重度·证据)/状态与 state 快照';
COMMENT ON COLUMN test_run.report IS '整轮聚合报告：四维通过率、能力宏平均、P0 否决数、blocked/error 等；旧运行为空对象';

DO $$
BEGIN
    -- 仅当旧版 multi_turn 模板题仍存在时归档；新 v2 数据不受影响。
    IF EXISTS (
        SELECT 1 FROM test_case
         WHERE suite = 'multi_turn'
           AND COALESCE(meta->>'schema', '') <> 'mt-eval/2'
    ) THEN
        UPDATE test_case
           SET suite = 'multi_turn_v1', enabled = false
         WHERE suite = 'multi_turn'
           AND COALESCE(meta->>'schema', '') <> 'mt-eval/2';
        UPDATE test_run SET mode = 'multi_turn_v1' WHERE mode = 'multi_turn';
        DELETE FROM test_seed_state WHERE suite = 'multi_turn';
    END IF;
END $$;
