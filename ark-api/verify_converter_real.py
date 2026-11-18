"""跨语言证据转换器 —— 真实双库端到端验证（v2，用 ConceptAnchor）。

用户原问题：
  「首先搜中文嘛，搜中文的同时把这个中文的关键要检索的关键词翻译成英文，
   然后在英文的库里面检索，然后中文文献和英文文献出来的内容，AI 在同时去
   进行判定，用哪一条证据来支撑我们比如需要做的辅助诊断和干预方案」

中文侧 = 万方 468,202 条（标题 99.4% 中文、摘要 99.5% 中文）
英文侧 = Europe PMC v2 37,000 条（纯度 99.8%，high 92.8%）

验证三件事：
  ① 同一个临床问题，中文库和英文库能否各自召回
  ② 打分排序后能否给出可溯源证据链（doc_id/语种/标题/期刊/年份/命中词）
  ③ 中英文证据能否都进 Top，不被单语压死

不做假演示：所有数据来自真实落盘文件。
"""
from __future__ import annotations

import collections
import glob
import json
import os
import sys

sys.path.insert(0, "/root/work2/ArkBrain-Agent/ark-api")
import cross_lingual_evidence as cle

CN_BASE = "/root/work2/ArkBrain-Agent/corpus/literature-wf"
# ⚠️ 这里是本机，不是团队服务器。/opt/arkbrain/corpus-cn/epmc-v2 在本机是个
# 空目录（12K），会让英文库静默加载 0 条 —— 已踩过一次，别再改回去。
EN_BASE = "/root/work2/ArkBrain-Agent/corpus/literature-epmc-v2"
if not os.path.isdir(EN_BASE):
    raise SystemExit(f"英文库缺失: {EN_BASE}")


def load_cn(limit_per_file: int = 0) -> list[cle.EvidenceCandidate]:
    out: list[cle.EvidenceCandidate] = []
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
            # 万方语料没有预存判据标签，就地算（纯本地计算，几毫秒）
            from longevity_relevance import relevance_level, tag_hallmarks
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
                # ⚠️ 必须传 —— 六维里的 relevance(25) + hallmark(9) 靠这两项
                relevance_level=r.get("relevance_level") or "",
                hallmark_tags=list(r.get("hallmark_tags") or []),
            ))
            n += 1
            if limit_per_file and n >= limit_per_file:
                break
    return out


# ============================================================
# 概念锚点 —— 中文词 → 标准化概念 → 英文词
# 这是「转换器」的核心：中文检索词不靠 AI 硬翻，靠概念映射
# ============================================================
ANCHORS = {
    "肌少症": cle.ConceptAnchor(
        concept_id="MESH:D055948",
        label_zh="肌少症",
        label_en="sarcopenia",
        aliases_zh=["肌肉减少症", "肌肉衰减症", "骨骼肌减少"],
        aliases_en=["sarcopenia", "muscle wasting", "muscle loss"],
        source="MeSH",
    ),
    "运动": cle.ConceptAnchor(
        concept_id="MESH:D015444",
        label_zh="运动",
        label_en="exercise",
        aliases_zh=["体力活动", "体育锻炼", "运动训练", "抗阻训练"],
        aliases_en=["exercise", "physical activity", "resistance training",
                    "aerobic exercise", "training"],
        source="MeSH",
    ),
    "线粒体": cle.ConceptAnchor(
        concept_id="GO:0005739",
        label_zh="线粒体",
        label_en="mitochondria",
        aliases_zh=["线粒体功能", "线粒体功能障碍", "线粒体自噬"],
        aliases_en=["mitochondria", "mitochondrial", "mitophagy",
                    "mitochondrial dysfunction"],
        source="GO",
    ),
    "NAD": cle.ConceptAnchor(
        concept_id="MESH:D009243",
        label_zh="烟酰胺腺嘌呤二核苷酸",
        label_en="NAD",
        aliases_zh=["烟酰胺", "NAD+", "烟酰胺腺嘌呤二核苷酸",
                    "烟酰胺单核苷酸", "NMN"],
        aliases_en=["NAD", "NAD+", "nicotinamide adenine dinucleotide",
                    "NMN", "nicotinamide", "NAD precursor"],
        source="MeSH",
    ),
    "肠道菌群": cle.ConceptAnchor(
        concept_id="MESH:D064753",
        label_zh="肠道菌群",
        label_en="gut microbiota",
        aliases_zh=["肠道微生物", "菌群", "微生物组", "肠道微生态"],
        aliases_en=["gut microbiota", "gut microbiome", "microbiome",
                    "microbiota", "dysbiosis"],
        source="MeSH",
    ),
    "炎症": cle.ConceptAnchor(
        concept_id="MESH:D007249",
        label_zh="炎症",
        label_en="inflammation",
        aliases_zh=["发炎", "炎性", "慢性炎症", "炎性衰老"],
        aliases_en=["inflammation", "inflammatory", "inflammaging",
                    "chronic inflammation"],
        source="MeSH",
    ),
    "老年": cle.ConceptAnchor(
        concept_id="MESH:D000368",
        label_zh="老年",
        label_en="elderly",
        aliases_zh=["衰老", "增龄", "老龄", "老年人"],
        aliases_en=["elderly", "aging", "ageing", "older adults",
                    "senescence", "aged"],
        source="MeSH",
    ),
}

