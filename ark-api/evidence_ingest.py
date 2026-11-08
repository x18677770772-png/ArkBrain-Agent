#!/usr/bin/env python3
"""evidence_documents 语料导入器（Phase 1 证据层首版）。

把本机 corpus/ 下的四类源记录映射成 evidence_documents 行并幂等写入：

| 源文件 | source_system | doc_type | 行数（实测） |
|---|---|---|---|
| genes/open-genes-all.jsonl | opengenes | gene | 2410 |
| drugage/drugage.csv | drugage | drug_evidence | 3423（含 7 行完全重复 -> 3416 条不同记录）|
| literature/europepmc-epigenetic-clock.jsonl | europe_pmc | literature | 5 |
| datasets/clock_descriptions.csv | europe_pmc | clock | 233 |

本轮只导小样本（--limit），不导全量。

## 幂等与冻结契约（关键约束，勿绕过）

本表有一道 DB 触发器 evidence_documents_freeze_grading_trg：写入后
payload / evidence_grade / grade_basis / checksum 四元组不可变
（DESIGN §2.6 的分级可回放契约）。因此：

- 同一 (source_system, source_id, source_version) 且内容相同 -> UPSERT 命中，
  只刷新可变的镜像列（title / doc_key / cited_by / content_text / alt_ids），
  新增行数 = 0（幂等）。
- 同一三元组但内容变了（checksum 不同）-> 不覆盖。冻结契约规定修订走
  「新版本行 + 旧行 superseded」，而不是就地改四元组。导入器把这种行计入
  changed 统计并原样跳过 —— 需要落新内容时应提升 --source-version。
- 撤稿状态（status / retracted_at / retraction_*）不由导入器触碰：
  重导语料不得复活已撤稿的行。

## 分级映射（v1 裁决，理由见 .ai/DESIGN-evidence-documents.md §4.1）

grade_basis 强制 <rule_name>@v<version> 格式（DB CHECK）：

- opengenes.anchor_confidence@v1 —— 双轴：(curator 置信档) x (可引用文献锚点档)。
  规则名**不叫** confidence_level：实现读的是两轴，光叫 confidence_level 会让
  复核者按「纯置信度映射」去回放，对不上（DESIGN §2.6 回放契约要求规则名能定位实现）。
- drugage.lifespan_sig@v1 —— ITP（独立多中心测试）x 显著性。效应方向
  （延长/缩短）**不进分级**：分级只表达证据强度，方向留在 payload。
- europe_pmc.pub_type@v1 —— 文献研究设计（关键词判定，封顶 high：
  系统综述需人工复核才可升 strongest，见 DESIGN §4.1 备注）。
- europe_pmc.clock_method@v1 —— 时钟方法条目：语料不含被引论文研究设计信息，
  且时钟行是工具说明而非延寿论断本身 -> 统一 low（工具文档不得冒用高等级
  去支撑延寿结论）。
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent

#: 语料快照版本。修订语料时应提升此值 —— 走「新版本行 + 旧行 superseded」，
#: 而不是就地改已冻结的四元组（DESIGN §2.6）。
DEFAULT_SOURCE_VERSION = "v1"

#: grade_basis 合法性（与 DB CHECK 同规则，导入前先挡一道）。
GRADE_BASIS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/+]*@v[0-9]+$")

#: checksum 合法性（与 DB CHECK 同规则）。
CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")

DOC_TYPES = ("gene", "drug_evidence", "literature", "guideline", "dataset", "clock")
SOURCE_SYSTEMS = ("opengenes", "drugage", "europe_pmc", "nhanes", "biolearn")
EVIDENCE_GRADES = ("strongest", "high", "moderate", "low", "weakest")


# --------------------------------------------------------------------------
# 规范化工具
# --------------------------------------------------------------------------

def canonical_json(value: Any) -> str:
    """规范化 JSON 序列化。

    sort_keys + 紧凑分隔符 + 不转义非 ASCII：保证同一份 payload
    在任何机器、任何时刻算出同一个 sha256（checksum 的前提）。
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def checksum_of(payload: Any) -> str:
    """payload -> 64 位十六进制 sha256。

    对 canonical_json(payload) 取 sha256。已实测 PG jsonb 往返后
    再规范化仍 100% 字节一致，故该值可由库中行反算复核。
    """
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _clean(value: Any) -> str:
    """去首尾空白 + 折叠内部连续空白。"""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_pmid(raw: Any) -> str | None:
    """PMID 归一化：去空白、去 'pmid:' 前缀；非纯数字 -> None。

    语料实测：基因记录的 pmid 尾部带空格，且有 16 条非数字脏值。
    """
    text = _clean(raw)
    if not text:
        return None
    text = re.sub(r"^(pmid|pubmed):", "", text, flags=re.IGNORECASE).strip()
    if not text.isdigit():
        return None
    return text


