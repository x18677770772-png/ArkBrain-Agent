"""从 .wf_index.json 的 doc_topics 回填 evidence_documents.topic_tags。

背景：全量入库后 `topic_tags` 整列为空（active 0 行有值），但
`corpus/*/.wf_index.json` 的 `doc_topics` 存着每条文献命中的抓取主题，
覆盖 468,158 条 active 万方文献（100%，已用 probe_topic_tags.py 实测）。

本脚本只做这一件事，不动其它列（其它 14 列已由 backfill_db_labels.py 回填）。

关键设计：
1. **只补空值，不覆盖已有值** —— superseded 层已有 53,793 行带 topic_tags，
   回滚/重跑都不该改写它们。
2. **source_id 前缀归一** —— 库里是 `wf:xdkf200739058`，索引里是裸 id，
   匹配时两边都试，避免整列 0 命中（这是 probe 首跑踩过的坑）。
3. **验收判据是「active 非空行数 == 468,158」**，不是「跑完没报错」。

用法：
    python3 backfill_topic_tags.py --dry-run     # 只统计，不写库
    python3 backfill_topic_tags.py               # 真写
    python3 backfill_topic_tags.py --verify      # 只验（回填后核对用）
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from db import create_pool

INDEX_GLOBS = (
    "/root/work2/ArkBrain-Agent/corpus/*/.wf_index.json",
)
WANFANG_SOURCES = ("wanfang_zh", "wanfang_zh_core")
BATCH = 2000


def load_index_topics() -> dict[str, list[str]]:
    """把多个索引的 doc_topics 合并成 {裸id: [topics...]}。

    `recovered` 这类占位主题保留（它表示「从 rejected 里捞回的」），
    但去重，避免同一条文献被同一主题写两遍。
    """
    merged: dict[str, list[str]] = {}
    for pattern in INDEX_GLOBS:
        for p in sorted(glob.glob(pattern)):
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            for k, v in (d.get("doc_topics") or {}).items():
                topics = v.get("topics") if isinstance(v, dict) else None
                if not topics:
                    continue
                bucket = merged.setdefault(k, [])
                for t in topics:
                    if t and t not in bucket:
                        bucket.append(t)
    return merged


async def run(dry_run: bool, verify_only: bool) -> int:
    idx = load_index_topics()
    print(f"索引内唯一 source_id: {len(idx):,}")

    pool = await create_pool()
    try:
        async with pool.acquire() as c:
            if verify_only:
                return await _verify(c)

            rows = await c.fetch(
                "SELECT source_id, source_system, topic_tags FROM evidence_documents "
                "WHERE source_system = ANY($1::text[]) AND status='active'",
                list(WANFANG_SOURCES),
            )
            print(f"库里 active 万方: {len(rows):,}")

            to_write: list[tuple[str, list[str]]] = []
            no_index: list[str] = []
            already: int = 0
            for r in rows:
                if r["topic_tags"]:                 # 已有值，不覆盖
                    already += 1
                    continue
                sid = r["source_id"]
                topics = idx.get(sid) or idx.get(sid.removeprefix("wf:"))
                if not topics:
                    no_index.append(sid)
                    continue
                to_write.append((sid, topics))

            print(f"  已有值（跳过）: {already:,}")
            print(f"  待写入        : {len(to_write):,}")
            print(f"  索引无对应    : {len(no_index):,}")
            if no_index[:5]:
                print(f"  无对应样例    : {no_index[:5]}")

            if dry_run:
                print("\n[dry-run] 不写库。")
                return 0

            t0 = time.time()
            written = 0
            for i in range(0, len(to_write), BATCH):
                chunk = to_write[i:i + BATCH]
                # 用 jsonb 传一整批：二维 text[] 会被压平成 text，导致
                # "column is of type text[] but expression is of type text"。
                # jsonb_array_elements 逐条展开，ARRAY(...) 还原成 text[]。
                # 注意：db.create_pool 的 init 已给 jsonb 挂了 json.dumps encoder，
                # 这里必须传 Python list，不能再 json.dumps 一次（否则变标量，
                # 报 "cannot extract elements from a scalar"）。
                payload = [{"source_id": sid, "tags": tags} for sid, tags in chunk]
                n = await c.execute(
                    """
                    UPDATE evidence_documents AS e
                       SET topic_tags = v.tags
                      FROM (
                        SELECT x->>'source_id' AS source_id,
                               ARRAY(SELECT jsonb_array_elements_text(x->'tags')) AS tags
                          FROM jsonb_array_elements($1::jsonb) AS x
                      ) AS v
                     WHERE e.source_id = v.source_id
                       AND e.source_system = ANY($2::text[])
                       AND e.status = 'active'
                       AND (e.topic_tags IS NULL OR array_length(e.topic_tags,1) IS NULL)
                    """,
                    payload, list(WANFANG_SOURCES),
                )
                written += int(n.split()[-1])
                if (i // BATCH) % 10 == 0:
                    print(f"  ... {written:,}/{len(to_write):,} "
                          f"({time.time() - t0:.1f}s)", flush=True)

            print(f"\n写入完成: {written:,} 行，耗时 {time.time() - t0:.1f}s")
            return await _verify(c)
    finally:
        await pool.close()


async def _verify(c) -> int:
    """验收：active 非空行数必须等于 active 总数。"""
    print("\n=== 验收 ===")
    total = await c.fetchval(
        "SELECT count(*) FROM evidence_documents "
        "WHERE source_system = ANY($1::text[]) AND status='active'",
        list(WANFANG_SOURCES),
    )
    filled = await c.fetchval(
        "SELECT count(*) FROM evidence_documents "
        "WHERE source_system = ANY($1::text[]) AND status='active' "
        "AND topic_tags IS NOT NULL AND array_length(topic_tags,1)>0",
        list(WANFANG_SOURCES),
    )
    print(f"  active 总数        : {total:,}")
    print(f"  topic_tags 非空    : {filled:,}")
    if total == filled:
        print("  ✅ 100% 填充")
        ok = True
    else:
        print(f"  ❌ 缺 {total - filled:,} 行（{filled / total * 100:.1f}%）")
        ok = False

    # superseded 层不应被本脚本改写（脚本只补 active）。
    # 但它的总数会随「新版本入库后退役旧版本」正常增长（如 v4 入库退役 v3 重叠行），
    # 所以这里不写死基线，改为打印按版本的构成，便于人工判断是哪次退役带来的增量。
    sup_rows = await c.fetch(
        "SELECT source_system, source_version, count(*) AS n "
        "FROM evidence_documents WHERE status='superseded' AND topic_tags IS NOT NULL "
        "AND array_length(topic_tags,1)>0 "
        "GROUP BY 1,2 ORDER BY 3 DESC"
    )
    sup = sum(r["n"] for r in sup_rows)
    print(f"  superseded 非空     : {sup:,}（本脚本不写这一层；构成见下）")
    for r in sup_rows:
        print(f"      {r['source_system']:18} {str(r['source_version']):5} {r['n']:>8}")

    dist = await c.fetch(
        "SELECT unnest(topic_tags) AS t, count(*) AS n FROM evidence_documents "
        "WHERE source_system = ANY($1::text[]) AND status='active' "
        "GROUP BY 1 ORDER BY 2 DESC LIMIT 25",
        list(WANFANG_SOURCES),
    )
    print("\n=== topic 分布（active 万方）===")
    for r in dist:
        print(f"  {r['t']:<28} {r['n']:>9,}")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    return asyncio.run(run(a.dry_run, a.verify))


if __name__ == "__main__":
    sys.exit(main())
