-- 记录默认测试集已投放；运营删除默认题后不会在下次打开面板时被自动补回。
CREATE TABLE IF NOT EXISTS test_seed_state (
  suite text PRIMARY KEY,
  seeded_at timestamptz NOT NULL DEFAULT now(),
  seed_count integer NOT NULL DEFAULT 0
);
