"""从 payload._derived 回填 europe_pmc 行的结构化列（topic_tags/hallmarks/relevance）。

背景：ingest_epmc_v2.py 把主题写在 payload._derived.topics，但 evidence_documents
的结构化列（topic_tags / hallmarks / relevance）是独立的列，需要显式写。
不写的话 active 全库 topic_tags 覆盖率停在 92.7%（europe_pmc 28,362 行为空），
下游按 topic 过滤时英文证据会被整层漏掉。

为什么单独写一个脚本而不是改 backfill_structured.py：
后者把 source_id 硬编成 `wf:<doc_id>`，只对万方有效；europe_pmc 的 source_id
是 pmid / pmcid / checksum 兜底，前缀规则不适用。

只补空值，不覆盖已有（与 backfill_topic_tags.py 同一纪律）。

用法：
    python3 backfill_epmc_columns.py --dry-run
    python3 backfill_epmc_columns.py
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from db import create_pool

BATCH = 1000


def _arr(value):
    """payload 里的 list → text[]；空值统一给 None（区分「没有」与「未回填」）。"""
    if not value:
        return None
    if isinstance(value, str):
        return [value]
    return [str(x) for x in value]


async def run(dry_run: bool) -> int:
    pool = await create_pool()
    try:
        async with pool.acquire() as c:
            rows = await c.fetch(
                """
                SELECT source_id,
                       payload->'_derived'->'topics'  AS topics,
                       payload->'_derived'->'hallmarks' AS hallmarks,
                       payload->'_derived'->'relevance' AS relevance
                  FROM evidence_documents
                 WHERE source_system='europe_pmc'
                   AND status='active'
                   AND (topic_tags IS NULL OR array_length(topic_tags,1) IS NULL)
                """
            )
            print(f"待回填 europe_pmc 行: {len(rows):,}")

            payload_rows = []
            for r in rows:
                t = r["topics"]
                rel = r["relevance"]
                # jsonb 取标量在 asyncpg 里是 JSON 文本，需解引号
                if isinstance(rel, str):
                    rel = rel.strip('"')
                payload_rows.append({
                    "source_id": r["source_id"],
                    "topic_tags": _arr(t),
                    "hallmarks": _arr(r["hallmarks"]),
                    "relevance": (rel or None) if isinstance(rel, str) else None,
                })

            if dry_run:
                print("\n[dry-run] 不写库。样例：")
                for p in payload_rows[:3]:
                    print("  ", p)
                return 0

            written = 0
            for i in range(0, len(payload_rows), BATCH):
                batch = payload_rows[i:i + BATCH]
                n = await c.execute(
                    """
                    UPDATE evidence_documents AS e
                       SET topic_tags = v.topic_tags,
                           hallmarks  = COALESCE(e.hallmarks, v.hallmarks),
                           relevance  = COALESCE(e.relevance, v.relevance)
                      FROM (
                        SELECT x->>'source_id' AS source_id,
                               CASE WHEN jsonb_typeof(x->'topic_tags')='array'
                                    THEN ARRAY(SELECT jsonb_array_elements_text(x->'topic_tags'))
                               END AS topic_tags,
                               CASE WHEN jsonb_typeof(x->'hallmarks')='array'
                                    THEN ARRAY(SELECT jsonb_array_elements_text(x->'hallmarks'))
                               END AS hallmarks,
                               NULLIF(x->>'relevance','') AS relevance
                          FROM jsonb_array_elements($1::jsonb) AS x
                      ) AS v
                     WHERE e.source_id = v.source_id
                       AND e.source_system = 'europe_pmc'
                       AND e.status = 'active'
                    """,
                    batch,
                )
                written += int(n.split()[-1])
            print(f"\n写入 {written:,} 行")
    finally:
        await pool.close()

    # 验收
    pool = await create_pool()
    try:
        async with pool.acquire() as c:
            total = await c.fetchval(
                "SELECT count(*) FROM evidence_documents "
                "WHERE source_system='europe_pmc' AND status='active'")
            filled = await c.fetchval(
                "SELECT count(*) FROM evidence_documents "
                "WHERE source_system='europe_pmc' AND status='active' "
                "AND topic_tags IS NOT NULL AND array_length(topic_tags,1)>0")
            print(f"\n=== 验收 europe_pmc ===")
            print(f"  active       : {total:,}")
            print(f"  topic_tags   : {filled:,} ({filled / total * 100:.1f}%)")
            rows = await c.fetch(
                "SELECT unnest(topic_tags) t, count(*) n FROM evidence_documents "
                "WHERE source_system='europe_pmc' AND status='active' "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 20")
            print("\n  topic 分布:")
            for r in rows:
                print(f"    {r['t']:<22} {r['n']:>7,}")
            return 0 if filled == total else 1
    finally:
        await pool.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    return asyncio.run(run(a.dry_run))


if __name__ == "__main__":
    sys.exit(main())
