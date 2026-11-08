"""真实回答评测流水线：合成响应及 mock 网络，不产生 LLM 消耗。"""
import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

import eval_e2e as e2e
from evaluate_citations import evaluate_citations, load_answers


def response(text="证据 ^[1]^", evidence=None, search_count=1):
    return {"choices": [{"message": {"content": text}, "grounding": {
        "evidence": evidence if evidence is not None else [
            {"ref_num": 1, "url": "https://pubmed.ncbi.nlm.nih.gov/42661334/"}]}}],
        "usage": {"search_count": search_count, "prompt_tokens": 10,
                  "completion_tokens": 20, "total_tokens": 30}}


@pytest.mark.parametrize("text,expected", [
    ("甲^[1]^乙 ^[ 2 ]^ 丙 ^ [3] ^", [1, 2, 3]),
    ("^[1]^重复^[1]^", [1, 1]),
    ("[1] 2026 ^[x]^", []),
])
def test_corner_parsing(text, expected):
    assert [c["ref_num"] for c in e2e.parse_corners(text)] == expected


@pytest.mark.parametrize("ref,expected", [
    ("https://pubmed.ncbi.nlm.nih.gov/42661334/?x=1", ("pmid", "42661334")),
    ("PMID: 42661334", ("pmid", "42661334")),
    ("42661334", ("pmid", "42661334")),
    ("https://doi.org/10.1234/ABC", ("doi", "10.1234/abc")),
    ("https://example.org/42661334", None),
])
def test_identifier_normalization(ref, expected):
    assert e2e.normalize_reference(ref) == expected


def test_mismatch_retains_unmatched_and_unused_groundings():
    row = e2e.build_answer("a", "q", response("^[1]^ ^[9]^"), "req")
    assert row["status"] == "citation_mismatch"
    assert row["citations"][1]["ref_id"].startswith("unresolved:")
    assert row["corner_count"] == 2 and row["groundings_count"] == 1
    assert row["llm_request_id"] == "req"


def test_equal_counts_but_wrong_numbers_are_mismatch():
    assert e2e.build_answer("a", "q", response("^[2]^"), "r")["status"] == "citation_mismatch"


@pytest.mark.parametrize("evidence,count", [([], 0), (None, 0), ([], 1)])
def test_no_grounding_cannot_resolve(evidence, count):
    row = e2e.build_answer("a", "q", response(evidence=evidence, search_count=count), "r")
    assert row["status"] == "no_grounding"
    # PMID 语法不合法，评测器不可误命中任何实体。
    assert all(c["ref_type"] == "pmid" and c["ref_id"].startswith("unresolved:")
               for c in row["citations"])


def test_llm_failure_continues_and_preserves_request_id(tmp_path):
    request = httpx.Request("POST", "http://localhost/v1/chat/completions")
    failed = httpx.Response(429, request=request, headers={"X-Request-Id": "failed-rid"})
    call = AsyncMock(side_effect=[httpx.HTTPStatusError("error", request=request, response=failed),
                                (response(), "ok-rid")])
    evaluator = AsyncMock(return_value={"summary": {}, "answers": []})
    result = asyncio.run(e2e.run_pipeline(
        [{"question": "q1"}, {"question": "q2"}], call,
        tmp_path / "input.jsonl", evaluator=evaluator))
    assert [a["status"] for a in result["answers"]] == ["llm_error", "ok"]
    assert result["answers"][0]["llm_request_id"] == "failed-rid"
    assert result["summary"]["llm_ok"] == 1
    assert result["summary"]["llm_error"] == 1
    assert result["summary"]["usage"]["total_tokens"] == 30


def test_mock_e2e_with_real_evaluator(tmp_path):
    from test_evidence import _setup_env, _teardown_env, _insert_row, SAMPLE_LITERATURE
    env = _setup_env()
    try:
        _insert_row(env, SAMPLE_LITERATURE)
        payload = response(evidence=[{"ref_num": 1, "pmid": "99999999"}])
        call = AsyncMock(side_effect=[(payload, "rid-1"),
                                     (response(search_count=0), "rid-2")])

        async def evaluate(records, **kwargs):
            return await env._with_conn(lambda conn: evaluate_citations(records, conn=conn))

        path = tmp_path / "answers.jsonl"
        report = asyncio.run(e2e.run_pipeline(
            [{"question": "q"}, {"question": "q2"}], call, path, evaluator=evaluate))
        assert len(load_answers(path)) == 2
        s = report["summary"]
        assert (s["hit_rate"], s["valid_rate"], s["citation_accuracy"]) == (0.5, 1, 0.5)
        assert s["failure_reasons"]["not_found"] == 1
        assert s["usage"]["total_tokens"] == 60
        assert report["answers"][1]["citations"][0]["reason"] == "not_found"
    finally:
        _teardown_env(env)


def test_bad_json_keeps_audit_id(tmp_path):
    async def run():
        transport = httpx.MockTransport(lambda request: httpx.Response(
            200, text="not json", headers={"x-request-id": "audit-rid"}))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            async def call(question):
                return await e2e.call_gateway(client, "fake", question)
            evaluator = AsyncMock(return_value={"summary": {}, "answers": []})
            return await e2e.run_pipeline([{"question": "q"}], call,
                                         tmp_path / "bad.jsonl", evaluator=evaluator)
    assert asyncio.run(run())["answers"][0]["llm_request_id"] == "audit-rid"


@pytest.mark.parametrize("payload", [[], {"choices": [None]},
    {"choices": [{"message": None}]}, response() | {"usage": []},
    {"choices": [{"message": {"content": "x"}, "grounding": "bad"}]}])
def test_malformed_response_continues(tmp_path, payload):
    call = AsyncMock(side_effect=[(payload, "bad"), (response(), "ok")])
    evaluator = AsyncMock(return_value={"summary": {}, "answers": []})
    report = asyncio.run(e2e.run_pipeline([{"question": "q"}] * 2, call,
                                        tmp_path / "bad.jsonl", evaluator=evaluator))
    assert [a["status"] for a in report["answers"]] == ["llm_error", "ok"]


def test_summary_mismatch_overlaps_no_grounding(tmp_path):
    call = AsyncMock(return_value=(response(evidence=[], search_count=0), "r"))
    evaluator = AsyncMock(return_value={"summary": {}, "answers": []})
    report = asyncio.run(e2e.run_pipeline([{"question": "q"}], call,
                                        tmp_path / "a.jsonl", evaluator=evaluator))
    assert report["summary"]["citation_mismatch"] == 1
    assert report["summary"]["no_grounding"] == 1


def test_baichuan_prompt_uses_supported_user_role():
    async def run():
        def handler(request):
            import json
            body = json.loads(request.content)
            assert all(m['role'] in ('user', 'assistant') for m in body['messages'])
            assert '^[1]^' in body['messages'][0]['content']
            assert '需医学顾问审核' in body['messages'][0]['content']
            assert 'test-question' in body['messages'][-1]['content']
            return httpx.Response(200, json=response(), headers={'x-request-id': 'rid'})
        async with httpx.AsyncClient(base_url='http://localhost',
                                     transport=httpx.MockTransport(handler)) as client:
            return await e2e.call_gateway(client, 'fake-token', 'test-question')
    assert asyncio.run(run())[1] == 'rid'
