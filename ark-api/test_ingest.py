#!/usr/bin/env python3
"""evidence_ingest 语料导入器测试（ark-api/evidence_ingest.py）。

覆盖：
  · 小样本导入：四源各取少量 -> 独占 schema 内落库 -> 行数/类型/分级分布断言
  · 幂等性：同一批行连导两次 -> 第二次新增 0 行、总数不变
  · 分级映射正确性：构造已知 confidenceLevel / ITP / 研究设计的样本，
    断言映射到预期 evidence_grade（且 grade_basis 必带规则版本）
  · CJK 检索：导入中文 title 行 -> evidence_search_query 命中
  · 校验失败路径：非法 doc_type / grade_basis 缺 @vN / 非 64 位 checksum
    -> 应用层 validate_row 与 DB CHECK 双重拒绝，断言具体异常类型 + 约束名

Run:
    /usr/bin/python3 ark-api/test_ingest.py          # 独立执行
    cd ark-api && /usr/bin/python3 -m pytest test_ingest.py -q

【测试隔离】每次 run 独占一个 schema（pytest_ev_<uuid4>），迁移与全部查询都在该 schema 内进行，
  结束即整体 DROP —— 与 public 及其它 run 完全隔离，既不误删真实语料，也不互相踩踏。
  （schema 前缀与 test_evidence.py 刻意相同但各自 uuid4 不同，故两文件可并发跑而不撞名。）

【语料来源】本文件**不依赖**本机 corpus/ 目录（该目录不入库，别机没有）。
  语料样本在 tmp 目录里现造：既保证自包含可复现，也避免把「机器上有语料」
  变成测试通过的前置条件。真实语料的分布见 .ai/DESIGN-evidence-documents.md §4。

【负向断言】负向用例精确断言异常类型（asyncpg.CheckViolationError）与 constraint_name，
  应用层则断言 ValueError 的具体消息片段 —— 不「抛了任意异常就算约束生效」。
"""
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 与 ark-api/test_evidence.py 同惯例：os.environ 优先，缺失时给开发库默认值。
os.environ.setdefault("DATABASE_URL", "postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain")

from db import create_pool  # noqa: E402
from migrate import run_migrations  # noqa: E402
import evidence_ingest as ing  # noqa: E402

#: 独占 schema 名：只允许安全字符，防 SQL 注入面
_SCHEMA_RE = re.compile(r"^pytest_ev_[0-9a-f]{12}$")

#: 本文件专用的 source_version 段，避免与真实语料 v1 撞唯一键
SV = "pytest-ingest-v1"


def _schema_name() -> str:
    return f"pytest_ev_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------- 语料样本
# 语料按 evidence_ingest.CORPUS_FILES 的目录结构现造，字段名与真实语料一致
# （真实语料列名见 .ai/DESIGN-evidence-documents.md §4）。

#: Open Genes 记录：confidenceLevel 决定策展置信档，researches 的分支决定证据锚点档
def gene_record(gid: str, symbol: str, confidence: str,
                primary_pmid: str | None = None,
                primary_doi: str | None = None) -> dict:
    """构造一条 Open Genes 记录。

    分级规则是**双轴**的（DESIGN §4.1）：锚点档（A1..A6）由 researches 的分支结构决定，
    策展置信档由 confidenceLevel 决定。故要覆盖全部分级，必须同时控制这两轴。
    """
    record = {
        # 真实语料的 id 是**整数**（2410 条全部如此），不是字符串。
        "id": int(gid[1:]) if gid[1:].isdigit() else gid,
        "symbol": symbol,
        "name": f"{symbol} protein",
        "aliases": [],
        "confidenceLevel": {"id": 1, "name": confidence},
        "researches": {},
        # 真实语料这两列非空（A5 靠它们判定「有衰老特异性策展」）；
        # 留空数组会让 A5 分支在测试里成为死路径。
        "agingMechanisms": [{"name": "cellular senescence"}],
        "diseases": [{"name": "aging"}],
    }
    if primary_pmid or primary_doi:
        entry = {"modelOrganism": "mouse", "comment": "lifespan extension"}
        if primary_pmid:
            entry["pmid"] = primary_pmid
        if primary_doi:
            entry["doi"] = primary_doi
        record["researches"]["increaseLifespan"] = [entry]
    return record


def bare_gene_record(gid: str, symbol: str, confidence: str) -> dict:
    """构造一条**真正裸**的 Open Genes 记录（无引用标识、无衰老策展）。

    注意：真实语料 2410 条**没有一条**长这样（它们的 agingMechanisms/diseases
    均非空）。故此形状只用于钉住 A6 分支，不代表语料实况。
    """
    record = gene_record(gid, symbol, confidence)
    record["agingMechanisms"] = []
    record["diseases"] = []
    return record


def gene_record_with_researches(gid: str, symbol: str, confidence: str,
                                 researches: dict) -> dict:
    """构造一条带指定 researches 分支结构的 Open Genes 记录（用于锚点档 A3/A4/A5）。"""
    record = gene_record(gid, symbol, confidence)
    record["researches"] = researches
    return record


def drugage_row(compound: str, species: str, itp: str, avg_sig: str, max_sig: str) -> dict:
    """构造一条 DrugAge 行（15 列齐全 —— source_id 由全列规范化哈希派生）。"""
    return {
        "compound_name": compound, "species": species, "strain": "",
        "dosage": "0.01 mg/kg", "age_at_initiation": "2 mo",
        "treatment_duration": "life", "avg_lifespan_change_percent": "13.5",
        "avg_lifespan_significance": avg_sig, "max_lifespan_change_percent": "20.0",
        "max_lifespan_significance": max_sig, "gender": "both",
        "weight_change_percent": "5.0", "weight_change_significance": "NS",
        "ITP": itp, "pubmed_id": "12345678",
    }


def literature_record(pmid: str, title: str, abstract: str = "") -> dict:
    """构造一条 Europe PMC 文献记录。

    isOpenAccess 用真实语料的 "N"（5 条文献记录实测值，非 "F"）。
    """
    return {
        "pmid": pmid, "pmcid": None, "title": title, "journal": "Test Journal",
        "year": "2024", "abstract": abstract, "isOpenAccess": "N",
    }


