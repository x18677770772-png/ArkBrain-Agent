"""ark-gateway 独立迁移 runner（与 ark-api/migrate.py 同风格，但目录/记账表各自独立）。

- 迁移目录：ark-gateway/migrations/（本服务唯一 DDL 真源，不动 ark-api 的 migrations/）
- 记账表：gw_schema_migrations（与 ark-api 的 schema_migrations 互不干扰）
- 并发安全：PG advisory lock（固定 key）包裹整个迁移——多实例并发启动时串行化，
  防止同时判定"迁移未执行"造成重复 DDL / 账本主键冲突（Review 返工 P2）
用法:
    /usr/bin/python3 ark-gateway/migrate.py   # 独立执行
    app.py lifespan 启动时 await run_migrations(pool)  # 幂等，已应用的跳过
"""
from pathlib import Path

import asyncpg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# PG advisory lock 固定 key（仅本服务迁移互斥；"ark-gw-1" ASCII，< 2^63 为正 bigint）
MIGRATION_LOCK_KEY = 0x61726B2D67772D31


async def run_migrations(pool: asyncpg.Pool) -> list[str]:
    """按文件名序应用未执行过的 migrations/*.sql，返回本次应用的文件名列表。"""
    async with pool.acquire() as conn:
        # 会话级 advisory lock：同一时刻只有一个实例在跑迁移（finally 必然释放）
        await conn.execute("SELECT pg_advisory_lock($1::bigint)", MIGRATION_LOCK_KEY)
        try:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS gw_schema_migrations (
                    version text PRIMARY KEY,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )""")
            applied = {r["version"] for r in
                       await conn.fetch("SELECT version FROM gw_schema_migrations")}
            ran = []
            for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if sql_file.name in applied:
                    continue
                await conn.execute(sql_file.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO gw_schema_migrations (version) VALUES ($1)", sql_file.name)
                ran.append(sql_file.name)
            return ran
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1::bigint)", MIGRATION_LOCK_KEY)
