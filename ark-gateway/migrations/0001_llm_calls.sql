-- 0001_llm_calls.sql — GW 全量 LLM 调用审计表（只存哈希不存原文，裁决1/裁决8）
-- 执行方：ark-gateway/migrate.py（gw_schema_migrations 记账，幂等；与 ark-api 的
-- schema_migrations 相互独立——GW 用独立迁移逻辑，见 D-011）。
-- 复用 arkbrain-pg（同一 PG 实例/库），tenant_id 第一天预留（对齐蓝图 FRC）。

CREATE TABLE IF NOT EXISTS llm_calls (
  id                bigserial PRIMARY KEY,
  tenant_id         integer NOT NULL DEFAULT 1,
  request_id        text NOT NULL,
  provider          text NOT NULL,
  model             text NOT NULL DEFAULT '',
  prompt_sha256     text NOT NULL,                       -- 脱敏后出域 prompt 的 sha256（不存原文）
  response_sha256   text NOT NULL DEFAULT '',            -- 还原后回给业务方的 assistant 文本 sha256
  prompt_tokens     integer NOT NULL DEFAULT 0,
  completion_tokens integer NOT NULL DEFAULT 0,
  cost_estimate     numeric(12,6) NOT NULL DEFAULT 0,    -- 按 provider 单价表估算（元）
  duration_ms       integer NOT NULL DEFAULT 0,
  actor             text NOT NULL DEFAULT 'unknown',
  desens_hits       jsonb NOT NULL DEFAULT '{}'::jsonb,  -- {"phone":n,"id":n,"name":n,"total":n}
  status            text NOT NULL DEFAULT 'ok'
                    CHECK (status IN ('ok','error','rate_limited')),
  created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS llm_calls_created_idx    ON llm_calls (created_at DESC);
CREATE INDEX IF NOT EXISTS llm_calls_tenant_day_idx ON llm_calls (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS llm_calls_request_idx    ON llm_calls (request_id);
