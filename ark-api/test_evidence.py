#!/usr/bin/env python3
"""evidence_documents 证据层冒烟测试（Phase 1 数据层第一张表）。

覆盖：建表迁移幂等 / 三类样例插入 / 中文 CJK bigram 检索命中 / 撤稿状态流转 / teardown 清理。

Run:
    /usr/bin/python3 ark-api/test_evidence.py          # 独立执行
    cd ark-api && /usr/bin/python3 -m pytest test_evidence.py -q

【测试数据隔离】所有测试行的 source_id 一律以 'pytest-' 开头，teardown 只按该前缀删除，
绝不触碰真实语料行（evidence_documents 将来会装全量语料，误删不可恢复）。
"""
import asyncio
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from db import create_pool  # noqa: E402
from migrate import run_migrations  # noqa: E402

MIGRATION_SQL = HERE.parent / "migrations" / "0002_evidence_documents.sql"

# 测试行前缀：teardown 的唯一删除依据
TEST_PREFIX = "pytest-"

# 样例行（三个 doc_type 各一）
SAMPLE_GENE = {
    "doc_type": "gene",
    "source_system": "opengenes",
    "source_id": f"{TEST_PREFIX}gene-tert",
    "doc_key": "TERT",
    "title": "TERT 与端粒维持",
    "evidence_grade": "moderate",
    "grade_basis": "opengenes.confidence_level",
    "payload": {"symbol": "TERT", "confidence_level": "moderate"},
    "content_text": "TERT telomerase reverse transcriptase longevity telomere maintenance",
    "cited_by": [],
}
SAMPLE_DRUG = {
    "doc_type": "drug_evidence",
    "source_system": "drugage",
    "source_id": f"{TEST_PREFIX}drug-rapamycin",
    "doc_key": "Rapamycin|Mus musculus",
    "title": "Rapamycin prolongs lifespan in mice",
    "evidence_grade": "low",
    "grade_basis": "drugage.species_strain_sig",
    "payload": {"compound": "Rapamycin", "species": "Mus musculus"},
    "content_text": "Rapamycin lifespan extension mice evidence",
    "cited_by": ["doi:10.9999/pytest.lit.001"],
}
SAMPLE_LITERATURE = {
    "doc_type": "literature",
    "source_system": "europe_pmc",
    "source_id": f"{TEST_PREFIX}lit-001",
    "doc_key": "99999999",
    "title": "Epigenetic clock and aging",
    "evidence_grade": "high",
    "grade_basis": "europe_pmc.pub_type",
    "payload": {"pmid": "99999999"},
    "content_text": "DNA methylation age prediction epigenetic clock",
    "cited_by": [],
}
# 中文检索验证行：content_text 故意留空 —— 命中与否只取决于 title 是否入索引
SAMPLE_CJK = {
    "doc_type": "clock",
    "source_system": "europe_pmc",
    "source_id": f"{TEST_PREFIX}clock-horvath",
    "doc_key": "HorvathClock2013",
    "title": "表观遗传时钟与衰老",
    "evidence_grade": "high",
    "grade_basis": "europe_pmc.clock_method",
    "payload": {"clock_type": "DNA methylation age"},
    "content_text": "",
    "cited_by": [],
}


# ---------------------------------------------------------------- asyncpg 小工具
# ark-api 用 asyncpg（无 psycopg）；db.create_pool 已注册 jsonb codec（dict⇄str 直通）。
async def _with_conn(fn):
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            return await fn(conn)
    finally:
        await pool.close()


def _fetch(sql: str, *args):
    return asyncio.run(_with_conn(lambda c: c.fetch(sql, *args)))


def _fetchrow(sql: str, *args):
    return asyncio.run(_with_conn(lambda c: c.fetchrow(sql, *args)))


def _execute(sql: str, *args):
    return asyncio.run(_with_conn(lambda c: c.execute(sql, *args)))


def _insert_row(row: dict) -> None:
    """插入一条证据行（字段名与表列一一对应）。"""
    _execute(
        """INSERT INTO evidence_documents
             (doc_type, source_system, source_id, doc_key, title, authors,
              doi_pmid, evidence_grade, grade_basis, payload, cited_by,
              content_text, checksum)
           VALUES ($1,$2,$3,$4,$5,$6::jsonb,$7,$8,$9,$10::jsonb,$11,$12,$13)""",
        row["doc_type"], row["source_system"], row["source_id"], row["doc_key"],
        row["title"], "[]", None, row["evidence_grade"], row["grade_basis"],
        row["payload"], row["cited_by"], row["content_text"],
        f"pytest-checksum-{row['source_id']}",
    )


def _cleanup() -> None:
    """teardown：只删测试前缀行，不动真实语料。"""
    _execute("DELETE FROM evidence_documents WHERE source_id LIKE $1", TEST_PREFIX + "%")