def clock_row(name: str, doi: str = "https://doi.org/10.7554/eLife.61073") -> dict:
    """构造一条时钟方法条目。

    doi 用**真实语料的形状**：233 条 clock_descriptions 全部带 `https://doi.org/` 前缀。
    若这里用裸 DOI，`normalize_doi` 的 URL 前缀剥离分支就永远不被执行 ——
    而真实语料 100% 走那条路径（漏了它，每行 cited_by 会变成
    `doi:https://doi.org/10.7554/...`，撤稿传播的标识符匹配就断了）。
    """
    return {
        "clock_name": name, "description": f"{name} aging clock",
        "modality": "proteomics", "year": "2021", "n_features": "136",
        "citation": "Test et al. Test clock. Nature 1 (2021).",
        "doi": doi,
    }


# ---------------------------------------------------------------- 独占 schema 环境
class IngestEnv:
    """独占 schema 的测试环境：schema 名 + 建在该 schema 上的连接池。

    连接池必须与查询在**同一个事件循环**内使用（asyncpg 绑定 loop），
    故每次操作都自建自销一个池（见 _run），而不是跨用例复用长驻池。
    """

    def __init__(self, schema: str):
        self.schema = schema
        self._settings = {"search_path": schema}

    async def _with_conn(self, fn):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await fn(conn)
        finally:
            await pool.close()

    def fetch(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetch(sql, *args)))

    def fetchrow(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchrow(sql, *args)))

    def fetchval(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchval(sql, *args)))

    def execute(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.execute(sql, *args)))

    async def _upsert(self, rows):
        """跑一次 upsert_rows（真实导入路径：validate -> INSERT .. ON CONFLICT）。"""
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await ing.upsert_rows(conn, rows)
        finally:
            await pool.close()

    def upsert(self, rows) -> dict:
        return asyncio.run(self._upsert(rows))


async def _create_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        await pool.close()


async def _drop_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        await pool.close()


async def _bootstrap(env: IngestEnv) -> None:
    """在独占 schema 内跑全部迁移（0001 建 tenants → 0002 建表 → 0003 修 F1/F2/F3）。"""
    pool = await create_pool(server_settings=env._settings)
    try:
        await run_migrations(pool)
    finally:
        await pool.close()


def _setup_env() -> IngestEnv:
    schema = _schema_name()
    assert _SCHEMA_RE.match(schema), f"schema 名不安全：{schema}"
    asyncio.run(_create_schema(schema))
    env = IngestEnv(schema)
    asyncio.run(_bootstrap(env))
    return env


def _teardown_env(env: IngestEnv) -> None:
    asyncio.run(_drop_schema(env.schema))


def _cleanup(env: IngestEnv) -> None:
    """行内清理：只删本文件的 source_version 段（隔离 schema 之外的第二道保险）。"""
    env.execute("DELETE FROM evidence_documents WHERE source_version = $1", SV)


def _count(env: IngestEnv) -> int:
    return env.fetchval("SELECT count(*) FROM evidence_documents")


# ================================================================ 用例

def test_ingest_small_sample_import(env: IngestEnv) -> None:
    """小样本导入：四源各少量 -> 落库 -> 行数 / doc_type / 分级分布断言。

    走的是真实导入路径：build_*_row -> validate_row -> upsert_rows（含 ON CONFLICT）。
    """
    _cleanup(env)
    try:
        gene = gene_record("G1", "GHR", "highest", primary_pmid="19587680")
        drug = drugage_row("Rapamycin", "Mus musculus", "Yes", "S", "S")
        lit = literature_record("99999901", "A meta-analysis of epigenetic clocks")
        clock = clock_row("TestClock")

        rows = [
            ing.build_gene_row(gene, SV),
            ing.build_drugage_row(drug, SV),
            ing.build_literature_row(lit, SV),
            ing.build_clock_row(clock, SV),
        ]

        stats = env.upsert(rows)
        assert stats["inserted"] == 4, f"应新增 4 行，实际 {stats}"
        assert stats["updated"] == 0, f"首次导入不应有更新行，实际 {stats}"
        assert stats["skipped_conflict"] == 0, f"首次导入不应有冲突跳过，实际 {stats}"
        assert _count(env) == 4, f"库内应 4 行，实际 {_count(env)}"

        # doc_type 覆盖四个来源
        types = {r["doc_type"] for r in env.fetch(
            "SELECT DISTINCT doc_type FROM evidence_documents")}
        assert types == {"gene", "drug_evidence", "literature", "clock"}, \
            f"doc_type 覆盖不全：{types}"

        # 分级分布：双轴规则下 GHR(A1+highest)->strongest，
        # Rapamycin(ITP+avg S)->strongest，meta-analysis->high（封顶），时钟->low
        grades = {r["evidence_grade"] for r in env.fetch(
            "SELECT DISTINCT evidence_grade FROM evidence_documents")}
        assert grades == {"strongest", "high", "low"}, f"分级集合不符：{grades}"

        # 每行的 grade_basis 都必须带规则版本（DB CHECK 同规则）
        bases = {r["grade_basis"] for r in env.fetch(
            "SELECT DISTINCT grade_basis FROM evidence_documents")}
        assert bases == {
            ing.GENE_GRADE_BASIS, ing.DRUGAGE_GRADE_BASIS,
            ing.LITERATURE_GRADE_BASIS, ing.CLOCK_GRADE_BASIS,
        }, f"grade_basis 集合不符：{bases}"
        for basis in bases:
            assert "@v1" in basis, f"grade_basis 缺规则版本：{basis}"

        # checksum 必为 64 位小写 hex（与 DB CHECK 同规则）
        for r in env.fetch("SELECT checksum FROM evidence_documents"):
            assert re.match(r"^[0-9a-f]{64}$", r["checksum"]), \
                f"checksum 格式不符：{r['checksum']}"
    finally:
        _cleanup(env)