def normalize_doi(raw: Any) -> str | None:
    """DOI 归一化：去空白、去 URL 前缀（https://doi.org/ 等），保留大小写。

    DESIGN §2.5：doi_pmid_norm 存规范化值；cited_by 用 'doi:<id>' 前缀格式。
    """
    text = _clean(raw)
    if not text:
        return None
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^doi:", "", text, flags=re.IGNORECASE).strip()
    return text or None


# --------------------------------------------------------------------------
# 源加载器（load_*）：只负责把语料读成 dict 列表，不做映射
# --------------------------------------------------------------------------

def load_opengenes(path: Path) -> list[dict[str, Any]]:
    """读 genes/open-genes-all.jsonl（每行一个 JSON 对象）。"""
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} JSON 解析失败: {exc}") from exc
    return records


def load_drugage(path: Path) -> list[dict[str, Any]]:
    """读 drugage/drugage.csv（15 列，带表头）。

    实测列名（2026-11-06 本机语料复测，顺序即文件列序）：
    compound_name, species, strain, dosage, age_at_initiation, treatment_duration,
    avg_lifespan_change_percent, avg_lifespan_significance, max_lifespan_change_percent,
    max_lifespan_significance, gender, weight_change_percent, weight_change_significance,
    ITP, pubmed_id
    """
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows: list[dict[str, Any]] = []
        for row in reader:
            rows.append({(k or "").strip(): (v if v is not None else "") for k, v in row.items()})
        return rows


def load_literature(path: Path) -> list[dict[str, Any]]:
    """读 literature/europepmc-epigenetic-clock.jsonl。

    实测键（7 个）：title, abstract, journal, year, pmid, pmcid, isOpenAccess
    """
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} JSON 解析失败: {exc}") from exc
    return records


def load_clocks(path: Path) -> list[dict[str, Any]]:
    """读 datasets/clock_descriptions.csv。

    实测列名：clock_name, description, modality, year, n_features, citation, doi
    """
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows: list[dict[str, Any]] = []
        for row in reader:
            rows.append({(k or "").strip(): (v if v is not None else "") for k, v in row.items()})
        return rows


# --------------------------------------------------------------------------
# 分级规则 v1（设计裁决，理由与实测分布见 .ai/DESIGN-evidence-documents.md §4.1）
#
# 【为什么不能直接按 confidence_level 1:1 映射】
#   Open Genes 88% 落在 lowest（G10）。1:1 映射会把 2128 条挤进 weakest 一档，
#   五档失去区分度 —— 但**不能**用「cited_by 非空」来切（G14：非空不等于独立文献背书，
#   可能是重复/已撤稿/无关/不支持该论断的引用）。
#
# 【本轮采用的两轴规则】
#   轴一「证据锚点」anchor_class：按记录自身 research 分支里**支持长寿论断**的
#     可引用标识符在哪一支、是什么强度来分档 —— 这是**可复核的质量标准**，
#     落在源记录结构上，不是导入后拼出来的引用数组。
#       A1 primary_pmid   increaseLifespan 分支带 PMID  → 主实验且可 PubMed 检索
#       A2 primary_doi    increaseLifespan 分支带 DOI   → 主实验可引用但非 PubMed 收录
#       A3 longevity_cite 长寿相关分支（延寿效应/早衰症/改善关键生命过程）带引用
#       A4 ageexpr_cite   仅 ageRelatedChangesOfGene 带引用（衰老相关表达变化）
#       A5 other_or_curated 其它分支带引用，**或**无可引用标识但有策展的衰老特异性证据
#       A6 bare           既无可引用标识，也无衰老特异性策展（仅通用蛋白/GO 注释）
#   轴二「策展置信」confidenceLevel：只在 A1/A2 上有区分度（其余锚点档内
#     confidenceLevel 恒为 lowest，携带零信息），故仅用于 A1/A2 分档。
#     —— 这是刻意的取舍：不让 88% 的 lowest 参与降档，避免「几乎全是 weakest」。
#   规则名 `opengenes.anchor_confidence@v1`（规则名自带实现语义，与 @v1 版本同现）。