# ---------------------------------------------------------------- 用例

def test_migration_idempotent() -> None:
    """建表迁移能跑通，且跑两次不报错。"""
    sql = MIGRATION_SQL.read_text(encoding="utf-8")

    # (1) 迁移 SQL 连跑两次：DDL 层幂等（CREATE TABLE/INDEX ... IF NOT EXISTS +
    #     CREATE OR REPLACE FUNCTION），第二遍必须不抛异常。
    _execute(sql)
    _execute(sql)

    # (2) migrate.py 层幂等：schema_migrations 记账，已应用则跳过。
    async def _migrate_twice():
        pool = await create_pool()
        try:
            first = await run_migrations(pool)
            second = await run_migrations(pool)
            return first, second
        finally:
            await pool.close()

    _first, second = asyncio.run(_migrate_twice())
    assert second == [], f"第二次 run_migrations 应无新增（实际 {second}）"

    # (3) 记账落库
    row = _fetchrow("SELECT version FROM schema_migrations WHERE version = $1",
                    "0002_evidence_documents.sql")
    assert row is not None, "schema_migrations 未记录 0002"

    # (4) 表与关键对象存在（限定 public schema：迁移只往 public 建表；
    #     开发库可能残留其他 schema 的同名探测表，不应干扰判定）
    tbl = _fetchrow("""SELECT count(*) AS n FROM information_schema.tables
                        WHERE table_schema = 'public'
                          AND table_name = 'evidence_documents'
                          AND table_type = 'BASE TABLE'""")
    assert tbl["n"] == 1, "evidence_documents 表不存在"

    # (5) 列齐全（含 id / doc_type / payload / content_tsv / embedding 占位）
    cols = {r["column_name"] for r in _fetch(
        """SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'evidence_documents'""")}
    for name in ("id", "tenant_id", "doc_type", "source_system", "source_id",
                 "source_version", "doc_key", "title", "authors", "doi_pmid",
                 "evidence_grade", "grade_basis", "status", "retracted_at",
                 "retraction_source", "payload", "cited_by", "content_text",
                 "content_tsv", "embedding", "embedding_model", "checksum",
                 "ingested_at", "updated_at"):
        assert name in cols, f"列缺失：{name}"

    fns = {r["proname"] for r in _fetch(
        """SELECT p.proname FROM pg_proc p
             JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public'
              AND p.proname IN ('evidence_cjk_bigrams','evidence_search_query')""")}
    assert fns == {"evidence_cjk_bigrams", "evidence_search_query"}, f"分词函数缺失：{fns}"

    idx = {r["indexname"] for r in _fetch(
        """SELECT indexname FROM pg_indexes
            WHERE schemaname = 'public' AND tablename = 'evidence_documents'""")}
    for name in ("evidence_documents_type_grade_idx",
                 "evidence_documents_doi_pmid_uidx",
                 "evidence_documents_content_tsv_idx",
                 "evidence_documents_source_uniq",
                 "evidence_documents_doc_key_idx",
                 "evidence_documents_status_idx",
                 "evidence_documents_cited_by_gin"):
        assert name in idx, f"索引缺失：{name}"


def test_insert_three_types() -> None:
    """插入 gene / drug_evidence / literature 各一条，回读字段一致且可按 doc_key 反查。"""
    _cleanup()
    try:
        for row in (SAMPLE_GENE, SAMPLE_DRUG, SAMPLE_LITERATURE):
            _insert_row(row)

        got = _fetch("""SELECT doc_type, source_system, source_id, doc_key, title,
                               evidence_grade, grade_basis, cited_by, checksum
                          FROM evidence_documents
                         WHERE source_id LIKE $1
                         ORDER BY doc_type""", TEST_PREFIX + "%")
        assert len(got) == 3, f"应回读 3 行（实际 {len(got)}）"

        by_type = {r["doc_type"]: r for r in got}
        assert set(by_type) == {"gene", "drug_evidence", "literature"}, f"类型不齐：{set(by_type)}"

        g = by_type["gene"]
        assert g["doc_key"] == "TERT" and g["evidence_grade"] == "moderate"
        assert g["grade_basis"] == "opengenes.confidence_level"
        assert g["checksum"].startswith("pytest-checksum-"), "checksum 未落库"

        d = by_type["drug_evidence"]
        assert d["doc_key"] == "Rapamycin|Mus musculus"
        assert list(d["cited_by"]) == ["doi:10.9999/pytest.lit.001"], f"cited_by 不对：{d['cited_by']}"

        lit = by_type["literature"]
        assert lit["source_system"] == "europe_pmc" and lit["doc_key"] == "99999999"

        # 反查锚点：AI 回答里的引用 → 证据行候选集（doc_key 非唯一，故按 doc_type + doc_key 查）
        hit = _fetch("""SELECT id FROM evidence_documents
                         WHERE doc_type = 'gene' AND doc_key = 'TERT'""")
        assert len(hit) == 1, f"按 (doc_type, doc_key) 反查应命中 1 行（实际 {len(hit)}）"

        # 来源三元组唯一：同 source_system+source_id+source_version 不得重复
        dup = False
        try:
            _insert_row(SAMPLE_GENE)
        except Exception:
            dup = True
        assert dup, "来源三元组唯一索引未生效（同三元组重复插入应报错）"
    finally:
        _cleanup()


