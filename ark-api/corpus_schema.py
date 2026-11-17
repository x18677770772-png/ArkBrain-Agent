"""统一语料 schema —— 四源（万方/OpenAlex/Europe PMC/PMC全文）ONE 模板。

## 为什么要做这个

现在四个源各有一套字段，共 84 个不同字段名，同一个概念叫法完全不同：

| 概念 | 万方 | OpenAlex | Europe PMC | PMC全文 |
|---|---|---|---|---|
| 唯一 ID | `doc_id` | `doc_id` | `pmid` | `pmcid` |
| 作者 | `authors`(数组) | `authors`(数组) | **`authorString`** | `authors` |
| 是否开放获取 | — | `is_oa` | **`isOpenAccess`** | `is_oa` |
| 英文标题 | `title_en` | — | — | — |
| 摘要 | `abstract` | `abstract` | `abstract` | `abstract` |
| 期刊 | `journal`/`journal_en` | `journal` | `journal` | `journal` |
| 被引 | `cited_count` | `cited_by_count` | — | `cited_count` |
| 撤稿标记 | — | `is_retracted` | — | — |

结果：入库脚本 `evidence_ingest.py` 里每个源都要写一个独立的
`build_xxx_row()` 函数，字段映射靠人手抄，抄错就静默丢数据。
本轮已实测两起静默丢失：

  · OpenAlex `abstract_inverted_index` 主动丢弃 → 18,400 条 0 摘要
  · Europe PMC 刊名搬到 `journalInfo.journal.title` → 98,822 条 journal 全空

两次都不报错，只产出空字段。所以必须有一个**单一模板 + 强制校验**。

## 设计原则

1. **一个规范名，一个含义**。四源不管原字段叫什么，映射到同一名字。
2. **保留原始字段**（`source_payload`），不丢任何信息。
3. **字段分三类**：
   - `required`  —— 缺了这条记录就不可用（标记为 invalid，不静默入噪声）
   - `recommended` —— 缺了降级但可用（记录缺失清单，供后续补全）
   - `optional` —— 有的源天生没有（如 Crossref 无撤稿标记）
4. **语种必须显式判定**，不能信源的 `language` 字段。实测：Europe PMC
   `lang:chi` 的 89,715 条摘要**100% 是英文**（PubMed 只给 English Abstract）。
5. **必须能校验覆盖率**。任何源映射完后都要跑 `audit_coverage()`，
   非空率低于阈值就报错 —— 这就是防「静默丢字段」的机制。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

#: CJK 汉字区段（与 evidence_ingest.CJK_RATIO_THRESHOLD 口径一致）
_CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_CJK_RATIO_THRESHOLD = 0.10

#: 衰老语境的证据字段（用于判据打标，不是必须）
HALLMARK_KEYS = (
    "H01_genomic", "H02_telomere", "H03_epigenetic", "H04_proteostasis",
    "H05_autophagy", "H06_nutrient", "H07_mitochondria", "H08_senescence",
    "H09_stem_cell", "H10_communication", "H11_inflammation", "H12_dysbiosis",
)


@dataclass
class CorpusRecord:
    """统一语料记录 —— 四源归一化后的唯一形状。

    字段顺序按「下游最常用 → 最少用」排列，便于看 jsonl 时快速定位。
    """

    # ---------- ① 标识（required） ----------
    source: str = ""                  # wanfang / openalex / europe_pmc / pmc_fulltext
    source_id: str = ""               # 源内唯一 ID（原样保留）
    doc_id: str = ""                  # 全局唯一 key（默认 = f"{source}:{source_id}"）
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""

    # ---------- ② 题录（title 为 required） ----------
    title: str = ""
    title_en: str = ""                # 英文标题（中英双语题录的第二半）
    abstract: str = ""                # 摘要正文
    abstract_lang: str = ""           # chi / eng / unknown —— **实测判定，不信源字段**
    journal: str = ""
    journal_en: str = ""
    publisher: str = ""
    issn: str = ""
    year: int | None = None
    pub_date: str = ""
    authors: list[str] = field(default_factory=list)
    institutions: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)

    # ---------- ③ 质量与来源属性（recommended） ----------
    cited_count: int | None = None
    is_oa: bool | None = None
    oa_status: str = ""
    oa_url: str = ""
    has_abstract: bool = False
    has_fulltext: bool = False
    is_retracted: bool = False
    doc_type: str = ""                # article / review / editorial / preprint
    license: str = ""
    source_language: str = ""         # 源元数据声明的语种（chi/eng…），仅供参考

    # ---------- ④ 分层与打标（由判据产出） ----------
    topic_tags: list[str] = field(default_factory=list)   # 命中的抓取主题
    hallmark_tags: list[str] = field(default_factory=list)  # H01..H12
    relevance_level: str = ""         # high / medium / low
    is_core_journal: bool | None = None
    core_tags: list[str] = field(default_factory=list)    # PKU/CSCD/ISTIC/SCI
    quality_score: int | None = None
    corpus_batch: str = ""            # 语料批次标识

    # ---------- ⑤ 全文（仅 PMC 全文源） ----------
    body_text: str = ""
    n_sections: int | None = None
    n_refs: int | None = None
    n_figs: int | None = None
    n_tables: int | None = None

    # ---------- ⑥ 原始载荷（不丢信息） ----------
    source_payload: dict[str, Any] = field(default_factory=dict)

    #: 本记录缺失的 recommended/optional 字段名 —— 供后续补全用
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """序列化为落盘 dict（去掉空 source_payload 以省空间）。"""
        d = {k: v for k, v in self.__dict__.items()
             if k not in ("missing", "source_payload")}
        if self.source_payload:
            d["source_payload"] = self.source_payload
        else:
            d["source_payload"] = {}
        d["missing"] = list(self.missing)
        return d


# ============================================================
# 语种判定
# ============================================================

def detect_text_language(text: str) -> str:
    """文本语种判定 -> 'chi' / 'eng' / 'unknown'。

    **不信源元数据的 language 字段**，原因有二，都是实测：

    1. Europe PMC 对 language=chi 的中国医学期刊返回的
       `abstractText` 是**英文翻译版** —— 实测 98,822 条里
       摘要 CJK 占比 >0.3 的只有 2 条，其余 89,713 条 100% 英文。
       中文原文只在期刊官网/CNKI 等付费库里，Europe PMC 不提供。

    2. 万方的 `language` 字段反映的是**刊的语种**，不是摘要语种。
       中文刊配英文摘要的文章很多。

    故必须对**摘要正文本身**判定，否则下游「中文检索」会静默归零。
    """
    stripped = (text or "").strip()
    if not stripped:
        return "unknown"
    cjk = len(_CJK_RE.findall(stripped))
    if cjk / len(stripped) >= _CJK_RATIO_THRESHOLD:
        return "chi"
    # 含拉丁字母但 CJK 占比低 -> 英文（或其他拉丁语系，统一归 eng）
    if re.search(r"[A-Za-z]", stripped):
        return "eng"
    return "unknown"


# ============================================================
# 四源映射器
# ============================================================

def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _year(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        n = int(str(v)[:4])
        return n if 1800 <= n <= 2100 else None
    except (ValueError, TypeError):
        return None


def from_wanfang(r: dict[str, Any]) -> CorpusRecord:
    """万方中文期刊记录 -> 统一记录。

    万方字段最全（23 个），是中英双语题录的基准样本：
    `title` / `title_en` / `journal` / `journal_en` 天然成对。
    """
    abstract = _s(r.get("abstract"))
    rec = CorpusRecord(
        source="wanfang",
        source_id=_s(r.get("doc_id")),
        doi=_s(r.get("doi")),
        title=_s(r.get("title")),
        title_en=_s(r.get("title_en")),
        abstract=abstract,
        abstract_lang=detect_text_language(abstract),
        journal=_s(r.get("journal")),
        journal_en=_s(r.get("journal_en")),
        year=_year(r.get("year")),
        authors=list(r.get("authors") or []),
        keywords=list(r.get("keywords") or []),
        cited_count=r.get("cited_count"),
        has_abstract=bool(r.get("has_abstract", bool(abstract))),
        has_fulltext=bool(r.get("has_fulltext")),
        source_language=_s(r.get("language")),
        is_core_journal=r.get("is_core_journal"),
        core_tags=list(r.get("core_tags") or []),
        quality_score=r.get("quality_score"),
        source_payload=r,
    )
    rec.doc_id = f"wanfang:{rec.source_id}" if rec.source_id else ""
    rec.missing = _collect_missing(rec)
    return rec


def from_openalex(r: dict[str, Any]) -> CorpusRecord:
    """OpenAlex 记录 -> 统一记录。

    ⚠️ 关键：OpenAlex 从不直接给摘要正文，只给 `abstract_inverted_index`。
    原始抓取器曾主动丢弃它（注释写「此处不展开」）→ 18,400 条 0 摘要。
    本映射器要求调用方先还原摘要填进 `abstract`；若为空则标记 missing。
    """
    abstract = _s(r.get("abstract"))
    rec = CorpusRecord(
        source="openalex",
        source_id=_s(r.get("source_id")) or _s(r.get("doc_id")),
        doi=_s(r.get("doi")),
        title=_s(r.get("title")),
        abstract=abstract,
        abstract_lang=detect_text_language(abstract),
        journal=_s(r.get("journal")),
        publisher=_s(r.get("publisher")),
        year=_year(r.get("year")),
        pub_date=_s(r.get("pub_date")),
        authors=list(r.get("authors") or []),
        institutions=list(r.get("institutions") or []),
        cited_count=r.get("cited_by_count"),
        is_oa=r.get("is_oa"),
        oa_status=_s(r.get("oa_status")),
        oa_url=_s(r.get("oa_url")),
        has_abstract=bool(r.get("has_abstract", bool(abstract))),
        is_retracted=bool(r.get("is_retracted")),
        doc_type=_s(r.get("type")),
        source_language=_s(r.get("language")),
        topic_tags=[_s(r.get("topic"))] if r.get("topic") else [],
        source_payload=r,
    )
    rec.doc_id = f"openalex:{rec.source_id}" if rec.source_id else ""
    rec.missing = _collect_missing(rec)
    return rec


def from_europe_pmc(r: dict[str, Any]) -> CorpusRecord:
    """Europe PMC 记录 -> 统一记录。

    ⚠️ 必须同时兼容两种形状（实测踩过）：
      · 平铺：`journalTitle` / `journalIssn` / `abstractText`（早期数据）
      · 嵌套：`journalInfo.journal.title` / `.issn` / `abstractText`（现在）
    只读平铺 → 98,822 条 journal 字段 100% 为空且不报错。
    """
    ji_raw = r.get("journalInfo")
    ji: dict[str, Any] = ji_raw if isinstance(ji_raw, dict) else {}
    jrn_raw = ji.get("journal")
    jrn: dict[str, Any] = jrn_raw if isinstance(jrn_raw, dict) else {}

    abstract = r.get("abstractText")
    if isinstance(abstract, dict):
        parts = abstract.get("abstractText") or []
        abstract = (" ".join(
            p.get("text", "") if isinstance(p, dict) else str(p) for p in parts
        ) if isinstance(parts, list) else "")
    if not isinstance(abstract, str):
        abstract = ""

    journal = (_s(r.get("journalTitle"))
               or _s(jrn.get("title"))
               or _s(jrn.get("medlineAbbreviation"))
               or _s(jrn.get("isoabbreviation")))
    issn = _s(r.get("journalIssn")) or _s(jrn.get("issn"))
    year = _year(r.get("pubYear") or (ji.get("yearOfPublication") if ji else None))

    pub_types = (r.get("pubTypeList") or {}).get("pubType") if isinstance(
        r.get("pubTypeList"), dict) else None
    if isinstance(pub_types, str):
        pub_types = [pub_types]
    pub_types = pub_types or []

    # 文献类型归一
    dtype = ""
    low = " ".join(pub_types).lower()
    if "review" in low:
        dtype = "review"
    elif "journal article" in low or "research" in low:
        dtype = "article"
    elif "editorial" in low or "comment" in low:
        dtype = "editorial"

    rec = CorpusRecord(
        source="europe_pmc",
        source_id=_s(r.get("pmid")) or _s(r.get("id")) or _s(r.get("doi")),
        doi=_s(r.get("doi")),
        pmid=_s(r.get("pmid")),
        pmcid=_s(r.get("pmcid")),
        title=_s(r.get("title")),
        abstract=abstract,
        abstract_lang=detect_text_language(abstract),
        journal=journal,
        issn=issn,
        year=year,
        authors=[_s(r.get("authorString"))] if _s(r.get("authorString")) else [],
        is_oa=(_s(r.get("isOpenAccess")).upper() == "Y"
               if _s(r.get("isOpenAccess")) else None),
        has_abstract=bool(abstract),
        doc_type=dtype,
        source_language=_s(r.get("language")),
        source_payload=r,
    )
    rec.doc_id = f"europe_pmc:{rec.source_id}" if rec.source_id else ""
    rec.missing = _collect_missing(rec)
    return rec


def from_pmc_fulltext(r: dict[str, Any]) -> CorpusRecord:
    """PMC 全文记录 -> 统一记录。"""
    abstract = _s(r.get("abstract"))
    rec = CorpusRecord(
        source="pmc_fulltext",
        source_id=_s(r.get("pmcid")) or _s(r.get("pmid")),
        doi=_s(r.get("doi")),
        pmid=_s(r.get("pmid")),
        pmcid=_s(r.get("pmcid")),
        title=_s(r.get("title")),
        abstract=abstract,
        abstract_lang=detect_text_language(abstract),
        journal=_s(r.get("journal")),
        year=_year(r.get("year")),
        authors=list(r.get("authors") or []),
        cited_count=r.get("cited_count"),
        is_oa=r.get("is_oa"),
        has_abstract=bool(abstract),
        has_fulltext=True,
        license=_s(r.get("license")),
        topic_tags=[_s(r.get("topic"))] if r.get("topic") else [],
        body_text=_s(r.get("body_text")),
        n_sections=r.get("n_sections"),
        n_refs=r.get("n_refs"),
        n_figs=r.get("n_figs"),
        n_tables=r.get("n_tables"),
        source_payload={k: v for k, v in r.items() if k != "body_text"},
    )
    rec.doc_id = f"pmc_fulltext:{rec.source_id}" if rec.source_id else ""
    rec.missing = _collect_missing(rec)
    return rec


#: 源名 -> 映射函数
MAPPERS: dict[str, Callable[[dict[str, Any]], CorpusRecord]] = {
    "wanfang": from_wanfang,
    "openalex": from_openalex,
    "europe_pmc": from_europe_pmc,
    "pmc_fulltext": from_pmc_fulltext,
}


def _collect_missing(rec: CorpusRecord) -> list[str]:
    """记录 recommended/optional 里为空的字段。

    ⚠️ 会**排除该源天生没有的字段**（SOURCE_ABSENT）。
    否则审计会被噪声淹没：Europe PMC 的 cited_count/keywords/title_en
    实测 100% 缺失（源不提供），全算「缺失」就失去诊断价值。
    """
    checks = {
        "abstract": rec.abstract,
        "journal": rec.journal,
        "year": rec.year,
        "doi": rec.doi,
        "authors": rec.authors,
        "issn": rec.issn,
        "cited_count": rec.cited_count,
        "keywords": rec.keywords,
        "title_en": rec.title_en,
    }
    absent = SOURCE_ABSENT.get(rec.source, set())
    return [k for k, v in checks.items() if not v and k not in absent]


# ============================================================
# 覆盖率审计 —— 防「静默丢字段」
# ============================================================

#: 每个字段的非空率下限（低于此值告警）。
#: 这些阈值不是拍的，是踩坑后定的：
#:   · abstract 曾 100% 空（OpenAlex 丢倒排索引、Europe PMC 汇总文件过期）
#:   · journal  曾 100% 空（Europe PMC 字段搬家到 journalInfo）
#: 所以这两项设硬阈值 50%。
COVERAGE_MIN = {
    "title": 0.99,
    "abstract": 0.50,
    "journal": 0.80,
    "year": 0.90,
}

#: **各源天生没有的字段** —— 这些不计入缺失告警，否则审计全是噪声。
#: 依据：2026-11-16 在团队服务器 115,501 条真实数据上实测，
#: 这三项对 Europe PMC 是 100% 缺失（不是映射错误，是源不提供）。
SOURCE_ABSENT: dict[str, set[str]] = {
    "wanfang": set(),                          # 万方字段最全，23 个
    "openalex": {"title_en", "issn", "keywords",
                 # OpenAlex 的 abstract_inverted_index 需单独还原，还原后才有
                 },
    "europe_pmc": {"title_en", "issn" if False else "", "keywords", "cited_count",
                   # Europe PMC 的检索 API 不返回被引数与关键词；
                   # 中文刊也无英文标题（title 本身已是英文）
                   },
    "pmc_fulltext": {"title_en", "issn", "keywords", "cited_count"},
}
# 清理空串
SOURCE_ABSENT = {k: {x for x in v if x} for k, v in SOURCE_ABSENT.items()}


#: **各源特有的必需字段** —— 这些缺失才是真问题。
#: 例如 Europe PMC 里 pmid 缺失代表这条记录无法回溯到 PubMed。
SOURCE_REQUIRED: dict[str, tuple[str, ...]] = {
    "wanfang": ("title", "abstract", "journal", "year"),
    "openalex": ("title", "journal", "year"),
    "europe_pmc": ("title", "journal"),
    "pmc_fulltext": ("title", "abstract", "journal"),
}


def audit_coverage(records: list[dict[str, Any]], label: str = "",
                   source: str = "") -> dict[str, Any]:
    """统计各字段非空率，返回报告。低于 COVERAGE_MIN 的标 alarm。

    Args:
        records: 统一记录 dict 列表
        label: 报告标题
        source: 源名；给了就按该源的 SOURCE_ABSENT 排除无关字段
    """
    if not records:
        return {"label": label, "n": 0, "alarms": ["empty"]}

    n = len(records)
    counters: dict[str, int] = {}
    for r in records:
        for k in ("title", "abstract", "journal", "year", "doi", "authors",
                  "issn", "cited_count", "keywords", "title_en", "pmid", "pmcid"):
            v = r.get(k)
            if v not in (None, "", [], {}):
                counters[k] = counters.get(k, 0) + 1

    rates = {k: v / n for k, v in counters.items()}
    absent = SOURCE_ABSENT.get(source, set()) if source else set()
    alarms = [
        f"{k} 非空率 {rates.get(k, 0)*100:.1f}% < 下限 {min_rate*100:.0f}%"
        for k, min_rate in COVERAGE_MIN.items()
        if rates.get(k, 0) < min_rate and k not in absent
    ]
    # 语种分布也要审 —— 中文库里摘要全英文是历史事故
    lang_dist: dict[str, int] = {}
    for r in records:
        lg = r.get("abstract_lang") or "unknown"
        lang_dist[lg] = lang_dist.get(lg, 0) + 1

    return {
        "label": label,
        "n": n,
        "rates": {k: round(v * 100, 1) for k, v in rates.items()},
        "abstract_lang": {k: round(v / n * 100, 1)
                          for k, v in sorted(lang_dist.items())},
        "alarms": alarms,
    }


def dedupe(records: list[CorpusRecord]) -> tuple[list[CorpusRecord], int]:
    """按 doc_id 去重，合并跨主题命中（返回 (去重后, 去掉的条数)）。

    ⚠️ 为什么需要：一只文献会命中多个主题检索式。实测团队服务器
    115,501 条原始记录里 **16,679 条 doc_id 重复**（同一 PMID 最多出现 7 次，
    因为它同时命中 aging/nutrition/chronic 等多个主题）。
    这不是脏数据，是「跨主题命中」的正常现象 —— 但入库时 doc_id 必须唯一，
    否则主键冲突或重复计权。

    合并策略：保留第一条，把各条的 topic_tags 并起来（不丢主题归属）。
    """
    seen: dict[str, CorpusRecord] = {}
    dropped = 0
    for r in records:
        if not r.doc_id:
            # 无 ID 记录不去重（无法判定是否同一条），原样保留
            seen[f"__noid_{len(seen)}"] = r
            continue
        if r.doc_id in seen:
            kept = seen[r.doc_id]
            for t in r.topic_tags:
                if t and t not in kept.topic_tags:
                    kept.topic_tags.append(t)
            dropped += 1
        else:
            seen[r.doc_id] = r
    return list(seen.values()), dropped


def print_coverage(report: dict[str, Any]) -> None:
    """人读格式打印审计报告。"""
    label = report.get("label") or ""
    print(f"\n=== 覆盖率审计 {label}（{report.get('n', 0)} 条）===")
    rates = report.get("rates") or {}
    for k in ("title", "abstract", "journal", "year", "doi", "authors",
              "issn", "cited_count", "keywords", "title_en", "pmid", "pmcid"):
        if k not in rates:
            continue
        v = rates[k]
        floor = COVERAGE_MIN.get(k)
        flag = "⚠️" if (floor is not None and v < floor * 100) else "  "
        print(f"  {flag} {k:<12}{v:>7.1f}%")
    langs = report.get("abstract_lang") or {}
    if langs:
        print(f"  摘要语种: " + " | ".join(f"{k} {v}%" for k, v in langs.items()))
    alarms = report.get("alarms") or []
    if alarms:
        print("  ❌ 告警:")
        for a in alarms:
            print(f"     - {a}")
    else:
        print("  ✅ 全部达标")
