-- 测试结果：保留单题真实路由/执行轨迹与自动归因，供失败复盘和一键重跑查看。
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS route_trace jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS attribution text NOT NULL DEFAULT '';
