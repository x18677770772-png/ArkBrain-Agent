"""ark-gateway 数据层：asyncpg 连接池 + llm_calls 审计写入 + 今日指标聚合。

复用 arkbrain-pg（与 ark-api 同一 PG 实例/库）；本服务只写 llm_calls，
不碰 ark-api 的领域表（领域单写者边界见 D-002）。
"""
import json
from decimal import Decimal

import asyncpg

from config import get_env


def load_dsn() -> str:
    dsn = get_env("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL 未配置（环境变量或 ark-gateway/.env）")
    return dsn


async def _init_conn(conn: asyncpg.Connection) -> None:
    """jsonb ⇄ Python 对象直通（对齐 ark-api：否则读回是 str，处处手动 loads）。"""
    await conn.set_type_codec(
        "jsonb", schema="pg_catalog",
        encoder=lambda v: json.dumps(v, ensure_ascii=False),
        decoder=json.loads,
    )


async def create_pool() -> asyncpg.Pool:
    return await asyncpg.create_pool(load_dsn(), min_size=1, max_size=4, init=_init_conn)


async def insert_llm_call(pool: asyncpg.Pool, *, tenant_id: int, request_id: str,
                          provider: str, model: str, prompt_sha256: str,
                          response_sha256: str, prompt_tokens: int,
                          completion_tokens: int, cost_estimate: Decimal,
                          duration_ms: int, actor: str, desens_hits: dict,
                          status: str) -> None:
    """全量审计落库（只存哈希不存原文——裁决1/裁决8）。"""
    await pool.execute("""
        INSERT INTO llm_calls (
          tenant_id, request_id, provider, model,
          prompt_sha256, response_sha256,
          prompt_tokens, completion_tokens, cost_estimate,
          duration_ms, actor, desens_hits, status
        ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13)""",
        tenant_id, request_id, provider, model,
        prompt_sha256, response_sha256,
        prompt_tokens, completion_tokens, cost_estimate,
        duration_ms, actor, desens_hits, status)


async def fetch_today_metrics(pool: asyncpg.Pool) -> dict:
    """GET /admin/metrics 数据：今日调用数/成本/各 provider 用量（server 时区「今日」）。"""
    total = await pool.fetchrow("""
        SELECT count(*)                          AS calls,
               coalesce(sum(cost_estimate), 0)   AS cost,
               coalesce(sum(prompt_tokens), 0)   AS prompt_tokens,
               coalesce(sum(completion_tokens), 0) AS completion_tokens,
               coalesce(sum(
                   CASE WHEN desens_hits->>'total' IS NULL
                        THEN 0 ELSE (desens_hits->>'total')::int END), 0) AS desens_total
        FROM llm_calls
        WHERE created_at >= date_trunc('day', now())""")
    by_provider_rows = await pool.fetch("""
        SELECT provider,
               count(*)                            AS calls,
               coalesce(sum(cost_estimate), 0)     AS cost,
               coalesce(sum(prompt_tokens), 0)     AS prompt_tokens,
               coalesce(sum(completion_tokens), 0) AS completion_tokens
        FROM llm_calls
        WHERE created_at >= date_trunc('day', now())
        GROUP BY provider
        ORDER BY provider""")
    by_provider = {
        row["provider"]: {
            "calls": row["calls"],
            "cost_estimate": float(row["cost"]),
            "prompt_tokens": row["prompt_tokens"],
            "completion_tokens": row["completion_tokens"],
        }
        for row in by_provider_rows
    }
    return {
        "calls": total["calls"],
        "cost_estimate": float(total["cost"]),
        "prompt_tokens": total["prompt_tokens"],
        "completion_tokens": total["completion_tokens"],
        "desens_hits_total": total["desens_total"],
        "by_provider": by_provider,
    }