def test_cjk_search_hits_title() -> None:
    """核心验证：title='表观遗传时钟与衰老' 必须能被 evidence_search_query('遗传') 命中。"""
    _cleanup()
    try:
        _insert_row(SAMPLE_CJK)

        # 检索侧与索引侧同构（evidence_search_query = 同一 bigram 函数 + simple 配置）
        hits = _fetch(
            """SELECT id, title FROM evidence_documents
                WHERE content_tsv @@ evidence_search_query($1)""", "遗传")
        assert len(hits) == 1, f"中文 bigram 检索应命中 1 行（实际 {len(hits)}）"
        assert hits[0]["title"] == "表观遗传时钟与衰老"

        # 反向对照：切到拉丁词不应命中中文行
        miss = _fetch(
            """SELECT id FROM evidence_documents
                WHERE content_tsv @@ evidence_search_query($1)""", "CRISPR")
        assert len(miss) == 0, f"无关查询不应命中（实际 {len(miss)}）"

        # 分词函数本身的形态：重叠 bigram
        bigrams = _fetchrow("SELECT evidence_cjk_bigrams($1) AS b", "表观遗传时钟与衰老")
        for gram in ("表观", "观遗", "遗传", "传时", "时钟", "钟与", "与衰", "衰老"):
            assert gram in bigrams["b"], f"bigram 缺 {gram}：{bigrams['b']}"
    finally:
        _cleanup()


def test_retraction_flow() -> None:
    """撤稿状态流转：active → retracted，写入撤稿留痕字段，并从可引用候选中消失。"""
    _cleanup()
    try:
        _insert_row(SAMPLE_LITERATURE)

        before = _fetchrow("""SELECT status, retracted_at, retraction_source
                                FROM evidence_documents WHERE source_id = $1""",
                           SAMPLE_LITERATURE["source_id"])
        assert before["status"] == "active" and before["retracted_at"] is None

        _execute(
            """UPDATE evidence_documents
                  SET status = 'retracted',
                      retracted_at = now(),
                      retraction_source = 'europe_pmc',
                      updated_at = now()
                WHERE source_id = $1""",
            SAMPLE_LITERATURE["source_id"])

        after = _fetchrow("""SELECT status, retracted_at, retraction_source
                               FROM evidence_documents WHERE source_id = $1""",
                          SAMPLE_LITERATURE["source_id"])
        assert after["status"] == "retracted", f"status 未流转（实际 {after['status']}）"
        assert after["retracted_at"] is not None, "retracted_at 留痕未写入"
        assert after["retraction_source"] == "europe_pmc", "retraction_source 未写入"

        # 撤稿后不再进入可引用候选集
        active = _fetch("""SELECT id FROM evidence_documents
                             WHERE status = 'active' AND source_id = $1""",
                        SAMPLE_LITERATURE["source_id"])
        assert len(active) == 0, "撤稿行仍在 active 候选集中"

        # 状态枚举受 CHECK 约束保护
        bad = False
        try:
            _execute("UPDATE evidence_documents SET status = 'bogus' WHERE source_id = $1",
                     SAMPLE_LITERATURE["source_id"])
        except Exception:
            bad = True
        assert bad, "status CHECK 约束未生效（应拒绝 'bogus'）"
    finally:
        _cleanup()


def test_teardown_leaves_no_test_rows() -> None:
    """teardown 后不留测试行（真实语料行不受影响）。"""
    _cleanup()
    rows = _fetch("SELECT id FROM evidence_documents WHERE source_id LIKE $1",
                  TEST_PREFIX + "%")
    assert len(rows) == 0, f"teardown 后仍有 {len(rows)} 条测试行"


def main() -> int:
    """独立执行入口（pytest 模式下由 pytest 逐个收集）。"""
    tests = [test_migration_idempotent, test_insert_three_types,
             test_cjk_search_hits_title, test_retraction_flow,
             test_teardown_leaves_no_test_rows]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS: {t.__name__}")
        except Exception as exc:  # noqa: BLE001 — 独立执行器需打印全部失败项
            failed += 1
            print(f"FAIL: {t.__name__}: {exc}")
    print("\n全部通过" if failed == 0 else f"\n{failed} 项失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
