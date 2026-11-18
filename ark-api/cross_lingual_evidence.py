"""转换器原型 —— 中文查询 → 概念锚点 → 中英文双库检索 → 证据合并。

## 回答用户的两个问题

**问 A：机器翻译是直接用 AI 翻译吗？**
不是。分三层，用 AI 最少的：
  · 第 1 层 **概念锚定**（免费确定性）：中文术语 → Wikidata/MeSH → 标准化概念 ID
    → 自动拿到该概念的英文规范名 + 英文别名（实测已验证）
  · 第 2 层 **术语表 + 词典**（免费确定性）：MeSH 中文译本、ICD-11、SNOMED 中文
  · 第 3 层 **AI 翻译**（仅兜底）：只在第 1、2 层都映射不到时用，且只翻**查询词**，
    不翻语料。一次查询几十个 token，成本可忽略。

为什么这很重要：直接 AI 翻查询词，同一个「肌少症」不同模型可能给出
sarcopenia / muscle atrophy / muscular atrophy 三种，各查一遍才齐；
而概念锚定一次给出规范名 + 全部别名，召回更全、结果可复现。

**问 B：能不能做一个转换器，中文搜 + 英文搜 + AI 判定用哪条证据？**
能，而且这是这个库的核心价值所在。三步：

```
中文查询
  ↓ ① 概念锚定：抽术语 → 标准化概念ID → 中英文规范名 + 别名
  ↓ ② 并行检索：中文库（万方）+ 英文库（Europe PMC / OpenAlex / PMC）
  ↓ ③ 证据合并排序：不是逐条比对，是用可计算信号做配对去重 + 排序
```

关于 ③ **绝不能只让 AI 判断**，三个理由（都是这个库已经踩过的）：
  1. 无依据：「AI 说这条更相关」不可审计，不满足证据链要求
  2. 结果不可复现：同一问题两次调用可能选不同的证据
  3. 成本爆炸：上千条候选逐条送模型判

正确做法是**六维可计算信号**先筛，AI 只处理排名靠前的少数（见 rank_evidence）。

## 本模块只实现「不依赖数据库」的纯函数部分
DB 检索由调用方传入候选集，便于单测与离线验证。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

#: 概念资源：实测可用性（2026-11-16）
#: · Wikidata：二甲双胍→metformin  eindeutig、甲氨蝶呤→methotrexate(+MTX别名)、
#:   雷帕霉素→sirolimus(+rapamycin 别名)。免费无限制。
#:   局限：「线粒体功能障碍」「衰老细胞」这类**组合概念**未命中 —— 需拆词。
#: · MeSH：SPARQL 可查，有中文译本 CMeSH（需下载，非在线）。
#: · UMLS：最权威但需 API key，暂不用。
CONCEPT_SOURCES = ("wikidata", "mesh", "manual_glossary")


@dataclass
class ConceptAnchor:
    """一个标准化概念锚点 —— 跨语言检索的枢纽。"""

    concept_id: str                 # Wikidata QID / MeSH D号 / 自建术语 ID
    label_zh: str = ""
    label_en: str = ""
    aliases_zh: list[str] = field(default_factory=list)
    aliases_en: list[str] = field(default_factory=list)
    source: str = ""
    mesh_id: str = ""

    def query_terms(self, lang: str) -> list[str]:
        """返回该语言下可用的全部检索词（规范名 + 别名）。"""
        if lang == "zh":
            return [t for t in [self.label_zh] + self.aliases_zh if t]
        return [t for t in [self.label_en] + self.aliases_en if t]


#: ⚠️ **术语表不能靠语料词频自动抽取** —— 实测过，跑不通。
#: 从万方 8 个 A 层文件抽 2-8 字中文词组，Top 30 高频词是：
#:   评分(10,069) / 检测(10,024) / 的表达(8,983) / 作用(8,797) /
#:   的影响(8,768) / 意义(8,554) / 每组(8,446) / 表达(8,276) /
#:   选取(7,378) / 降低(7,234) / 分别为(7,221)
#: 全是**摘要模板词**（「方法：选取…，检测…，评分为…」），
#: 真正的医学术语「肌少症」只有 33 次、「端粒」71 次 —— 频率低得多。
#: 医学中文的术语密度低、模板词密度高，词频统计必然被噪声淹没。
#:
#: 所以术语表必须来自**结构化词表**：
#:   ① Wikidata（实测可用：二甲双胍→metformin、甲氨蝶呤→methotrexate+MTX别名、
#:      雷帕霉素→sirolimus+rapamycin别名）；组合词需拆分（见下）
#:   ② MeSH 中文译本 CMeSH（最权威，需下载）
#:   ③ ICD-11 / SNOMED CT 中文扩展
#: 这三者都是确定性映射，不依赖统计，也不花 AI 的钱。
#:
#: 组合概念拆分表 —— Wikidata 对「线粒体功能障碍」「衰老细胞」这类
#: 「名词+状态/功能」的组合词搜不到，要拆成「线粒体」+「功能障碍」两个概念。
#: 这是实测踩到的：6 个测试词里 2 个未命中，都是这种结构。
COMPOUND_SPLIT = {
    "线粒体功能障碍": ("线粒体", "功能障碍"),
    "衰老细胞": ("衰老细胞", "细胞衰老"),
    "肌少症": ("肌少症", "肌肉减少症"),
}


def extract_terms(query: str, glossary: dict[str, ConceptAnchor]) -> list[str]:
    """从中文查询里抽出术语（最长匹配优先）。

    不用分词器 —— 医学术语按术语表精确匹配比通用分词准。
    实测反例：通用分词会把「肌少症」切碎，而术语表能整体命中。
    """
    found: list[str] = []
    text = query
    # 按术语长度降序，保证「肌少症」先于「肌」匹配
    for term in sorted(glossary, key=len, reverse=True):
        if term and term in text:
            if not any(term in f or f in term for f in found):
                found.append(term)
            text = text.replace(term, " ")
    return found


@dataclass
class EvidenceCandidate:
    """一条候选证据（来自任一语料库）。"""

    doc_id: str
    title: str
    abstract: str = ""
    journal: str = ""
    year: int | None = None
    cited_count: int | None = None
    relevance_level: str = ""      # high / medium / low
    hallmark_tags: list[str] = field(default_factory=list)
    abstract_lang: str = ""
    source: str = ""               # wanfang / europe_pmc / openalex / pmc_fulltext
    doi: str = ""

    def text(self) -> str:
        return f"{self.title} {self.abstract}".lower()


#: 研究设计强度分级 —— EBM 证据金字塔。
#: 用于证据链排序，不同设计的产品不可等价替代。
DESIGN_STRENGTH = {
    "meta-analysis": 5, "systematic review": 5,
    "randomized controlled trial": 4, "rct": 4, "randomised": 4,
    "cohort": 3, "prospective": 3, "longitudinal": 3,
    "case-control": 2, "cross-sectional": 2,
    "case report": 1, "in vitro": 1, "animal": 1, "mice": 1, "rat": 1,
}


def _as_int(v: Any) -> int | None:
    """多源 year 归一：'2024' / 2024 / '2024.0' / None 都能处理。"""
    if v is None or v == "":
        return None
    try:
        return int(float(str(v)[:4]))
    except (ValueError, TypeError):
        return None


def design_strength(cand: EvidenceCandidate) -> int:
    """推断研究设计强度（1-5）。无信息返回 2（中性，不惩罚也不奖励）。"""
    t = cand.text()
    for kw, score in DESIGN_STRENGTH.items():
        if kw in t:
            return score
    return 2


def score_candidate(cand: EvidenceCandidate, anchors: list[ConceptAnchor],
                    *, need_lang: str = "") -> dict[str, Any]:
    """六维可计算打分 —— 每维都有依据，可审计。

    返回 {score, dims}，dims 逐项说明得分来源，供人工复核。
    这是替代「AI 凭感觉挑」的核心机制。
    """
    texts = cand.text()
    dims: dict[str, float] = {}

    # ① 概念召回 —— 三层计分（缺一层就会漏进离题文献）：
    #    · 概念覆盖：查询的 N 个概念命中几个（权重 20）
    #    · 命中密度：命中的不同同义词个数（权重 10，上限）
    #    · 全概念门槛：**所有概念都必须命中，否则重罚**（权重 -15）
    #
    # 为什么必须有第三层（2026-11-18 实测的真实事故）：
    #   查询「肠道菌群 + 老年 + 炎症」，一篇《Visceral Obesity and Its
    #   Complications: The Role of Mitochondrial Dysfunction and Inflammation》
    #   同时进了「NAD+线粒体」「肠道菌群老年炎症」「肌少症运动」三个问题的 Top2。
    #   它靠 inflammation / mitochondrial 这类**跨领域共有宽泛词**拿满分，
    #   但完全没有 gut microbiota，也没有 elderly —— 对本次问题毫无针对性。
    #   只算「命中几个」的话，越宽泛的词越占便宜，宽泛词越能保住满分。
    #
    # 罚分的意义：证据链里宁可少一条，也不能让「什么题都答得上」的万金油
    # 文章占首位 —— 医生拿着它做方案，是被误导。
    hit_concepts = 0
    hit_terms = 0
    missing_concepts: list[str] = []
    for a in anchors:
        terms = [t.lower() for t in (a.query_terms("zh") + a.query_terms("en")) if t]
        n_hit = sum(1 for t in terms if t in texts)
        if n_hit:
            hit_concepts += 1
            hit_terms += n_hit
        else:
            missing_concepts.append(a.label_zh or a.label_en or a.concept_id)
    coverage = (hit_concepts / len(anchors)) if anchors else 0.0
    density = min(hit_terms / 4.0, 1.0)          # 命中4个同义词即满分
    penalty = 0.0
    if anchors and len(missing_concepts) == len(anchors):
        penalty = -15.0      # 一个都没命中 —— 不该出现在证据链里
    elif missing_concepts:
        # 每缺一个概念罚 5 分，上限 -15（缺一半以上就与全员缺失等价）
        penalty = -min(len(missing_concepts) * 5.0, 15.0)
    dims["concept_recall"] = round(
        coverage * 20.0 + density * 10.0 + penalty, 2)

    # ② 语料相关等级 —— 库内判据已算过，直接复用不重算
    dims["relevance"] = {"high": 25.0, "medium": 12.0, "low": 0.0}.get(
        cand.relevance_level, 0.0)

    # ③ 衰老标志命中 —— 与本次查询无关，反映文献是否真在长寿医学域内
    dims["hallmark"] = min(len(cand.hallmark_tags), 3) * 3.0

    # ④ 研究设计强度 —— EBM 金字塔
    dims["design"] = (design_strength(cand) - 1) * 5.0

    # ⑤ 证据新鲜度 —— 近 5 年加权，衰减函数避免「越新越好」的极端
    # ⚠️ year 必须防御性转 int：不同语料源里它可能是 "2024" 字符串（万方）
    # 也可能是 int 2024（OpenAlex），直接比较会 TypeError。
    year_i = _as_int(cand.year)
    if year_i and 1980 < year_i < 2030:
        age = max(0, 2026 - year_i)
        dims["recency"] = max(0.0, 10.0 - age * 0.5)
    else:
        dims["recency"] = 0.0

    # ⑥ 影响力 —— log 压缩，避免高被引综述垄断
    cites = _as_int(cand.cited_count) or 0
    dims["impact"] = min(10.0, math.log10(cites + 1) * 5.0)

    # ⑦ 语种偏好 —— 运营/临床场景优先中文可读
    if need_lang:
        dims["lang_pref"] = 8.0 if cand.abstract_lang == need_lang else 0.0
    else:
        dims["lang_pref"] = 0.0

    total = sum(dims.values())
    # ⚠️ missing_concepts 不能放进 dims —— dims 全是数值，要参与 sum()。
    # 放进去会 TypeError: unsupported operand type(s) for +: 'float' and 'list'
    return {"score": round(total, 2),
            "dims": {k: round(v, 2) for k, v in dims.items()},
            "missing_concepts": missing_concepts}


#: 同一文献在不同库里的重复识别键
_NORM_TITLE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def title_fingerprint(title: str) -> str:
    """标题指纹 —— 用于跨库配对去重。

    同一篇中文论文可能同时出现在万方（中文题录）和 Europe PMC
    （英文题录 `[English title]`），标题字面不同，不能靠标题串匹配。
    故先用 DOI/PMID 精确配对，再用「标题指纹 + 年份」兜底。
    """
    t = title.lower().strip()
    t = re.sub(r"^\[|\]$", "", t)          # 去 PubMed 的方括号英译标记
    t = _NORM_TITLE_RE.sub("", t)
    return t[:120]


#: 标题指纹的最小长度 —— 太短的标题不具备唯一性。
#: 实测 bug：候选标题都是 "Sarcopenia"（6 词以内）且无 DOI 时，
#: 指纹完全相同 → 10 篇**不同文献**被归成一组 → Top 只剩 1 条。
#: 真实语料里短标题并不少见（`Aging`、`Sarcopenia`、`Autophagy` 这类单词标题）。
MIN_FINGERPRINT_LEN = 20


def pair_duplicates(cands: Iterable[EvidenceCandidate]) -> dict[str, list[str]]:
    """跨库配对：把指向同一文献的记录归到一组。

    配对优先级（只有确定性的键才配对，宁可不合并也不要误合并）：
      ① DOI 精确（归一化大小写）
      ② 无 DOI 时：标题指纹 + 年份，且**指纹长度 ≥ MIN_FINGERPRINT_LEN**
      ③ 其余一律不配对（各自独立）

    ⚠️ 为什么不按 PMID 配对：EvidenceCandidate 里没有 pmid 字段，
    多源统一记录才有。要按 PMID 配对请走 corpus_schema.dedupe()。

    ⚠️ 为什么要有 ③：短标题（如 "Sarcopenia"）的不同文献指纹相同，
    合并就是**丢证据**。证据链里少一条真证据比多一条重复更严重。
    返回 {组key: [doc_id, ...]}，只含 >=2 条的组。
    """
    groups: dict[str, list[str]] = {}
    for c in cands:
        fp = title_fingerprint(c.title)
        if c.doi:
            key = f"doi:{c.doi.lower().strip()}"
        elif c.year and len(fp) >= MIN_FINGERPRINT_LEN:
            key = f"title:{fp}|{int(c.year)}"
        else:
            continue          # 无法确定性判定，不参与配对
        groups.setdefault(key, []).append(c.doc_id)
    return {k: v for k, v in groups.items() if len(v) > 1}


def merge_and_rank(
    zh_cands: list[EvidenceCandidate],
    en_cands: list[EvidenceCandidate],
    anchors: list[ConceptAnchor],
    *,
    top_k: int = 10,
    need_lang: str = "",
    min_lang_slots: int = 2,
) -> list[dict[str, Any]]:
    """核心：中文库候选 + 英文库候选 → 合并 → 打分 → 排序 → top_k。

    这是「转换器」的输出。返回每项带 scored dims，便于证据链里说明
    **为什么选这条**（可审计，不是 AI 凭感觉）。
    """
    # ⚠️ 先按 doc_id 去重再打分。同一篇文献会命中多个主题检索式
    # （实测 PMC 1,800 篇里 204 篇跨主题重复，11.3%），
    # 不去重会导致同一篇在 Top 里出现 3 次，白白挤掉其它证据。
    raw = list(zh_cands) + list(en_cands)
    all_cands: list[EvidenceCandidate] = list(
        {c.doc_id: c for c in raw}.values())    # 保留最后一条（通常字段更全）
    by_id: dict[str, EvidenceCandidate] = {c.doc_id: c for c in all_cands}
    dups = pair_duplicates(all_cands)

    # 配对去重：同一文献的多语言版本只留一条主记录，
    # 选优规则 = **摘要更长者优先**（信息更全），平手看被引。
    # 不按分数选优 —— 分数里含语种偏好，会导致「选中的那条恰好是
    # 因为符合语种偏好而非内容更好」，让证据链说不清理由。
    dup_of: dict[str, str] = {}
    other_versions: dict[str, list[str]] = {}
    for members in dups.values():
        best = max(
            (by_id[m] for m in members if m in by_id),
            key=lambda c: (len(c.abstract or ""), c.cited_count or 0),
        )
        for m in members:
            if m == best.doc_id or m not in by_id:
                continue
            dup_of[m] = best.doc_id
            other_versions.setdefault(best.doc_id, []).append(m)

    scored: list[dict[str, Any]] = []
    for c in all_cands:
        if c.doc_id in dup_of:
            continue                      # 被同组更好版本替代
        s = score_candidate(c, anchors, need_lang=need_lang)
        scored.append({
            "doc_id": c.doc_id,
            "title": c.title,
            "journal": c.journal,
            "year": c.year,
            "source": c.source,
            "abstract_lang": c.abstract_lang,
            "cited_count": c.cited_count,
            "score": s["score"],
            "dims": s["dims"],
            "missing_concepts": s["missing_concepts"],
            # 同一文献的其它语种版本 —— 证据链里可注明
            # 「已有英文原版」或「仅中文报道」，避免重复引用同一条
            "other_lang_versions": other_versions.get(c.doc_id, []),
        })

    # 一个概念都没命中的候选直接剔除 —— 它们能进 Top 只是因为
    # design/recency/impact 这些与查询无关的维度凑分。
    # 证据链只放「确实讲到这个问题」的文献。
    # 注意：anchors 为空时（纯关键词检索模式）不做此剔除，否则全被删掉。
    if anchors:
        scored = [x for x in scored
                  if len(x["missing_concepts"]) < len(anchors)]
    scored.sort(key=lambda x: -x["score"])

    # ⚠️ **语种配额** —— 纯按分数排序会让中文库被系统性压掉。
    # demo 实测：中文候选 10 条、英文 58 条，Top 5 **全是英文**。
    # 根因是英文库同时占三方面优势：被引数高、年份新、recency 满分。
    # 但中文证据对门店/临床场景是**必要的**（医生和员工读中文），
    # 且中文报告常记录本地人群、本土方案，与英文文献不可替代。
    #
    # 规则（简单直白，别绕）：
    #   1. 语种数 < 2 → 不做配额，原样返回前 top_k
    #   2. 某语种在 Top 里的条数 < min_lang_slots → 从该语种**未入选的最高分**
    #      条目补进来；同时从 Top 里删掉**条数最多的那个语种**的最低分条目，
    #      保持总数不变、总量上限不被突破。
    langs_present = {c.abstract_lang for c in all_cands if c.abstract_lang}
    if len(langs_present) < 2 or top_k <= 0:
        return scored[:top_k]

    result = list(scored[:top_k])
    for lang in langs_present:
        have = sum(1 for r in result if r["abstract_lang"] == lang)
        while have < min_lang_slots:
            # 该语种尚未入选的最高分条目
            ref = {r["doc_id"] for r in result}
            extra = next((x for x in scored
                          if x["abstract_lang"] == lang and x["doc_id"] not in ref), None)
            if extra is None:
                break                    # 该语种没有更多候选
            if len(result) >= top_k:
                # 从「条数最多的语种」里删最低分那条，腾出位置
                donors = sorted(
                    {r["abstract_lang"] for r in result if r["abstract_lang"] != lang},
                    key=lambda lg: -sum(1 for r in result if r["abstract_lang"] == lg),
                )
                if not donors:
                    break
                donor = donors[0]
                victim_idx = next(
                    (i for i in range(len(result) - 1, -1, -1)
                     if result[i]["abstract_lang"] == donor), None)
                if victim_idx is None:
                    break
                result.pop(victim_idx)
            result.append(extra)
            have += 1
    result.sort(key=lambda x: -x["score"])
    return result[:top_k]