GENE_LONGEVITY_BRANCHES = (
    "geneAssociatedWithLongevityEffects",
    "geneAssociatedWithProgeriaSyndromes",
    "interventionToGeneImprovesVitalProcesses",
)
GENE_AGE_EXPR_BRANCH = "ageRelatedChangesOfGene"
GENE_PRIMARY_BRANCH = "increaseLifespan"

GENE_GRADE_BASIS = "opengenes.anchor_confidence@v1"
DRUGAGE_GRADE_BASIS = "drugage.lifespan_sig@v1"
LITERATURE_GRADE_BASIS = "europe_pmc.pub_type@v1"
CLOCK_GRADE_BASIS = "europe_pmc.clock_method@v1"


def _research_entries(record: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """产出 (分支名, 条目) 序列 —— 只取 dict 型的条目，防御脏数据。"""
    researches = record.get("researches") or {}
    if not isinstance(researches, dict):
        return
    for branch, entries in researches.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict):
                yield branch, entry


def _entry_pmid(entry: dict[str, Any]) -> str | None:
    return normalize_pmid(entry.get("pmid"))


def _entry_doi(entry: dict[str, Any]) -> str | None:
    return normalize_doi(entry.get("doi"))


def _entry_has_citation(entry: dict[str, Any]) -> bool:
    return bool(_entry_pmid(entry) or _entry_doi(entry))


def _has_aging_curation(record: dict[str, Any]) -> bool:
    """记录里是否存在**衰老特异性**的策展内容（非通用蛋白/GO 注释）。"""
    for field in ("agingMechanisms", "diseases", "diseaseCategories", "methylationCorrelation"):
        value = record.get(field)
        if isinstance(value, list) and any(
            isinstance(x, dict) and _clean(x.get("name")) for x in value
        ):
            return True
        if isinstance(value, list) and value and not all(isinstance(x, dict) for x in value):
            return True
    return False


def gene_anchor_class(record: dict[str, Any]) -> str:
    """Open Genes 证据锚点档（A1..A6），见模块 docstring 的轴一定义。"""
    entries = list(_research_entries(record))
    primary = [e for branch, e in entries if branch == GENE_PRIMARY_BRANCH]
    if any(_entry_pmid(e) for e in primary):
        return "A1"
    if any(_entry_doi(e) for e in primary):
        return "A2"
    if any(_entry_has_citation(e) for b, e in entries if b in GENE_LONGEVITY_BRANCHES):
        return "A3"
    if any(_entry_has_citation(e) for b, e in entries if b == GENE_AGE_EXPR_BRANCH):
        return "A4"
    if any(_entry_has_citation(e) for _, e in entries):
        return "A5"
    if _has_aging_curation(record):
        return "A5"
    return "A6"


def gene_confidence(record: dict[str, Any]) -> str:
    """策展置信度（'highest'/'high'/'moderate'/'low'/'lowest'）。"""
    value = record.get("confidenceLevel")
    if isinstance(value, dict):
        value = value.get("name")
    return _clean(value) or "lowest"


def grade_gene(record: dict[str, Any]) -> tuple[str, str]:
    """Open Genes 分级 -> (evidence_grade, grade_basis)。"""
    anchor = gene_anchor_class(record)
    confidence = gene_confidence(record)
    if anchor == "A1":
        grade = "strongest" if confidence in ("highest", "high") else "high"
    elif anchor == "A2":
        grade = "high" if confidence in ("highest", "high") else "moderate"
    elif anchor == "A3":
        grade = "moderate"
    elif anchor in ("A4", "A5"):
        grade = "low"
    else:
        grade = "weakest"
    return grade, GENE_GRADE_BASIS


