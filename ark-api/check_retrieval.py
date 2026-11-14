"""检索层体检 —— 只查库、不调模型，零成本评估新数据量的实际覆盖。

为什么要做：8.4 万条数据入库后，「检索能命中多少」和「命中质量如何」
决定了后续花百川钱的价值。如果检索层有短板，先修检索再花钱评测。

检查项：
1. 每个主题的召回量（对比抓取前的 2.5 万条基线）
2. 零召回问题占比（问题问得出来但库里检不到 → 语料缺口）
3. 召回结果的期刊分布（是否集中在少数几本刊）
4. 核心期刊占比（B 层数据是否真被优先召回）
5. 摘要完整度（注入 LLM 的上下文是否够长）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zh_retriever as zr  # noqa: E402

QUESTIONS = json.loads(Path("/tmp/rag_questions_200.json").read_text(encoding="utf-8"))


async def main() -> int:
    dsn = os.environ["DATABASE_URL"]
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    report = {"total": len(QUESTIONS), "zero": 0, "details": [],
              "journals": Counter(), "core_hits": 0, "total_hits": 0,
              "abstract_lens": []}

    async with pool.acquire() as conn:
        # 全库可检索文献量
        total_docs = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents "
            "WHERE status='active' AND doc_type='literature'")
        print(f"可检索文献总量: {total_docs}")

    for q in QUESTIONS:
        hits = await zr.retrieve(pool, q["question"], limit=5, doc_type="literature")
        n = len(hits)
        if n == 0:
            report["zero"] += 1
            report["details"].append({"q": q["question"], "topic": q["topic"],
                                      "hits": 0, "keywords": zr.extract_keywords(q["question"])})
            continue
        report["total_hits"] += n
        for h in hits:
            # journal 现在是独立列（0008 迁移加的），不在 payload 里
            j = h.get("journal") or (h.get("payload") or {}).get("journal") \
                if isinstance(h.get("payload"), dict) else h.get("journal")
            if j:
                report["journals"][str(j)] += 1
            # 核心期刊标记来自结构化列
            if h.get("is_core_journal"):
                report["core_hits"] += 1
            ab = str(h.get("abstract_text") or h.get("content_text") or "")
            report["abstract_lens"].append(len(ab))
        report["details"].append({"q": q["question"], "topic": q["topic"], "hits": n,
                                  "keywords": zr.extract_keywords(q["question"])})

    # 核心期刊召回占比（用新结构化列）
    async with pool.acquire() as conn:
        core_total = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE status='active' "
            "AND doc_type='literature' AND is_core_journal IS TRUE")
        active_total = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE status='active' "
            "AND doc_type='literature' AND is_core_journal IS NOT NULL")
    print(f"核心期刊: {core_total} / 已标注 {active_total}"
          f" ({core_total/active_total*100:.1f}%)" if active_total else "")

    print("\n=== 检索体检结果 ===")
    print(f"问题总数: {report['total']}")
    print(f"零召回: {report['zero']} ({report['zero']/report['total']*100:.1f}%)")
    print(f"平均召回: {report['total_hits'] / max(1, report['total'] - report['zero']):.1f} 条/题")
    print("\n零召回的问题（语料缺口）:")
    for d in report["details"]:
        if d["hits"] == 0:
            print(f"  [{d['topic']}] {d['q'][:32]}  关键词={d['keywords']}")
    print("\n命中期刊 TOP10:")
    for j, c in report["journals"].most_common(10):
        print(f"  {j[:28]:30s} {c}")
    print(f"\n期刊去重数: {len(report['journals'])}")
    await pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
