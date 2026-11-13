"""0004 真实 PostgreSQL 回归；仅写随机独占 schema，通过 docker exec psql 执行。"""
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest


MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
MIGRATION = MIGRATIONS / "0004_answer_citations.sql"
PSQL = ["docker", "exec", "-i", "arkbrain-pg", "psql", "-X", "-U", "arkbrain",
        "-d", "arkbrain", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose"]


def psql(sql, *, schema=None, succeeds=True, tuples=False):
    prefix = f'SET search_path TO "{schema}";\n' if schema else ""
    command = PSQL + (["-qAt"] if tuples else [])
    result = subprocess.run(command, input=prefix + sql, text=True,
                            capture_output=True, timeout=60)
    if succeeds:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, result.stdout
    return result


@pytest.fixture(scope="module")
def schema():
    # 先读文件，避免缺失迁移时创建数据库对象。
    migration = MIGRATION.read_text(encoding="utf-8")
    name = "pytest_ac_" + uuid4().hex
    try:
        psql(f'CREATE SCHEMA "{name}";')
        for filename in ("0001_init.sql", "0002_evidence_documents.sql",
                         "0003_evidence_version_fix.sql"):
            psql((MIGRATIONS / filename).read_text(encoding="utf-8"), schema=name)
        result = psql(migration, schema=name)
        print(f"\nISOLATED SCHEMA: {name}\nFIRST 0004 APPLY:\n{result.stdout}")
        yield name
    finally:
        result = psql(f'DROP SCHEMA IF EXISTS "{name}" CASCADE;')
        print(f"CLEANUP:\n{result.stdout}")


def test_reapply_preserves_rows_and_objects(schema):
    psql("INSERT INTO answer_citations(answer_id,cited_pmid,match_status) "
         "VALUES ('synthetic-repeat','99999999','not_found');", schema=schema)
    first = psql("SELECT id FROM answer_citations WHERE answer_id='synthetic-repeat';",
                 schema=schema).stdout
    result = psql(MIGRATION.read_text(encoding="utf-8"), schema=schema)
    print("REPEAT 0004 APPLY:\n" + result.stdout + result.stderr)
    assert psql("SELECT id FROM answer_citations WHERE answer_id='synthetic-repeat';",
                schema=schema).stdout == first
    result = psql("SELECT count(*) AS index_count FROM pg_indexes "
                  "WHERE schemaname=current_schema() AND tablename='answer_citations';",
                  schema=schema, tuples=True)
    assert result.stdout.strip() == "7"


def test_table_shape_and_indexes(schema):
    result = psql("\\d answer_citations", schema=schema)
    print("TABLE DEFINITION:\n" + result.stdout)
    for field in ("id", "tenant_id", "answer_id", "evidence_id", "cited_pmid",
                  "cited_doi", "match_status", "confidence", "span_text", "created_at"):
        assert field in result.stdout
    for name in ("answer_citations_answer_id_idx", "answer_citations_evidence_id_idx",
                 "answer_citations_match_status_idx", "answer_citations_tenant_created_idx"):
        assert name in result.stdout
    assert "numeric(4,3)" in result.stdout
    # 不能悄悄把外键解析到 public。
    result = psql("SELECT n.nspname FROM pg_constraint c "
                  "JOIN pg_class t ON t.oid=c.conrelid "
                  "JOIN pg_class ref ON ref.oid=c.confrelid "
                  "JOIN pg_namespace n ON n.oid=ref.relnamespace "
                  "WHERE t.oid='answer_citations'::regclass AND c.contype='f';", schema=schema)
    assert schema in result.stdout and "public" not in result.stdout


@pytest.mark.parametrize("status", ["matched", "not_found", "mismatched", "retracted"])
def test_allowed_status_and_null_evidence(schema, status):
    result = psql("INSERT INTO answer_citations(answer_id,match_status,span_text) "
                  f"VALUES ('synthetic-{status}','{status}','合成回答，需医学顾问审核') "
                  "RETURNING evidence_id IS NULL AS nullable_fk, tenant_id, "
                  "id IS NOT NULL AS generated_id, created_at IS NOT NULL AS timestamp_set;",
                  schema=schema, tuples=True)
    assert result.stdout.strip() == "t|1|t|t"
    if status == "not_found":
        print("NULL FK / DEFAULTS (nullable_fk|tenant_id|generated_id|timestamp_set):\n"
              + result.stdout)


def test_illegal_status_rejected(schema):
    result = psql("INSERT INTO answer_citations(answer_id,match_status) "
                  "VALUES ('synthetic-invalid','invalid');", schema=schema, succeeds=False)
    print("ILLEGAL STATUS REJECTED:\n" + result.stderr)
    assert "23514" in result.stderr
    assert "answer_citations_match_status_check" in result.stderr


def test_nonexistent_evidence_rejected(schema):
    result = psql("INSERT INTO answer_citations(answer_id,match_status,evidence_id) "
                  f"VALUES ('synthetic-fk','matched','{uuid4()}');", schema=schema, succeeds=False)
    assert "23503" in result.stderr and "answer_citations_evidence_id_fkey" in result.stderr


def test_existing_evidence_and_raw_mismatch_preserved(schema):
    # 从本 schema 的真实证据表形状插入假证据，不复制主库数据。
    psql("INSERT INTO evidence_documents(doc_type,source_system,source_id,doc_key,title,"
         "evidence_grade,grade_basis,payload,checksum) VALUES "
         "('gene','opengenes','synthetic-ac','SYNTHETIC','合成证据','low','test@v1',"
         "'{}',repeat('0',64));", schema=schema)
    result = psql("INSERT INTO answer_citations(answer_id,evidence_id,cited_pmid,match_status,confidence) "
                  "SELECT 'synthetic-bound',id,'raw-wrong-pmid','mismatched',0.875 "
                  "FROM evidence_documents WHERE source_id='synthetic-ac' "
                  "RETURNING cited_pmid,confidence;", schema=schema)
    assert "raw-wrong-pmid" in result.stdout and "0.875" in result.stdout


def test_duplicate_pmid_rejected(schema):
    sql = ("INSERT INTO answer_citations(answer_id,cited_pmid,match_status) "
           "VALUES ('synthetic-dedup','12345678','not_found');")
    psql(sql, schema=schema)
    result = psql(sql, schema=schema, succeeds=False)
    assert "23505" in result.stderr and "answer_citations_answer_pmid_key" in result.stderr
    # 相同 PMID 可以用于另一回答。
    psql(sql.replace("synthetic-dedup", "synthetic-other"), schema=schema)


def test_doi_only_dedup_allows_distinct_dois(schema):
    sql = ("INSERT INTO answer_citations(answer_id,cited_doi,match_status) "
           "VALUES ('synthetic-doi','10.9999/synthetic-a','not_found');")
    psql(sql, schema=schema)
    result = psql(sql, schema=schema, succeeds=False)
    assert "23505" in result.stderr and "answer_citations_answer_doi_uidx" in result.stderr
    psql(sql.replace("synthetic-a", "synthetic-b"), schema=schema)


@pytest.mark.parametrize("column", ["answer_id", "tenant_id", "match_status"])
def test_required_columns(schema, column):
    values = {"answer_id": "'synthetic-null'", "tenant_id": "1", "match_status": "'not_found'"}
    values[column] = "NULL"
    result = psql(f"INSERT INTO answer_citations({','.join(values)}) "
                  f"VALUES ({','.join(values.values())});", schema=schema, succeeds=False)
    assert "23502" in result.stderr and column in result.stderr