def _float_or_none(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def grade_drugage(row: dict[str, Any]) -> tuple[str, str]:
    """DrugAge 分级 -> (evidence_grade, grade_basis)。

    规则（按序命中即返回）：
      1. ITP=Yes 且平均寿命变化显著（S）        -> strongest
         ITP = NIA Intervention Testing Program（跨实验室多中心盲法复现），
         是本语料里唯一的「独立复现」信号 —— 用户任务书指定的「ITP=Yes 且显著 → 较高档」。
      2. ITP=Yes 且非显著                       -> moderate
         （复现了但没显著：证据强度取决于「是否复现」，而非「是否显著」）
      3. ITP=No 且平均寿命变化显著（S）          -> moderate
      4. ITP=No 且仅最大寿命变化显著（S）        -> low
      5. 其余（非 ITP 且均不显著）              -> weakest
    方向（延寿 / 缩短）**不进分级** —— 分级只表达「证据强度」，方向是结论本身，
    由 payload 保留原值；把方向混进等级会让「缩短 96%」和「延长 13%」同档，
    反而丢掉可复核性（理由见 DESIGN §4.1）。
    """
    itp = _clean(row.get("ITP")).lower() == "yes"
    avg_sig = _clean(row.get("avg_lifespan_significance")).upper() == "S"
    max_sig = _clean(row.get("max_lifespan_significance")).upper() == "S"
    if itp and avg_sig:
        return "strongest", DRUGAGE_GRADE_BASIS
    if itp:
        return "moderate", DRUGAGE_GRADE_BASIS
    if avg_sig:
        return "moderate", DRUGAGE_GRADE_BASIS
    if max_sig:
        return "low", DRUGAGE_GRADE_BASIS
    return "weakest", DRUGAGE_GRADE_BASIS


# Europe PMC 文献研究设计识别（语料无 pub_type 字段，只能从 title+abstract 文本判定）。
# 关键词表刻意保守：命中即采信，不命中不猜。
_LIT_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("meta", ("systematic review", "meta-analysis", "meta analysis", "metaanalys"), "high"),
    ("rct", ("randomized", "randomised", "randomly assigned", "randomly allocated",
             "clinical trial", "controlled trial", "placebo-controlled", "placebo controlled"),
     "high"),
    ("cohort", ("longitudinal", "cohort", "prospective", "retrospective"), "moderate"),
    ("case_control", ("case-control", "case control", "cross-sectional", "cross sectional"),
     "moderate"),
    ("pilot", ("pilot study", "pilot ", "feasibility", "preliminary", "proof-of-concept"), "low"),
    ("case_report", ("case report", "case series"), "weakest"),
    ("perspective", ("this perspective", "perspective argues", "commentary", "editorial",
                     "we argue", "in this article we", "viewpoint"), "weakest"),
)

#: 文献分级的自动判定**封顶 high**：DESIGN §4.1 备注「系统综述不能仅凭 pub_type
#: 自动等于最高可信度，映射表须经人工复核后才生效」。本语料连 pub_type 都没有，
#: 只能文本匹配 —— 若文本命中「meta-analysis」就自动给 strongest，等于把
#: G14 挑战过的做法换个输入源再来一次。故 strongest 只留给人工复核过的行。
LITERATURE_AUTO_GRADE_CAP = "high"

#: 五档的强弱序（index 越小越强），用于把等级钳到封顶档。
_GRADE_STRENGTH_ORDER = ("strongest", "high", "moderate", "low", "weakest")


def _cap_grade(grade: str) -> str:
    """把文献自动判定等级钳到 LITERATURE_AUTO_GRADE_CAP（不得自动给 strongest）。

    封顶必须在代码里生效，不能只靠 _LIT_RULES 表里恰好没人写 strongest ——
    否则日后有人加一条 strongest 规则，DESIGN §4.1 的「不自动给 strongest」
    就静默失效，而没有任何测试会拦住它。

    强弱序里 index 越小越强（strongest=0），故「比封顶档更强」= index 更小。
    """
    cap_idx = _GRADE_STRENGTH_ORDER.index(LITERATURE_AUTO_GRADE_CAP)
    grade_idx = _GRADE_STRENGTH_ORDER.index(grade)
    if grade_idx < cap_idx:      # 比封顶档更强 -> 降级到封顶档
        return LITERATURE_AUTO_GRADE_CAP
    return grade



def classify_literature_design(record: dict[str, Any]) -> tuple[str, str]:
    """判定文献研究设计 -> (design_label, evidence_grade)。"""
    text = " ".join([
        _clean(record.get("title")),
        _clean(record.get("abstract")).lower(),
    ]).lower()
    for label, needles, grade in _LIT_RULES:
        if any(needle in text for needle in needles):
            return label, grade
    return "unclassified", "low"