CASES = [
    ("肌少症的运动干预", ["肌少症", "运动"], "干预方案"),
    ("NAD+前体与线粒体功能", ["NAD", "线粒体"], "成分方案"),
    ("肠道菌群与老年炎症", ["肠道菌群", "炎症", "老年"], "机制证据"),
]

print("=" * 80)
print("加载真实语料")
print("=" * 80)
cn = load_cn(limit_per_file=8000)
en = load_en()
print(f"中文库 万方       : {len(cn):>8,} 条")
print(f"英文库 Europe PMC : {len(en):>8,} 条")

print("\n" + "=" * 80)
print("跨语言证据检索 + 排序（中文检索 → 概念锚定 → 双库检索 → 六维打分）")
print("=" * 80)

for q_desc, anchor_keys, intent in CASES:
    anchors = [ANCHORS[k] for k in anchor_keys]
    print(f"\n{'═' * 80}")
    print(f"【临床问题】{q_desc}    用途：{intent}")
    print(f"  中文检索词: {'、'.join(anchors[i].query_terms('zh')[0] for i in range(len(anchors)))}")
    en_terms = []
    for a in anchors:
        en_terms.extend(a.query_terms("en")[:3])
    print(f"  概念锚定后英文检索词: {' / '.join(en_terms)}")

    ranked = cle.merge_and_rank(cn, en, anchors, top_k=8, min_lang_slots=3)

    print(f"\n  证据链 Top {len(ranked)}：")
    for i, item in enumerate(ranked, 1):
        lg = "🇨🇳" if item["abstract_lang"] == "chi" else "🇬🇧"
        title = (item["title"] or "")[:50]
        journal = (item.get("journal") or "")[:16]
        print(f"   {i}. {lg} {item['score']:>5.1f}分 | {journal:<16} {item.get('year','')} | {title}")
        mk = item.get("matched_keywords") or []
        if mk:
            print(f"        命中词: {', '.join(str(m)[:14] for m in mk[:6])}")

    mix = collections.Counter(i["abstract_lang"] for i in ranked)
    print(f"\n  语种构成: 中文 {mix.get('chi', 0)} / 英文 {mix.get('eng', 0)}  "
          f"→ {'✅ 双语均有' if mix.get('chi') and mix.get('eng') else '⚠️ 单语'}")

print("\n" + "=" * 80)
print("结论")
print("=" * 80)
print("""
若上述三个案例的中文与英文证据都能进 Top，说明转换器在真实双库上可用：
  · 中文库(万方) 提供本土人群、中药/针刺、中文可读的落地方案
  · 英文库(EPMC) 提供机制深度、高被引综述、循证等级更高的研究设计
  · 证据链每条都带 doc_id + 命中词，可溯源、可审计，不是 AI 凭感觉
""")
