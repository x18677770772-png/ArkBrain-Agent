"""验收新抓的语料纯度：主题命中率 + 覆盖率 + 摘要语种。

对比口径：
  v1 = 团队服务器旧的 98,822 条（75.2% 离题）
  v2 = 带衰老约束 + TITLE_ABS 限定的新语料
"""
import collections
import glob
import json
import os
import sys

sys.path.insert(0, "/root/work2/ArkBrain-Agent/ark-api")

import corpus_schema as cs
from longevity_relevance import relevance_level, tag_hallmarks

BASE = sys.argv[1] if len(sys.argv) > 1 else "/tmp/epmc-v2-smoke2"

#: 主题 -> 期望命中的标志/关键词（验证「抓的是X，能不能打上X」）
EXPECT = {
    "telomere": "H02_telomere",
    "epigenetic": "H03_epigenetic",
    "inflammation": "H11_inflammation",
    "mitochondria": "H07_mitochondria",
    "stem_cell": "H09_stem_cell",
    "microbiome": "H12_dysbiosis",
}

#: 主题 -> 该主题必须出现的词族（判断是否真在讲这个主题）
THEME_WORDS = {
    "aging": ("aging", "ageing", "aged", "older"),
    "longevity": ("longevity", "lifespan", "life span", "health span"),
    "senescence": ("senescence", "senescent", "senolytic"),
    "elderly": ("elderly", "geriatric", "older adult", "frail"),
    "chronic": ("chronic", "diabetes", "hypertension", "cardiovascular"),
    "nutrition": ("nutrition", "diet", "supplement", "vitamin", "caloric"),
    "exercise": ("exercise", "physical activity", "sarcopenia", "muscle"),
    "tcm": ("tcm", "traditional chinese medicine", "acupuncture",
            "herbal", "中药", "针灸", "中医"),
    "mitochondria": ("mitochondri", "mitophagy", "oxidative stress"),
    "telomere": ("telomere",),
    "epigenetic": ("epigenetic", "dna methylation", "histone"),
    "inflammation": ("inflammation", "inflammatory", "inflammaging"),
    "stem_cell": ("stem cell", "progenitor"),
    "microbiome": ("microbiota", "microbiome", "dysbiosis"),
    "psychology": ("depression", "cognitive", "mental health", "dementia"),
}

print(f"{'主题':<14}{'条数':>6}{'主题命中':>9}{'high':>7}{'low':>7}{'摘要eng':>9}")
print("-" * 60)
tot = collections.Counter()
theme_tot = collections.Counter()
for d in sorted(glob.glob(os.path.join(BASE, "*"))):
    if not os.path.isdir(d):
        continue
    topic = os.path.basename(d)
    p = os.path.join(d, "records.jsonl")
    if not os.path.exists(p):
        continue
    recs = []
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    if not recs:
        continue
    words = THEME_WORDS.get(topic, ())
    theme_hit = 0
    lv = collections.Counter()
    lang = collections.Counter()
    hall_hit = 0
    exp = EXPECT.get(topic)
    for r in recs:
        txt = ((r.get("title") or "") + " " + (r.get("abstract") or "")).lower()
        if any(w in txt for w in words):
            theme_hit += 1
        lv[relevance_level({"title": r.get("title") or "",
                            "abstract": r.get("abstract") or "",
                            "journal": r.get("journal") or ""})] += 1
        lang[r.get("abstract_lang") or "unknown"] += 1
        if exp and exp in tag_hallmarks({"title": r.get("title") or "",
                                         "abstract": r.get("abstract") or ""}):
            hall_hit += 1
    n = len(recs)
    tot["n"] += n
    tot["theme"] += theme_hit
    tot["high"] += lv["high"]
    tot["low"] += lv["low"]
    tot["eng"] += lang.get("eng", 0)
    theme_tot[topic] = theme_hit / n
    flag = "⚠️" if theme_hit / n < 0.70 else "  "
    print(f"{flag}{topic:<13}{n:>6}{theme_hit/n*100:>8.1f}%"
          f"{lv['high']/n*100:>6.1f}%{lv['low']/n*100:>6.1f}%"
          f"{lang.get('eng',0)/n*100:>8.1f}%")

print("-" * 60)
if tot["n"]:
    print(f"  合计        {tot['n']:>6}{tot['theme']/tot['n']*100:>8.1f}%"
          f"{tot['high']/tot['n']*100:>6.1f}%{tot['low']/tot['n']*100:>6.1f}%"
          f"{tot['eng']/tot['n']*100:>8.1f}%")

# 覆盖率审计
allrecs = []
for d in sorted(glob.glob(os.path.join(BASE, "*"))):
    p = os.path.join(d, "records.jsonl")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line:
                try:
                    allrecs.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
rep = cs.audit_coverage(allrecs, "epmc-v2 小样本", source="europe_pmc")
cs.print_coverage(rep)

# 最差的三个主题抽样看
print("\n=== 主题命中率最低的 3 个主题，抽样看标题 ===")
worst = sorted(theme_tot.items(), key=lambda x: x[1])[:3]
for topic, rate in worst:
    p = os.path.join(BASE, topic, "records.jsonl")
    if not os.path.exists(p):
        continue
    print(f"\n[{topic}] 命中率 {rate*100:.1f}%")
    for i, line in enumerate(open(p, encoding="utf-8")):
        if i >= 4:
            break
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        print(f"  {(r.get('title') or '')[:76]}")