def grade_literature(record: dict[str, Any]) -> tuple[str, str]:
    """Europe PMC 文献分级 -> (evidence_grade, grade_basis)。"""
    _, grade = classify_literature_design(record)
    return _cap_grade(grade), LITERATURE_GRADE_BASIS


def grade_clock(row: dict[str, Any]) -> tuple[str, str]:
    """时钟方法条目分级 -> (evidence_grade, grade_basis)。

    时钟行是**测量工具的说明**，不是「某干预延长寿命」的论断本身；语料里没有
    被引论文的研究设计信息，无法按设计分档。故统一 `low`：
    工具文档不得冒用基因/药物/文献的高等级去支撑延寿结论（延寿宣称红线）。
    """
    return "low", CLOCK_GRADE_BASIS


# --------------------------------------------------------------------------
# 记录 -> evidence_documents 行映射
# --------------------------------------------------------------------------

#: DrugAge 规范化的字段白名单（列序固定）——DESIGN §4.2 要求「导入前固定」。
#: 用**全部 15 列**而非子集：实测子集键会让 407 条不同记录撞成同一个 source_id
#: （UPSERT 时互相覆盖 → 丢记录），全列规范化得 3416 个不同 source_id。
DRUGAGE_CANONICAL_COLUMNS = (
    "compound_name", "species", "strain", "dosage", "age_at_initiation",
    "treatment_duration", "avg_lifespan_change_percent", "avg_lifespan_significance",
    "max_lifespan_change_percent", "max_lifespan_significance", "gender",
    "weight_change_percent", "weight_change_significance", "ITP", "pubmed_id",
)


def _canon_component(value: Any) -> str:
    """规范化单值：去首尾空白、内部空白折叠、NULL -> 空串、分隔符转义。"""
    return _clean(value).replace("\\", "\\\\").replace("|", "\\|")


def drugage_source_id(row: dict[str, Any]) -> str:
    """DrugAge 无原生 ID -> sha256(规范化全行内容)。

    与 DESIGN §4.2 一致：内容哈希判「是不是同一条记录」，checksum 判「内容是否变」。
    边界（同 DESIGN §4.2 备注）：字段增删或规范化规则变更会改变哈希。
    """
    parts = [_canon_component(row.get(col)) for col in DRUGAGE_CANONICAL_COLUMNS]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _collect_cited_by(entries: Iterable[tuple[str, dict[str, Any]]]) -> list[str]:
    """从 research 条目收集被引标识 -> ['pmid:123', 'doi:10.x/..']（去重、排序）。"""
    found: set[str] = set()
    for _, entry in entries:
        pmid = _entry_pmid(entry)
        if pmid:
            found.add(f"pmid:{pmid}")
        doi = _entry_doi(entry)
        if doi:
            found.add(f"doi:{doi}")
    return sorted(found)


def _gene_text(record: dict[str, Any]) -> tuple[str, str]:
    """基因行 -> (title, content_text)。"""
    symbol = _clean(record.get("symbol"))
    name = _clean(record.get("name"))
    title = f"{symbol} — {name}" if name else symbol
    parts: list[str] = [symbol, name]
    aliases = record.get("aliases")
    if isinstance(aliases, list):
        parts.extend(_clean(a) for a in aliases if _clean(a))
    for field in ("agingMechanisms", "diseases"):
        value = record.get(field)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and _clean(item.get("name")):
                    parts.append(_clean(item["name"]))
    for branch, entry in list(_research_entries(record))[:20]:
        bits = [branch, _clean(entry.get("modelOrganism")),
                _clean(entry.get("interventionResultForLifespan"))]
        change = _float_or_none(entry.get("lifespanMeanChangePercent"))
        if change is not None:
            bits.append(f"lifespan change {change:+.1f}%")
        comment = _clean(entry.get("comment"))
        if comment:
            bits.append(comment[:400])
        parts.append(" ".join(b for b in bits if b))
    return title, " ".join(p for p in parts if p)[:20000]