def test_ingest_idempotent(env: IngestEnv) -> None:
    """幂等性：同一批行连导两次 -> 第二次新增 0 行、库内总数不变。

    这是导入器最关键的契约：重复跑不产生新行（否则重导语料会把证据层灌爆）。
    """
    _cleanup(env)
    try:
        gene = gene_record("G2", "TERT", "moderate", primary_pmid="19587681")
        drug = drugage_row("Metformin", "Mus musculus", "No", "S", "NS")
        lit = literature_record("99999902", "A randomized controlled trial of rapamycin")
        clock = clock_row("IdemClock")

        rows = [
            ing.build_gene_row(gene, SV),
            ing.build_drugage_row(drug, SV),
            ing.build_literature_row(lit, SV),
            ing.build_clock_row(clock, SV),
        ]

        first = env.upsert(rows)
        assert first["inserted"] == 4, f"首次导入应新增 4 行，实际 {first}"
        count_after_first = _count(env)

        second = env.upsert(rows)
        assert second["inserted"] == 0, \
            f"第二次导入新增行数必须为 0，实际 {second}"
        assert second["skipped_conflict"] == 0, \
            f"内容未变不应算冲突跳过，实际 {second}"
        assert _count(env) == count_after_first, \
            f"第二次导入后总行数应不变（{count_after_first} -> {_count(env)}）"

        # 第三次再来一次，确认不是「两次才收敛」
        third = env.upsert(rows)
        assert third["inserted"] == 0, f"第三次导入新增行数必须为 0，实际 {third}"
        assert _count(env) == count_after_first, "第三次导入后总行数仍应不变"
    finally:
        _cleanup(env)


def test_ingest_changed_content_is_skipped_not_overwritten(env: IngestEnv) -> None:
    """内容变了（checksum 不同）-> 不覆盖、计入 skipped_conflict。

    冻结契约（DB 触发器）规定：分级四元组写入后不可变，修订须走「新版本行 + 旧行 superseded」。
    导入器若就地覆盖会撞上触发器，故必须靠 UPSERT 的 WHERE checksum 把冲突挡在写入之前。
    """
    _cleanup(env)
    try:
        row = ing.build_gene_row(
            gene_record("G3", "SIRT1", "highest", primary_pmid="19587682"), SV)
        env.upsert([row])
        before = env.fetchrow(
            "SELECT checksum, evidence_grade FROM evidence_documents WHERE source_id = $1",
            row["source_id"])
        # 必须**跨过分级边界**：A1+highest -> strongest，A1+moderate -> high。
        # 若新旧同级（如 high vs highest 都是 strongest），分级断言就是
        # strongest == strongest —— 即便分级被改写也照样通过，断言没有牙齿。
        assert before["evidence_grade"] == "strongest", \
            f"前置条件不符：期望 strongest，实际 {before['evidence_grade']}"

        # 同 source_id / source_version，但 payload 变了 -> checksum 必然不同
        changed = ing.build_gene_row(
            gene_record("G3", "SIRT1", "moderate", primary_pmid="19587682"), SV)
        assert changed["checksum"] != row["checksum"], "payload 变了 checksum 应不同"
        assert changed["evidence_grade"] != before["evidence_grade"], \
            "新旧行必须跨过分级边界，否则分级断言无区分力"

        stats = env.upsert([changed])
        assert stats["inserted"] == 0, f"内容已变不得新增行，实际 {stats}"
        assert stats["skipped_conflict"] == 1, \
            f"内容已变应计入 skipped_conflict，实际 {stats}"
        assert stats["updated"] == 0, f"内容已变不得覆盖旧行，实际 {stats}"

        after = env.fetchrow(
            "SELECT checksum, evidence_grade FROM evidence_documents WHERE source_id = $1",
            row["source_id"])
        assert after["checksum"] == before["checksum"], "旧行 checksum 不得被改写"
        assert after["evidence_grade"] == before["evidence_grade"], \
            "旧行分级不得被改写（冻结四元组）"
    finally:
        _cleanup(env)


def test_gene_grade_mapping(env: IngestEnv) -> None:
    """分级映射（Open Genes 双轴）：锚点档 x 策展置信档 -> evidence_grade。

    规则见 .ai/DESIGN-evidence-documents.md §4.1：
      A1（increaseLifespan 带 PMID）+ highest/high -> strongest；否则 -> high
      A2（increaseLifespan 带 DOI）+ highest/high   -> high；  否则 -> moderate
      A3（长寿分支带引用）-> moderate
      A4/A5（仅表达变化/其它分支或策展）-> low
      A6（裸记录）-> weakest
    """
    _cleanup(env)
    try:
        cases = [
            # (说明, 记录, 预期 evidence_grade)
            ("A1 + highest -> strongest",
             gene_record("GA1", "A1G", "highest", primary_pmid="11111111"), "strongest"),
            ("A1 + high -> strongest",
             gene_record("GA2", "A2G", "high", primary_pmid="11111112"), "strongest"),
            ("A1 + moderate -> high",
             gene_record("GA3", "A3G", "moderate", primary_pmid="11111113"), "high"),
            ("A1 + lowest -> high（置信档低但锚点强）",
             gene_record("GA4", "A4G", "lowest", primary_pmid="11111114"), "high"),
            ("A2 + highest -> high（可引用但非 PubMed 收录）",
             gene_record("GA5", "A5G", "highest", primary_doi="10.1234/abc"), "high"),
            ("A2 + moderate -> moderate",
             gene_record("GA6", "A6G", "moderate", primary_doi="10.1234/def"), "moderate"),
            ("A6 裸记录（无引用无策展）-> weakest",
             bare_gene_record("GA7", "A7G", "highest"), "weakest"),
            ("A5 有衰老特异性策展但无引用 -> low",
             gene_record("GA11", "A11G", "highest"), "low"),
            ("A3 长寿分支带引用 -> moderate",
             gene_record_with_researches(
                 "GA8", "A8G", "highest",
                 {"geneAssociatedWithLongevityEffects": [{"doi": "10.1234/lon"}]}), "moderate"),
            ("A4 仅衰老表达变化带引用 -> low",
             gene_record_with_researches(
                 "GA9", "A9G", "highest",
                 {"ageRelatedChangesOfGene": [{"doi": "10.1234/age"}]}), "low"),
            ("A5 其它分支带引用 -> low",
             gene_record_with_researches(
                 "GA10", "A10G", "highest",
                 {"proteinRegulatesOtherGenes": [{"doi": "10.1234/other"}]}), "low"),
        ]
        for desc, record, expected in cases:
            grade, basis = ing.grade_gene(record)
            assert grade == expected, f"{desc}：预期 {expected}，实际 {grade}"
            assert basis == ing.GENE_GRADE_BASIS, f"{desc}：grade_basis 不符：{basis}"

        # 锚点档本身也要对（A1..A6）—— 分级是双轴，锚点错了分级必错
        assert ing.gene_anchor_class(
            gene_record("X1", "X1G", "highest", primary_pmid="22222222")) == "A1"
        assert ing.gene_anchor_class(
            gene_record("X2", "X2G", "highest", primary_doi="10.1234/ghi")) == "A2"
        assert ing.gene_anchor_class(bare_gene_record("X3", "X3G", "highest")) == "A6"
        assert ing.gene_anchor_class(gene_record_with_researches(
            "X4", "X4G", "highest",
            {"geneAssociatedWithProgeriaSyndromes": [{"pmid": "22222223"}]})) == "A3"
        assert ing.gene_anchor_class(gene_record_with_researches(
            "X5", "X5G", "highest",
            {"ageRelatedChangesOfGene": [{"pmid": "22222224"}]})) == "A4"
        assert ing.gene_anchor_class(gene_record_with_researches(
            "X6", "X6G", "highest",
            {"additionalEvidences": [{"doi": "10.1234/add"}]})) == "A5"
        # A5 的两条路径都要钉住：其它分支带引用，**或**有衰老特异性策展
        assert ing.gene_anchor_class(gene_record("X7", "X7G", "highest")) == "A5"
        # 长寿分支集合的三个成员都要认（少一个就有一批记录错档）
        for branch in ("geneAssociatedWithLongevityEffects",
                       "geneAssociatedWithProgeriaSyndromes",
                       "interventionToGeneImprovesVitalProcesses"):
            assert ing.gene_anchor_class(gene_record_with_researches(
                "X8", "X8G", "highest", {branch: [{"doi": "10.1234/lon"}]})) == "A3", \
                f"长寿分支 {branch} 未被认作 A3"
    finally:
        _cleanup(env)


