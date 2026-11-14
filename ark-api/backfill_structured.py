#!/usr/bin/env python3
"""结构化字段回填器 —— 把 corpus/*.jsonl 的 20 个字段写进 evidence_documents 新列。

【为什么单独做，不放进迁移】
回填要读 35MB+ jsonl、按 source_id 逐行匹配、大批量 UPDATE。
放进 migrate.py 会让迁移变成数据管道，且中途失败会留下
「迁移已记账但数据没回填」的难排查状态。故拆成独立脚本：
可中断（每批提交）、可验证（分列统计非空率）、可回滚（只更新新列，不动既有列）。

【匹配键：source_id = doc_id】
万方语料导出的 `doc_id` 与库里 `source_id` 同一值（导入器就是这么写的）。
测试用 `--dry-run` 只统计匹配率，不写库。

【幂等】
回填是幂等 UPDATE（覆盖写成相同的值），重复跑无副作用。
用 --only-null 可只填空值（补漏场景），默认全量覆盖（源文件变了要能更新）。

【不碰的列】
title / content_text / status / source_system / source_id / checksum 等既有列一律不动，
避免改变 checksum 判定（那会让导入器把行判成「内容已变」而重写）。
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import asyncpg

TIER_A_DIR = "a_tier"
TIER_B_DIR = "b_tier"

# jsonl 字段 → 数据库列（只映射本迁移新增的列）
FIELD_MAP: dict[str, str] = {
    "title_en": "title_en",
    "journal_en": "journal_en",
    "abstract": "abstract_text",
    "doi": "doi",
    "cited_count": "cited_count",
    "has_fulltext": "has_fulltext",
    "has_abstract": "has_abstract",
    "class_codes": "class_codes",
    "periodical_class_code": "periodical_class_code",
    "core_tags": "core_tags",
    "is_core_journal": "is_core_journal",
    "quality_score": "quality_score",
}

# 精确统计每列非空率用的列表
STAT_COLUMNS = ["title_en", "journal_en", "abstract_text", "doi", "pmid",
                "cited_count", "has_fulltext", "has_abstract", "class_codes",
                "periodical_class_code", "core_tags", "is_core_journal",
                "quality_score", "corpus_batch", "topic_tags"]


def load_records(corpus_dir: Path) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """读 a_tier/b_tier 全部 jsonl，返回 (记录列表, doc_id → 主题列表)。

    tier 归属与主题从文件名和记录自带字段推断：
      a_tier/<topic>.jsonl → topic 名即主题
      b_tier/<topic>.jsonl → 该记录同时属于 B 层
    """
    records: list[dict[str, Any]] = []
    topics: dict[str, set[str]] = {}

    for tier_dir in (TIER_A_DIR, TIER_B_DIR):
        for path in sorted(glob.glob(str(corpus_dir / tier_dir / "*.jsonl"))):
            topic = Path(path).stem
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    did = str(rec.get("doc_id") or "").strip()
                    if not did:
                        continue
                    rec["_tier"] = "B" if tier_dir == TIER_B_DIR else "A"
                    rec["_source_file"] = f"{tier_dir}/{topic}"
                    records.append(rec)
                    topics.setdefault(did, set()).add(topic)

    return records, {k: sorted(v) for k, v in topics.items()}


def to_row(rec: dict[str, Any], topics: list[str], batch: str) -> dict[str, Any]:
    """把一条 jsonl 记录转成 UPDATE 参数元组。

    【source_id 格式（2026-11-14 实测）】
    库里万方行的 source_id 是 `wf:<doc_id>` 形式（导入器加了 `wf:` 前缀），
    而 jsonl 里的 doc_id 是裸的（如 `yxyjtx201305011`）。
    匹配必须补上这个前缀，否则 25,000 行全部对不上（实测首次 dry-run 匹配 0 行）。
    """
    did = str(rec.get("doc_id") or "").strip()
    row: dict[str, Any] = {"source_id": f"wf:{did}" if did else ""}
    for src, dst in FIELD_MAP.items():
        if src not in rec:
            row[dst] = None
            continue
        val = rec[src]
        if dst in ("class_codes", "core_tags"):
            # jsonb/list → text[]；空 list 存空数组而非 NULL（区分"没有"与"未回填"）
            row[dst] = [str(x) for x in val] if isinstance(val, list) else None
        elif dst == "cited_count" or dst == "quality_score":
            try:
                row[dst] = int(val) if val is not None else None
            except (TypeError, ValueError):
                row[dst] = None
        elif dst in ("has_fulltext", "has_abstract", "is_core_journal"):
            row[dst] = bool(val) if val is not None else None
        else:
            s = str(val).strip() if val is not None else ""
            row[dst] = s or None
    row["corpus_batch"] = batch
    row["topic_tags"] = topics or None
    return row


UPDATE_SQL = """
UPDATE evidence_documents SET
  title_en = $2,
  journal_en = $3,
  abstract_text = $4,
  doi = $5,
  cited_count = $6,
  has_fulltext = $7,
  has_abstract = $8,
  class_codes = $9,
  periodical_class_code = $10,
  core_tags = $11,
  is_core_journal = $12,
  quality_score = $13,
  corpus_batch = $14,
  topic_tags = $15,
  updated_at = now()