def build_gene_row(record: dict[str, Any], source_version: str) -> dict[str, Any]:
    """Open Genes 记录 -> evidence_documents 行（纯函数，便于单测）。"""
    grade, basis = grade_gene(record)
    payload = record
    title, content_text = _gene_text(record)
    return {
        "doc_type": "gene",
        "source_system": "opengenes",
        "source_id": _clean(record.get("id")),
        "source_version": source_version,
        "doc_key": _clean(record.get("symbol")),
        "title": title,
        "authors": [],
        "journal": None,
        "pub_year": None,
        "doi_pmid": None,
        "alt_ids": [],
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": payload,
        "cited_by": _collect_cited_by(_research_entries(record)),
        "content_text": content_text,
        "checksum": checksum_of(payload),
    }


def build_drugage_row(row: dict[str, Any], source_version: str) -> dict[str, Any]:
    """DrugAge 行 -> evidence_documents 行。"""
    grade, basis = grade_drugage(row)
    compound = _clean(row.get("compound_name"))
    species = _clean(row.get("species"))
    strain = _clean(row.get("strain"))
    avg = _float_or_none(row.get("avg_lifespan_change_percent"))
    avg_text = f"{avg:+.1f}%" if avg is not None else "n/a"
    title = f"{compound} — {species}（平均寿命 {avg_text}）"
    parts = [
        compound, species, strain, _clean(row.get("dosage")),
        f"avg lifespan change {avg_text}",
        f"avg significance {_clean(row.get('avg_lifespan_significance'))}",
        f"max lifespan change {_clean(row.get('max_lifespan_change_percent'))}",
        f"max significance {_clean(row.get('max_lifespan_significance'))}",
        f"ITP {_clean(row.get('ITP'))}",
        f"pubmed {_clean(row.get('pubmed_id'))}",
    ]
    pmid = normalize_pmid(row.get("pubmed_id"))
    cited_by = [f"pmid:{pmid}"] if pmid else []
    return {
        "doc_type": "drug_evidence",
        "source_system": "drugage",
        "source_id": drugage_source_id(row),
        "source_version": source_version,
        "doc_key": f"{compound}|{species}",
        "title": title,
        "authors": [],
        "journal": None,
        "pub_year": None,
        "doi_pmid": None,
        "alt_ids": [],
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": dict(row),
        "cited_by": cited_by,
        "content_text": " ".join(p for p in parts if p)[:20000],
        "checksum": checksum_of(dict(row)),
    }


def build_literature_row(record: dict[str, Any], source_version: str) -> dict[str, Any]:
    """Europe PMC 文献记录 -> evidence_documents 行。"""
    grade, basis = grade_literature(record)
    pmid = normalize_pmid(record.get("pmid"))
    pmcid = _clean(record.get("pmcid"))
    title = _clean(record.get("title"))
    journal = _clean(record.get("journal")) or None
    year = _float_or_none(record.get("year"))
    alt_ids = [pmcid] if pmcid else []
    content_text = " ".join(p for p in [
        title, _clean(record.get("abstract")), journal or "",
        str(int(year)) if year is not None else "",
    ] if p)[:20000]
    return {
        "doc_type": "literature",
        "source_system": "europe_pmc",
        "source_id": pmid or _clean(record.get("pmcid")) or checksum_of(record)[:16],
        "source_version": source_version,
        "doc_key": pmid or "",
        "title": title,
        "authors": [],
        "journal": journal,
        "pub_year": int(year) if year is not None else None,
        "doi_pmid": pmid,
        "alt_ids": alt_ids,
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": record,
        "cited_by": [],
        "content_text": content_text,
        "checksum": checksum_of(record),
    }


def build_clock_row(row: dict[str, Any], source_version: str) -> dict[str, Any]:
    """时钟方法条目 -> evidence_documents 行。"""
    grade, basis = grade_clock(row)
    name = _clean(row.get("clock_name"))
    doi = normalize_doi(row.get("doi"))
    year = _float_or_none(row.get("year"))
    content_text = " ".join(p for p in [
        name, _clean(row.get("description")), _clean(row.get("modality")),
        _clean(row.get("n_features")), _clean(row.get("citation")),
        str(int(year)) if year is not None else "",
    ] if p)[:20000]
    return {
        "doc_type": "clock",
        "source_system": "europe_pmc",
        "source_id": name,
        "source_version": source_version,
        "doc_key": name,
        "title": f"{name} — {_clean(row.get('modality'))} 时钟".strip(" —"),
        "authors": [],
        "journal": None,
        "pub_year": int(year) if year is not None else None,
        "doi_pmid": None,
        "alt_ids": [],
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": dict(row),
        "cited_by": [f"doi:{doi}"] if doi else [],
        "content_text": content_text,
        "checksum": checksum_of(dict(row)),
    }