def test_drugage_grade_mapping(env: IngestEnv) -> None:
    """分级映射（DrugAge）：ITP（独立复现）x 显著性 -> evidence_grade。

    规则见 evidence_ingest.grade_drugage 的 docstring。
    """
    _cleanup(env)
    try:
        cases = [
            ("ITP=Yes + 平均寿命显著 -> strongest",
             drugage_row("A", "Mus musculus", "Yes", "S", "S"), "strongest"),
            ("ITP=Yes + 非显著 -> moderate（复现了但没显著）",
             drugage_row("B", "Mus musculus", "Yes", "NS", "NS"), "moderate"),
            ("ITP=No + 平均寿命显著 -> moderate",
             drugage_row("C", "Mus musculus", "No", "S", "NS"), "moderate"),
            ("ITP=No + 仅最大寿命显著 -> low",
             drugage_row("D", "Mus musculus", "No", "NS", "S"), "low"),
            ("ITP=No + 均不显著 -> weakest",
             drugage_row("E", "Mus musculus", "No", "NS", "NS"), "weakest"),
        ]
        for desc, row, expected in cases:
            grade, basis = ing.grade_drugage(row)
            assert grade == expected, f"{desc}：预期 {expected}，实际 {grade}"
            assert basis == ing.DRUGAGE_GRADE_BASIS, f"{desc}：grade_basis 不符：{basis}"
    finally:
        _cleanup(env)


def test_literature_grade_mapping(env: IngestEnv) -> None:
    """分级映射（Europe PMC 文献）：研究设计关键词 -> evidence_grade（封顶 high）。

    封顶 high 的理由见 evidence_ingest.LITERATURE_AUTO_GRADE_CAP 与 DESIGN §4.1：
    系统综述不能仅凭关键词自动等于最高可信度。
    """
    _cleanup(env)
    try:
        cases = [
            ("meta-analysis -> high（封顶，不得 strongest）",
             literature_record("1", "A meta-analysis of epigenetic clocks"), "high"),
            ("systematic review -> high",
             literature_record("2", "A systematic review of aging clocks"), "high"),
            ("randomized controlled trial -> high",
             literature_record("3", "A randomized controlled trial of metformin"), "high"),
            ("cohort -> moderate",
             literature_record("4", "A prospective cohort study of telomere length"), "moderate"),
            ("pilot -> low",
             literature_record("5", "A pilot study of the Horvath clock"), "low"),
            ("case report -> weakest",
             literature_record("6", "A case report of a centenarian"), "weakest"),
            ("未识别设计 -> low（保守默认，不猜）",
             literature_record("7", "Telomere length in wild mice"), "low"),
        ]
        for desc, record, expected in cases:
            grade, basis = ing.grade_literature(record)
            assert grade == expected, f"{desc}：预期 {expected}，实际 {grade}"
            assert basis == ing.LITERATURE_GRADE_BASIS, f"{desc}：grade_basis 不符：{basis}"

        # 封顶断言：任何自动判定都不得越过 high
        for record in [literature_record("8", "meta analysis of clocks"),
                       literature_record("9", "randomized trial of rapamycin")]:
            grade, _ = ing.grade_literature(record)
            assert grade in ("high", "moderate", "low", "weakest"), \
                f"自动判定越过 high 封顶：{grade}"
            assert grade != "strongest", "strongest 只留给人工复核过的行"
    finally:
        _cleanup(env)


def test_clock_grade_mapping(env: IngestEnv) -> None:
    """分级映射（时钟条目）：一律 low。

    时钟行是**测量工具的说明**，不是延寿论断本身；工具文档不得冒用高等级去支撑延寿结论。
    """
    _cleanup(env)
    try:
        for name in ("ClockA", "ClockB"):
            grade, basis = ing.grade_clock(clock_row(name))
            assert grade == "low", f"时钟条目应为 low，实际 {grade}"
            assert basis == ing.CLOCK_GRADE_BASIS, f"grade_basis 不符：{basis}"
    finally:
        _cleanup(env)


def test_cjk_search_hits_chinese_title(env: IngestEnv) -> None:
    """CJK 检索：导入中文 title 行 -> evidence_search_query 命中。

    检索侧与索引侧必须同构（同一 bigram 函数 + simple 配置）——
    否则中文 title 静默检索不到（DESIGN §2.6 的隐式契约）。
    """
    _cleanup(env)
    try:
        row = ing.build_gene_row(
            gene_record("GCJK", "表观遗传时钟", "moderate", primary_pmid="33333333"), SV)
        assert row["title"], "中文 title 不应为空"
        env.upsert([row])

        # 用与索引侧同构的检索入口命中
        hit = env.fetchrow(
            """SELECT doc_key FROM evidence_documents
                WHERE doc_key = $1 AND content_tsv @@ evidence_search_query($2)""",
            row["doc_key"], "表观遗传时钟")
        assert hit is not None, "中文 title 应被 evidence_search_query 命中"

        # 二元切分确为重叠 bigram（与 DESIGN §4 实测一致）
        bigrams = env.fetchval("SELECT evidence_cjk_bigrams($1)", "表观遗传时钟")
        assert bigrams == "表观 观遗 遗传 传时 时钟", f"bigram 切分不符：{bigrams}"

        # 英文词也能命中同一行（拉丁文原样保留，不被 CJK 切分吃掉）
        hit_en = env.fetchrow(
            """SELECT doc_key FROM evidence_documents
                WHERE doc_key = $1 AND content_tsv @@ evidence_search_query($2)""",
            row["doc_key"], "protein")
        assert hit_en is not None, "英文检索应命中同一行（拉丁文原样保留）"
    finally:
        _cleanup(env)


