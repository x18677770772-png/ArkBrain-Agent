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
from anchor_dictionary import AnchorDictionary
from db import create_pool

async def main():
    spec = pec.load_spec_or_topics('specs/tengyan-v2.yaml')
    topic = spec['claims'][0]
    pool = await create_pool()
    async with pool.acquire() as conn:
        cands = await pec.fetch_candidates(
            conn, topic['concepts'], topic['hallmarks'], topic['layers'], topic['relevance'],
            limit_per_concept=40, core_concepts=topic['core_concepts'], core_limit=120)
    print("候选数:", len(cands))
    n_empty = sum(1 for c in cands if not c.abstract)
    print(f"abstract 为空: {n_empty} / {len(cands)}")
    print("\n前5条:")
    for c in cands[:5]:
        print(f"  [{len(c.abstract):4d}字] {c.title[:44]}")
        if c.abstract:
            print(f"        {c.abstract[:100]}")

asyncio.run(main())
