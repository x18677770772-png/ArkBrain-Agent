"""用本地语料的 core_tags 补齐库内 is_core_journal —— 零 API 成本。

【问题】库内 11,064 行 is_core_journal 为 NULL。其中 wanfang_zh / wanfang_zh_core
这两批的 payload 里其实没有 core_tags（抓取时把 mark 写进了本地 jsonl 的
core_tags 字段，入库时未映射）。所以拿本地文件对齐 doc_id 即可回填，
不需要重新调用万方。

【口径】严格沿用代码里既有的 CORE_STRICT = (PKU, CSCD, SCI, SSCI, A&HCI, NJU)。
ISTIC（中国科技核心）不属于严格口径，只用于 A 层质量打分（CORE_ALL），
故标 False —— 这与既有 design 一致，不是我新造的口径。
不引入猜测：core_tags 为空的标 False（该文献确实无核心标记）。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import asyncpg

DSN = os.environ["DATABASE_URL"]
CORPUS = Path("/root/work2/ArkBrain-Agent/corpus/literature-wf")
CORE_STRICT = ("PKU", "CSCD", "SCI", "SSCI", "A&HCI", "NJU")


def load_core_map() -> dict[str, tuple[bool, list[str]]]:
    """doc_id -> (是否严格核心, core_tags)。同时读 a_tier 和 b_tier。"""
    out: dict[str, tuple[bool, list[str]]] = {}
    for tier in ("a_tier", "b_tier"):
        d = CORPUS / tier
        if not d.exists():
            continue
        for f in sorted(d.glob("*.jsonl")):
            for line in f.open(encoding="utf-8"):
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                doc_id = str(rec.get("doc_id") or "")
                if not doc_id:
                    continue
                tags = rec.get("core_tags") or []
                if not isinstance(tags, list):
                    tags = [tags]
                tags = [str(t) for t in tags]
                is_core = any(t in CORE_STRICT for t in tags)
                # b_tier 覆盖 a_tier（同一条在两层都出现时以严格层结果为准）
                prev = out.get(doc_id)
                if prev is None or (is_core and not prev[0]):
                    out[doc_id] = (is_core, tags)
    return out


async def main() -> int:
    cmap = load_core_map()
    print(f"本地语料 core_tags 映射条数: {len(cmap):,}")
    strict_n = sum(1 for v in cmap.values() if v[0])
    print(f"  其中严格核心: {strict_n:,} / 非核心: {len(cmap)-strict_n:,}")

    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2)
    async with pool.acquire() as conn:
        before = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE is_core_journal IS NULL")
        print(f"\n执行前 is_core_journal NULL: {before:,}")

        updated_core = updated_false = 0
        # 分批更新：core=True 一批，False 一批，都带 doc_key 对齐
        docs = await conn.fetch("""
            SELECT id, payload->>'doc_id' AS doc_id
            FROM evidence_documents
            WHERE is_core_journal IS NULL
              AND source_system IN ('wanfang_zh','wanfang_zh_core')
        """)
        print(f"待更新且可对齐 doc_id 的行: {len(docs):,}")

        core_ids, false_ids, nomatch = [], [], 0
        for row in docs:
            did = row["doc_id"]
            if not did or did not in cmap:
                nomatch += 1
                continue
            if cmap[did][0]:
                core_ids.append(row["id"])
            else:
                false_ids.append(row["id"])

        if core_ids:
            updated_core = await conn.execute(
                "UPDATE evidence_documents SET is_core_journal = TRUE "
                "WHERE id = ANY($1::bigint[])", core_ids)
        if false_ids:
            updated_false = await conn.execute(
                "UPDATE evidence_documents SET is_core_journal = FALSE "
                "WHERE id = ANY($1::bigint[])", false_ids)

        print(f"\n  标为核心: {updated_core}")
        print(f"  标为非核心: {updated_false}")
        print(f"  本地无对应对照（保持 NULL）: {nomatch:,}")

        after = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE is_core_journal IS NULL")
        core_total = await conn.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE is_core_journal IS TRUE")
        print(f"\n执行后 is_core_journal NULL: {after:,}  (原 {before:,})")
        print(f"库内核心期刊总数: {core_total:,}")

        # 残留分布
        print("\n仍为 NULL 的来源分布：")
        for r in await conn.fetch("""
            SELECT source_system, count(*) AS n
            FROM evidence_documents WHERE is_core_journal IS NULL
            GROUP BY 1 ORDER BY 2 DESC"""):
            print(f"  {r['source_system']:18s} {r['n']:,}")
    await pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