def test_validate_row_rejects_illegal_values(env: IngestEnv) -> None:
    """应用层校验：非法 doc_type / grade_basis 缺 @vN / 非 64 位 checksum -> ValueError。

    应用层与 DB CHECK 同规则（先在应用层挡一道，避免把必然失败的行打到 DB）。
    """
    _cleanup(env)
    try:
        base = ing.build_gene_row(
            gene_record("GV", "GHR", "moderate", primary_pmid="44444444"), SV)

        # 非法 doc_type
        bad_type = {**base, "doc_type": "not_a_type"}
        try:
            ing.validate_row(bad_type)
            raise AssertionError("非法 doc_type 应被 validate_row 拒绝")
        except ValueError as exc:
            assert "doc_type 非法" in str(exc), f"报错消息不符：{exc}"

        # grade_basis 缺 @vN
        bad_basis = {**base, "grade_basis": "opengenes.anchor_confidence"}
        try:
            ing.validate_row(bad_basis)
            raise AssertionError("grade_basis 缺 @vN 应被 validate_row 拒绝")
        except ValueError as exc:
            assert "grade_basis 不符合" in str(exc), f"报错消息不符：{exc}"

        # 非 64 位 checksum
        for bad_sum in ("abc123", base["checksum"][:63], base["checksum"].upper()):
            bad_checksum = {**base, "checksum": bad_sum}
            try:
                ing.validate_row(bad_checksum)
                raise AssertionError(f"非法 checksum 应被拒绝：{bad_sum}")
            except ValueError as exc:
                assert "checksum 不是 64 位小写 hex" in str(exc), f"报错消息不符：{exc}"

        # 合法行必须通过（防止上面的负向断言把正例也拒了）
        ing.validate_row(base)
    finally:
        _cleanup(env)


def test_db_check_rejects_illegal_values(env: IngestEnv) -> None:
    """DB CHECK：绕过应用层直接写库，非法值仍被 DB 拒（并断言约束名）。

    导入层之外的写入路径（手工修数、运维脚本）也必须被 DB 挡住 —— 这才是 CHECK 的意义。
    """
    _cleanup(env)
    try:
        import asyncpg

        def raw_insert(**overrides):
            """绕过 validate_row 直接 INSERT（模拟绕过导入层的写入）。"""
            fields = {
                "doc_type": "gene", "source_system": "opengenes",
                "source_id": "pytest-ingest-raw", "source_version": SV,
                "doc_key": "RAW", "title": "raw row",
                "evidence_grade": "moderate",
                "grade_basis": ing.GENE_GRADE_BASIS,
                "checksum": "a" * 64,
                "payload": json.dumps({"symbol": "RAW"}),
            }
            fields.update(overrides)
            env.execute(
                """INSERT INTO evidence_documents
                     (doc_type, source_system, source_id, source_version, doc_key, title,
                      evidence_grade, grade_basis, payload, checksum)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10)""",
                fields["doc_type"], fields["source_system"], fields["source_id"],
                fields["source_version"], fields["doc_key"], fields["title"],
                fields["evidence_grade"], fields["grade_basis"],
                fields["payload"], fields["checksum"])

        # 非法 doc_type -> evidence_documents_doc_type_check
        try:
            raw_insert(doc_type="not_a_type")
            raise AssertionError("非法 doc_type 应被 DB CHECK 拒绝")
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name == "evidence_documents_doc_type_check", \
                f"CHECK 约束名不符：{exc.constraint_name}"

        # grade_basis 缺 @vN -> evidence_documents_grade_basis_check
        try:
            raw_insert(grade_basis="opengenes.anchor_confidence")
            raise AssertionError("grade_basis 缺 @vN 应被 DB CHECK 拒绝")
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name == "evidence_documents_grade_basis_check", \
                f"CHECK 约束名不符：{exc.constraint_name}"

        # 非 64 位 checksum -> evidence_documents_checksum_check
        try:
            raw_insert(checksum="abc123")
            raise AssertionError("非 64 位 checksum 应被 DB CHECK 拒绝")
        except asyncpg.CheckViolationError as exc:
            assert exc.constraint_name == "evidence_documents_checksum_check", \
                f"CHECK 约束名不符：{exc.constraint_name}"

        # 合法行仍可写入（防止负向断言误伤正例）
        raw_insert()
        assert _count(env) == 1, "合法行应写入成功"
    finally:
        _cleanup(env)


