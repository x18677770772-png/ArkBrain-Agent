#!/usr/bin/env python3
"""把 rematch 收回的文献合进主语料库（a_tier / b_tier），修复分层不变量。

【为什么需要这个脚本】
ark-api/rematch_rejected.py 把 rejected.jsonl 全量重判后，收回 32,577 条
（A 层 16,078 / B 层 16,499），写进了 corpus/literature-wf/rematch/。
但主库的分层不变量是：

    每条文献都进 a_tier（tier="wanfang_zh"，宽松层）
    核心期刊文献 **另外再进一份** b_tier（tier="wanfang_zh_core"，严格层）

实测验证（2026-11-20）：现有 a_tier 302,672 条 / b_tier 116,410 条，
b_tier 的 doc_id 100% 包含在 a_tier 里，两层记录的唯一字段差异就是 tier
（a 侧 wanfang_zh / b 侧 wanfang_zh_core）。

而 rematch_rejected.py 写的是**二选一**：
    tier = TIER_B if any(t in CORE_STRICT for t in tags) else TIER_A
所以 rematch 目录里 a_tier-* 和 b_tier-* 的 doc_id 互不重叠（交集 0），
直接并进主库会让「核心期刊文献不再出现在宽松层」——检索会漏掉它们。

本脚本按不变量重新分层：
    · 全部 32,577 条 → a_tier（tier="wanfang_zh"）
    · 其中核心期刊的 → b_tier 再写一份（tier="wanfang_zh_core"）
保持与主库完全一致的字段口径。

【不动的东西】
· still_rejected.jsonl（16,443 条，领域错位 10,250 / 无摘要 6,027）不进库
· 主库已有记录一条不改，只追加
· rejected.jsonl 保留原样（作为审计留痕）

【主题归属】
rematch 收回记录自带 topic 字段（32,559/32,577 有值，98.9%）。
18 条无 topic 的走 wfdata_harvest.CONFIG 的检索式回判：
标题+摘要命中哪个主题的检索词，就归哪个主题；都判不出才算 "recovered"。

用法：
    python3 merge_rematch_into_corpus.py --dry-run     # 先看清单
    python3 merge_rematch_into_corpus.py               # 真写
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CORPUS_DIR = REPO_ROOT / "corpus" / "literature-wf"
REMATCH_DIR = CORPUS_DIR / "rematch"
INDEX_PATH = CORPUS_DIR / ".wf_index.json"

TIER_A_VALUE = "wanfang_zh"       # 宽松层，全收
TIER_B_VALUE = "wanfang_zh_core"  # 严格层，核心期刊


def load_jsonl(path: Path) -> list[dict]:
    """读 jsonl，坏行跳过并计数。"""
    rows, bad = [], 0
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


def existing_doc_ids() -> set[str]:
    """主库现有的全部 doc_id（a_tier + b_tier）。"""
    ids: set[str] = set()
    for sub in ("a_tier", "b_tier"):
        for f in sorted((CORPUS_DIR / sub).glob("*.jsonl")):
            for r in load_jsonl(f):
                did = r.get("doc_id")
                if did:
                    ids.add(str(did))
    return ids


def infer_topic_for_untagged(records: list[dict]) -> None:
    """给没有 topic 字段的记录回判主题（用抓取期同一套检索式关键词）。

    判据用标题+摘要是因为：抓取阶段就是按检索式命中入库的，
    标题/摘要里没有任何主题词却仍被抓到的情况只可能是跨主题牵连，
    这类记录归到 "recovered"（保留但不强派主题），比硬塞错主题安全。
    """
    try:
        sys.path.insert(0, str(REPO_ROOT / "ark-api"))
        from wfdata_harvest import CONFIG  # noqa: WPS433
    except Exception as exc:  # pragma: no cover
        print(f"  ⚠ 无法加载 CONFIG，未标注记录保持 topic=None：{exc}")
        return

    for r in records:
        if r.get("topic"):
            continue
        text = f"{r.get('title') or ''} {r.get('abstract') or ''}"
        if not text.strip():
            continue
        # 逐主题用其检索式的关键词（去掉 AND/OR/括号）粗匹配，
        # 命中词数最多的主题胜出；平局则保持 None 交给 "recovered"。
        best, best_hits = None, 0
        for name, topic in CONFIG.items():
            words = [w for w in _split_query(topic.query) if len(w) >= 2]
            hits = sum(1 for w in words if w in text)
            if hits > best_hits:
                best, best_hits = name, hits
        if best and best_hits >= 2:
            r["topic"] = best


def _split_query(query: str) -> list[str]:
    """把万方检索式拆成关键词列表（去掉逻辑符和括号）。"""
    for token in (" AND ", " OR ", "(", ")", " "):
        query = query.replace(token, "\n")
    return [t.strip() for t in query.split("\n") if t.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(description="rematch 收回文献并入主语料库")
    ap.add_argument("--dry-run", action="store_true", help="只统计不写盘")
    ap.add_argument("--no-backup", action="store_true", help="跳过备份（不建议）")
    args = ap.parse_args()

    print("=" * 74)
    print("rematch 收回文献 → 主语料库合并")
    print("=" * 74)

    if not REMATCH_DIR.is_dir():
        print(f"✗ 找不到 {REMATCH_DIR}")
        return 1

    # ── 1. 收齐 rematch 收回的记录（排除 still_rejected.jsonl）──────────
    recovered: list[dict] = []
    per_file = {}
    for f in sorted(REMATCH_DIR.glob("*.jsonl")):
        if f.name == "still_rejected.jsonl":
            continue
        rows = load_jsonl(f)
        per_file[f.name] = len(rows)
        recovered.extend(rows)

    # 跨文件去重（同一 doc_id 只留第一份，与主库口径一致）
    uniq, dup = {}, 0
    for r in recovered:
        did = str(r.get("doc_id") or "")
        if not did:
            continue
        if did in uniq:
            dup += 1
            continue
        uniq[did] = r
    recovered = list(uniq.values())

    print(f"\n读出 rematch 收回记录   : {len(recovered):,} 条（去重 {dup} 条）")
    print(f"仍剔除（不入库）        : "
          f"{len(load_jsonl(REMATCH_DIR / 'still_rejected.jsonl')):,} 条")

    # ── 2. 与主库查重 ────────────────────────────────────────────────
    print("\n扫描主库现有 doc_id …")
    have = existing_doc_ids()
    fresh = [r for r in recovered if str(r.get("doc_id")) not in have]
    clash = len(recovered) - len(fresh)
    print(f"主库现有 doc_id         : {len(have):,}")
    print(f"与主库重复（跳过）      : {clash:,}")
    print(f"将新增                  : {len(fresh):,}")

    if not fresh:
        print("\n没有需要新增的记录，退出。")
        return 0

    # ── 3. 补主题 ────────────────────────────────────────────────────
    infer_topic_for_untagged(fresh)
    untagged = sum(1 for r in fresh if not r.get("topic"))
    print(f"\n新增记录中无主题的      : {untagged} 条（归 recovered）")

    # ── 4. 按主库口径分层 ────────────────────────────────────────────
    # 判据与主库一致：看 is_core_journal（rematch 里已有这个字段）
    a_rows, b_rows = [], []
    for r in fresh:
        rec_a = dict(r)
        rec_a["tier"] = TIER_A_VALUE          # 全部进宽松层
        a_rows.append(rec_a)
        if bool(r.get("is_core_journal")):
            rec_b = dict(r)
            rec_b["tier"] = TIER_B_VALUE      # 核心期刊再进严格层
            b_rows.append(rec_b)

    print(f"\n将写入 a_tier（wanfang_zh）      : {len(a_rows):,} 条")
    print(f"将写入 b_tier（wanfang_zh_core） : {len(b_rows):,} 条")

    by_topic = defaultdict(int)
    for r in a_rows:
        by_topic[str(r.get("topic") or "recovered")] += 1
    print("\n主题分布（a_tier 侧）：")
    for t, n in sorted(by_topic.items(), key=lambda x: -x[1]):
        print(f"  {t:<24} {n:>7,}")

    # ── 5. 备份 ──────────────────────────────────────────────────────
    if not args.dry_run and not args.no_backup:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = CORPUS_DIR.parent.parent / "backups" / f"wf-corpus-pre-merge-{stamp}"
        bak.mkdir(parents=True, exist_ok=True)
        for sub in ("a_tier", "b_tier"):
            shutil.copytree(CORPUS_DIR / sub, bak / sub)
        shutil.copy2(INDEX_PATH, bak / ".wf_index.json")
        print(f"\n备份 → {bak}")

    if args.dry_run:
        print("\n(dry-run：未写入任何文件)")
        return 0

    # ── 6. 追加写入（按主题分文件，与主库同名文件口径一致）────────────
    def append_by_topic(rows: list[dict], sub: str) -> None:
        out_dir = CORPUS_DIR / sub
        grouped = defaultdict(list)
        for r in rows:
            grouped[str(r.get("topic") or "recovered")].append(r)
        for topic, items in grouped.items():
            path = out_dir / f"{topic}.jsonl"
            before = path.stat().st_size if path.exists() else 0
            with path.open("a", encoding="utf-8") as fh:
                for r in items:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            after = path.stat().st_size
            print(f"  + {sub}/{topic}.jsonl  {len(items):>6} 条 "
                  f"({before/1024:.0f}→{after/1024:.0f} KB)")

    print("\n追加写入主库：")
    append_by_topic(a_rows, "a_tier")
    append_by_topic(b_rows, "b_tier")

    # ── 7. 同步 .wf_index.json ──────────────────────────────────────
    idx = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    doc_topics = idx.setdefault("doc_topics", {})
    for r in fresh:
        did = str(r.get("doc_id"))
        topic = str(r.get("topic") or "recovered")
        rec = doc_topics.get(did)
        if isinstance(rec, dict):
            ts = list(rec.get("topics") or [])
            if topic not in ts:
                ts.append(topic)
            rec["topics"] = ts
        elif isinstance(rec, list):
            if topic not in rec:
                rec.append(topic)
        else:
            doc_topics[did] = {"topics": [topic], "tier": TIER_A_VALUE}
    idx["generated_at"] = datetime.now(timezone.utc).isoformat()
    idx["version"] = int(idx.get("version") or 1) + 1
    INDEX_PATH.write_text(
        json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n索引已更新            : doc_topics={len(doc_topics):,} "
          f"version={idx['version']}")

    # ── 8. 事后校验 ─────────────────────────────────────────────────
    print("\n" + "=" * 74)
    print("校验")
    print("=" * 74)
    a_ids, b_ids = set(), set()
    for f in sorted((CORPUS_DIR / "a_tier").glob("*.jsonl")):
        for r in load_jsonl(f):
            if r.get("doc_id"):
                a_ids.add(str(r["doc_id"]))
    for f in sorted((CORPUS_DIR / "b_tier").glob("*.jsonl")):
        for r in load_jsonl(f):
            if r.get("doc_id"):
                b_ids.add(str(r["doc_id"]))
    print(f"合并后 a_tier doc_id    : {len(a_ids):,}")
    print(f"合并后 b_tier doc_id    : {len(b_ids):,}")
    print(f"b_tier ⊂ a_tier ?       : {b_ids <= a_ids}  "
          f"{'✓ 分层不变量保持' if b_ids <= a_ids else '✗ 违反！'}")
    print(f"索引覆盖新增记录        : "
          f"{sum(1 for r in fresh if str(r.get('doc_id')) in doc_topics):,}/{len(fresh):,}")

    report = {
        "merged_at": datetime.now(timezone.utc).isoformat(),
        "recovered_input": len(recovered),
        "skipped_duplicates": clash,
        "added_total": len(fresh),
        "added_a_tier": len(a_rows),
        "added_b_tier": len(b_rows),
        "untagged_topic": untagged,
        "topic_distribution": dict(by_topic),
        "index_version": idx["version"],
        "invariant_b_subset_a": bool(b_ids <= a_ids),
    }
    (REMATCH_DIR / "merge_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n合并报告 → {REMATCH_DIR / 'merge_report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
