"""引用评测回归：真实 PG、独占 pytest_ev_<uuid4> schema，绝不修改 public。

输入为 JSON 数组或 JSONL：每条包含 answer_id/question/answer_text/citations；
引用包含 raw/ref_type/ref_id，可选 evidence_id（UUID）。doc_key 多候选保留歧义，
只有显式 evidence_id 才绑定；分级分布只统计已消歧命中引用，每次引用计一次。
"""
import asyncio
import json
from datetime import datetime
from uuid import uuid4

import pytest

from test_evidence import (
    SAMPLE_GENE, SAMPLE_LITERATURE, _insert_row, _setup_env, _teardown_env,
)
from evaluate_citations import evaluate_citations, load_answers, main, render_text


@pytest.fixture(scope="module")
def database():
    env = _setup_env()
    try:
        yield env
    finally:
        _teardown_env(env)


@pytest.fixture
def env(database):
    assert database.schema.startswith("pytest_ev_")
    database.execute("TRUNCATE answer_citations, evidence_documents")
    return database


def citation(ref_id="TERT", ref_type="doc_key", **extra):
    return {"raw": "^[1]^", "ref_type": ref_type, "ref_id": ref_id, **extra}


def answer(*citations):
    return {"answer_id": "ans-001", "question": "证据是什么？",
            "answer_text": "这是一条合成测试回答。需医学顾问审核。",
            "citations": list(citations)}


def evaluate(env, *citations, tenant_id=1):
    return asyncio.run(env._with_conn(
        lambda conn: evaluate_citations([answer(*citations)], conn=conn,
                                        tenant_id=tenant_id)))


def first(report):
    return report["answers"][0]["citations"][0]


def test_hit_miss_and_metric_denominators(env):
    _insert_row(env, SAMPLE_GENE)
    result = evaluate(env, citation(), citation("missing-synthetic-key"))
    s = result["summary"]
    assert (s["total_citations"], s["hit_count"], s["valid_count"]) == (2, 1, 1)
    assert (s["hit_rate"], s["valid_rate"], s["citation_accuracy"]) == (0.5, 1, 0.5)
    assert s["failure_reasons"]["not_found"] == 1
    assert first(result)["hit"] is True and first(result)["valid"] is True
    assert first(result)["resolved_evidence_id"]


@pytest.mark.parametrize("status", ["active", "retracted", "superseded"])
def test_status_validity(env, status):
    extra = {"status": status}
    if status == "retracted":
        extra.update(retracted_at=datetime.now(), retraction_source="manual")
    _insert_row(env, SAMPLE_LITERATURE, **extra)
    result = evaluate(env, citation("99999999", "pmid"))
    row = first(result)
    assert row["hit"] is True
    assert row["valid"] is (status == "active")
    if status != "active":
        assert row["reason"] == status
        assert result["summary"]["failure_reasons"][status] == 1


def test_retracted_backing_invalidates_active_derived(env):
    _insert_row(env, SAMPLE_LITERATURE, status="retracted",
                retracted_at=datetime.now(), retraction_source="manual",
                alt_ids=["doi:10.9999/backing"])
    _insert_row(env, SAMPLE_GENE, cited_by=["doi:10.9999/backing"])
    result = evaluate(env, citation())
    assert first(result)["hit"] is True
    assert first(result)["valid"] is False
    assert first(result)["reason"] == "tainted_by_retracted_backing"
    assert result["summary"]["failure_reasons"]["tainted_by_retracted_backing"] == 1
    assert first(result)["candidates"][0]["status"] == "active"


def test_active_literature_entity_tainted_by_retracted_version(env):
    _insert_row(env, SAMPLE_LITERATURE, source_version="v1", status="retracted",
                retracted_at=datetime.now(), retraction_source="manual")
    _insert_row(env, SAMPLE_LITERATURE, source_version="v2")
    current_id = str(env.fetchval("SELECT id FROM evidence_documents WHERE status='active'"))
    row = first(evaluate(env, citation("99999999", "pmid", evidence_id=current_id)))
    assert row["hit"] is True and row["valid"] is False
    assert row["reason"] == "tainted_by_retracted_backing"


def test_validity_uses_authoritative_eligible_entrypoint(env, monkeypatch):
    import evaluate_citations as module

    _insert_row(env, SAMPLE_GENE)
    calls = []

    async def no_eligible(doc_key, tenant_id=1, **kwargs):
        calls.append((doc_key, tenant_id, kwargs.get("conn")))
        return []

    monkeypatch.setattr(module, "eligible_evidence", no_eligible)
    row = first(evaluate(env, citation()))
    assert row["hit"] is True and row["valid"] is False
    assert len(calls) == 1 and calls[0][:2] == ("TERT", 1)
    assert calls[0][2] is not None