def test_collect_rows_limit_and_summary(env: IngestEnv) -> None:
    """collect_rows 的 limit 语义 + summarize 统计口径。

    limit 是**每个源各取**多少条（不是总共），故四源 limit=2 -> 8 行。
    """
    _cleanup(env)
    try:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "genes").mkdir()
            (root / "drugage").mkdir()
            (root / "literature").mkdir()
            (root / "datasets").mkdir()

            genes = [gene_record(f"GL{i}", f"GSYM{i}", "moderate",
                                 primary_pmid=f"5555550{i}") for i in range(3)]
            (root / "genes" / "open-genes-all.jsonl").write_text(
                "\n".join(json.dumps(g, ensure_ascii=False) for g in genes),
                encoding="utf-8")

            import csv as _csv
            with (root / "drugage" / "drugage.csv").open(
                    "w", encoding="utf-8", newline="") as fh:
                w = _csv.DictWriter(fh, fieldnames=list(ing.DRUGAGE_CANONICAL_COLUMNS))
                w.writeheader()
                for i in range(3):
                    w.writerow(drugage_row(f"Cmp{i}", "Mus musculus", "No", "S", "NS"))

            lits = [literature_record(f"6000000{i}", f"Study {i}") for i in range(3)]
            (root / "literature" / "europepmc-epigenetic-clock.jsonl").write_text(
                "\n".join(json.dumps(l, ensure_ascii=False) for l in lits),
                encoding="utf-8")

            with (root / "datasets" / "clock_descriptions.csv").open(
                    "w", encoding="utf-8", newline="") as fh:
                w = _csv.DictWriter(fh, fieldnames=[
                    "clock_name", "description", "modality", "year",
                    "n_features", "citation", "doi"])
                w.writeheader()
                for i in range(3):
                    w.writerow(clock_row(f"LimClock{i}"))

            # limit=2 是**每源各取 2** -> 合计 8 行
            rows = ing.collect_rows(root, 2, SV)
            assert len(rows) == 8, f"limit=2 x 4 源应 8 行，实际 {len(rows)}"

            summary = ing.summarize(rows)
            assert summary["total"] == 8, f"汇总总数不符：{summary}"
            assert summary["by_doc_type"] == {
                "gene": 2, "drug_evidence": 2, "literature": 2, "clock": 2,
            }, f"按类型分布不符：{summary['by_doc_type']}"
            # 五档全部出现（未出现的档补 0），便于下游断言口径稳定
            assert set(summary["by_grade"]) == set(ing.EVIDENCE_GRADES), \
                f"分级档位不全：{summary['by_grade']}"
            assert sum(summary["by_grade"].values()) == 8, "分级计数总数对不上"

            # limit=0 / None -> 全量（每源 3 条 -> 12 行）
            all_rows = ing.collect_rows(root, 0, SV)
            assert len(all_rows) == 12, f"limit=0 应为全量 12 行，实际 {len(all_rows)}"

            # 指定单一源
            only_gene = ing.collect_rows(root, 0, SV, sources=["genes"])
            assert len(only_gene) == 3, f"仅 genes 源应 3 行，实际 {len(only_gene)}"
            assert all(r["doc_type"] == "gene" for r in only_gene), "源过滤未生效"

            # 落库后行数与 collect_rows 一致
            stats = env.upsert(rows)
            assert stats["inserted"] == 8, f"应新增 8 行，实际 {stats}"
            assert _count(env) == 8, f"库内应 8 行，实际 {_count(env)}"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- 规则名 / 归一化 / checksum

def test_grade_basis_rule_names_are_pinned(env: IngestEnv) -> None:
    """四个规则名必须**逐字**钉住。

    规则名是分级可回放契约的锚（DESIGN §2.6）：复核者按规则名去找实现。
    若规则名被改名（`anchor_confidence` -> `confidence_level`），旧名就指向
    「不存在的规则」——回放无从落地。而只断言「等于模块常量」是抓不到改名的
    （常量跟着一起改，断言照样过），故这里断言**字面量**。
    """
    _cleanup(env)
    try:
        assert ing.GENE_GRADE_BASIS == "opengenes.anchor_confidence@v1", \
            f"基因规则名不符：{ing.GENE_GRADE_BASIS}"
        assert ing.DRUGAGE_GRADE_BASIS == "drugage.lifespan_sig@v1", \
            f"药物规则名不符：{ing.DRUGAGE_GRADE_BASIS}"
        assert ing.LITERATURE_GRADE_BASIS == "europe_pmc.pub_type@v1", \
            f"文献规则名不符：{ing.LITERATURE_GRADE_BASIS}"
        assert ing.CLOCK_GRADE_BASIS == "europe_pmc.clock_method@v1", \
            f"时钟规则名不符：{ing.CLOCK_GRADE_BASIS}"

        # 库里的行也必须带这些字面量（端到端，不只是常量）
        row = ing.build_gene_row(
            gene_record("GNAME", "GNAMEG", "moderate", primary_pmid="66666666"), SV)
        env.upsert([row])
        stored = env.fetchval(
            "SELECT grade_basis FROM evidence_documents WHERE source_id = $1",
            row["source_id"])
        assert stored == "opengenes.anchor_confidence@v1", f"库内规则名不符：{stored}"
    finally:
        _cleanup(env)


def test_normalize_identifiers(env: IngestEnv) -> None:
    """PMID / DOI 归一化：脏值必须被挡住，URL 前缀必须被剥掉。

    语料实测（DESIGN §4）：基因记录的 pmid 尾部带空格，且有 16 条非数字脏值
    （float 序列化的 '22549493.0'）。挡不住就会漏进 cited_by —— 撤稿传播的
    标识符匹配就断了（且 `evidence_cite_norm` 不认浮点形态）。
    """
    _cleanup(env)
    try:
        # 干净值：去掉空白与 'pmid:'/'pubmed:' 前缀
        assert ing.normalize_pmid("12345678") == "12345678"
        assert ing.normalize_pmid("  12345678  ") == "12345678"
        assert ing.normalize_pmid("pmid:12345678") == "12345678"
        assert ing.normalize_pmid("pubmed:12345678") == "12345678"

        # 脏值：非纯数字 -> None（绝不进 cited_by）
        assert ing.normalize_pmid("22549493.0") is None, "浮点 PMID 未被挡"
        assert ing.normalize_pmid("not-a-number") is None, "非数字 PMID 未被挡"
        assert ing.normalize_pmid("") is None
        assert ing.normalize_pmid(None) is None

        # DOI：剥 'https://doi.org/' / 'http://dx.doi.org/' / 'doi:' 前缀
        assert ing.normalize_doi("https://doi.org/10.7554/eLife.61073") \
            == "10.7554/eLife.61073"
        assert ing.normalize_doi("http://dx.doi.org/10.7554/eLife.61073") \
            == "10.7554/eLife.61073"
        assert ing.normalize_doi("doi:10.7554/eLife.61073") == "10.7554/eLife.61073"
        assert ing.normalize_doi("10.7554/eLife.61073") == "10.7554/eLife.61073"
    finally:
        _cleanup(env)