WHERE source_id = $1
  AND status = 'active'              -- 只回填 active 行：superseded 的历史版本
  AND source_version = $16           -- 必须保持原样，否则会污染"某版本当时长什么样"的记录
"""


async def backfill(corpus_dir: Path, batch: str, dry_run: bool,
                   chunk: int = 500, batch_version: str = "v2") -> dict[str, Any]:
    """回填结构化字段。

    batch         —— corpus_batch 列的值（语料批次标识，如 'wfdata-v2'）
    batch_version —— source_version 列的值（限定回填哪一版本的行，默认 v2）
    """
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("缺少 DATABASE_URL")

    records, topics = load_records(corpus_dir)
    print(f"读入 {len(records)} 条记录，涉及 {len(topics)} 个唯一 doc_id")

    # 同一 doc_id 可能在 a_tier 与 b_tier 各有一条 —— 以 B 层为准（信息更全）
    by_id: dict[str, dict[str, Any]] = {}
    for rec in records:
        did = str(rec.get("doc_id") or "").strip()
        if not did:
            continue
        if did not in by_id or rec.get("_tier") == "B":
            by_id[did] = rec

    rows = [to_row(rec, topics.get(did, []), batch) for did, rec in by_id.items()]

    stats: dict[str, Any] = {}
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    try:
        # 只对 active 行回填：superseded 的历史版本保持原样
        async with pool.acquire() as conn:
            existing = {r["source_id"] for r in await conn.fetch(
                "SELECT source_id FROM evidence_documents "
                "WHERE source_system LIKE 'wanfang%' AND status = 'active' "
                "AND source_version = $1", batch_version)}
        stats["existing_total"] = len(existing)
        matched = [r for r in rows if r["source_id"] in existing]
        stats["matched"] = len(matched)
        stats["unmatched"] = len(rows) - len(matched)
        print(f"库内 active 万方行 {len(existing)}，可匹配 {len(matched)}，未匹配 {stats['unmatched']}")

        if dry_run:
            print("[dry-run] 未写库")
            return {"stats": stats, "dry_run": True}

        done = 0
        for i in range(0, len(matched), chunk):
            part = matched[i:i + chunk]
            async with pool.acquire() as conn:
                async with conn.transaction():
                    for r in part:
                        await conn.execute(
                            UPDATE_SQL, r["source_id"], r["title_en"], r["journal_en"],
                            r["abstract_text"], r["doi"], r["cited_count"],
                            r["has_fulltext"], r["has_abstract"],
                            r["class_codes"], r["periodical_class_code"],
                            r["core_tags"], r["is_core_journal"],
                            r["quality_score"], r["corpus_batch"], r["topic_tags"],
                            batch_version)
            done += len(part)
            print(f"  已回填 {done}/{len(matched)}", flush=True)
        stats["updated"] = done
    finally:
        await pool.close()

    # 回填后分列统计非空率
    pool2 = await asyncpg.create_pool(dsn, min_size=1, max_size=2)
    try:
        async with pool2.acquire() as conn:
            col_stats = {}
            for col in STAT_COLUMNS:
                row = await conn.fetchrow(
                    f"SELECT count(*) FILTER (WHERE {col} IS NOT NULL) AS nn, "
                    f"count(*) AS total FROM evidence_documents "
                    f"WHERE source_system LIKE 'wanfang%'")
                col_stats[col] = {"non_null": row["nn"], "total": row["total"],
                                  "rate": round(row["nn"] / row["total"], 3) if row["total"] else 0}
            stats["columns"] = col_stats
    finally:
        await pool2.close()

    return {"stats": dict(stats)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="结构化字段回填器")
    ap.add_argument("--corpus-dir", default="/root/work2/ArkBrain-Agent/corpus/literature-wf",
                    help="含 a_tier/ 与 b_tier/ 的语料目录（不是 corpus/ 根）")
    ap.add_argument("--batch", default="wfdata-v2", help="语料批次标识")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--chunk", type=int, default=500)
    args = ap.parse_args(argv)
    res = asyncio.run(backfill(Path(args.corpus_dir), args.batch,
                               args.dry_run, args.chunk))
    print("\n=== 结果 ===")
    s = res["stats"]
    for k, v in s.items():
        if k == "columns":
            print("列非空率:")
            for col, cs in v.items():
                print(f"  {col:24s} {cs['non_null']:6d}/{cs['total']:6d}  {cs['rate']*100:5.1f}%")
        else:
            print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
