"""跨语言证据链完整闭环 —— 医生输入一句话，走完全流程。

## 流程

    医生输入「肌少症的运动干预」
       ↓ ① anchor_dictionary 切词 + 查锚点（Wikidata）
    概念: 肌少症(Q1787939) + 运动(Q219067)
       ↓ ② 自动生成中英双语检索词
    中文: 肌少症/肌肉衰减症/老年性肌少症 | 运动/体力活动/体能锻炼
    英文: sarcopenia | exercise/physical activity/training
       ↓ ③ 双库检索（万方 46.8 万 / Europe PMC 3.7 万）
    中文候选 + 英文候选，各带语种、年份、被引、期刊
       ↓ ④ 六维打分 + 语种配额
    证据链 Top N，每条带 doc_id + 分数 + 命中词
       ↓ ⑤ 百川复核（抽样）
    判断每条证据是否真能支撑该临床问题

## 与之前 demo 的区别

之前 `demo_converter.py`：手写 7 个锚点，只能演示。
本脚本：从 52 条锚点表自动解析，跑真实库，并抽样送百川复核。

## 用法

    python3 verify_full_chain.py                 # 3 个案例全跑
    python3 verify_full_chain.py --audit 2       # 每案抽 2 条送百川
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cross_lingual_evidence as cle
from anchor_dictionary import AnchorDictionary

CN_BASE = "/root/work2/ArkBrain-Agent/corpus/literature-wf"
EN_BASE = "/root/work2/ArkBrain-Agent/corpus/literature-epmc-v2"


def load_cn(limit_per_file: int = 0) -> list[cle.EvidenceCandidate]:
    out: list[cle.EvidenceCandidate] = []
    from longevity_relevance import relevance_level, tag_hallmarks
    for f in sorted(glob.glob(os.path.join(CN_BASE, "*_tier", "*.jsonl"))):
        n = 0
        for line in open(f, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            src = {"title": r.get("title") or "",
                   "title_en": r.get("title_en") or "",
                   "abstract": r.get("abstract") or "",
                   "keywords": r.get("keywords") or []}
            out.append(cle.EvidenceCandidate(
                doc_id=r.get("doc_id") or f"cn:{len(out)}",
                title=r.get("title") or "",
                abstract=r.get("abstract") or "",
                year=r.get("year"),
                cited_count=r.get("cited_count") or 0,
                journal=r.get("journal") or "",
                doi=r.get("doi") or "",
                source="wanfang",
                abstract_lang="chi",
                relevance_level=relevance_level(src),
                hallmark_tags=tag_hallmarks(src),
            ))
            n += 1
            if limit_per_file and n >= limit_per_file:
                break
    return out


def load_en(limit_per_file: int = 0) -> list[cle.EvidenceCandidate]:
    out: list[cle.EvidenceCandidate] = []
    for f in sorted(glob.glob(os.path.join(EN_BASE, "*", "records.jsonl"))):
        n = 0
        for line in open(f, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            out.append(cle.EvidenceCandidate(
                doc_id=r.get("doc_id") or f"en:{len(out)}",
                title=r.get("title") or "",
                abstract=r.get("abstract") or "",
                year=r.get("year"),
                cited_count=r.get("cited_count") or 0,
                journal=r.get("journal") or "",
                doi=r.get("doi") or "",
                source="europe_pmc",
                abstract_lang="eng",
                relevance_level=r.get("relevance_level") or "",
                hallmark_tags=list(r.get("hallmark_tags") or []),
            ))
            n += 1
            if limit_per_file and n >= limit_per_file:
                break
    return out


CASES = [
    ("肌少症的运动干预", "干预方案"),
    ("NAD+前体与线粒体功能", "成分方案"),
    ("肠道菌群与老年炎症", "机制证据"),
    ("抑郁情绪与衰老", "心理干预"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", type=int, default=0,
                    help="每个案例抽样几条送百川复核（0=不送）")
    ap.add_argument("--top", type=int, default=6)
    args = ap.parse_args()

    dic = AnchorDictionary()
    print("=" * 82)
    print(f"锚点词典: {dic.stats()['anchors']} 个锚点 / "
          f"{dic.stats()['term_keys']} 个检索词")
    print("=" * 82)

    cn = load_cn(limit_per_file=8000)
    en = load_en()
    print(f"\n中文库 万方: {len(cn):>8,} 条   英文库 EPMC: {len(en):>8,} 条\n")

    total_audited = 0
    total_ok = total_wrong = 0

    for question, purpose in CASES:
        print("=" * 82)
        print(f"【临床问题】{question}    用途：{purpose}")
        print("=" * 82)

        hits = dic.resolve(question)
        if not hits:
            print("  ⚠️ 未解析出任何概念，跳过")
            continue

        print("\n① 概念解析（锚点词典）:")
        for matched, a in hits:
            print(f"   命中「{matched}」→ {a.concept_id}  {a.label_zh} / {a.label_en}")

        anchors = [a for _, a in hits]
        print("\n② 自动生成的检索词:")
        for a in anchors:
            print(f"   中文: {'、'.join(a.query_terms('zh'))}")
            print(f"   英文: {' / '.join(a.query_terms('en'))}")

        ranked = cle.merge_and_rank(cn, en, anchors, top_k=args.top,
                                    min_lang_slots=2)
        print(f"\n③④ 双库检索 + 六维打分 → 证据链 Top {len(ranked)}:")
        for i, item in enumerate(ranked, 1):
            lg = "🇨🇳" if item["abstract_lang"] == "chi" else "🇬🇧"
            print(f"   {i}. {lg} {item['score']:>6.1f}分 | "
                  f"{(item.get('journal') or '')[:20]:<20} {item.get('year','')} "
                  f"| {(item['title'] or '')[:44]}")
            mk = item.get("matched_keywords") or []
            if mk:
                print(f"        命中: {', '.join(str(m)[:12] for m in mk[:5])}")

        mix = collections.Counter(i["abstract_lang"] for i in ranked)
        print(f"\n   语种: 中文 {mix.get('chi', 0)} / 英文 {mix.get('eng', 0)}"
              f"  {'✅' if mix.get('chi') and mix.get('eng') else '⚠️ 单语'}")

        # ⑤ 百川复核
        if args.audit and ranked:
            import baichuan_audit as ba
            print(f"\n⑤ 百川医疗模型复核（抽 {min(args.audit, len(ranked))} 条）:")
            total_audited += min(args.audit, len(ranked))
            for item in ranked[:args.audit]:
                res = ba.audit_evidence_relevance(
                    question, item["doc_id"], item["title"],
                    item.get("abstract") or "", journal=item.get("journal") or "",
                    year=item.get("year"))
                total_audited += 0
                if res.verdict == "ok":
                    total_ok += 1
                elif res.verdict == "wrong":
                    total_wrong += 1
                mark = {"ok": "✅能支撑", "wrong": "❌不能支撑",
                        "partial": "🔶部分相关", "unsure": "🔶不确定",
                        "error": "💥失败"}.get(res.verdict, "?")
                print(f"     {mark}  {(item['title'] or '')[:44]}")
                if res.reasons:
                    print(f"        {res.reasons[0][:100]}")
                if res.cached:
                    print("        （缓存命中，未重复计费）")
        print()

    if args.audit:
        print("=" * 82)
        print(f"百川复核汇总: 共 {total_audited} 条 | ✅能支撑 {total_ok} "
              f"| ❌不能支撑 {total_wrong}")
        print("=" * 82)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
