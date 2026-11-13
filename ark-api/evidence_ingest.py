#!/usr/bin/env python3
"""evidence_documents 语料导入器（Phase 1 证据层首版）。

把本机 corpus/ 下的四类源记录映射成 evidence_documents 行并幂等写入：

| 源文件 | source_system | doc_type | 行数（实测） |
|---|---|---|---|
| genes/open-genes-all.jsonl | opengenes | gene | 2410 |
| drugage/drugage.csv | drugage | drug_evidence | 3423（含 7 行完全重复 -> 3416 条不同记录）|
| literature/europepmc-epigenetic-clock.jsonl | europe_pmc | literature | 5 |
| datasets/clock_descriptions.csv | europe_pmc | clock | 233 |
| literature-cn/literature-enriched.jsonl | cn_journal_zh / cn_journal_en / cn_journal_meta | literature | 5000（按内容层级分三层，见 .ai/FIX-cn-corpus.md）|
| literature-wf/*.jsonl | wanfang_zh | literature | 万方中文期刊（真中文标题/摘要），见 .ai/FIX-wfdata-harvest.md |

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
#: source_system 枚举 —— 与 DB CHECK 同集合（0004 起含 cn_journal_* 三层）。
#: cn_journal_zh/en/meta = 中文期刊文献语料（corpus/literature-cn）按**内容层级**分层，
#: 与既有 europe_pmc 语料区分（详见 .ai/FIX-cn-corpus.md）。
SOURCE_SYSTEMS = (
    "opengenes", "drugage", "europe_pmc",
    "cn_journal_zh", "cn_journal_en", "cn_journal_meta",
    "wanfang_zh", "wanfang_zh_core",
    "nhanes", "biolearn",
)
#: 中文期刊语料的三个内容层级。
CN_SOURCE_SYSTEMS = ("cn_journal_zh", "cn_journal_en", "cn_journal_meta")
#: 万方中文语料单独一层（**不**参与 cn_journal_* 的跨层退役，见 0006 迁移注释）。
WANFANG_SOURCE_SYSTEM = "wanfang_zh"
#: 万方 B 层（严格：仅核心期刊 PKU/CSCD/SCI）。见 0007 迁移注释。
WANFANG_CORE_SOURCE_SYSTEM = "wanfang_zh_core"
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


def load_literature_cn(path: Path) -> list[dict[str, Any]]:
    """读 literature-cn/literature-enriched.jsonl（中文文献语料）。

    与 load_literature 的区别：本语料是**三源混合**（Europe PMC 的 MED / CBA / PMC
    三个 source 通道），每条的可用标识符不同：

    | _raw.source | 条数（实测 5,000 条语料） | 标识符      |
    |-------------|--------------------------|-------------|
    | MED         | 4,259                    | pmid        |
    | CBA         |   728                    | _raw.id    |
    | PMC         |    13                    | pmcid      |

    故本 loader **不做**「每条必须有 pmid」的假设，只做最低限度校验：
    记录必须是 dict，且至少有一个可用标识符（pmid / pmcid / _raw.id）——
    三个都没有的行无法在库里唯一定位，入库会退化成内容哈希派生 id，
    那种行在导入时应显式报错，而不是悄悄落库。

    语料里的 abstract 由 ark-api/enrich_abstracts.py 回补（原始抓取用
    resultType=lite，不带摘要）；本 loader 不要求 abstract 非空 —— 没补回来的
    行仍然是合法文献行，只是正文为空。
    """
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} JSON 解析失败: {exc}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path}:{lineno} 不是 JSON 对象")
            kind, _ = literature_cn_ident(record)
            if kind == "hash":
                # kind == 'hash' 意味着三源标识符全空（退化成了内容哈希派生 id）。
                # 那种行在库里无法回溯到源库标识，且哈希会随任何字段变动而变，
                # 故在导入层就拒绝，不静默落库。
                raise ValueError(
                    f"{path}:{lineno} 无可用标识符（pmid / pmcid / _raw.id 均为空）"
                )
            records.append(record)
    return records


def literature_cn_ident(record: dict[str, Any]) -> tuple[str, str]:
    """中文文献行的标识符 -> (kind, ident)。

    kind ∈ {med, pmc, cba, hash}。三个来源的 ID 是**不同编号空间**
    （MED 用 PMID、PMC 用 PMCID、CBA 用 CBA 序号），故 kind 必须参与
    source_id 的拼接 —— 否则 CBA 的 '640314' 与 MED 的 PMID '640314'
    会撞成同一个 (source_system, source_id, source_version) 三元组，
    后导的行会静默覆盖前一行（DESIGN §4.2 记录过 DrugAge 的同类事故）。

    三者都没有时退化为 'hash'：用内容哈希派生一个稳定 id（仍可重复导入，
    只是失去可回溯的源库标识）。实测本语料 0 条走该分支。
    """
    pmid = normalize_pmid(record.get("pmid"))
    if pmid:
        return "med", pmid
    pmcid = _clean(record.get("pmcid"))
    if pmcid:
        return "pmc", pmcid
    raw = record.get("_raw") or {}
    raw_source = _clean(raw.get("source")).upper()
    raw_id = _clean(raw.get("id"))
    if raw_source in ("MED", "CBA", "PMC") and raw_id:
        return raw_source.lower(), raw_id
    return "hash", checksum_of(record)[:16]


def load_wanfang_zh(path: Path) -> list[dict[str, Any]]:
    """读 corpus/literature-wf/<tier>/（万方中文语料，每主题一个 jsonl）。

    path 可以是目录（默认，走目录下全部 *.jsonl）或单个 jsonl 文件。
    万方语料由 ark-api/wfdata_harvest.py 抓取，按长寿医学主题分文件落盘，
    跨主题重复的文献在抓取阶段已去重（同一 doc_id 只留一份），故此处
    读到的每个 doc_id 在该层内唯一。

    主题归属从 .wf_index.json 合并进记录的 _topics 字段：
    「一篇文献同时命中抗衰老与线粒体」是有价值的信息（跨主题命中的证据），
    但它不属于源记录本身，故单独放 _topics，由 builder 归入 payload._derived。
    """
    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"万方语料目录里没有 *.jsonl: {path}")

    # .wf_index.json 在 corpus/literature-wf/ 根下，而语料在 a_tier/ b_tier/ 子目录
    index_path = (path if path.is_dir() else path.parent)
    for parent in (index_path, index_path.parent):
        candidate = parent / ".wf_index.json"
        if candidate.exists():
            index_path = candidate
            break
    doc_topics: dict[str, list[str]] = {}
    if index_path.exists() and index_path.is_file():
        try:
            raw_index = json.loads(
                index_path.read_text(encoding="utf-8")).get("doc_topics", {})
        except json.JSONDecodeError:
            raw_index = {}
        for doc_id, value in raw_index.items():
            # v2 索引：{"topics": [...], "tier": "A"/"B"}
            # v1 索引：["topic1", ...]
            if isinstance(value, dict):
                doc_topics[doc_id] = list(value.get("topics") or [])
            elif isinstance(value, list):
                doc_topics[doc_id] = list(value)

    records: list[dict[str, Any]] = []
    for file_path in files:
        with file_path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"{file_path}:{lineno} JSON 解析失败: {exc}") from exc
                if not isinstance(record, dict):
                    raise ValueError(f"{file_path}:{lineno} 不是 JSON 对象")
                doc_id = _clean(record.get("doc_id"))
                if not doc_id:
                    # 没有万方原生 id 的行无法去重、无法回溯到源库 -> 导入层拒绝
                    raise ValueError(f"{file_path}:{lineno} 无 doc_id")
                record["_topics"] = list(doc_topics.get(doc_id, []))
                records.append(record)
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


# --------------------------------------------------------------------------
# 万方中文文献（corpus/literature-wf）
# --------------------------------------------------------------------------

#: 万方中文文献的分级规则名。
#:
#: 【为什么不复用 europe_pmc.pub_type@v1】
#: 回放契约要求「规则名能定位实现」（DESIGN §2.6）。europe_pmc.pub_type@v1 的
#: 实现是一张**英文**关键词表（"meta-analysis"/"cohort"/"randomized"…），
#: 万方语料是中文标题+中文摘要，英文词表对中文文献几乎不命中 —— 全部落到
#: unclassified/low，等于中文文献在库里一律最低级。故另立中文规则，
#: 规则名 wanfang.zh_design@v1 一眼可定位到本函数。
WANFANG_GRADE_BASIS = "wanfang.zh_design@v1"

#: 中文研究设计关键词表（按强度从强到弱匹配，命中即止）。
#:
#: 与英文表 _LIT_RULES 同构：同一套「设计 -> 等级」映射，只是词表换成中文。
#: 「综述」单列为 meta/high 是保守取舍：中文「综述」未必是系统综述，
#: 但与英文表的处理一致 —— 自动判定封顶 high，strongest 只留给人工复核
#: （DESIGN §4.1 备注：系统综述不能仅凭关键词就等于最高可信度）。
_ZH_LIT_RULES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("meta", ("系统综述", "meta分析", "meta 分析", "荟萃分析", "文献综述", "综述"), "high"),
    ("rct", ("随机对照", "随机分组", "双盲", "随机双盲", "安慰剂对照", "临床试验"), "high"),
    ("cohort", ("队列研究", "队列分析", "前瞻性研究", "前瞻性队列", "随访研究"), "moderate"),
    ("case_control", ("病例对照", "回顾性研究", "横断面研究", "现况调查"), "moderate"),
    ("pilot", ("预实验", "初步研究", "可行性研究", "小样本"), "low"),
    ("case_report", ("病例报告", "病例分析", "个案报告"), "weakest"),
    ("perspective", ("述评", "评论", "编者按", "观点", "专家共识", "指南解读"), "weakest"),
)


def classify_literature_zh_design(record: dict[str, Any]) -> tuple[str, str]:
    """中文文献研究设计判定 -> (design_label, evidence_grade)。"""
    text = " ".join([
        _clean(record.get("title")),
        _clean(record.get("abstract")),
    ]).lower()
    for label, needles, grade in _ZH_LIT_RULES:
        if any(needle in text for needle in needles):
            return label, grade
    return "unclassified", "low"


def grade_literature_zh(record: dict[str, Any]) -> tuple[str, str]:
    """万方中文文献分级 -> (evidence_grade, grade_basis)。"""
    _, grade = classify_literature_zh_design(record)
    return _cap_grade(grade), WANFANG_GRADE_BASIS


def build_wanfang_zh_row(record: dict[str, Any], source_version: str,
                          source_system: str = WANFANG_SOURCE_SYSTEM) -> dict[str, Any]:
    """万方中文期刊文献记录（corpus/literature-wf）-> evidence_documents 行。

    【两层语料，一个 builder】
    source_system 决定落哪一层：
      · 'wanfang_zh'      —— A 层（宽松，corpus/literature-wf/a_tier）
      · 'wanfang_zh_core' —— B 层（严格，corpus/literature-wf/b_tier，核心期刊）
    B 层是 A 层的子集（同一篇文献可同时落两层），两层用不同 source_system，
    version_group 天然分组（'src:<source_system>|<source_id>'）互不干扰。

    【为什么是单独一层，而不是并进 cn_journal_*】
    万方语料来自**另一个采集通道**（万方 AI HUB 的 OpenPeriodicalChi），
    与 Europe PMC 的 language=chi 语料不是同一批数据：ID 编号空间不同、
    采集时间不同、摘要质量也不同（万方是中文原文，Europe PMC 那批多是英文
    翻译版）。混进 cn_journal_* 会让「这批中文文献从哪来」在库里无法回溯。
    详见 migrations/0006_evidence_wanfang_corpus.sql 头注释。

    【为什么不按「有摘要 / 无摘要」分三层】
    与 0005 的 cn_journal_* 分三层理由正相反：cn_journal_* 分层是因为
    zh/en/meta 三者的**可检索性**根本不同（只有 zh 有真中文正文可命中）。
    万方语料里无摘要的行仍带中文标题 + 期刊名 + 关键词，同样能被中文检索命中，
    分层只会逼检索侧写出「source_system IN ('wanfang_zh','wanfang_zh_meta')」
    这种自相矛盾的条件。故用 payload._derived.has_abstract 标记内容完整度。

    【为什么 doi_pmid 留空、DOI 放 alt_ids】
    0003 建了部分唯一索引：
        UNIQUE (doi_pmid_norm) WHERE doc_type='literature' AND status='active'
    万方中文期刊里相当一部分论文**同时**被 Europe PMC 收录（同一篇论文、
    同一个 DOI）。若把 DOI 写进 doi_pmid：
      · 与既有 europe_pmc / cn_journal_* 文献行撞这个唯一索引 -> 导入报错；
      · 要让路就得把既有行置为 superseded —— 那是改既有数据（撤销稿要求
        「原有 11,064 条零变动」）。
    故 doi_pmid 一律留空，DOI 放 alt_ids：
      · identifiers_norm = 主标识符 ∪ alt_ids（0003 的
        evidence_identifiers_norm），撤稿信号按 DOI 仍能命中本行，传播不丢；
      · version_group 走 'src:<source_system>|<source_id>' 分支（doi_pmid_norm 为空），
        与既有文献行不同组，不产生跨通道版本歧义。
    代价：本行不参与「按 DOI 的文献实体唯一性」，这是有意的取舍。

    【source_id 带 wf: 前缀】
    万方 ID（Periodical.Id，形如 yxyjtx201305011）是自己的编号空间。
    虽然 source_system 不同即不会与既有行撞三元组，但 doc_key 是引用侧的
    业务键，不加前缀有与裸 PMID 混淆的风险（DESIGN §4.2 记录过 DrugAge
    因 id 撞车互相覆盖的事故）。
    """
    grade, basis = grade_literature_zh(record)
    doc_id = _clean(record.get("doc_id"))
    title = _clean(record.get("title"))
    journal = _clean(record.get("journal")) or None
    year = _float_or_none(record.get("year"))
    abstract = _clean(record.get("abstract"))
    keywords = record.get("keywords") or []
    doi = normalize_doi(record.get("doi"))

    source_id = f"wf:{doc_id}"
    doc_key = source_id

    alt_ids: list[str] = []
    if doi:
        alt_ids.append(doi)

    # 检索侧只索引 title + content_tsv（0002 生成列），
    # 摘要与关键词必须进 content_text，否则中文正文搜不到。
    keyword_text = " ".join(str(k) for k in keywords)
    parts = [title, abstract, keyword_text, journal or "",
             str(int(year)) if year is not None else ""]
    content_text = " ".join(p for p in parts if p)[:20000]

    record = dict(record)
    topics = list(record.pop("_topics", []))

    payload = dict(record)
    payload["_derived"] = {
        "has_abstract": bool(abstract),
        "abstract_language": detect_text_language(abstract),
        "abstract_chars": len(abstract),
        "topics": topics,
        "source_channel": "WANFANG",
        "collection": _clean(record.get("collection")),
        "design_label": classify_literature_zh_design(record)[0],
        "tier": _clean(record.get("tier")),
        "is_core_journal": bool(record.get("is_core_journal")),
        "class_codes": list(record.get("class_codes") or []),
        "periodical_class_code": _clean(record.get("periodical_class_code")),
    }

    return {
        "doc_type": "literature",
        "source_system": source_system,
        "source_id": source_id,
        "source_version": source_version,
        "doc_key": doc_key,
        "title": title,
        "authors": [str(a) for a in (record.get("authors") or [])],
        "journal": journal,
        "pub_year": int(year) if year is not None else None,
        "doi_pmid": None,
        "alt_ids": alt_ids,
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": payload,
        "cited_by": [],
        "content_text": content_text,
        "checksum": checksum_of(payload),
    }


def build_wanfang_core_row(record: dict[str, Any], source_version: str) -> dict[str, Any]:
    """B 层（严格核心期刊）记录 -> evidence_documents 行（source_system=wanfang_zh_core）。"""
    return build_wanfang_zh_row(record, source_version, WANFANG_CORE_SOURCE_SYSTEM)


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


#: CJK 汉字区段（扩展 A + 统一表意文字 + 兼容汉字）。与 DB 侧
#: evidence_cjk_bigrams() 的取字范围保持一致。
_CJK_CHAR_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

#: 摘要语种判定阈值：CJK 字符占比 >= 该值判为中文。
#: 低于该值但含拉丁字母 -> 英文；都不含 -> unknown。
CJK_RATIO_THRESHOLD = 0.10


def detect_text_language(text: str) -> str:
    """文本语种判定 -> 'chi' / 'eng' / 'unknown'。

    中文文献语料的**实测事实**（2026-11-13，全量 5,000 条）：
    Europe PMC 对 language=chi 的中国医学期刊返回的 abstractText 是
    **英文翻译版**（journal 提交给 MED 的是英文题录），中文原文只在期刊
    官网 / CNKI 等付费库里有，Europe PMC 不提供。
    故入库时必须显式标注摘要实际语种，否则下游会误以为
    「中文文献库 = 库里全是中文」，中文检索命中率会静默归零。
    """
    stripped = (text or "").strip()
    if not stripped:
        return "unknown"
    if len(_CJK_CHAR_RE.findall(stripped)) / len(stripped) >= CJK_RATIO_THRESHOLD:
        return "chi"
    if re.search(r"[A-Za-z]", stripped):
        return "eng"
    return "unknown"


def cn_content_tier(record: dict[str, Any]) -> str:
    """中文期刊文献的内容层级 -> 'zh' / 'en' / 'meta'。

    判定（实测 2026-11-13，全量 5,000 条）：
      zh   —— 有真中文内容：中文摘要（abstract_lang=chi）或中文正文（has_zh_body）
      en   —— 只有英文翻译摘要
      meta —— 连摘要都没有（仅标题/期刊/年份/DOI 等元数据）

    zh 的两条来源：
      · 中文摘要 —— 183 条 OA 记录里 177 条，其 PMC 全文 XML 的 <abstract>
        节点就是中文原文（均长 681 字符）。
      · 只有中文正文 —— 另外 6 条（共识/指南类）XML 里**没有 <abstract> 节点**
        （实测 6/183），但正文中文占比 22~61%。它们没有中文摘要，但有真中文
        正文，中文检索能命中，故同归 zh 层。
    """
    if (record.get("abstract_lang") or "").strip() == "chi":
        return "zh"
    if bool(record.get("has_zh_body")):
        return "zh"
    if _clean(record.get("abstract")):
        return "en"
    return "meta"


def build_literature_cn_row(record: dict[str, Any], source_version: str) -> dict[str, Any]:
    """中文期刊文献记录（corpus/literature-cn）-> evidence_documents 行。

    与 build_literature_row 的差异（及原因）：

    · source_system 按**内容层级**取三选一：'cn_journal_zh' / 'cn_journal_en' /
      'cn_journal_meta'。这批语料里同时存在真中文、英文翻译摘要、仅元数据三种
      内容状态，检索用途完全不同（中文提问只能命中有真中文的那层），
      放进 source_system 才能让检索侧一句 WHERE 就完成路由。

    · source_id 带来源前缀（'med:42927958' / 'cba:640314' / 'pmc:PMC13268819'）
      —— 三个来源的 ID 是不同编号空间，不加前缀理论上会撞
      （DESIGN §4.2 记录过 DrugAge 因 id 撞车互相覆盖的事故）。

    · doc_key：MED 行用**裸 pmid**（与既有 europe_pmc 文献行一致，故按 PMID
      的引用能解析到本行）；无 pmid 的行用带前缀的 source_id（保持 doc_key
      唯一，不与任何 PMID 语义混淆）。

    · doi_pmid：只有 MED 行有 PMID -> doi_pmid = pmid（版本组落进 'lit:<pmid>'
      实体命名空间，与既有文献行同一套语义）。CBA / PMC 行 Europe PMC 未给
      PMID / DOI -> doi_pmid 留空（宁可没有主标识符，也不要拿别的编号空间
      的号来冒充，否则撤稿信号会误命中别的论文）。

    · alt_ids：放 DOI 与 PMCID（'PMC...' 前缀天然不与数字 PMID 撞号）。
      **不**放 CBA 序号 —— 它是数字，留给 source_id / doc_key 就够，
      放进标识符集合会让数字 PMID 的撤稿信号有假命中面。

    · content_text 按层构造：
      zh   —— title + 中文摘要 + 中文关键词 + 中文正文（截断 20,000）
      en   —— title + 英文摘要 + journal + year
      meta —— title + journal + year（不含摘要 —— 没有摘要可放）
      摘要与正文必须进 content_text：检索侧（content_tsv 生成列）只索引
      title + content_text，不看 payload。
    """
    grade, basis = grade_literature(record)
    kind, ident = literature_cn_ident(record)
    pmid = normalize_pmid(record.get("pmid"))
    pmcid = _clean(record.get("pmcid"))
    doi = normalize_doi(record.get("doi"))
    title = _clean(record.get("title"))
    journal = _clean(record.get("journal")) or None
    year = _float_or_none(record.get("year"))
    abstract = _clean(record.get("abstract"))
    keywords = _clean(record.get("keywords"))
    fulltext_zh = _clean(record.get("fulltext_zh"))

    tier = cn_content_tier(record)
    source_system = f"cn_journal_{tier}"

    source_id = f"{kind}:{ident}"
    doc_key = pmid if pmid else source_id

    alt_ids: list[str] = []
    if doi:
        alt_ids.append(doi)
    if pmcid:
        alt_ids.append(pmcid)

    if tier == "zh":
        parts = [title, abstract, keywords, fulltext_zh, journal or "",
                 str(int(year)) if year is not None else ""]
    elif tier == "en":
        parts = [title, abstract, journal or "",
                 str(int(year)) if year is not None else ""]
    else:  # meta
        parts = [title, journal or "",
                 str(int(year)) if year is not None else "", doi or ""]
    content_text = " ".join(p for p in parts if p)[:20000]

    # payload：源记录 + 派生标注（派生标注是确定性函数，不含时间戳，
    # 故 checksum 稳定、重复导入命中 UPSERT 幂等）。
    payload = dict(record)
    payload["_derived"] = {
        "content_tier": tier,
        "content_lang": "chi" if tier == "zh" else ("eng" if tier == "en" else "none"),
        "needs_zh_abstract": tier != "zh",
        "abstract_language": (record.get("abstract_lang") or "").strip() or "unknown",
        "abstract_source": (record.get("abstract_source") or "").strip(),
        "source_channel": kind.upper(),
    }

    return {
        "doc_type": "literature",
        "source_system": source_system,
        "source_id": source_id,
        "source_version": source_version,
        "doc_key": doc_key,
        "title": title,
        "authors": _split_author_string(record.get("authorString")),
        "journal": journal,
        "pub_year": int(year) if year is not None else None,
        "doi_pmid": pmid,
        "alt_ids": alt_ids,
        "url": None,
        "evidence_grade": grade,
        "grade_basis": basis,
        "payload": payload,
        "cited_by": [],
        "content_text": content_text,
        "checksum": checksum_of(payload),
    }


def _split_author_string(raw: Any) -> list[str]:
    """authorString -> 作者列表。

    语料格式 'Zhang QJ, Yan L, Xiong SJ.' -> ['Zhang QJ', 'Yan L', 'Xiong SJ']。
    空串 / 非串一律返回 []。分号与中文顿号也一并切（不同期刊分隔符不一）。
    末尾的句点去掉（语料里作者串以 '.' 收尾，属标点不是作者名的一部分）。
    """
    text = _clean(raw)
    if not text:
        return []
    parts = [p.strip().rstrip(".") for p in re.split(r"[,;、，；]", text)]
    return [p for p in parts if p]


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
VALUES ($1,$2,$3,$4,$5,$6,$7::text::jsonb,$8,$9,$10,$11,$12,$13,$14,$15::text::jsonb,$16,$17,$18)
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
#: authors/payload 参数已 json.dumps：先按 text 传输再转 jsonb，避免 db.create_pool
#: 的 JSONB codec 二次编码，同时兼容 asyncpg 默认 codec。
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


#: 跨层退役：同一篇论文换了内容层级（en -> zh）时，先把旧层的 active 行
#: 置为 superseded，再插新层。
#:
#: 【为什么必须做】
#: 0003 建了部分唯一索引：
#:     UNIQUE (doi_pmid_norm) WHERE doc_type='literature' AND status='active'
#: 同一篇论文在新层（source_system 不同 -> 三元组不同 -> 走 INSERT 新行）
#: 落库时，若旧层那行还 active，同一个 doi_pmid_norm 就会撞这个唯一索引，
#: 报 duplicate key 而不是干净地「旧行 superseded + 新行 active」。
#: 故插入前必须先把旧层的 active 行退役。
#:
#: 【只动 status，不动冻结四元组】
#: status 是可写列（0003 明示：状态字段仍可写），payload / evidence_grade /
#: grade_basis / checksum 不碰 —— 冻结契约不破。
_RETIRE_OTHER_TIER_SQL = """
UPDATE evidence_documents
   SET status = 'superseded', updated_at = now()
 WHERE doc_type = 'literature'
   AND source_system = ANY($1::text[])
   AND source_system <> $2
   AND doi_pmid_norm IS NOT NULL
   AND doi_pmid_norm = evidence_cite_norm($3)
   AND status = 'active'
