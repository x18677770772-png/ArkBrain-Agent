"""导入 europe_pmc 语料（corpus/literature-epmc-v2/*/records.jsonl）。

背景（2026-11-23 实测）：语料已抓 37,000 条（13 个主题 × records.jsonl），
但 DB 里 europe_pmc 只有 238 条 —— 抓取端落了盘，**导入端从来没跑过**。
上一轮「英文库 4,527+238 条是明显短板」的结论，根因就在这里。

设计要点：
1. **不新建 builder** —— 直接用 evidence_ingest.build_literature_row，
   它与 epmc-v2 的 schema 对齐（pmid/title/abstract/journal/year 同名）。
2. **source_id 用 pmid** —— 与既有 238 条同口径，重复的会走 upsert 更新，
   不会产生同源重复行（验收里会核对）。
3. **topic_tags 从记录自带的 topic_tags 取** —— epmc_harvest_v2 落盘时已写入，
   不像万方那样需要从索引回填。这一步漏了的话 topic 分布就是空的。
4. **验收判据**：active 行数 == 语料唯一 pmid 数（不是「跑完没报错」）。

用法：
    python3 ingest_epmc_v2.py --dry-run
    python3 ingest_epmc_v2.py --version v2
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
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

CORPUS_ROOT = REPO_ROOT / "corpus" / "literature-epmc-v2"
BATCH_SIZE = 1000


def load_records() -> list[dict]:
    """读所有主题目录的 records.jsonl，跳过坏的 JSON 行并计数。"""
    records: list[dict] = []
    bad = 0
    for p in sorted(glob.glob(str(CORPUS_ROOT / "*" / "records.jsonl"))):
        topic = Path(p).parent.name
        with open(p, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                r["_topic_dir"] = topic
                records.append(r)
    if bad:
        print(f"  ⚠ {bad} 行 JSON 解析失败已跳过")
    return records


def merge_by_source_id(records: list[dict], version: str) -> tuple[list[dict], int]:
    """按 source_id 合并多条记录，把 topic_tags 取并集。

    ⚠️ 为什么必须做：同一篇文献常被多个主题收录（37,000 行只有 28,468 个
    source_id）。upsert_rows 对「同三元组但 checksum 不同」的行是
    **跳过不覆盖**（skipped_conflict），所以直接导会出现「前 N 条入库、
    后面同 id 的其余主题全被丢弃」，topic 分布因此在主题间失真。

    合并后每个 source_id 一条记录：topic_tags 取并集，其余字段取第一条
    （同一 pmid 的 title/abstract 在源库是同一份，主题只是一张标签）。
    """
    import evidence_ingest as ei
    groups: dict[str, list[dict]] = {}
    for r in records:
        sid = ei.build_literature_row(r, version)["source_id"]
        groups.setdefault(sid, []).append(r)

    merged: list[dict] = []
    dup_groups = 0
    for sid, g in groups.items():
        if len(g) > 1:
            dup_groups += 1
        base = dict(g[0])
        topics = sorted({t for r in g for t in (r.get("topic_tags") or [])})
        dirs = sorted({str(r["_topic_dir"]) for r in g if r.get("_topic_dir")})
        base["topic_tags"] = topics
        base["_topic_dirs"] = dirs
        merged.append(base)
    return merged, dup_groups


async def main() -> int:
    ap = argparse.ArgumentParser(description="Europe PMC 语料导入")
    ap.add_argument("--version", default="v2", help="source_version（默认 v2）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    args = ap.parse_args()

    from db import create_pool
    import evidence_ingest as ei

    print("=" * 76)
    print(f"Europe PMC 语料导入  corpus={CORPUS_ROOT.name}  version={args.version}")
    print("=" * 76)

    records = load_records()
    print(f"  语料行数        : {len(records):,}")
    records, dup_groups = merge_by_source_id(records, args.version)
    print(f"  合并后唯一行    : {len(records):,}")
    print(f"  多主题重复合并  : {dup_groups:,} 组（topic_tags 已取并集）")

    # 主题覆盖
    from collections import Counter
    tc = Counter()
    for r in records:
        for t in (r.get("topic_tags") or []):
            tc[t] += 1
    print(f"  topic 覆盖      : {len(tc)} 个主题")
    for t, n in tc.most_common(15):
        print(f"    {t:<24} {n:>7,}")

    if args.dry_run:
        print("\n(dry-run：未写库)")
        return 0

    pool = await create_pool()
    started = time.time()
    grand = {"inserted": 0, "updated": 0, "skipped": 0}
    done = 0
    try:
        # ── 预筛：doi_pmid 全局唯一（不区分 source_system）
        # evidence_documents_doi_pmid_active_uidx 的谓词是
        #   doc_type='literature' AND doi_pmid_norm IS NOT NULL AND status='active'
        # 不区分 source_system → europe_pmc 的 pmid 若已被 cn_journal_en 占用，
        # 整批会 UniqueViolation 中断（实测 Key (doi_pmid_norm)=(42161847)）。
        # 处置：读一遍库里已占用的 doi_pmid，把冲突行跳过并计数（不静默）。
        async with pool.acquire() as conn:
            taken = {r["doi_pmid_norm"] for r in await conn.fetch(
                "SELECT doi_pmid_norm FROM evidence_documents "
                "WHERE doc_type='literature' AND status='active' "
                "AND doi_pmid_norm IS NOT NULL"
            )}
        print(f"  库内已占用 doi_pmid: {len(taken):,}")

        kept: list[dict] = []
        skipped_pmid: list[str] = []
        for r in records:
            pmid = ei.normalize_pmid(r.get("pmid"))
            if pmid and pmid in taken:
                skipped_pmid.append(pmid)
                continue
            kept.append(r)
            if pmid:
                taken.add(pmid)          # 本批内也去重
        print(f"  doi_pmid 冲突跳过: {len(skipped_pmid):,}")
        if skipped_pmid[:5]:
            print(f"    样例: {skipped_pmid[:5]}")
        print(f"  实际待导入      : {len(kept):,}")

        records = kept

        for i in range(0, len(records), args.batch_size):
            batch = records[i:i + args.batch_size]
            rows = []
            for r in batch:
                row = ei.build_literature_row(r, args.version)
                # build_literature_row 的 doc_key 只取 pmid，无 pmid 时给空串，
                # 而 validate_row 要求 doc_key 非空 → 13,624 条无 pmid 行会整批报错
                # (实测 ValueError: doc_key 为空（europe_pmc））。
                # 用 source_id 兜底：它本身是 pmid/pmcid/checksum 三选一，唯一性已保证。
                if not row.get("doc_key"):
                    row["doc_key"] = row["source_id"]
                # build_literature_row 不读 topic_tags，这里补上：
                # 不补的话 DB 的 topic_tags 列会是空的（万方踩过一次）
                row.setdefault("payload", {})
                row["payload"]["_derived"] = {
                    "topics": list(r.get("topic_tags") or []),
                    "hallmarks": list(r.get("hallmark_tags") or []),
                    "relevance": r.get("relevance_level"),
                    "corpus_batch": r.get("corpus_batch"),
                    "topic_dirs": r.get("_topic_dirs") or [r.get("_topic_dir")],
                }
                rows.append(row)
            async with pool.acquire() as conn:
                stats = await ei.upsert_rows(conn, rows)
            grand["inserted"] += stats["inserted"]
            grand["updated"] += stats["updated"]
            grand["skipped"] += stats["skipped_conflict"]
            done += len(batch)
            if (i // args.batch_size) % 5 == 0:
                print(f"  ... {done:,}/{len(records):,} "
                      f"新增 {grand['inserted']:,} 更新 {grand['updated']:,} "
                      f"跳过 {grand['skipped']:,} | {time.time() - started:.1f}s",
                      flush=True)
    finally:
        await pool.close()

    print(f"\n本轮写入: 新增 {grand['inserted']:,} / 更新 {grand['updated']:,} "
          f"/ 跳过 {grand['skipped']:,}，耗时 {(time.time() - started)/60:.1f} 分钟")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
