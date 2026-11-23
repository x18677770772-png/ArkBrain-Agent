"""全库现状核对（只读）。入库轮结束后用来看总量/重复/topic 填充。"""
import asyncio
import sys

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from db import create_pool

ACTIVE = "status='active'"


async def main() -> None:
    pool = await create_pool()
    async with pool.acquire() as c:
        print("=== 各源 active ===")
        rows = await c.fetch(
            f"SELECT source_system, count(*) n FROM evidence_documents WHERE {ACTIVE} "
            "GROUP BY 1 ORDER BY 2 DESC")
        for r in rows:
            print(f"  {r['source_system']:<24} {r['n']:>9,}")

        total_active = await c.fetchval(f"SELECT count(*) FROM evidence_documents WHERE {ACTIVE}")
        total_all = await c.fetchval("SELECT count(*) FROM evidence_documents")
        print(f"\nactive 总数 : {total_active:,}")
        print(f"全部行数    : {total_all:,}")
        print(f"superseded  : {total_all - total_active:,}")

        dup = await c.fetchval(
            f"SELECT count(*) FROM (SELECT source_system, source_id "
            f"FROM evidence_documents WHERE {ACTIVE} GROUP BY 1,2 HAVING count(*)>1) x")
        print(f"同源同 id 重复: {dup:,} {'✓' if dup == 0 else '❌'}")

        filled = await c.fetchval(
            f"SELECT count(*) FROM evidence_documents WHERE {ACTIVE} "
            "AND topic_tags IS NOT NULL AND array_length(topic_tags,1)>0")
        print(f"\ntopic_tags 非空: {filled:,} / {total_active:,} "
              f"({filled / total_active * 100:.1f}%)")

        print("\n=== topic 分布（active 全库）===")
        rows = await c.fetch(
            f"SELECT unnest(topic_tags) t, count(*) n FROM evidence_documents "
            f"WHERE {ACTIVE} GROUP BY 1 ORDER BY 2 DESC LIMIT 30")
        for r in rows:
            print(f"  {r['t']:<24} {r['n']:>8,}")

        print("\n=== europe_pmc 专项 ===")
        n = await c.fetchval(
            f"SELECT count(*) FROM evidence_documents WHERE source_system='europe_pmc' AND {ACTIVE}")
        print(f"  europe_pmc active: {n:,}")
        rows = await c.fetch(
            f"SELECT unnest(topic_tags) t, count(*) n FROM evidence_documents "
            f"WHERE source_system='europe_pmc' AND {ACTIVE} GROUP BY 1 ORDER BY 2 DESC LIMIT 15")
        for r in rows:
            print(f"    {r['t']:<22} {r['n']:>7,}")

    await pool.close()


asyncio.run(main())
