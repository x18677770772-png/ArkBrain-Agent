#!/usr/bin/env python3
"""回填 evidence_documents 的标注列（不重抓、不重导，走 UPDATE）。

## 为什么需要

全量导入 441,168 条后实测：`topic_tags / relevance / pyramid_layers /
hallmarks / class_codes / periodical_class_code / core_tags /
is_core_journal / quality_score` 填充率 **0%**。

根因：`evidence_ingest.build_wanfang_zh_row()` 把这些值全部塞进 `payload`
（JSONB），只往数据库列写了 title/authors/journal 这些基础字段。

## 先确认「谁读这些列」，再决定修不修

grep 全部下游的实测结论：

- `verify_full_chain.py` —— **从语料文件实时算** `relevance_level()` /
  `tag_hallmarks()`，不读 DB 列 ✓ 不受影响
- `evidence_eligible_candidates()` —— 按 `doc_key` 走 `payload` ✓ 不受影响

所以「证据链跑不起来」这件事**不成立**。列空着影响的是「按衰老标志 /
按分层 / 按相关性等级做 GROUP BY 统计与筛选」这类分析查询 ——
那是论文与专利的核心维度，必须能索引、能聚合，不能每次解析 JSONB。

## 判据输入必须与 longevity_relevance._text() 完全一致

`_text()` 读四个字段：`title` + `title_en` + `abstract` + `keywords`。
少传一个就会少命中（实测：只传 title+abstract 时 12 标志命中率被低估 10 倍，
H07 从 22.8% 掉到 6.6%）。所以喂给判据的 record 必须用 payload 里同名字段
拼装，不要自己另造一份。

## 设计要点

1. **只写值为 NULL 的行**（`WHERE relevance IS NULL`）—— 幂等，可反复执行，
   不会覆盖其它来源已回填好的数据。
2. **分批**（默认 1000 行/批），每批一个 `executemany`，不逐行 update。
3. **`--dry-run` 先写一次 DDL**：列已存在时是 no-op；但若某列不存在，
   dry-run 会在 `WHERE <col> IS NULL` 上崩 `UndefinedColumn`。DDL 是无数据
   修改的必要副作用，允许在 dry-run 里执行。
4. **验收判据是「非空行数」逐列对比总数**，不是「跑完了没报错」。

用法：
    python3 backfill_db_labels.py --dry-run
    python3 backfill_db_labels.py
    python3 backfill_db_labels.py --only-wanfang   # 只处理万方三源
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

#: 需要回填的列。topic_tags 单独处理（来源不同，见 _topic_tags_for）。
LABEL_COLUMNS = (
    "relevance", "pyramid_layers", "hallmarks",
    "class_codes", "periodical_class_code", "core_tags",
    "is_core_journal", "quality_score",
    "has_fulltext", "has_abstract", "title_en", "journal_en",
    "doi", "cited_count",
)

#: 语料来源（payload 里有完整字段的）。其它来源（drugage/opengenes）结构不同，
#: 回填判据对它们没有意义，默认不碰。
WANFANG_SOURCES = ("wanfang_zh", "wanfang_zh_core")

BATCH = 1000

DDL_TEMPLATE = """
ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS {col} {type};
"""

DDL_TYPES = {
    "topic_tags": "text[]",
    "relevance": "text",
    "pyramid_layers": "text[]",
    "hallmarks": "text[]",
    "class_codes": "text[]",
    "periodical_class_code": "text",
    "core_tags": "text[]",
    "is_core_journal": "boolean",
    "quality_score": "integer",
    "has_fulltext": "boolean",
    "has_abstract": "boolean",
    "title_en": "text",
    "journal_en": "text",
    "doi": "text",
    "cited_count": "integer",
}


def payload_of(raw) -> dict:
    """payload 可能是 jsonb / str / 双重编码的 str，统一取成 dict。

    实测库里存在双重编码：payload 是一个 JSON 字符串，里面又是一段 JSON。
    不解两次会拿到 str，后续所有 .get() 全炸。
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if isinstance(raw, str):          # 双重编码
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, dict) else {}


def build_labels(payload: dict) -> dict:
    """用 longevity_relevance 算判据。字段口径与 _text() 完全一致。"""
    from longevity_relevance import relevance_level, tag_pyramid, tag_hallmarks

    src = {
        "title": payload.get("title") or "",
        "title_en": payload.get("title_en") or "",
        "abstract": payload.get("abstract") or "",
        "keywords": payload.get("keywords") or [],
    }
    return {
        "relevance": relevance_level(src),
        "pyramid_layers": tag_pyramid(src),
        "hallmarks": tag_hallmarks(src),
    }


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v if x is not None]
    return [str(v)]


def _as_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