@pytest.mark.parametrize("ref_type,ref_id", [
    ("pmid", "  PMID:99999999  "),
    ("doi", "https://doi.org/10.9999/MiXeD.Paper"),
])
def test_pmid_doi_normalization_and_alias(env, ref_type, ref_id):
    _insert_row(env, SAMPLE_LITERATURE, alt_ids=["doi:10.9999/mixed.paper"])
    assert first(evaluate(env, citation(ref_id, ref_type)))["valid"] is True


@pytest.mark.parametrize("ref_type,ref_id", [
    ("pmid", "doi:10.9999/paper"),
    ("doi", "PMID:99999999"),
])
def test_identifier_type_mismatch_cannot_hit(env, ref_type, ref_id):
    _insert_row(env, SAMPLE_LITERATURE, alt_ids=["doi:10.9999/paper"])
    row = first(evaluate(env, citation(ref_id, ref_type)))
    assert row["hit"] is False
    assert row["valid"] is False and row["reason"] == "not_found"
    assert row["candidates"] == []


def test_multiple_candidates_need_explicit_evidence_id(env):
    _insert_row(env, SAMPLE_GENE)
    _insert_row(env, SAMPLE_GENE, source_id="pytest-second-independent")
    ambiguous = evaluate(env, citation())
    row = first(ambiguous)
    assert row["hit"] is True and row["valid"] is False
    assert row["reason"] == "ambiguous" and len(row["candidates"]) == 2
    assert ambiguous["summary"]["ambiguous_count"] == 1
    assert sum(ambiguous["summary"]["grade_distribution"].values()) == 0
    chosen = str(row["candidates"][0]["id"])
    bound = first(evaluate(env, citation(evidence_id=chosen)))
    assert bound["valid"] is True and bound["resolved_evidence_id"] == chosen


def test_history_is_not_silently_replaced_with_active(env):
    _insert_row(env, SAMPLE_GENE, source_version="old", status="superseded")
    _insert_row(env, SAMPLE_GENE, source_version="new")
    result = evaluate(env, citation())
    assert first(result)["reason"] == "ambiguous"
    old_id = str(env.fetchval("SELECT id FROM evidence_documents WHERE status='superseded'"))
    bound = first(evaluate(env, citation(evidence_id=old_id)))
    assert bound["reason"] == "superseded" and bound["valid"] is False


def test_evidence_id_must_match_reference(env):
    _insert_row(env, SAMPLE_GENE)
    result = evaluate(env, citation(evidence_id=str(uuid4())))
    row = first(result)
    assert row["hit"] is True and row["valid"] is False
    assert row["reason"] == "binding_mismatch"
    assert row["resolved_evidence_id"] is None
    assert result["summary"]["binding_mismatch_count"] == 1
    assert result["summary"]["failure_reasons"]["not_found"] == 0
    assert result["summary"]["hit_rate"] == 1
    assert result["summary"]["valid_rate"] == 0


def test_nonexistent_reference_with_binding_is_still_not_found(env):
    result = evaluate(env, citation("missing", evidence_id=str(uuid4())))
    row = first(result)
    assert row["hit"] is False and row["reason"] == "not_found"
    assert result["summary"]["binding_mismatch_count"] == 0
    assert result["summary"]["failure_reasons"]["not_found"] == 1


def test_empty_references_and_empty_batch(env):
    for result in (evaluate(env), asyncio.run(env._with_conn(
            lambda conn: evaluate_citations([], conn=conn)))):
        s = result["summary"]
        assert s["total_citations"] == 0
        assert s["hit_rate"] == s["valid_rate"] == s["citation_accuracy"] == 0
        assert sum(s["grade_distribution"].values()) == 0


def test_grade_distribution_counts_resolved_citation_occurrences(env):
    grades = ["strongest", "high", "moderate", "low", "weakest"]
    for grade in grades:
        _insert_row(env, SAMPLE_GENE, source_id=f"pytest-grade-{grade}",
                    doc_key=grade, evidence_grade=grade)
    citations = [citation(grade) for grade in grades] + [citation("low")]
    result = evaluate(env, *citations)
    assert result["summary"]["grade_distribution"] == {
        "strongest": 1, "high": 1, "moderate": 1, "low": 2, "weakest": 1}


def test_grade_distribution_includes_resolved_invalid_evidence(env):
    _insert_row(env, SAMPLE_GENE, status="superseded", evidence_grade="weakest")
    result = evaluate(env, citation())
    assert result["summary"]["valid_count"] == 0
    assert result["summary"]["grade_distribution"]["weakest"] == 1


def test_batch_aggregates_across_answers(env):
    _insert_row(env, SAMPLE_GENE)
    records = [answer(citation()), {**answer(citation("missing")), "answer_id": "ans-002"}]
    result = asyncio.run(env._with_conn(
        lambda conn: evaluate_citations(records, conn=conn)))
    assert len(result["answers"]) == 2
    assert result["summary"]["total_citations"] == 2
    assert result["summary"]["citation_accuracy"] == 0.5


