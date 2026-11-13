#!/usr/bin/env python3
"""中文期刊语料（corpus/literature-cn）入库测试（ark-api/evidence_ingest.py）。

覆盖：
  · 三层内容分层的判定与映射（cn_journal_zh / cn_journal_en / cn_journal_meta）
  · 行构造：source_system / doc_type / content_text / 标识符 / payload 派生标注
  · 中文检索：中文 title + 中文摘要 -> evidence_search_query 命中
  · 幂等性：同一批行连导两次 -> 第二次新增 0 行
  · 跨层退役：论文从 en 层变 zh 层 -> 旧层行 superseded，且不撞唯一索引
  · 既有行不受影响：导入中文语料不改动 europe_pmc 等既有行

【测试隔离】每次 run 独占一个 schema（pytest_ev_<uuid4>），迁移与全部查询都在该 schema 内进行，
  结束即整体 DROP —— 与 public 及其它 run 完全隔离。
  （schema 前缀与 test_evidence.py / test_ingest.py 刻意相同但各自 uuid4 不同，可并发跑。）

【语料来源】本文件**不依赖**本机 corpus/ 目录（该目录不入库，别机没有）。
  语料样本在内存里现造：字段名与真实语料一致（见 .ai/FIX-cn-corpus.md）。

Run:
    /usr/bin/python3 ark-api/test_ingest_cn.py
    cd ark-api && /usr/bin/python3 -m pytest test_ingest_cn.py -q
"""
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 与 ark-api/test_ingest.py 同惯例：os.environ 优先，缺失时给开发库默认值。
os.environ.setdefault("DATABASE_URL", "postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain")

from db import create_pool  # noqa: E402
from migrate import run_migrations  # noqa: E402
import evidence_ingest as ing  # noqa: E402

#: 独占 schema 名：只允许安全字符，防 SQL 注入面
_SCHEMA_RE = re.compile(r"^pytest_ev_[0-9a-f]{12}$")

#: 本文件专用的 source_version 段，避免与真实语料 v1 撞唯一键
SV = "pytest-cn-v1"


def _schema_name() -> str:
    return f"pytest_ev_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------- 语料样本

def cn_med_record(
    pmid: str = "42927958",
    title: str = "口腔衰老与全身衰老关联的生物学机制",
    abstract: str = "衰老并非由单一事件驱动，而是多种机制共同作用的结果。",
    doi: str = "10.3760/cma.j.cn112137-20260624-01670",
    **extra: Any,
) -> dict[str, Any]:
    """一条 MED 源中文期刊记录（结构与 corpus/literature-cn 真实语料一致）。"""
    record: dict[str, Any] = {
        "title": title,
        "abstract": abstract,
        "journal": "Zhonghua Yi Xue Za Zhi",
        "year": "2026",
        "pmid": pmid,
        "pmcid": "",
        "isOpenAccess": "N",
        "doi": doi,
        "authorString": "Zhang QJ, Yan L, Xiong SJ.",
        "issn": "0376-2491",
        "pubTypes": [],
        "language": "chi",
        "_raw": {"id": pmid, "source": "MED", "pmid": pmid, "doi": doi},
    }
    record.update(extra)
    return record


def cn_cba_record(cba_id: str = "640314") -> dict[str, Any]:
    """一条 CBA 源记录（无 pmid / 无 pmcid / 无 doi，只能按 _raw.id 定位）。"""
    return {
        "title": "Establishment and measurement of D-galactose induced aging model",
        "abstract": "",
        "journal": "",
        "year": "",
        "pmid": "",
        "pmcid": "",
        "isOpenAccess": "N",
        "doi": "",
        "authorString": "Zhu Yazhen.",
        "issn": "",
        "pubTypes": [],
        "language": "chi",
        "_raw": {"id": cba_id, "source": "CBA",
                 "title": "Establishment and measurement of D-galactose induced aging model"},
    }


def cn_oa_record(pmcid: str = "PMC13534516", pmid: str = "42260309") -> dict[str, Any]:
    """一条 OA 记录（PMCID 只在 _raw 里 —— 真实语料 183 条 OA 全是这个形状）。"""
    return cn_med_record(
        pmid=pmid,
        title="口腔衰老的生物学基础",
        abstract="衰老并非由单一事件驱动，而是遗传稳定性下降、表观遗传调控异常等多种机制共同作用的结果。",
        doi="",
        pmcid=pmcid,
        abstract_lang="chi",
        abstract_source="epmc_fulltext_xml",
        keywords="衰老, 口腔疾病, 细胞衰老",
        fulltext_zh="口腔衰老是全身衰老在口腔的体现。衰老导致细胞、组织和器官的功能降低。",
        has_zh_body=True,
        _raw={"id": pmid, "source": "MED", "pmid": pmid, "pmcid": pmcid},
    )


