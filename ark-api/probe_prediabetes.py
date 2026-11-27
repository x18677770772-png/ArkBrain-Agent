import asyncio, sys, os
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
for p in ('/root/work2/ArkBrain-Agent/ark-gateway/.env', '/root/work2/ArkBrain-Agent/ark-api/.env'):
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, _, v = line.partition('=')
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from db import create_pool

async def main():
    pool = await create_pool()
    async with pool.acquire() as conn:
        for kw in ['糖尿病前期', '空腹血糖受损', '糖耐量减低', '糖耐量受损', '糖尿病前期人群']:
            n = await conn.fetchval("""
                SELECT count(*) FROM evidence_documents
                 WHERE status='active' AND source_system LIKE 'wanfang%'
                   AND (title ILIKE $1 OR content_text ILIKE $1)
            """, f'%{kw}%')
            print(f"{kw:12} {n}")
        print()
        # 分层：pre-diabetes + 生活方式
        n2 = await conn.fetchval("""
            SELECT count(*) FROM evidence_documents
             WHERE status='active' AND source_system LIKE 'wanfang%'
               AND (title ILIKE '%糖尿病前期%' OR content_text ILIKE '%糖尿病前期%')
               AND (title ILIKE '%生活方式%' OR content_text ILIKE '%生活方式%'
                    OR title ILIKE '%饮食干预%' OR content_text ILIKE '%饮食干预%'
                    OR title ILIKE '%运动干预%' OR content_text ILIKE '%运动干预%')
        """)
        print("糖尿病前期 ∩ 生活方式/干预:", n2)
        print()
        # 看几条糖尿病前期的标题
        rows = await conn.fetch("""
            SELECT title FROM evidence_documents
             WHERE status='active' AND source_system LIKE 'wanfang%'
               AND title ILIKE '%糖尿病前期%'
             ORDER BY cited_count DESC NULLS LAST LIMIT 10
        """)
        print("糖尿病前期标题样本:")
        for r in rows: print("  ", r['title'][:60])
    await pool.close()

asyncio.run(main())