def test_tenant_scope_applies_to_reverse_lookup(env):
    _insert_row(env, SAMPLE_GENE)
    row = first(evaluate(env, citation(), tenant_id=2))
    assert row["hit"] is False and row["reason"] == "not_found"
    assert row["candidates"] == []


@pytest.mark.parametrize("invalid", [
    {"answer_id": "missing-required-fields"},
    answer({"raw": "^[1]^", "ref_type": "url", "ref_id": "x"}),
    answer(citation(ref_id="")),
    answer(citation(evidence_id="not-a-uuid")),
    answer(citation(ref_id=123)),
])
def test_malformed_input_is_rejected_before_scoring(env, invalid):
    with pytest.raises(ValueError):
        asyncio.run(env._with_conn(
            lambda conn: evaluate_citations([invalid], conn=conn)))


@pytest.mark.parametrize("invalid", [
    [answer(), answer()],
    answer(),
    None,
])
def test_duplicate_answer_ids_and_nonlist_batches_rejected(env, invalid):
    with pytest.raises(ValueError):
        asyncio.run(env._with_conn(
            lambda conn: evaluate_citations(invalid, conn=conn)))


def test_json_and_jsonl_input_formats(tmp_path):
    records = [answer(citation()), {**answer(), "answer_id": "ans-002"}]
    for name, content in [
        ("answers.json", json.dumps(records, ensure_ascii=False)),
        ("answers.jsonl", "\n".join(json.dumps(row, ensure_ascii=False) for row in records)),
    ]:
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        assert load_answers(path) == records


def test_text_report_contains_metrics(env):
    text = render_text(evaluate(env, citation("missing")))
    assert "hit_rate" in text and "valid_rate" in text
    assert "citation_accuracy" in text and "not_found" in text


def test_cli_writes_json_and_text_in_isolated_schema(env, tmp_path, monkeypatch, capsys):
    # main 通过生产入口建池，但以 monkeypatch 强制 search_path，绝不落到 public。
    from db import create_pool
    import evaluate_citations as module

    async def isolated_pool():
        return await create_pool(server_settings=env._settings)

    monkeypatch.setattr(module, "create_pool", isolated_pool)
    _insert_row(env, SAMPLE_GENE)
    source = tmp_path / "input.jsonl"
    source.write_text(json.dumps(answer(citation())), encoding="utf-8")
    for fmt in ("json", "text"):
        output = tmp_path / f"report.{fmt}"
        assert main(["--input", str(source), "--output", str(output), "--format", fmt]) in (None, 0)
        content = output.read_text(encoding="utf-8")
        assert json.loads(content)["summary"]["valid_count"] == 1
    assert "citation_accuracy" in capsys.readouterr().out


def test_cli_cannot_overwrite_input_or_existing_report(tmp_path, monkeypatch):
    import evaluate_citations as module

    async def unexpected_pool():
        pytest.fail("输出路径检查必须先于数据库访问")

    monkeypatch.setattr(module, "create_pool", unexpected_pool)
    source = tmp_path / "input.jsonl"
    original = json.dumps(answer(citation()))
    source.write_text(original, encoding="utf-8")
    existing = tmp_path / "report.json"
    existing.write_text("preserve-existing-report", encoding="utf-8")
    for target in (source, existing):
        before = target.read_bytes()
        with pytest.raises(SystemExit) as exc:
            main(["--input", str(source), "--output", str(target)])
        assert exc.value.code == 1
        assert target.read_bytes() == before
    assert source.read_text(encoding="utf-8") == original


def test_cli_invalid_jsonl_fails_without_report(tmp_path, monkeypatch):
    import evaluate_citations as module

    async def unexpected_pool():
        pytest.fail("输入校验必须先于数据库访问")

    monkeypatch.setattr(module, "create_pool", unexpected_pool)
    source = tmp_path / "bad.jsonl"
    source.write_text(json.dumps(answer()) + "\n{broken-json", encoding="utf-8")
    output = tmp_path / "report.json"
    with pytest.raises(SystemExit) as exc:
        main(["--input", str(source), "--output", str(output)])
    assert exc.value.code == 1
    assert not output.exists()


def test_cli_database_failure_does_not_create_success_report(tmp_path, monkeypatch, capsys):
    import asyncpg
    import evaluate_citations as module

    async def failing_pool():
        raise asyncpg.CannotConnectNowError("synthetic database outage")

    monkeypatch.setattr(module, "create_pool", failing_pool)
    source = tmp_path / "input.jsonl"
    source.write_text(json.dumps(answer(citation())), encoding="utf-8")
    output = tmp_path / "report.json"
    with pytest.raises(SystemExit) as exc:
        main(["--input", str(source), "--output", str(output)])
    assert exc.value.code == 1
    assert not output.exists()
    captured = capsys.readouterr()
    assert "citation_accuracy" not in captured.out
    assert "评测失败" in captured.err
