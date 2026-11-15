"""用新判据对 rejected.jsonl 全量重判 —— 零 API 成本。

【为什么零成本】rejected.jsonl 存的是**完整记录**（摘要、关键词、分类号、被引数全在），
当初可能是为了排查方便这么设计的，但它成了这次判据修正的救命设计：
修正规则后直接对本地文件重跑即可，不需要再调用万方 API（1.7 万条重抓要 ¥170）。

【做什么】
1. 用 longevity_relevance 的判据重判每条 rejected 记录
2. 通过者补打三级标签（relevance / pyramid_layers / hallmarks）
3. 按原 a_tier/.b_tier 分层规则写入对应 jsonl（B 层要求核心期刊）
4. 未通过者写入新的 rejected 文件（保留原文件，不覆盖）
5. 产出统计报告，含**逐条可核对的抽查样本**

【安全设计】
· 不删任何原文件；输出到 `<out-dir>/rematch/` 子目录
· 支持 --dry-run 只统计不写文件
· 支持 --sample 对每条判定给出随机抽查，便于人工验收
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import longevity_relevance as lr
from wfdata_tiering import CORE_STRICT, core_tags, TIER_A, TIER_B


def main() -> int:
    ap = argparse.ArgumentParser(description="rejected 全量重判（零成本）")
    ap.add_argument("--in-dir", default="/root/work2/ArkBrain-Agent/corpus/literature-wf",
                    help="语料根目录（含 rejected.jsonl 与 a_tier/b_tier）")
    ap.add_argument("--out-dir", default=None,
                    help="输出目录，默认 <in-dir>/rematch")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写文件")
    ap.add_argument("--sample", type=int, default=10, help="每类抽查样本数")
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()

    in_dir = Path(args.in_dir)
    out_dir = Path(args.out_dir or (in_dir / "rematch"))
    rej_path = in_dir / "rejected.jsonl"
    if not rej_path.exists():
        print(f"✗ 找不到 {rej_path}")
        return 1

    rng = random.Random(args.seed)
    stats = Counter()
    kept_by_tier: dict[str, list] = defaultdict(list)
    still_rejected: list = []
    samples: dict[str, list] = defaultdict(list)
    reason_counter = Counter()
    tag_counter = {"pyramid": Counter(), "hallmark": Counter(), "relevance": Counter()}
    seen_ids: set[str] = set()
    dup = 0

    total_lines = 0
    for line in rej_path.open(encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        total_lines += 1
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            stats["解析失败"] += 1
            continue

        doc_id = str(d.get("doc_id") or "")
        if doc_id:
            if doc_id in seen_ids:
                dup += 1
                continue
            seen_ids.add(doc_id)

        reason = lr.classify(d)
        if reason:
            stats[f"仍剔除:{reason.split(':')[0]}"] += 1
            reason_counter[reason.split(":")[0]] += 1
            still_rejected.append({**d, "reject_reason": reason,
                                   "rematch": "still_rejected"})
            if len(samples["still_rejected"]) < args.sample:
                samples["still_rejected"].append(d)
            continue

        lab = lr.label_record(d)
        tags = core_tags(d)
        tier = TIER_B if any(t in CORE_STRICT for t in tags) else TIER_A
        out = {**d,
               "tier": "B" if tier == TIER_B else "A",
               "relevance": lab["relevance"],
               "in_core_domain": lab["in_core_domain"],
               "pyramid_layers": lab["pyramid_layers"],
               "pyramid_labels": lab["pyramid_labels"],
               "hallmarks": lab["hallmarks"],
               "hallmark_labels": lab["hallmark_labels"],
               "rematch": "recovered_from_rejected",
               "original_reject_reason": d.get("reject_reason")}
        out.pop("reject_reason", None)
        kept_by_tier[tier].append(out)

        stats[f"收回:{tier}"] += 1
        tag_counter["relevance"][lab["relevance"]] += 1
        for k in lab["pyramid_layers"]:
            tag_counter["pyramid"][k] += 1
        for k in lab["hallmarks"]:
            tag_counter["hallmark"][k] += 1
        if lab["relevance"] in samples or len(samples[lab["relevance"]]) < args.sample:
            if len(samples[lab["relevance"]]) < args.sample:
                samples[lab["relevance"]].append(d)

    recovered = sum(v for k, v in stats.items() if k.startswith("收回"))
    print("=" * 70)
    print("rejected 全量重判结果")
    print("=" * 70)
    print(f"输入行数     : {total_lines}")
    print(f"重复 doc_id  : {dup}")
    print(f"收回         : {recovered}  ({recovered / max(total_lines, 1) * 100:.1f}%)")
    print(f"仍剔除       : {len(still_rejected)}  ({len(still_rejected) / max(total_lines, 1) * 100:.1f}%)")
    print()
    print("分层分布：")
    for k in sorted(stats):
        print(f"  {stats[k]:>6}  {k}")
    print()
    print("相关性等级（收回文献）：")
    for k, v in tag_counter["relevance"].most_common():
        print(f"  {v:>6}  {k}")
    print()
    print("金字塔分层命中：")
    from longevity_taxonomy import LAYER_LABELS
    for k, v in tag_counter["pyramid"].most_common():
        print(f"  {v:>6}  {LAYER_LABELS.get(k, k)}")
    print()
    print("12 衰老标志命中：")
    from longevity_taxonomy import HALLMARK_LABELS
    for k, v in tag_counter["hallmark"].most_common():
        print(f"  {v:>6}  {HALLMARK_LABELS.get(k, k)}")

    print()
    print("=" * 70)
    print("抽查样本（人工验收用）")
    print("=" * 70)
    for label, items in samples.items():
        print(f"\n[{label}]")
        for d in items:
            print(f"  · {str(d.get('journal'))[:18]:<18} {str(d.get('title'))[:52]}")
            print(f"    pcc={d.get('periodical_class_code')} 原reason={d.get('reject_reason')} "
                  f"引={d.get('cited_count')}")

    if args.dry_run:
        print("\n(dry-run：未写任何文件)")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for tier, items in kept_by_tier.items():
        sub = "b_tier" if tier == TIER_B else "a_tier"
        # 按主题分开写，与原结构一致
        by_topic: dict[str, list] = defaultdict(list)
        for it in items:
            by_topic[str(it.get("topic") or "recovered")].append(it)
        for topic, rows in by_topic.items():
            p = out_dir / f"{sub}-{topic}.jsonl"
            with p.open("w", encoding="utf-8") as fh:
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"写入 {p} ({len(rows)} 条)")

    p = out_dir / "still_rejected.jsonl"
    with p.open("w", encoding="utf-8") as fh:
        for r in still_rejected:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"写入 {p} ({len(still_rejected)} 条)")

    # 统计落盘，便于后续论文引用
    report = {
        "input_lines": total_lines,
        "duplicates_skipped": dup,
        "recovered": recovered,
        "still_rejected": len(still_rejected),
        "tier_distribution": {k: v for k, v in stats.items() if k.startswith("收回")},
        "relevance_distribution": dict(tag_counter["relevance"]),
        "pyramid_hits": dict(tag_counter["pyramid"]),
        "hallmark_hits": dict(tag_counter["hallmark"]),
        "still_rejected_reasons": dict(reason_counter),
    }
    (out_dir / "rematch_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写入 {out_dir / 'rematch_report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