# --------------------------------------------------------------------------
# 写入层
# --------------------------------------------------------------------------

_INSERT_SQL = """
INSERT INTO evidence_documents
  (doc_type, source_system, source_id, source_version, doc_key, title, authors,
   journal, pub_year, doi_pmid, alt_ids, url, evidence_grade, grade_basis,
   payload, cited_by, content_text, checksum)
VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb,$8,$9,$10,$11,$12,$13,$14,$15::jsonb,$16,$17,$18)
ON CONFLICT (source_system, source_id, source_version) DO UPDATE
   SET doc_key    = EXCLUDED.doc_key,
       title     = EXCLUDED.title,
       authors   = EXCLUDED.authors,
       journal   = EXCLUDED.journal,
       pub_year  = EXCLUDED.pub_year,
       doi_pmid  = EXCLUDED.doi_pmid,
       alt_ids   = EXCLUDED.alt_ids,
       url       = EXCLUDED.url,
       cited_by  = EXCLUDED.cited_by,
       content_text = EXCLUDED.content_text,
       updated_at = now()
 WHERE evidence_documents.checksum = EXCLUDED.checksum
RETURNING (xmax = 0) AS inserted;
"""

#: UPSERT 的 WHERE 子句只允许刷新**非冻结**列。冻结四元组
#: （payload / evidence_grade / grade_basis / checksum）由 DB 触发器保护，
#: 这里再挡一道：checksum 不同即视为「内容已变」，不覆盖（须走新版本行）。
#: 触发器会在这条 UPDATE 上抛 RaiseError，故必须靠 WHERE 让它根本不发生。
_FROZEN_COLUMNS = ("payload", "evidence_grade", "grade_basis", "checksum")


def validate_row(row: dict[str, Any]) -> None:
    """入库前的自检 —— 与 DB CHECK 同规则，先在应用层挡一道。"""
    if row["doc_type"] not in DOC_TYPES:
        raise ValueError(f"doc_type 非法: {row['doc_type']}")
    if row["source_system"] not in SOURCE_SYSTEMS:
        raise ValueError(f"source_system 非法: {row['source_system']}")
    if row["evidence_grade"] not in EVIDENCE_GRADES:
        raise ValueError(f"evidence_grade 非法: {row['evidence_grade']}")
    if not GRADE_BASIS_RE.match(row["grade_basis"]):
        raise ValueError(f"grade_basis 不符合 <rule>@v<n>: {row['grade_basis']}")
    if not CHECKSUM_RE.match(row["checksum"]):
        raise ValueError(f"checksum 不是 64 位小写 hex: {row['checksum']}")
    if not row["source_id"]:
        raise ValueError("source_id 为空")
    if not row["doc_key"]:
        raise ValueError(f"doc_key 为空（{row['source_system']}）")
    for ref in row["cited_by"]:
        if not (ref.startswith("pmid:") or ref.startswith("doi:")):
            raise ValueError(f"cited_by 前缀非法: {ref}")


