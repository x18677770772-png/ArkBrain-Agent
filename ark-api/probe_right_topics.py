import asyncio, sys, os
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from db import create_pool


async def main():
    pool = await create_pool()
    async with pool.acquire() as conn:
        print("=== T03 正确题材：人类 + 蛋白质补充 + 肌少症 ===")
        q = await conn.fetch("""
          SELECT title, pub_year FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%肌少%' OR title ILIKE '%肌肉衰减%' OR title ILIKE '%骨骼肌%')
            AND (title ILIKE '%蛋白%' OR title ILIKE '%营养%' OR title ILIKE '%抗阻%'
                 OR title ILIKE '%运动%')
            AND title NOT ILIKE '%大鼠%' AND title NOT ILIKE '%小鼠%'
            AND title NOT ILIKE '%细胞%' AND title NOT ILIKE '%机制%'
          ORDER BY pub_year DESC LIMIT 12
        """)
        for r in q:
            print(f"  [{r['pub_year']}] {r['title'][:60]}")
        print(f"  共 {len(q)} 条样本")

        print("\n=== T04 正确题材：人类 + 叶酸/B12 降 Hcy ===")
        q2 = await conn.fetch("""
          SELECT title, pub_year FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%同型半胱氨酸%' OR title ILIKE '%Hcy%')
            AND (title ILIKE '%叶酸%' OR title ILIKE '%维生素B12%'
                 OR title ILIKE '%甲钴胺%' OR title ILIKE '%B族%')
            AND title NOT ILIKE '%大鼠%' AND title NOT ILIKE '%小鼠%'
            AND title NOT ILIKE '%细胞%'
          ORDER BY pub_year DESC LIMIT 12
        """)
        for r in q2:
            print(f"  [{r['pub_year']}] {r['title'][:60]}")

        print("\n=== T02 正确题材：肠屏障 + 益生菌/定植（非过敏）===")
        q3 = await conn.fetch("""
          SELECT title, pub_year FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%肠%屏障%' OR title ILIKE '%肠道通透性%')
            AND title NOT ILIKE '%过敏%' AND title NOT ILIKE '%儿童%'
            AND title NOT ILIKE '%大鼠%' AND title NOT ILIKE '%小鼠%'
          ORDER BY pub_year DESC LIMIT 12
        """)
        for r in q3:
            print(f"  [{r['pub_year']}] {r['title'][:60]}")
    await pool.close()

asyncio.run(main())
