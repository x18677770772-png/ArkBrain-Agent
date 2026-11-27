import asyncio, sys
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from db import create_pool

async def main():
    pool = await create_pool()
    async with pool.acquire() as conn:
        print("=== T02「肠道屏障 × 益生菌」真实分布 ===")
        for label, sql in [
            ("肠道屏障(标题)", "title ILIKE '%肠道屏障%' OR title ILIKE '%肠黏膜屏障%' OR title ILIKE '%肠屏障%'"),
            ("益生菌(标题)", "title ILIKE '%益生菌%'"),
            ("屏障∩益生菌(标题)", "(title ILIKE '%肠道屏障%' OR title ILIKE '%肠黏膜屏障%' OR title ILIKE '%肠屏障%') AND title ILIKE '%益生菌%'"),
            ("屏障∩定植/重建(标题)", "(title ILIKE '%肠道屏障%' OR title ILIKE '%肠黏膜屏障%') AND (title ILIKE '%定植%' OR title ILIKE '%重建%')"),
            ("屏障∩时序/延后(全文)", "(content_text ILIKE '%肠道屏障%') AND (content_text ILIKE '%延后%' OR content_text ILIKE '%时序%' OR content_text ILIKE '%先行%')"),
        ]:
            n = await conn.fetchval(f"""
              SELECT count(*) FROM evidence_documents
              WHERE status='active' AND source_system LIKE 'wanfang%' AND ({sql})
            """)
            print(f"  {label}: {n}")

        print("\n=== 屏障∩益生菌 的样本标题 ===")
        rows = await conn.fetch("""
          SELECT title, pub_year FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%肠道屏障%' OR title ILIKE '%肠黏膜屏障%' OR title ILIKE '%肠屏障%')
            AND title ILIKE '%益生菌%'
          ORDER BY pub_year DESC LIMIT 12
        """)
        for r in rows:
            print(f"  [{r['pub_year']}] {r['title'][:62]}")
    await pool.close()

asyncio.run(main())
