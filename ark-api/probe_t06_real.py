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
        # 糖尿病前期 ∩ 生活方式干预（标题级，最严格）
        q1 = await conn.fetchval("""
          SELECT count(*) FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%糖尿病前期%' OR title ILIKE '%空腹血糖受损%'
                 OR title ILIKE '%糖耐量减低%' OR title ILIKE '%糖耐量受损%')
            AND (title ILIKE '%生活方式%' OR title ILIKE '%运动%' OR title ILIKE '%饮食%'
                 OR title ILIKE '%营养%' OR title ILIKE '%干预%')
        """)
        print(f"标题级 前期∩干预: {q1}")
        # 正文级
        q2 = await conn.fetchval("""
          SELECT count(*) FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (content_text ILIKE '%糖尿病前期%' OR content_text ILIKE '%空腹血糖受损%'
                 OR content_text ILIKE '%糖耐量减低%')
            AND (content_text ILIKE '%生活方式干预%' OR content_text ILIKE '%饮食干预%'
                 OR content_text ILIKE '%运动干预%')
        """)
        print(f"正文级 前期∩干预: {q2}")
        rows = await conn.fetch("""
          SELECT title, journal, pub_year FROM evidence_documents
          WHERE status='active' AND source_system LIKE 'wanfang%'
            AND (title ILIKE '%糖尿病前期%' OR title ILIKE '%空腹血糖受损%'
                 OR title ILIKE '%糖耐量减低%' OR title ILIKE '%糖耐量受损%')
            AND (title ILIKE '%生活方式%' OR title ILIKE '%运动%' OR title ILIKE '%饮食%'
                 OR title ILIKE '%营养%' OR title ILIKE '%干预%')
          ORDER BY cited_count DESC NULLS LAST LIMIT 15
        """)
        print("\n标题级匹配样本:")
        for r in rows:
            print(f"  [{r['pub_year']}] {r['title'][:55]}")
    await pool.close()

asyncio.run(main())
