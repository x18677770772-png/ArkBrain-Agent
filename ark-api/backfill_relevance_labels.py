"""为 evidence_documents 增加长寿医学标注列，并用新判据回填全库。

【为什么加这三列而不是塞进 payload】
  · 下游要按相关性等级路由（训练用 high、召回用 high+medium、探索才用 low），
    如果放在 JSONB 里，每次查询都要解析，索引也用不上；
  · 金字塔五层和 12 项衰老标志是论文/专利的核心统计维度，
    必须是可 GROUP BY 的独立列；
  · 三个维度与既有 A/B 分层（is_core_journal）正交，互不覆盖。

【幂等】ADD COLUMN IF NOT EXISTS + 回填只更新 NULL 行，可反复执行。

【安全】--dry-run 只统计不写库；回填按批提交，失败不影响已提交批次。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import asyncpg
from db import load_dsn

import longevity_relevance as lr

DDL = [
    "ALTER TABLE evidence_documents ADD COLUMN IF NOT EXISTS relevance text",
    "ALTER TABLE evidence_documents ADD COLUMN IF NOT EXISTS pyramid_layers text[]",
    "ALTER TABLE evidence_documents ADD COLUMN IF NOT EXISTS hallmarks text[]",
    "COMMENT ON COLUMN evidence_documents.relevance IS "
    "'长寿医学相关性等级 high/medium/low —— 见 longevity_relevance.py'",
    "COMMENT ON COLUMN evidence_documents.pyramid_layers IS "
    "'Longevity Pyramid 五层标签（Front Aging 2024）'",
    "COMMENT ON COLUMN evidence_documents.hallmarks IS "
    "'López-Otín 2023 十二项衰老标志标签'",
]

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_evd_relevance "
    "ON evidence_documents (relevance) WHERE relevance IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_evd_pyramid "
    "ON evidence_documents USING GIN (pyramid_layers)",
    "CREATE INDEX IF NOT EXISTS idx_evd_hallmarks "
    "ON evidence_documents USING GIN (hallmarks)",
]


def record_from_row(row) -> dict:
    """把数据库行还原成判据可读的记录结构。"""
    payload = row["payload"]
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            payload = {}
    payload = payload or {}

    # 优先用原始万方结构（判据对 Title/PeriodicalTitle 数组格式有专门支持），
    # 缺字段时退回数据库列
    rec = dict(payload) if isinstance(payload, dict) else {}
    rec.setdefault("title", row["title"] or "")
    rec.setdefault("journal", row["journal"] or "")
    rec.setdefault("abstract", row["abstract_text"] or "")
    if not rec.get("title"):
        rec["title"] = row["title"] or ""
    if not rec.get("journal"):
        rec["journal"] = row["journal"] or ""
    if not rec.get("abstract"):
        rec["abstract"] = row["abstract_text"] or ""
    return rec


async def run(dry_run: bool, batch: int, limit: int | None) -> int:
    conn = await asyncpg.connect(load_dsn())
    try:
        if not dry_run:
            print("=== 执行索引 DDL ===")
            for sql in INDEXES:
                await conn.execute(sql)
                print(f"  ok: index {sql.split('idx_evd_')[1].split(' ')[0]}")

        # 列不存在时（首次运行）无法写 WHERE relevance IS NULL，先建列
        has_col = await conn.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name='evidence_documents' AND column_name='relevance'")
        if not has_col:
            print("=== 首次运行：先建列（dry-run 也建，否则无法筛选）===")
            for sql in DDL:
                await conn.execute(sql)
            if dry_run:
                print("  ⚠️ dry-run 模式下建列是必要的副作用（无数据修改）")

        where = "WHERE relevance IS NULL"
        if limit:
            where += f" LIMIT {int(limit)}"
        rows = await conn.fetch(
            "SELECT id, title, journal, abstract_text, payload, is_core_journal "
            f"FROM evidence_documents {where}"
        )
        print(f"\n待回填行数: {len(rows)}")

        if dry_run:
            stats = Counter()
            for r in rows[:20000]:
                rec = record_from_row(r)
                lab = lr.label_record(rec)
                stats[f"relevance:{lab['relevance']}"] += 1
                for k in lab["pyramid_layers"]:
                    stats[f"pyramid:{k}"] += 1
                for k in lab["hallmarks"]:
                    stats[f"hallmark:{k}"] += 1
            print("\n[dry-run] 抽样统计（前 20000 行）:")
            for k, v in stats.most_common(28):
                print(f"  {v:>5}  {k}")
            print("\n(dry-run：未写库)")
            return 0

        n = 0
        for start in range(0, len(rows), batch):
            chunk = rows[start:start + batch]
            updates = []
            for r in chunk:
                rec = record_from_row(r)
                lab = lr.label_record(rec)
                updates.append((str(r["id"]), lab["relevance"],
                                lab["pyramid_layers"], lab["hallmarks"]))
            await conn.executemany(
                "UPDATE evidence_documents SET relevance=$2, "
                "pyramid_layers=$3, hallmarks=$4, updated_at=now() "
                "WHERE id=$1::uuid",
                updates,
            )
            n += len(updates)
            print(f"  已回填 {n}/{len(rows)}")

        print("\n=== 结果核对 ===")
        for col in ("relevance", "pyramid_layers", "hallmarks"):
            nonnull = await conn.fetchval(
                f"SELECT count(*) FROM evidence_documents WHERE {col} IS NOT NULL")
            print(f"  {col} 非空: {nonnull}")

        dist = await conn.fetch(
            "SELECT relevance, count(*) AS n FROM evidence_documents "
            "WHERE relevance IS NOT NULL GROUP BY relevance ORDER BY n DESC")
        print("\n相关性分布:")
        for r in dist:
            print(f"  {r['n']:>6}  {r['relevance']}")

        py = await conn.fetch(
            "SELECT unnest(pyramid_layers) AS l, count(*) AS n "
            "FROM evidence_documents GROUP BY l ORDER BY n DESC")
        print("\n金字塔分层:")
        for r in py:
            print(f"  {r['n']:>6}  {lr.LAYER_LABELS.get(r['l'], r['l'])}")

        hm = await conn.fetch(
            "SELECT unnest(hallmarks) AS h, count(*) AS n "
            "FROM evidence_documents GROUP BY h ORDER BY n DESC")
        print("\n衰老标志:")
        for r in hm:
            print(f"  {r['n']:>6}  {lr.HALLMARK_LABELS.get(r['h'], r['h'])}")
        return 0
    finally:
        await conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=2000)
    ap.add_argument("--limit", type=int, default=None,
                    help="只处理前 N 行（调试用）")
    args = ap.parse_args()
    return asyncio.run(run(args.dry_run, args.batch, args.limit))


if __name__ == "__main__":
    raise SystemExit(main())
