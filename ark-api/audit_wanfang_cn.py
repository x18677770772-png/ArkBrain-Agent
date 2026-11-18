"""万方中文库验收：能否直接喂给跨语言证据转换器。

用户的核心诉求是「先搜中文 → 翻关键词 → 搜英文 → AI 判定用哪条证据」。
这个转换器的中文侧依赖万方，所以必须先确认：
  ① 字段能否完整映射到 corpus_schema
  ② 摘要中文率是否真实（不是全英文）
  ③ 12 标志命中率（中文词表是否够）
  ④ 是否具备跨语言配对的确定性键（DOI/标题）
"""
from __future__ import annotations

import collections
import glob
import json
import os
import random
import re
import sys

sys.path.insert(0, "/root/work2/ArkBrain-Agent/ark-api")
import corpus_schema as cs
from longevity_relevance import relevance_level, tag_hallmarks
from longevity_taxonomy import HALLMARKS

BASE = "/root/work2/ArkBrain-Agent/corpus/literature-wf"


def cjk_ratio(s: str) -> float:
    s = s or ""
    return len(re.findall(r"[\u4e00-\u9fff]", s)) / max(len(s), 1)


files = sorted(glob.glob(os.path.join(BASE, "*_tier", "*.jsonl"))
               + glob.glob(os.path.join(BASE, "*tier", "*.jsonl")))
# 去重文件列表
files = sorted({os.path.abspath(f) for f in files})
print(f"共 {len(files)} 个文件\n")

sample_n = 0
stats = collections.Counter()
hall_counter = collections.Counter()
lang_counter = collections.Counter()
titles_cjk = 0
titles_all = 0
samples = []

for f in files:
    topic = os.path.basename(os.path.dirname(f)).replace("_tier", "")
    subj = os.path.basename(f).replace(".jsonl", "")
    n_file = 0
    with open(f, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                stats["bad_json"] += 1
                continue
            n_file += 1
            # 每 20 条抽 1 条做深度审计
            if n_file % 20 != 1:
                continue
            sample_n += 1
            rec = cs.from_wanfang(raw)
            rec.topic_tags = [subj]
            t = rec.title or ""
            a = rec.abstract or ""
            titles_all += 1
            if cjk_ratio(t) > 0.3:
                titles_cjk += 1
            stats["abstract_present"] += 1 if a else 0
            stats["journal_present"] += 1 if rec.journal else 0
            stats["year_present"] += 1 if rec.year else 0
            stats["doi_present"] += 1 if rec.doi else 0
            stats["title_en_present"] += 1 if raw.get("title_en") else 0
            stats["keywords_present"] += 1 if raw.get("keywords") else 0
            lang_counter[rec.abstract_lang or "none"] += 1
            lv = relevance_level({"title": t, "abstract": a,
                                 "journal": rec.journal or ""})
            stats[f"lv_{lv}"] += 1
            # 12 标志（注意 tag_hallmarks 在 longevity_relevance 里，
            # 不在 longevity_taxonomy —— 后者只有词表）
            for h in tag_hallmarks({"title": t, "abstract": a}):
                hall_counter[h] += 1
            if len(samples) < 6 and a and cjk_ratio(a) > 0.5:
                samples.append((subj, t[:60], a[:150]))

print(f"抽样审计 {sample_n} 条（每 20 条取 1）")
print(f"标题含中文 {titles_cjk}/{titles_all} = {titles_cjk/max(titles_all,1)*100:.1f}%")
print(f"摘要语种分布: {dict(lang_counter)}")
print()
print(f"{'字段':<20}{'覆盖率':>10}")
print("-"*32)
for k in ("abstract_present", "journal_present", "year_present",
          "doi_present", "title_en_present", "keywords_present"):
    print(f"{k:<20}{stats[k]/max(sample_n,1)*100:>9.1f}%")
print(f"{'relevance high':<20}{stats['lv_high']/max(sample_n,1)*100:>9.1f}%")
print(f"{'relevance medium':<20}{stats['lv_medium']/max(sample_n,1)*100:>9.1f}%")
print(f"{'relevance low':<20}{stats['lv_low']/max(sample_n,1)*100:>9.1f}%")

print("\n=== 12 标志命中率（中文语料）===")
for h in HALLMARKS:
    hid = h if isinstance(h, str) else getattr(h, "code", str(h))
    cnt = hall_counter.get(hid, 0)
    print(f"  {hid:<24}{cnt/max(sample_n,1)*100:>8.1f}%")

print("\n=== 中文摘要样本 ===")
for subj, t, a in samples:
    print(f"\n[{subj}] {t}")
    print(f"   {a}...")
