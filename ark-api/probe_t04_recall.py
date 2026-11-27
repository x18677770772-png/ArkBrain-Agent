import asyncio, sys, os
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from db import create_pool

async def main():
    pool = await create_pool()
    async with pool.acquire() as conn:
        q = await conn.fetch("""
          SELECT title, relevance, hallmarks, pyramid_layers, pub_year
          FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND title ILIKE '%叶酸%' AND title ILIKE '%同型半胱氨酸%'
          LIMIT 5
        """)
        print("=== 叶酸+同型半胱氨酸 文献的元数据 ===")
        for r in q:
            print(f"  {r['title'][:50]}")
            print(f"    relevance={r['relevance']} hallmarks={r['hallmarks']} layers={r['pyramid_layers']}")

        print("\n=== 各概念在库内的条数（限 high/medium + L3/L2）===")
        for term in ['同型半胱氨酸', '甲基化', '叶酸', '维生素B12', '甲钴胺', '甜菜碱']:
            n1 = await conn.fetchval("""
              SELECT count(*) FROM evidence_documents
              WHERE status='active' AND source_system LIKE 'wanfang%'
                AND relevance = ANY($2::text[])
                AND (title ILIKE $1 OR content_text ILIKE $1)
            """, f'%{term}%', ['high', 'medium'])
            print(f"  {term}: {n1} 条")
    await pool.close()

asyncio.run(main())
