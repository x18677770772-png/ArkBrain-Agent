import asyncio, sys
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
import os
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
        # 万方 content_text 里到底有什么？
        rows = await conn.fetch("""
            SELECT source_id, title, length(content_text) AS n,
                   left(content_text, 120) AS head
              FROM evidence_documents
             WHERE status='active' AND source_system LIKE 'wanfang%'
               AND (title ILIKE '%幽门螺杆菌%')
             ORDER BY length(content_text) DESC NULLS LAST
             LIMIT 8
        """)
        for r in rows:
            print(f"len={r['n']} | {r['title'][:45]}")
            print(f"   {r['head']}")
        print()
        # 全库 content_text 长度分布
        d = await conn.fetchrow("""
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE content_text IS NULL OR length(content_text)=0) AS empty,
                   count(*) FILTER (WHERE length(content_text) < 60) AS very_short,
                   count(*) FILTER (WHERE length(content_text) >= 60) AS ok_len,
                   avg(length(content_text))::int AS avg_len
              FROM evidence_documents
             WHERE status='active' AND source_system LIKE 'wanfang%'
        """)
        print("万方 content_text 分布:", dict(d))
    await pool.close()

asyncio.run(main())
