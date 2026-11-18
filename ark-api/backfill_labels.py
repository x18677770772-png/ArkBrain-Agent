#!/usr/bin/env python3
"""回填 relevance_level 与 hallmark_tags —— 不重抓，只重算。

## 为什么需要

`epmc_harvest_v2.py` 落盘时只填了 schema 字段，**没算判据**，
导致 37,000 条记录的 `relevance_level` 与 `hallmark_tags` 全为空。

后果不是「看起来不好看」，而是**证据链排序被破坏**：
`cross_lingual_evidence.score_candidate()` 的六维里有
    relevance    25 分（读 relevance_level）
    hallmark      9 分（读 hallmark_tags）
两维恒为 0 → 所有英文证据的分数精确等于 60.0 → Top8 无法区分高下。

实测症状（2026-11-18）：Top8 里前 5 条英文全是 `60.0分`，一模一样。

## 为什么不用重抓

判据是纯本地计算（`longevity_relevance.relevance_level` /
`tag_hallmarks`），不依赖网络，也不需要原始 API 响应 ——
落盘的 title/title_en/abstract/keywords 已经够算。
重抓 37,000 条要 ~9 分钟且浪费配额，重算只要几秒。

## 用法

    # 干跑，看会改多少
    python3 backfill_labels.py --dry-run

    # 正式回填（原子替换，先备份）
    python3 backfill_labels.py
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from longevity_relevance import relevance_level, tag_hallmarks


def relabel_one(rec: dict) -> tuple[str, list[str]]:
    """对一个落盘记录算判据。

    字段选择与抓取器保持一致：title + title_en + abstract + keywords。
    少一个字段会少命中（实测：只传 title+abstract 会漏掉英文标题里的标志词）。
    """
    src = {
        "title": rec.get("title") or "",
        "title_en": rec.get("title_en") or "",
        "abstract": rec.get("abstract") or "",
        "keywords": rec.get("keywords") or [],
    }
    return relevance_level(src), tag_hallmarks(src)


def backfill_file(path: Path, *, dry_run: bool) -> dict:
    """回填单个 jsonl，返回统计。"""
    stats = {"path": str(path), "total": 0, "changed_lv": 0,
             "changed_ht": 0, "bad_json": 0}
    tmp = None
    fh_out = None
    if not dry_run:
        tmp_fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        tmp = Path(tmp_name)
        fh_out = tmp.open("w", encoding="utf-8")

    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    stats["bad_json"] += 1
                    if fh_out:
                        fh_out.write(line + "\n")
                    continue
                stats["total"] += 1
                lv, ht = relabel_one(rec)
                if not rec.get("relevance_level") and lv:
                    stats["changed_lv"] += 1
                if not rec.get("hallmark_tags") and ht:
                    stats["changed_ht"] += 1
                # 已有值的也覆盖 —— 判据可能升级（补了英文词/词边界修正），
                # 留旧值会让同一库里新旧判据混用。
                rec["relevance_level"] = lv
                rec["hallmark_tags"] = ht
                if fh_out:
                    fh_out.write(json.dumps(rec, ensure_ascii=False) + "\n")
    finally:
        if fh_out:
            fh_out.close()

    if not dry_run and tmp is not None:
        # 先备份，再原子替换
        bak = path.with_suffix(path.suffix + f".bak-{datetime.now():%Y%m%d%H%M%S}")
        shutil.copy2(path, bak)
        tmp.replace(path)
        stats["backup"] = str(bak.name)
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description="回填判据标签")
    ap.add_argument("--base", default="corpus/literature-epmc-v2",
                    help="语料根目录")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    base = Path(args.base)
    if not base.exists():
        print(f"目录不存在: {base}", file=sys.stderr)
        return 2

    files = sorted(base.glob("*/records.jsonl"))
    if not files:
        print(f"{base} 下没有 */records.jsonl", file=sys.stderr)
        return 2

    print(f"{'干跑' if args.dry_run else '正式'}回填 {len(files)} 个文件\n")
    grand = {"total": 0, "changed_lv": 0, "changed_ht": 0, "bad_json": 0}
    print(f"{'主题':<16}{'条数':>7}{'补lv':>7}{'补标志':>7}")
    print("-" * 40)
    for f in files:
        st = backfill_file(f, dry_run=args.dry_run)
        for k in grand:
            grand[k] += st.get(k, 0)
        print(f"{f.parent.name:<16}{st['total']:>7}"
              f"{st['changed_lv']:>7}{st['changed_ht']:>7}")

    print("-" * 40)
    print(f"{'合计':<16}{grand['total']:>7}{grand['changed_lv']:>7}"
          f"{grand['changed_ht']:>7}")
    if grand["bad_json"]:
        print(f"⚠️ 坏行 {grand['bad_json']}")
    if not args.dry_run:
        print("\n✅ 已回填（原文件已带时间戳备份）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
