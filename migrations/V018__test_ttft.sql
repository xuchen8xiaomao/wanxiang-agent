-- 首 token 输出时间（TTFT）：测试用例级 + 运行汇总级
ALTER TABLE test_case_result ADD COLUMN IF NOT EXISTS ttft_ms numeric(10,1);
ALTER TABLE test_run ADD COLUMN IF NOT EXISTS avg_ttft_ms numeric(10,1) NOT NULL DEFAULT 0;

COMMENT ON COLUMN test_case_result.ttft_ms IS '首 token 输出时间（从发起请求到第一个文本片段返回，毫秒）；意图/组件类用例无文本输出，为 NULL';
COMMENT ON COLUMN test_run.avg_ttft_ms IS '本次运行所有用例的首 token 输出时间均值（毫秒）';