def test_cited_by_is_populated_and_prefix_validated(env: IngestEnv) -> None:
    """cited_by：三个来源都要**真的**产出，且前缀受校验。

    cited_by 是撤稿传播 传播① 的唯一输入（DESIGN §3.3：cited_by_norm 与
    identifiers_norm 求交）。它若为空，被撤稿的背书文献就不会排除其派生
    证据行 —— 正是「裸查 status='active' 虚高引用正确率」要防的那件事。
    """
    _cleanup(env)
    try:
        # 基因行：researches 里的 pmid / doi 都要收进 cited_by
        gene = ing.build_gene_row(gene_record_with_researches(
            "GCITE", "GCITEG", "moderate",
            {"increaseLifespan": [{"pmid": "77777777", "doi": "10.1234/cited"}]}),
            SV)
        assert gene["cited_by"] == ["doi:10.1234/cited", "pmid:77777777"], \
            f"基因行 cited_by 不符：{gene['cited_by']}"

        # 药物行：pubmed_id -> pmid:<归一化 PMID>
        # 用**带空格的脏值**（语料实测：pmid 尾部带空格），否则归一化分支不被执行
        dirty = drugage_row("CiteDrug", "Mus musculus", "No", "NS", "NS")
        dirty["pubmed_id"] = " 12345678 "
        drug = ing.build_drugage_row(dirty, SV)
        assert drug["cited_by"] == ["pmid:12345678"], \
            f"药物行 cited_by 不符（尾部空格须被去掉）：{drug['cited_by']}"

        # 时钟行：https://doi.org/ 前缀必须被剥掉（真实语料 233/233 都是 URL 形态）
        clock = ing.build_clock_row(clock_row("CiteClock"), SV)
        assert clock["cited_by"] == ["doi:10.7554/eLife.61073"], \
            f"时钟行 cited_by 不符：{clock['cited_by']}"

        # 浮点序列化的脏 PMID 不得进 cited_by（语料实测有 16 条 '22549493.0'）
        dirty_gene = ing.build_gene_row(gene_record_with_researches(
            "GCITED", "GCITEDG", "moderate",
            {"increaseLifespan": [{"pmid": "22549493.0"}]}), SV)
        assert dirty_gene["cited_by"] == [], \
            f"脏 PMID 不得进 cited_by：{dirty_gene['cited_by']}"

        # 前缀非法的引用必须被应用层拒
        bad = {**gene, "cited_by": ["ref:1234"]}
        try:
            ing.validate_row(bad)
            raise AssertionError("cited_by 前缀非法应被 validate_row 拒绝")
        except ValueError as exc:
            assert "cited_by 前缀非法" in str(exc), f"报错消息不符：{exc}"

        # 合法前缀必须通过（防负向断言误伤正例）
        ing.validate_row(gene)
    finally:
        _cleanup(env)


def test_checksum_is_canonical_and_deterministic(env: IngestEnv) -> None:
    """checksum 必须由 canonical_json 派生，且与键序无关。

    canonical_json 存在的唯一理由：同一份 payload 无论键序如何都算出同一个
    sha256。若漏了 sort_keys，checksum 就随 JSONL 的键序漂移 —— 语料重新
    序列化一次即被当成「内容已变」-> skipped_conflict -> 行永远不刷新。
    """
    _cleanup(env)
    try:
        payload = {"symbol": "TERT", "b": 2, "a": 1, "nested": {"y": 1, "x": 2}}
        reordered = {"nested": {"x": 2, "y": 1}, "a": 1, "b": 2, "symbol": "TERT"}

        assert ing.canonical_json(payload) == ing.canonical_json(reordered), \
            "canonical_json 与键序无关的断言失败"
        assert ing.checksum_of(payload) == ing.checksum_of(reordered), \
            "checksum 与键序无关的断言失败"

        # 行的 checksum 必须等于「该行 payload 的 canonical sha256」
        row = ing.build_gene_row(
            gene_record("GSUM", "GSUMG", "moderate", primary_pmid="88888888"), SV)
        import hashlib
        expected = hashlib.sha256(
            ing.canonical_json(row["payload"]).encode("utf-8")).hexdigest()
        assert row["checksum"] == expected, \
            f"行 checksum 与 canonical_json 不符：{row['checksum']} != {expected}"

        # 非 ASCII 必须原样进 JSON（不转义成 \\uXXXX）—— 否则中文 payload
        # 的 checksum 与库中 jsonb 往返后的值对不上
        assert "表观" in ing.canonical_json({"k": "表观"}), \
            "canonical_json 转义了非 ASCII"
    finally:
        _cleanup(env)


def test_source_id_derivation_is_stable(env: IngestEnv) -> None:
    """source_id 派生：基因用记录 id（不是 symbol），DrugAge 用全 15 列哈希。

    两处都踩过「看起来等价、其实不等价」的坑：
      · 基因：2410 条只有 2406 个不同 symbol（4 个 symbol 各 2 条记录）——
        用 symbol 当 source_id 会**静默丢掉 4 条**记录。
      · DrugAge：用**全 15 列**而非子集 —— 实测子集键会让 407 条不同记录
        撞成同一个 source_id（互相覆盖 -> 丢记录）。
    """
    _cleanup(env)
    try:
        # 同 symbol、不同 id -> 必须不同的 source_id（否则丢记录）
        r1 = ing.build_gene_row(
            gene_record("GSID1", "DUP", "moderate", primary_pmid="99999991"), SV)
        r2 = ing.build_gene_row(
            gene_record("GSID2", "DUP", "moderate", primary_pmid="99999992"), SV)
        assert r1["doc_key"] == r2["doc_key"], "doc_key 应同为 symbol"
        assert r1["source_id"] != r2["source_id"], \
            "同 symbol 不同 id 必须产出不同 source_id（否则丢记录）"
        assert r1["source_id"] == str(r1["payload"]["id"]), \
            f"基因 source_id 应取记录 id，实际 {r1['source_id']}"

        # DrugAge：全 15 列固定，且列序固定
        assert len(ing.DRUGAGE_CANONICAL_COLUMNS) == 15, \
            f"规范化列数应为 15，实际 {len(ing.DRUGAGE_CANONICAL_COLUMNS)}"
        assert ing.DRUGAGE_CANONICAL_COLUMNS[:3] == (
            "compound_name", "species", "strain"), \
            f"规范化列序不符：{ing.DRUGAGE_CANONICAL_COLUMNS[:3]}"

        # 内容不同 -> source_id 不同；内容相同 -> 相同（幂等键）
        a = ing.drugage_source_id(drugage_row("C1", "Mus musculus", "No", "S", "NS"))
        b = ing.drugage_source_id(drugage_row("C2", "Mus musculus", "No", "S", "NS"))
        c = ing.drugage_source_id(drugage_row("C1", "Mus musculus", "No", "NS", "NS"))
        assert a != b, "不同行不应撞 source_id"
        assert a != c, "显著性不同的行不应撞 source_id"

        # doc_key 用 compound|species（业务反查锚点）
        drug = ing.build_drugage_row(
            drugage_row("Rapamycin", "Mus musculus", "No", "S", "NS"), SV)
        assert drug["doc_key"] == "Rapamycin|Mus musculus", \
            f"药物 doc_key 不符：{drug['doc_key']}"
    finally:
        _cleanup(env)


