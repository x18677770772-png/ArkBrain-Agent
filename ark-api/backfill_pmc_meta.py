"""回填 PMC 已落盘记录的 journal/year/doi/pmid —— 这些字段旧解析器没抓。

背景：2026-11-16 实测 1,800 篇 PMC 全文的 `journal` 字段 **100% 为空**，
因为原 `xml_to_text()` 只提取 article-title/abstract/body，
没有解析 JATS 的 `<journal-meta>` 与 `<article-meta>`。
入库时 `journal`/`pub_year` 是必填项，空值等于丢掉「按刊名/年份筛选」两个维度。

回填策略：**不重抓 XML**（1,800 篇 ≈ 440MB 下载量），
而是利用记录里已有的 `sections`/标题信息无法反推刊名 —— 所以必须重新取 XML。
但只取 XML 的头部（journal-meta + article-meta 在文件最前面），
不需要下载整个文件后再解析正文。

实际上 Europe PMC 的 fullTextXML 是一次性返回完整 XML 的，
无法部分下载，所以这里仍然全量取，但**只解析元数据**、不重复写正文，
且并发限速 5 路，1,800 篇约 15-20 分钟。

用法：
    python3 backfill_pmc_meta.py --dry-run   # 先测 20 篇看命中率
    python3 backfill_pmc_meta.py             # 全量回填
"""
import argparse
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, "/root/work2/ArkBrain-Agent/ark-api")

import pmc_harvest as ph  # noqa: E402

LOCK = threading.Lock()
STATS = {"seen": 0, "filled_journal": 0, "filled_year": 0,
         "filled_doi": 0, "failed": 0, "no_xml": 0}


def backfill_one(pmcid: str) -> dict[str, str]:
    """取 XML 只为解析元数据（journal/year/doi/pmid）。"""
    xml = ph.fulltext_xml(pmcid)
    if not xml:
        with LOCK:
            STATS["no_xml"] += 1
        return {}
    try:
        parsed = ph.xml_to_text(xml)
    except Exception:
        with LOCK:
            STATS["failed"] += 1
        return {}
    return {k: parsed.get(k, "") for k in ("journal", "year", "doi", "pmid", "issn")}


def process_file(path: Path, workers: int, dry_run: bool,
                 sample: int | None) -> None:
    records = []
    for line in path.open(encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue

    need = [r for r in records if not r.get("journal")]
    print(f"\n{path.name}: 共 {len(records)} 篇，journal 空 {len(need)} 篇")
    if not need:
        return
    if sample:
        need = need[:sample]

    def work(rec: dict) -> dict:
        meta = backfill_one(rec["pmcid"])
        with LOCK:
            STATS["seen"] += 1
            if meta.get("journal"):
                STATS["filled_journal"] += 1
            if meta.get("year"):
                STATS["filled_year"] += 1
            if meta.get("doi"):
                STATS["filled_doi"] += 1
            if STATS["seen"] % 50 == 0:
                print(f"  进度 {STATS['seen']}/{len(need)}  "
                      f"journal 命中 {STATS['filled_journal']}  "
                      f"无XML {STATS['no_xml']}")
        return meta

    with ThreadPoolExecutor(max_workers=workers) as ex:
        metas = list(ex.map(work, need))

    # 合并回记录
    meta_by_id = {rec["pmcid"]: m for rec, m in zip(need, metas)}
    for rec in records:
        m = meta_by_id.get(rec["pmcid"])
        if not m:
            continue
        for k in ("journal", "year", "doi", "pmid", "issn"):
            if not rec.get(k) and m.get(k):
                rec[k] = m[k]

    if dry_run:
        print(f"  [dry-run] 不写回（已解析 {len(metas)} 篇）")
        return

    # 备份 + 原子替换
    backup = path.with_suffix(".jsonl.bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    tmp.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser(description="回填 PMC 记录的 journal/year/doi")
    ap.add_argument("--dir", default="/root/work2/ArkBrain-Agent/corpus/literature-pmc")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", type=int, default=None,
                    help="每个文件只测前 N 篇（配合 --dry-run 快速验命中率）")
    args = ap.parse_args()

    d = Path(args.dir)
    files = sorted(p for p in d.glob("*.jsonl"))
    if not files:
        print(f"✗ {d} 下没有 jsonl", file=sys.stderr)
        return 1

    # 清掉 .bak 的干扰（glob 已排除，但防 dtmp）
    for p in files:
        process_file(p, args.workers, args.dry_run, args.sample)

    print("\n" + "=" * 70)
    print(f"处理 {STATS['seen']} 篇 | journal 回填 {STATS['filled_journal']} "
          f"| year {STATS['filled_year']} | doi {STATS['filled_doi']}")
    print(f"无 XML {STATS['no_xml']} | 解析失败 {STATS['failed']}")
    if args.dry_run:
        print("（dry-run：未写回任何文件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