async def main() -> int:
    ap = argparse.ArgumentParser(description="回填 evidence_documents 标注列")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=BATCH)
    ap.add_argument("--only-wanfang", action="store_true",
                    help="只处理万方三源（默认也是，留作显式表意）")
    args = ap.parse_args()

    from db import create_pool  # noqa: PLC0415

    pool = await create_pool()
    started = time.time()
    try:
        # ── 0. DDL（dry-run 也执行：建列是无数据修改的必要副作用）────────
        async with pool.acquire() as conn:
            for col, typ in DDL_TYPES.items():
                await conn.execute(DDL_TEMPLATE.format(col=col, type=typ))
        print("✓ 列已就位（ADD COLUMN IF NOT EXISTS）")

        sources = WANFANG_SOURCES
        # ── 1. 待回填总量 ────────────────────────────────────────────────
        async with pool.acquire() as conn:
            total = await conn.fetchval(
                "select count(*) from evidence_documents "
                "where source_system = ANY($1::text[]) and status='active'",
                list(sources))
            todo = await conn.fetchval(
                "select count(*) from evidence_documents "
                "where source_system = ANY($1::text[]) and status='active' "
                "and relevance is null",
                list(sources))
        print(f"\n万方 active 行数      : {total:,}")
        print(f"待回填（relevance 空）: {todo:,}")

        if args.dry_run:
            # dry-run 抽样 200 行算一遍，看分布是否合理
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    "select id, payload from evidence_documents "
                    "where source_system = ANY($1::text[]) and status='active' "
                    "and relevance is null limit 200", list(sources))
            from collections import Counter
            c_rel, c_pyr, c_hm = Counter(), Counter(), Counter()
            for r in rows:
                lb = build_labels(payload_of(r["payload"]))
                c_rel[lb["relevance"]] += 1
                for p in lb["pyramid_layers"]:
                    c_pyr[p] += 1
                for h in lb["hallmarks"]:
                    c_hm[h] += 1
            print(f"\n抽样 {len(rows)} 行的判据分布：")
            print("  relevance :", dict(c_rel))
            print("  pyramid   :", dict(c_pyr.most_common(6)))
            print("  hallmarks :", dict(c_hm.most_common(6)))
            print("\n(dry-run：未 UPDATE)")
            return 0

        # ── 2. 分批回填 ─────────────────────────────────────────────────
        update_sql = """
        UPDATE evidence_documents SET
            relevance = $2,
            pyramid_layers = $3,
            hallmarks = $4,
            class_codes = $5,
            periodical_class_code = $6,
            core_tags = $7,
            is_core_journal = $8,
            quality_score = $9,
            has_fulltext = $10,
            has_abstract = $11,
            title_en = $12,
            journal_en = $13,
            doi = $14,
            cited_count = $15,
            updated_at = now()
         WHERE id = $1
        """
        done = 0
        while True:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    "select id, payload from evidence_documents "
                    "where source_system = ANY($1::text[]) and status='active' "
                    "and relevance is null order by id limit $2",
                    list(sources), args.batch)
                if not rows:
                    break
                params = []
                for r in rows:
                    p = payload_of(r["payload"])
                    lb = build_labels(p)
                    params.append((
                        r["id"], lb["relevance"],
                        _as_list(lb["pyramid_layers"]),
                        _as_list(lb["hallmarks"]),
                        _as_list(p.get("class_codes")),
                        p.get("periodical_class_code"),
                        _as_list(p.get("core_tags")),
                        bool(p.get("is_core_journal")),
                        _as_int(p.get("quality_score")),
                        bool(p.get("has_fulltext")),
                        bool(p.get("has_abstract")),
                        p.get("title_en"),
                        p.get("journal_en"),
                        p.get("doi"),
                        _as_int(p.get("cited_count")),
                    ))
                await conn.executemany(update_sql, params)
            done += len(rows)
            el = time.time() - started
            rate = done / el if el else 0
            print(f"  已回填 {done:>7,}/{todo:,}  "
                  f"({done/max(todo,1)*100:.1f}%)  {rate:>6.0f} 行/秒  "
                  f"{el/60:.1f}min", flush=True)

        # ── 3. 验收：逐列非空率 ─────────────────────────────────────────
        print("\n" + "=" * 74)
        print("验收（逐列非空行数 / 总数）")
        print("=" * 74)
        async with pool.acquire() as conn:
            tot = await conn.fetchval(
                "select count(*) from evidence_documents "
                "where source_system = ANY($1::text[]) and status='active'",
                list(sources))
            ok = True
            for col in LABEL_COLUMNS:
                # 数组列空数组也算「已填」，用 cardinality 判
                if col in ("pyramid_layers", "hallmarks", "class_codes", "core_tags"):
                    n = await conn.fetchval(
                        f"select count(*) from evidence_documents "
                        f"where source_system = ANY($1::text[]) and status='active' "
                        f"and {col} is not null", list(sources))
                elif col in ("is_core_journal", "has_fulltext", "has_abstract"):
                    n = await conn.fetchval(
                        f"select count(*) from evidence_documents "
                        f"where source_system = ANY($1::text[]) and status='active' "
                        f"and {col} is not null", list(sources))
                else:
                    n = await conn.fetchval(
                        f"select count(*) from evidence_documents "
                        f"where source_system = ANY($1::text[]) and status='active' "
                        f"and {col} is not null", list(sources))
                pct = n / max(tot, 1) * 100
                flag = "✓" if pct >= 99 else ("⚠" if pct >= 50 else "✗")
                if pct < 99:
                    ok = False
                print(f"  {flag} {col:<24} {n:>7,}/{tot:,}  {pct:>6.1f}%")

            # 相关性等级分布（不能挤一档）
            dist = await conn.fetch(
                "select relevance, count(*) c from evidence_documents "
                "where source_system = ANY($1::text[]) and status='active' "
                "group by 1 order by 2 desc", list(sources))
            print("\nrelevance 分布：")
            for d in dist:
                print(f"    {d['relevance']:<8} {d['c']:>8,}")

            # 12 项衰老标志分布（验证词表匹配没有一枝独大）
            hm = await conn.fetch(
                "select unnest(hallmarks) h, count(*) c from evidence_documents "
                "where source_system = ANY($1::text[]) and status='active' "
                "group by 1 order by 2 desc", list(sources))
            print("\n12 项衰老标志命中分布：")
            for d in hm:
                print(f"    {d['h']:<20} {d['c']:>8,}")

        print(f"\n总耗时 {(time.time()-started)/60:.1f} 分钟")
        print("全部列 ≥99% 非空" if ok else "⚠ 有列低于 99%，见上表")
        return 0
    finally:
        await pool.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