def test_gene_content_text_carries_searchable_fields(env: IngestEnv) -> None:
    """基因行的 content_text 必须带上可检索字段（别名 / 机制 / 疾病 / 研究分支）。

    content_text 是 GIN tsvector 的来源（与 title 一起）。少了它，别名、
    衰老机制、研究分支的词就检索不到 —— 召回无声地塌掉，且没有任何报错。
    """
    _cleanup(env)
    try:
        record = gene_record_with_researches(
            "GTXT", "GTXTG", "moderate",
            {"increaseLifespan": [{"pmid": "12121212", "comment": "longevity extension"}]})
        record["aliases"] = ["GTXT-Alias"]
        row = ing.build_gene_row(record, SV)

        for token in ("GTXTG", "GTXT-Alias", "cellular senescence", "aging",
                      "increaseLifespan", "longevity extension"):
            assert token in row["content_text"], \
                f"content_text 缺 {token!r}：{row['content_text'][:200]}"
        assert row["title"], "title 不应为空"
    finally:
        _cleanup(env)


def test_upsert_calls_validate_row(env: IngestEnv) -> None:
    """upsert_rows 必须先过应用层校验（非法行不得触达 DB）。"""
    _cleanup(env)
    try:
        bad = ing.build_gene_row(
            gene_record("GVAL", "GVALG", "moderate", primary_pmid="13131313"), SV)
        bad["doc_type"] = "not_a_type"
        try:
            env.upsert([bad])
            raise AssertionError("非法行应被 upsert_rows 拒绝")
        except ValueError as exc:
            assert "doc_type 非法" in str(exc), f"报错消息不符：{exc}"
        assert _count(env) == 0, "非法行不得落库"
    finally:
        _cleanup(env)


def test_upsert_refreshes_mirror_columns(env: IngestEnv) -> None:
    """重导时镜像列（title 等）应被刷新，且计入 updated。

    冻结契约只锁 payload/evidence_grade/grade_basis/checksum 四元组；
    镜像列（title/doc_key/cited_by/content_text/alt_ids）是允许变的。
    """
    _cleanup(env)
    try:
        row = ing.build_gene_row(
            gene_record("GMIR", "GMIRG", "moderate", primary_pmid="14141414"), SV)
        env.upsert([row])

        # 改一个镜像列（不改 payload -> checksum 不变 -> 走 UPDATE 而非冲突跳过）
        changed = {**row, "title": "刷新后的标题"}
        stats = env.upsert([changed])
        assert stats["inserted"] == 0, f"镜像列变更不得新增行，实际 {stats}"
        assert stats["updated"] == 1, f"镜像列变更应计入 updated，实际 {stats}"
        assert stats["skipped_conflict"] == 0, f"不应算冲突跳过，实际 {stats}"

        stored = env.fetchval(
            "SELECT title FROM evidence_documents WHERE source_id = $1", row["source_id"])
        assert stored == "刷新后的标题", f"镜像列未刷新：{stored}"
    finally:
        _cleanup(env)


def test_literature_grade_cap_is_enforced_in_code(env: IngestEnv) -> None:
    """文献分级的 high 封顶必须**在代码里**生效，不靠规则表恰好没人写 strongest。

    若只靠「表里没写 strongest」来封顶，日后有人加一条 strongest 规则，
    DESIGN §4.1 的「不自动给 strongest」就静默失效且无测试拦截。
    """
    _cleanup(env)
    try:
        # 直接给一条 strongest 规则，验证封顶把它压回 high
        original = ing._LIT_RULES
        try:
            ing._LIT_RULES = (("meta", ("meta-analysis",), "strongest"),) + original
            grade, _ = ing.grade_literature(
                literature_record("77000001", "A meta-analysis of clocks"))
            assert grade == "high", f"strongest 未被封顶压回 high，实际 {grade}"
        finally:
            ing._LIT_RULES = original

        # 封顶后仍不得出现 strongest
        for record in (literature_record("77000002", "meta analysis of clocks"),
                       literature_record("77000003", "randomized trial of rapamycin"),
                       literature_record("77000004", "A systematic review")):
            grade, _ = ing.grade_literature(record)
            assert grade != "strongest", f"自动判定给出 strongest：{grade}"
            assert grade in ("high", "moderate", "low", "weakest"), f"非法等级：{grade}"
    finally:
        _cleanup(env)


# ---------------------------------------------------------------- 用例清单
TESTS = [
    test_ingest_small_sample_import,
    test_ingest_idempotent,
    test_ingest_changed_content_is_skipped_not_overwritten,
    test_gene_grade_mapping,
    test_drugage_grade_mapping,
    test_literature_grade_mapping,
    test_clock_grade_mapping,
    test_cjk_search_hits_chinese_title,
    test_validate_row_rejects_illegal_values,
    test_db_check_rejects_illegal_values,
    test_collect_rows_limit_and_summary,
    test_grade_basis_rule_names_are_pinned,
    test_normalize_identifiers,
    test_cited_by_is_populated_and_prefix_validated,
    test_checksum_is_canonical_and_deterministic,
    test_source_id_derivation_is_stable,
    test_gene_content_text_carries_searchable_fields,
    test_upsert_calls_validate_row,
    test_upsert_refreshes_mirror_columns,
    test_literature_grade_cap_is_enforced_in_code,
]


# ---------------------------------------------------------------- pytest 入口
# 模块级 fixture：整个模块共用一个独占 schema，模块结束即 DROP。
try:
    import pytest

    @pytest.fixture(scope="module")
    def env():
        e = _setup_env()
        try:
            yield e
        finally:
            _teardown_env(e)

except ImportError:  # pragma: no cover — 无 pytest 时仅脚本模式可用
    pytest = None


if __name__ == "__main__":
    env = _setup_env()
    failed = 0
    try:
        for t in TESTS:
            try:
                t(env)
                print(f"PASS: {t.__name__}")
            except Exception as exc:  # noqa: BLE001 — 独立执行器需打印全部失败项
                failed += 1
                print(f"FAIL: {t.__name__}: {exc}")
        print("\n全部通过" if failed == 0 else f"\n{failed} 项失败")
    finally:
        _teardown_env(env)
    sys.exit(1 if failed else 0)