# ---------------------------------------------------------------- 独占 schema 环境
class IngestEnv:
    """独占 schema 的测试环境：schema 名 + 建在该 schema 上的连接池。

    连接池必须与查询在**同一个事件循环**内使用（asyncpg 绑定 loop），
    故每次操作都自建自销一个池，而不是跨用例复用长驻池。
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
    """在独占 schema 内跑全部迁移（0001..0005）。"""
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
    """行内清理：只删本文件的 source_version 段。"""
    env.execute("DELETE FROM evidence_documents WHERE source_version = $1", SV)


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


# ---------------------------------------------------------------- 纯函数层

def test_literature_cn_ident_three_kinds() -> None:
    """三源标识符：MED -> pmid、PMC -> pmcid、CBA -> _raw.id，且 kind 不同。"""
    assert ing.literature_cn_ident(cn_med_record()) == ("med", "42927958")
    assert ing.literature_cn_ident(cn_oa_record()) == ("med", "42260309")
    assert ing.literature_cn_ident(cn_cba_record()) == ("cba", "640314")


def test_literature_cn_ident_namespaces_do_not_collide() -> None:
    """MED 的 640314 与 CBA 的 640314 是不同编号空间 -> kind 必须不同。

    若不区分，二者会在 (source_system, source_id, source_version) 上撞车，
    后导的行静默覆盖前一行（DESIGN §4.2 记录过 DrugAge 的同类事故）。
    """
    med = ing.literature_cn_ident(cn_med_record(pmid="640314"))
    cba = ing.literature_cn_ident(cn_cba_record("640314"))
    assert med[0] != cba[0]
    assert f"{med[0]}:{med[1]}" != f"{cba[0]}:{cba[1]}"


def test_cn_content_tier_classification() -> None:
    """三层判定：有真中文 -> zh；仅英文摘要 -> en；无摘要 -> meta。"""
    assert ing.cn_content_tier(cn_oa_record()) == "zh"
    assert ing.cn_content_tier(cn_med_record(abstract="English abstract text.")) == "en"
    assert ing.cn_content_tier(cn_cba_record()) == "meta"
    # 只有中文正文（无中文摘要）也算 zh
    only_body = cn_med_record(abstract="", has_zh_body=True)
    assert ing.cn_content_tier(only_body) == "zh"


def test_build_row_source_system_follows_tier() -> None:
    """source_system 按内容层级取三选一，doc_type 恒为 literature。"""
    zh = ing.build_literature_cn_row(cn_oa_record(), SV)
    en = ing.build_literature_cn_row(cn_med_record(), SV)
    meta = ing.build_literature_cn_row(cn_cba_record(), SV)
    assert zh["source_system"] == "cn_journal_zh"
    assert en["source_system"] == "cn_journal_en"
    assert meta["source_system"] == "cn_journal_meta"
    for row in (zh, en, meta):
        assert row["doc_type"] == "literature"
        assert row["source_system"] in ing.CN_SOURCE_SYSTEMS
        ing.validate_row(row)          # 应用层校验须通过


def test_build_row_content_text_composition() -> None:
    """content_text：zh 层含中文摘要+关键词+正文；en 层含英文摘要；meta 层不含摘要。"""
    zh = ing.build_literature_cn_row(cn_oa_record(), SV)
    assert "口腔衰老" in zh["content_text"], "zh 层必须含标题"
    assert "遗传稳定性下降" in zh["content_text"], "zh 层必须含中文摘要"
    assert "细胞衰老" in zh["content_text"], "zh 层必须含中文关键词"
    assert "口腔衰老是全身衰老在口腔的体现" in zh["content_text"], "zh 层必须含中文正文"

    en = ing.build_literature_cn_row(
        cn_med_record(abstract="Aging is a multi-factorial process."), SV)
    assert "Aging is a multi-factorial process." in en["content_text"]

    meta = ing.build_literature_cn_row(cn_cba_record(), SV)
    assert "D-galactose" in meta["content_text"], "meta 层必须含标题"
    assert meta["content_text"].strip(), "meta 层 content_text 不得为空"


def test_build_row_identifiers_and_payload_flags() -> None:
    """标识符：MED 行 doi_pmid=pmid、alt_ids 带 DOI；payload 带派生标注。"""
    row = ing.build_literature_cn_row(cn_med_record(), SV)
    assert row["doi_pmid"] == "42927958"
    assert "10.3760/cma.j.cn112137-20260624-01670" in row["alt_ids"]
    assert row["doc_key"] == "42927958", "MED 行 doc_key 用裸 pmid（与既有文献行一致）"
    assert row["source_id"] == "med:42927958", "source_id 必须带来源前缀"

    derived = row["payload"]["_derived"]
    assert derived["content_tier"] == "en"
    assert derived["content_lang"] == "eng"
    assert derived["needs_zh_abstract"] is True, "en 层缺中文摘要 -> needs_zh_abstract"
    assert derived["source_channel"] == "MED"


def test_build_row_cba_has_no_pmid_and_no_numeric_alias() -> None:
    """CBA 行：无 doi_pmid；alt_ids 不放数字 CBA 序号（会与数字 PMID 假撞）。"""
    row = ing.build_literature_cn_row(cn_cba_record(), SV)
    assert row["doi_pmid"] is None
    assert "640314" not in row["alt_ids"]
    assert row["source_id"] == "cba:640314"
    assert row["doc_key"] == "cba:640314"


def test_build_row_authors_are_split() -> None:
    """authorString 拆成作者数组。"""
    row = ing.build_literature_cn_row(cn_med_record(), SV)
    assert row["authors"] == ["Zhang QJ", "Yan L", "Xiong SJ"]


def test_load_literature_cn_rejects_row_without_identifier(tmp_path: Path) -> None:
    """三源标识符全空的行 -> 报错（不能静默落库成内容哈希派生 id）。"""
    path = tmp_path / "cn.jsonl"
    bad = cn_med_record()
    bad["pmid"] = ""
    bad["_raw"] = {"id": "", "source": ""}
    path.write_text(json.dumps(bad, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        ing.load_literature_cn(path)
    except ValueError as exc:
        assert "无可用标识符" in str(exc)
    else:
        raise AssertionError("三源标识符全空的行应被拒绝")


# ---------------------------------------------------------------- DB 层

def test_import_cn_rows_lands_in_three_tiers(env: IngestEnv) -> None:
    """三层分别落库，行数与 source_system 分布正确。"""
    _cleanup(env)
    try:
        rows = [
            ing.build_literature_cn_row(cn_oa_record(), SV),
            ing.build_literature_cn_row(cn_med_record("42907185"), SV),
            ing.build_literature_cn_row(cn_cba_record(), SV),
        ]
        stats = env.upsert(rows)
        assert stats["inserted"] == 3, f"应新增 3 行，实际 {stats}"

        by_src = {
            r["source_system"]: r["n"]
            for r in env.fetch(
                "SELECT source_system, count(*) AS n FROM evidence_documents"
                " WHERE source_version = $1 GROUP BY 1", SV)
        }
        assert by_src == {"cn_journal_zh": 1, "cn_journal_en": 1, "cn_journal_meta": 1}
    finally:
        _cleanup(env)


def test_cn_content_text_is_non_empty_and_holds_abstract(env: IngestEnv) -> None:
    """content_text 非空且含摘要（检索侧只看 title + content_text）。"""
    _cleanup(env)
    try:
        row = ing.build_literature_cn_row(cn_oa_record(), SV)
        env.upsert([row])
        got = env.fetchrow(
            "SELECT content_text, title FROM evidence_documents WHERE source_id = $1",
            row["source_id"])
        assert got is not None
        assert got["content_text"].strip(), "content_text 不得为空"
        assert "遗传稳定性下降" in got["content_text"], "摘要必须进 content_text"
    finally:
        _cleanup(env)


def test_chinese_search_hits_cn_row(env: IngestEnv) -> None:
    """**最关键的功能验证**：中文关键词能命中中文期刊文献行。

    检索侧与索引侧必须同构（同一 bigram 函数 + simple 配置），
    否则中文行静默检索不到。
    """
    _cleanup(env)
    try:
        row = ing.build_literature_cn_row(cn_oa_record(), SV)
        env.upsert([row])
        hit = env.fetchrow(
            """SELECT doc_key FROM evidence_documents
                WHERE source_system = 'cn_journal_zh'
                  AND content_tsv @@ evidence_search_query($1)""",
            "口腔衰老")
        assert hit is not None, "中文关键词应命中 cn_journal_zh 行"

        # 二元切分确为重叠 bigram
        bigrams = env.fetchval("SELECT evidence_cjk_bigrams($1)", "口腔衰老")
        assert bigrams == "口腔 腔衰 衰老", f"bigram 切分不符：{bigrams}"
    finally:
        _cleanup(env)


def test_import_is_idempotent(env: IngestEnv) -> None:
    """幂等：同一批行连导两次 -> 第二次新增 0 行。"""
    _cleanup(env)
    try:
        rows = [
            ing.build_literature_cn_row(cn_oa_record(), SV),
            ing.build_literature_cn_row(cn_med_record("42907185"), SV),
            ing.build_literature_cn_row(cn_cba_record(), SV),
        ]
        first = env.upsert(rows)
        assert first["inserted"] == 3
        second = env.upsert(rows)
        assert second["inserted"] == 0, f"第二次导入新增应为 0，实际 {second}"
        assert second["updated"] == 3, f"第二次应为镜像刷新 3 行，实际 {second}"
        total = env.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE source_version = $1", SV)
        assert total == 3, f"总行数应保持 3，实际 {total}"
    finally:
        _cleanup(env)


def test_cross_tier_retires_old_row_without_unique_violation(env: IngestEnv) -> None:
    """跨层重导：论文从 en 层变 zh 层 -> 旧层行 superseded，且不撞唯一索引。

    0003 建了 UNIQUE(doi_pmid_norm) WHERE doc_type='literature' AND status='active'，
    若旧层行还 active，新层行插入时会报 duplicate key —— 故必须先退役。
    """
    _cleanup(env)
    try:
        en_row = ing.build_literature_cn_row(
            cn_med_record("42907185", abstract="English abstract."), SV)
        env.upsert([en_row])
        assert env.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE source_id = $1 AND status='active'",
            en_row["source_id"]) == 1

        # 同一篇论文补到中文摘要后重新入 zh 层
        zh_row = ing.build_literature_cn_row(
            cn_oa_record(pmcid="PMC13534516", pmid="42907185"), SV)
        assert zh_row["source_system"] == "cn_journal_zh"
        stats = env.upsert([zh_row])
        assert stats["inserted"] == 1, f"新层应新增 1 行，实际 {stats}"
        assert stats["retired"] == 1, f"旧层应退役 1 行，实际 {stats}"

        active = env.fetchval(
            "SELECT count(*) FROM evidence_documents"
            " WHERE source_system = $1 AND source_id = $2 AND status = 'active'",
            en_row["source_system"], en_row["source_id"])
        assert active == 0, "旧层行应被置为 superseded"
        assert env.fetchval(
            "SELECT count(*) FROM evidence_documents"
            " WHERE source_system = $1 AND source_id = $2 AND status = 'active'",
            zh_row["source_system"], zh_row["source_id"]) == 1
    finally:
        _cleanup(env)


def test_existing_rows_untouched_by_cn_import(env: IngestEnv) -> None:
    """导入中文语料不改动既有 europe_pmc 文献行。"""
    _cleanup(env)
    try:
        existing = ing.build_literature_row(
            {"title": "An existing English paper", "abstract": "Body",
             "journal": "Nature Aging", "year": "2024", "pmid": "19587680",
             "pmcid": "PMC", "isOpenAccess": "N"},
            "pytest-existing-v1")
        env.upsert([existing])
        before = env.fetchrow(
            "SELECT title, checksum, content_text FROM evidence_documents WHERE source_id = $1",
            existing["source_id"])
        assert before is not None

        env.upsert([ing.build_literature_cn_row(cn_oa_record(), SV)])

        after = env.fetchrow(
            "SELECT title, checksum, content_text FROM evidence_documents WHERE source_id = $1",
            existing["source_id"])
        assert dict(after) == dict(before), "既有行不得被中文语料导入改动"
    finally:
        _cleanup(env)
        env.execute("DELETE FROM evidence_documents WHERE source_version = $1",
                    "pytest-existing-v1")


def test_db_check_accepts_new_source_systems(env: IngestEnv) -> None:
    """DB CHECK 接受三个新枚举值（0005 迁移已放开）。"""
    for src in ing.CN_SOURCE_SYSTEMS:
        row = ing.build_literature_cn_row(cn_cba_record("6403" + src[-1]) if False
                                          else cn_oa_record(), SV)
        row["source_system"] = src
        row["source_id"] = f"probe:{src}"
        row["doc_key"] = f"probe:{src}"
        row["doi_pmid"] = None
        row["checksum"] = ing.checksum_of(row["payload"])
        env.upsert([row])
        got = env.fetchval(
            "SELECT count(*) FROM evidence_documents WHERE source_id = $1", row["source_id"])
        assert got == 1, f"{src} 应能落库"
    _cleanup(env)


if __name__ == "__main__":
    env = _setup_env()
    try:
        test_import_cn_rows_lands_in_three_tiers(env)
        test_cn_content_text_is_non_empty_and_holds_abstract(env)
        test_chinese_search_hits_cn_row(env)
        test_import_is_idempotent(env)
        test_cross_tier_retires_old_row_without_unique_violation(env)
        test_existing_rows_untouched_by_cn_import(env)
        test_db_check_accepts_new_source_systems(env)
        print("\n全部用例通过。")
    finally:
        _teardown_env(env)