async def upsert_rows(conn: Any, rows: list[dict[str, Any]]) -> dict[str, int]:
    """幂等写入。返回 {inserted, updated, skipped_conflict}。

    skipped_conflict = 同一三元组但 checksum 不同（内容已变）。
    此类行**不覆盖**：冻结契约要求走「新版本行 + 旧行 superseded」，
    需由调用方提升 source_version 后重导。
    """
    stats = {"inserted": 0, "updated": 0, "skipped_conflict": 0}
    for row in rows:
        validate_row(row)
        params = (
            row["doc_type"], row["source_system"], row["source_id"], row["source_version"],
            row["doc_key"], row["title"], json.dumps(row["authors"], ensure_ascii=False),
            row["journal"], row["pub_year"], row["doi_pmid"], row["alt_ids"], row["url"],
            row["evidence_grade"], row["grade_basis"],
            json.dumps(row["payload"], ensure_ascii=False), row["cited_by"],
            row["content_text"], row["checksum"],
        )
        rec = await conn.fetchrow(_INSERT_SQL, *params)
        if rec is None:
            # WHERE checksum = EXCLUDED.checksum 不成立 -> 内容已变，且冻结列不可改。
            stats["skipped_conflict"] += 1
        elif rec["inserted"]:
            stats["inserted"] += 1
        else:
            stats["updated"] += 1
    return stats


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """统计：各 doc_type 计数 + 分级分布（用于 CLI 输出与单测断言）。"""
    by_type: dict[str, int] = {}
    by_grade: dict[str, int] = {}
    for row in rows:
        by_type[row["doc_type"]] = by_type.get(row["doc_type"], 0) + 1
        by_grade[row["evidence_grade"]] = by_grade.get(row["evidence_grade"], 0) + 1
    return {
        "total": len(rows),
        "by_doc_type": dict(sorted(by_type.items())),
        "by_grade": {g: by_grade.get(g, 0) for g in EVIDENCE_GRADES},
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

CORPUS_FILES = {
    "genes": ("genes/open-genes-all.jsonl", load_opengenes),
    "drugage": ("drugage/drugage.csv", load_drugage),
    "literature": ("literature/europepmc-epigenetic-clock.jsonl", load_literature),
    "clocks": ("datasets/clock_descriptions.csv", load_clocks),
}

BUILDERS = {
    "genes": build_gene_row,
    "drugage": build_drugage_row,
    "literature": build_literature_row,
    "clocks": build_clock_row,
}


def collect_rows(corpus_dir: Path, limit: int | None, source_version: str,
                 sources: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """读语料 -> 映射成待入库行（纯函数，不碰 DB）。

    limit = 每个源各取多少条（None/0 = 全量）。本轮默认走小样本。
    """
    rows: list[dict[str, Any]] = []
    for name, (rel, loader) in CORPUS_FILES.items():
        if sources and name not in sources:
            continue
        path = corpus_dir / rel
        if not path.exists():
            raise FileNotFoundError(f"语料文件缺失: {path}")
        records = loader(path)
        if limit:
            records = records[:limit]
        builder = BUILDERS[name]
        rows.extend(builder(record, source_version) for record in records)
    return rows


def _print_stats(label: str, summary: dict[str, Any], stats: dict[str, int] | None = None) -> None:
    print(f"\n=== {label} ===")
    print(f"总行数: {summary['total']}")
    print("按 doc_type:")
    for doc_type, count in summary["by_doc_type"].items():
        print(f"  {doc_type:>14}: {count}")
    print("按 evidence_grade:")
    for grade in EVIDENCE_GRADES:
        print(f"  {grade:>14}: {summary['by_grade'][grade]}")
    if stats is not None:
        print(f"写入: 新增 {stats['inserted']} / 更新 {stats['updated']} "
              f"/ 内容已变跳过 {stats['skipped_conflict']}")


async def _run(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(HERE))
    from db import create_pool  # noqa: PLC0415 —— 延迟导入，避免模块级依赖 asyncpg

    corpus_dir = Path(args.corpus_dir).expanduser().resolve()
    rows = collect_rows(corpus_dir, args.limit, args.source_version, args.sources)
    summary = summarize(rows)
    _print_stats("待导入样本", summary)

    if args.dry_run:
        print("\n--dry-run：未写库。")
        return 0

    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            stats = await upsert_rows(conn, rows)
            total_rows = await conn.fetchval("SELECT count(*) FROM evidence_documents")
    finally:
        await pool.close()
    _print_stats("写入结果", summary, stats)
    print(f"库内 evidence_documents 总行数: {total_rows}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="evidence_documents 语料导入器（小样本验证用）")
    parser.add_argument("--corpus-dir", default=str(REPO_ROOT / "corpus"),
                        help="语料根目录（默认 <repo>/corpus）")
    parser.add_argument("--limit", type=int, default=100,
                        help="每个源各取多少条（0 = 全量；本轮默认 100）")
    parser.add_argument("--source-version", default=DEFAULT_SOURCE_VERSION,
                        help=f"语料快照版本（默认 {DEFAULT_SOURCE_VERSION}）")
    parser.add_argument("--sources", nargs="*", choices=sorted(CORPUS_FILES),
                        help="只导指定源（默认全部四个）")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.limit is not None and args.limit <= 0:
        args.limit = 0
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
