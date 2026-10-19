-- 0002_status_rate_limited.sql — Review返工 P1：保证 llm_calls.status CHECK 含 'rate_limited'
-- 背景：429 限流审计落 status='rate_limited'（D-011 全量审计），该枚举必须可达。
-- 0001_llm_calls.sql 已写入 'rate_limited'，且已应用文件不改；本迁移为防御性幂等加固：
-- 仅当现有 status CHECK 约束缺失 'rate_limited' 时才 DROP+重建，已含则整段跳过
-- （可重复执行——即使 gw_schema_migrations 记账被清空也不会出错）。
-- 执行方：ark-gateway/migrate.py（gw_schema_migrations 记账）。
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'llm_calls'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) NOT LIKE '%rate_limited%'
  ) THEN
    ALTER TABLE llm_calls DROP CONSTRAINT IF EXISTS llm_calls_status_check;
    ALTER TABLE llm_calls ADD CONSTRAINT llm_calls_status_check
      CHECK (status IN ('ok','error','rate_limited'));
  END IF;
END $$;
