"""核对 .wf_index.json 的 doc_topics 与 DB 中 active 万方文献的对应关系。

只读探针：不改数据库。用于判断 topic_tags 能否从索引回填。
"""
import asyncio
import glob
import json
import sys

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from db import create_pool


def load_index_topics() -> dict[str, set[str]]:
    docs: dict[str, set[str]] = {}
    for p in glob.glob('/root/work2/ArkBrain-Agent/corpus/*/.wf_index.json'):
        d = json.load(open(p, encoding='utf-8'))
        for k, v in (d.get('doc_topics') or {}).items():
            topics = v.get('topics') if isinstance(v, dict) else None
            if topics:
                docs.setdefault(k, set()).update(topics)
    return docs


async def main() -> None:
    docs = load_index_topics()
    print(f"索引内唯一 source_id: {len(docs):,}", flush=True)

    pool = await create_pool()
    async with pool.acquire() as c:
        # 逐层核对，避免一次传 2000 个参数触发问题
        rows = await c.fetch(
            "SELECT source_id, source_system FROM evidence_documents "
            "WHERE source_system LIKE 'wanfang%' AND status='active'"
        )
        print(f"库里 active 万方: {len(rows):,}", flush=True)

        by: dict[str, list[int]] = {}
        missing: dict[str, list[str]] = {}
        for r in rows:
            ss = r['source_system']
            by.setdefault(ss, [0, 0])
            by[ss][1] += 1
            # 库里 source_id 带 "wf:" 前缀（如 wf:xdkf200739058），索引里是裸 id
            sid = r['source_id']
            for cand in (sid, sid.removeprefix('wf:')):
                if cand in docs:
                    by[ss][0] += 1
                    break
            else:
                missing.setdefault(ss, []).append(sid)

        print("\n=== 命中率（按层）===", flush=True)
        for ss, (hit, tot) in sorted(by.items()):
            print(f"  {ss:<22} {hit:>8,}/{tot:>8,} = {hit / tot * 100:5.1f}%", flush=True)

        total_hit = sum(v[0] for v in by.values())
        total = sum(v[1] for v in by.values())
        print(f"\n  合计 {total_hit:,}/{total:,} = {total_hit / total * 100:.1f}%", flush=True)

        for ss, ids in missing.items():
            print(f"\n未命中样例 {ss}: {ids[:5]}", flush=True)

        # 索引 topic 的分布
        topic_count: dict[str, int] = {}
        for k in docs:
            for t in docs[k]:
                topic_count[t] = topic_count.get(t, 0) + 1
        print("\n=== 索引 topic 分布 ===", flush=True)
        for t, n in sorted(topic_count.items(), key=lambda x: -x[1]):
            print(f"  {t:<28} {n:>8,}", flush=True)

    await pool.close()


asyncio.run(main())
