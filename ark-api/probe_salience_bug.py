import asyncio, sys, os
sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
for p in ('/root/work2/ArkBrain-Agent/ark-gateway/.env', '/root/work2/ArkBrain-Agent/ark-api/.env'):
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, _, v = line.partition('=')
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

import plan_evidence_chain as pec
import cross_lingual_evidence as cle
from anchor_dictionary import AnchorDictionary
from db import create_pool

async def main():
    spec = pec.load_spec_or_topics('specs/tengyan-v2.yaml')
    topic = [c for c in spec['claims'] if c['id'].startswith('T06')][0]
    ad = AnchorDictionary()
    anchors = [ad.by_name[n] for n in topic['concepts'] if n in ad.by_name]
    print("锚点:", [a.label_zh for a in anchors])

    pool = await create_pool()
    async with pool.acquire() as conn:
        cands = await pec.fetch_candidates(
            conn, topic['concepts'], topic['hallmarks'], topic['layers'], topic['relevance'],
            limit_per_concept=40, core_concepts=topic['core_concepts'], core_limit=120)
    await pool.close()

    target = '糖尿病前期胰岛素抵抗的发病机制及经典复方干预的研究进展'
    for c in cands:
        if target in (c.title or ''):
            print(f"\n找到: {c.title}")
            print(f"  abstract长度: {len(c.abstract or '')}")
            print(f"  abstract前100: {(c.abstract or '')[:100]}")
            for a in anchors:
                terms = [t.lower() for t in (a.query_terms('zh') + a.query_terms('en')) if t]
                sal = max((cle._concept_salience(t, c.title, c.abstract) for t in terms), default=0.0)
                print(f"  {a.label_zh:12} terms={terms[:4]} salience={sal}")
            break

asyncio.run(main())