RETURNING id
"""


async def retire_other_tier(conn: Any, row: dict[str, Any]) -> int:
    """把同一篇论文在**其它内容层级**的 active 行置为 superseded。返回退役行数。

    只对中文期刊三层（cn_journal_*）生效 —— 其它来源的文献行不在本语料范围，
    不应被本导入器改状态。
    """
    if row.get("source_system") not in CN_SOURCE_SYSTEMS:
        return 0
    if not row.get("doi_pmid"):
        return 0
    recs = await conn.fetch(
        _RETIRE_OTHER_TIER_SQL,
        list(CN_SOURCE_SYSTEMS),
        row["source_system"],
        row["doi_pmid"],
    )
    return len(recs)


async def upsert_rows(conn: Any, rows: list[dict[str, Any]]) -> dict[str, int]:
    """幂等写入。返回 {inserted, updated, skipped_conflict}。

    skipped_conflict = 同一三元组但 checksum 不同（内容已变）。
    此类行**不覆盖**：冻结契约要求走「新版本行 + 旧行 superseded」，
    需由调用方提升 source_version 后重导。

    retired = 因内容层级变化而退役的旧层行（跨层重导时才会 > 0）。
    """
    stats = {"inserted": 0, "updated": 0, "skipped_conflict": 0, "retired": 0}
    for row in rows:
        validate_row(row)
        stats["retired"] += await retire_other_tier(conn, row)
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
    # 中文文献语料：5,000 条 language=chi。摘要经 ark-api/enrich_abstracts.py
    # 从 Europe PMC 回补（原始抓取用 resultType=lite，不带摘要）。
    "literature_cn": ("literature-cn/literature-enriched.jsonl", load_literature_cn),
    # 万方中文语料 A 层（宽松）：corpus/literature-wf/a_tier/*.jsonl
    # 抓取器 ark-api/wfdata_harvest.py 已做跨主题去重，每个 doc_id 在层内唯一。
    "literature_wf": ("literature-wf/a_tier", load_wanfang_zh),
    # 万方中文语料 B 层（严格）：仅核心期刊 PKU/CSCD/SCI，是 A 层的子集。
    "literature_wf_core": ("literature-wf/b_tier", load_wanfang_zh),
}

BUILDERS = {
    "genes": build_gene_row,
    "drugage": build_drugage_row,
    "literature": build_literature_row,
    "clocks": build_clock_row,
    "literature_cn": build_literature_cn_row,
    "literature_wf": build_wanfang_zh_row,
    "literature_wf_core": build_wanfang_core_row,
}


def collect_rows(corpus_dir: Path, limit: int | None, source_version: str,
                 sources: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """读语料 -> 映射成待入库行（纯函数，不碰 DB）。

    limit = 每个源各取多少条（None/0 = 全量）。本轮默认走小样本。

    缺失语料文件的处理（分两种）：
      · 该源被**显式指定**（--sources 里点名）-> 报错 FileNotFoundError。
        用户明确要导它却找不到文件，是配置错误，必须让用户看见。
      · 该源只是默认集合里的一员 -> 跳过并告警。
        语料目录不进库（别机没有），中文期刊语料尤其大；把它变成默认导入的
        硬前置会让「只导四源」的既有流程直接报错 —— 那是回归，不是正确。
    """
    rows: list[dict[str, Any]] = []
    for name, (rel, loader) in CORPUS_FILES.items():
        explicitly_selected = bool(sources) and name in sources
        if sources and name not in sources:
            continue
        path = corpus_dir / rel
        if not path.exists():
            if explicitly_selected:
                raise FileNotFoundError(f"语料文件缺失: {path}")
            print(f"[warn] 语料文件缺失，跳过该源: {path}", file=sys.stderr)
            continue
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
        retired = stats.get("retired", 0)
        extra = f" / 跨层退役 {retired}" if retired else ""
        print(f"写入: 新增 {stats['inserted']} / 更新 {stats['updated']} "
              f"/ 内容已变跳过 {stats['skipped_conflict']}{extra}")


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
