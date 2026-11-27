#!/usr/bin/env python3
"""万方中文语料全量导入器（分批 + 同源旧版本退役）。

【为什么另写一个，而不是直接用 evidence_ingest.py 的 --limit 0】
evidence_ingest.py 是为小样本验证设计的：collect_rows() 会把语料全部
读进内存再 upsert_rows() 逐条写。对 335,249 条（payload 平均 1.8KB）
意味着峰值内存约 600MB-1GB，而 upsert_rows 是**单条 fetchrow 串行**，
实测 2,000 条要 25 秒 → 全量 33.5 万条约 70 分钟，且中途失败没有断点。
本脚本改成：
  · 逐文件、逐批（默认 2000 条）流式读，峰值内存只有一批；
  · 每批 executemany 写（不是逐条 fetchrow）；
  · 断点续传：已导过的主题/批次记在 progress 文件，重跑只补未完成的。

【关键修复：同源旧版本退役】
evidence_ingest.py 的 retire_other_tier() 只退役「其它内容层级」
（cn_journal_zh/en/meta 之间互斥），**不退役同一 source_system 的旧版本**。
实测：v2 的 39,446 条与 v3 落库后的 300 条 source_id 完全相同，
但两行都 status='active' —— 检索会让同一篇文献出现两次。
（库内现状：v1 20,000 已 superseded，v2 39,446 active，v3 300 active）
本脚本在导入新版本前，把同 source_system + 同 source_id 的旧版本
status 置为 'superseded'，只动 status（可写列），不动冻结四元组。

【分批策略】
语料目录是 a_tier/ 15 个主题文件 + b_tier/ 15 个（b 是核心期刊的重复份）。
· a_tier 全量导入（subject = wanfang_zh）
· b_tier 全量导入（subject = wanfang_zh_core，只有核心期刊）
两者 source_system 不同、三元组不同，互不冲突。

用法：
    python3 ingest_full_wanfang.py --dry-run
    python3 ingest_full_wanfang.py --version v3
    python3 ingest_full_wanfang.py --version v3 --retire-old   # 导入前退役同源旧版本
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

CORPUS_DIR = REPO_ROOT / "corpus" / "literature-wf"
PROGRESS_PATH = HERE / ".ingest_full_progress.json"

#: 每批多少条。2000 条 × 平均 1.8KB payload ≈ 3.6MB，内存压力很小。
BATCH_SIZE = 2000


def load_jsonl_records(path: Path) -> list[dict]:
    rows = []
    bad = 0
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1
    if bad:
        print(f"  ⚠ {path.name}: {bad} 行解析失败已跳过")
    return rows


def iter_batches(records: list[dict], size: int):
    for i in range(0, len(records), size):
        yield records[i:i + size]


#: PG 的 TEXT/JSONB 列不接受 NUL（0x00），会抛
#: CharacterNotInRepertoireError: invalid byte sequence for encoding "UTF8": 0x00
#: 实测语料里有 26 条（共 46.8 万条）万方摘要含脏 NUL 字符（源库抓取时就带进来）。
#: 清洗放在**写入层**而不是改语料文件：语料是抓取原样，属于审计留痕，
#: 不能因为入库要求就篡改原始数据；而 NUL 在正文里没有任何语义价值。
def strip_nul(obj):
    """递归剔除字符串里的 NUL 字符。"""
    if isinstance(obj, str):
        return obj.replace("\x00", "") if "\x00" in obj else obj
    if isinstance(obj, dict):
        return {strip_nul(k): strip_nul(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [strip_nul(v) for v in obj]
    return obj


def load_progress() -> dict:
    if PROGRESS_PATH.exists():
        try:
            return json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {}


def save_progress(p: dict) -> None:
    PROGRESS_PATH.write_text(json.dumps(p, ensure_ascii=False, indent=2),
                            encoding="utf-8")


async def retire_same_source_old_versions(conn, source_system: str,
                                          new_version: str) -> int:
    """把同一 source_system 下、非新版本身的 active 行置为 superseded。

    只动 status（0003 迁移明确 status 仍可写），冻结四元组不碰。
    """
    sql = """
    UPDATE evidence_documents
       SET status = 'superseded', updated_at = now()
     WHERE source_system = $1
       AND source_version <> $2
       AND status = 'active'
       AND source_id IN (
           SELECT DISTINCT source_id FROM evidence_documents
            WHERE source_system = $1 AND source_version = $2
       )
    RETURNING id
    """
    recs = await conn.fetch(sql, source_system, new_version)
    return len(recs)


async def main() -> int:
    ap = argparse.ArgumentParser(description="万方中文语料全量导入")
    ap.add_argument("--version", default="v3", help="source_version（默认 v3）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    ap.add_argument("--retire-old", action="store_true",
                    help="导入后退役同源旧版本 active 行")
    ap.add_argument("--tiers", default="a_tier,b_tier",
                    help="要导入的层，逗号分隔")
    ap.add_argument("--topics", default="",
                    help="只导指定主题（逗号分隔文件名词干，如 anti_aging）")
    ap.add_argument("--corpus", default="literature-wf",
                    help="语料批次目录名（corpus/ 下），如 literature-wf-acc2。"
                         "不同批次主题集不同：acc2 独有 sleep/psychology/hormone/"
                         "skin_aging/social，主批次没有")
    args = ap.parse_args()

    # 延迟导入，避免 --dry-run 时依赖 asyncpg
    from db import create_pool  # noqa: PLC0415
    import evidence_ingest as ei  # noqa: PLC0415

    tiers = [t.strip() for t in args.tiers.split(",") if t.strip()]
    progress = load_progress()
    # run_key 必须带批次：两个批次有同名主题文件（如 senescence），
    # 否则 acc2 看到主批次的 [skip] 直接跳过整文件，等于没导。
    run_key = f"wanfang:{args.corpus}:{args.version}"
    corpus_dir = REPO_ROOT / "corpus" / args.corpus
    if not corpus_dir.is_dir():
        print(f"✗ 语料批次目录不存在: {corpus_dir}")
        return 1

    print("=" * 76)
    print(f"万方中文语料全量导入  corpus={args.corpus}  version={args.version}  tiers={tiers}")
    print(f"批次大小={args.batch_size}  断点={PROGRESS_PATH.name}")
    print("=" * 76)

    # ── 统计与建行 ────────────────────────────────────────────────────
    plan = {}
    topics_filter = {t.strip() for t in args.topics.split(",") if t.strip()}
    for tier in tiers:
        d = corpus_dir / tier
        files = sorted(d.glob("*.jsonl"))
        if topics_filter:
            files = [f for f in files if f.stem in topics_filter]
            if not files:
                print(f"  ⚠ {tier} 下没有匹配 {topics_filter} 的文件")
                continue
        total = sum(sum(1 for _ in f.open(encoding="utf-8", errors="replace"))
                    for f in files)
        plan[tier] = (files, total)
        print(f"  {tier:<10} {len(files)} 个文件  {total:>8,} 条")

    if not plan:
        print("✗ 没有可导入的文件")
        return 1

    if args.dry_run:
        print("\n(dry-run：未写库)")
        return 0

    pool = await create_pool()
    started = time.time()
    grand = {"inserted": 0, "updated": 0, "skipped": 0}

    try:
        for tier in tiers:
            files, total = plan[tier]
            source_system = (ei.WANFANG_CORE_SOURCE_SYSTEM if tier == "b_tier"
                             else ei.WANFANG_SOURCE_SYSTEM)
            builder = (ei.build_wanfang_core_row if tier == "b_tier"
                       else ei.build_wanfang_zh_row)
            print(f"\n── {tier} → source_system={source_system} ──")

            for fi, f in enumerate(files, 1):
                key = f"{run_key}:{tier}:{f.name}"
                done_n = progress.get(key, {}).get("done_rows", 0)
                cur_rows = sum(1 for _ in f.open(encoding="utf-8", errors="replace"))
                # 【不能只看 done 就整文件跳过】抓取会在两次入库之间往同一文件
                # 追加数据（如 psychology 从 72,205 长到 77,845）。若只认 done，
                # 增量会被静默漏掉，且报告显示「新增 0」让人以为已同步。
                # 判据改为：done 且已导行数 >= 当前行数 才算真完成。
                if progress.get(key, {}).get("done") and done_n >= cur_rows:
                    print(f"  [skip] {f.name} 已完成过（{done_n:,}/{cur_rows:,} 行）")
                    continue
                if done_n and done_n < cur_rows:
                    print(f"  [补增量] {f.name} 上次导到 {done_n:,} 行，"
                          f"现 {cur_rows:,} 行，补 {cur_rows - done_n:,} 条")

                records = load_jsonl_records(f)
                if done_n:
                    records = records[done_n:]
                    print(f"  [续跑] {f.name} 从第 {done_n:,} 条继续")

                file_start = len(records)
                processed = 0
                for batch in iter_batches(records, args.batch_size):
                    rows = [strip_nul(builder(r, args.version)) for r in batch]
                    async with pool.acquire() as conn:
                        stats = await ei.upsert_rows(conn, rows)
                    grand["inserted"] += stats["inserted"]
                    grand["updated"] += stats["updated"]
                    grand["skipped"] += stats["skipped_conflict"]
                    processed += len(batch)
                    progress[key] = {"done": False,
                                     "done_rows": done_n + processed,
                                     "total_rows": done_n + file_start}
                    save_progress(progress)
                    el = time.time() - started
                    print(f"    {f.name} {processed:>5}/{file_start:<5} "
                          f"新增{stats['inserted']:>4} 跳过{stats['skipped_conflict']:>4} "
                          f"| 累计 {grand['inserted']:>7,} | {el/60:.1f}min", flush=True)

                progress[key]["done"] = True
                save_progress(progress)
                print(f"  ✓ {f.name} 完成 ({fi}/{len(files)})")

        # ── 退役同源旧版本 ────────────────────────────────────────────
        if args.retire_old:
            print("\n── 退役同源旧版本 active 行 ──")
            async with pool.acquire() as conn:
                for tier in tiers:
                    ss = (ei.WANFANG_CORE_SOURCE_SYSTEM if tier == "b_tier"
                          else ei.WANFANG_SOURCE_SYSTEM)
                    n = await retire_same_source_old_versions(
                        conn, ss, args.version)
                    print(f"  {ss}: 退役 {n:,} 行（version≠{args.version}）")

        # ── 事后核对 ─────────────────────────────────────────────────
        print("\n" + "=" * 76)
        print("核对")
        print("=" * 76)
        async with pool.acquire() as conn:
            rows = await conn.fetch("""
                select source_system, source_version, status, count(*) c
                  from evidence_documents group by 1,2,3 order by 1,2,3""")
            for r in rows:
                print(f"  {r['source_system']:<20} {r['source_version']:<6} "
                      f"{r['status']:<12} {r['c']:>8,}")
            dup = await conn.fetchval("""
                select count(*) from (
                  select source_system, source_id from evidence_documents
                   where status='active' group by 1,2 having count(*)>1) t""")
            total_active = await conn.fetchval(
                "select count(*) from evidence_documents where status='active'")
        print(f"\n  active 总行数            : {total_active:,}")
        print(f"  active 里同源同 id 重复  : {dup:,}  "
              f"{'✓ 无重复' if dup == 0 else '✗ 有重复！'}")
        print(f"  总耗时                   : {(time.time()-started)/60:.1f} 分钟")
        print(f"  本轮写入                 : 新增 {grand['inserted']:,} / "
              f"更新 {grand['updated']:,} / 跳过 {grand['skipped']:,}")

    finally:
        await pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
