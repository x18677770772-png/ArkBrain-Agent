"""citation_writer 单元测试。

重点覆盖 2026-11-14 实测发现的幂等缺口：
0004 表的 UNIQUE(answer_id, cited_pmid) 与 UNIQUE INDEX(answer_id, cited_doi)
在 cited_pmid 和 cited_doi 都为 NULL 时**互相拦不住**（NULL != NULL），
ON CONFLICT DO NOTHING 完全不触发，同一 answer_id 连调两次行数翻倍。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import citation_writer as cw  # noqa: E402


class FakeConn:
    def __init__(self, store):
        self.store = store

    async def fetch(self, sql, *args):
        aid = args[0]
        return [{"evidence_id": r["evidence_id"]}
                for r in self.store if r["answer_id"] == aid
                and r["evidence_id"] is not None]

    async def execute(self, sql, tenant_id, answer_id, evidence_id,
                      cited_pmid, cited_doi, match_status, confidence, span_text):
        self.store.append({"answer_id": answer_id, "evidence_id": evidence_id,
                           "match_status": match_status})
        return "INSERT 0 1"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakePool:
    def __init__(self):
        self.store = []

    def acquire(self):
        return FakeConn(self.store)


def run(coro):
    return asyncio.run(coro)


class TestCollectCitations:
    def test_matched_when_evidence_id_present(self):
        sources = [{"n": 1, "id": "uuid-1", "title": "t"}]
        recs = cw.collect_evidence_citations("见 [E1] 所述", sources)
        assert len(recs) == 1
        assert recs[0]["match_status"] == cw.MATCH_MATCHED
        assert recs[0]["evidence_id"] == "uuid-1"

    def test_mismatched_when_ref_exceeds_injected(self):
        """引用 [E9] 但只注入 1 条 —— 幻觉编号，必须标 mismatched 且 evidence_id 为空。"""
        sources = [{"n": 1, "id": "uuid-1"}]
        recs = cw.collect_evidence_citations("见 [E9]", sources)
        assert recs[0]["match_status"] == cw.MATCH_MISMATCHED
        assert recs[0]["evidence_id"] is None
        assert recs[0]["confidence"] == 0.0

    def test_not_found_when_source_has_no_id(self):
        sources = [{"n": 1, "id": ""}]
        recs = cw.collect_evidence_citations("见 [E1]", sources)
        assert recs[0]["match_status"] == cw.MATCH_NOT_FOUND

    def test_duplicate_marks_collapsed(self):
        sources = [{"n": 1, "id": "uuid-1"}]
        recs = cw.collect_evidence_citations("[E1] 又 [E1]", sources)
        assert len(recs) == 1

    def test_case_insensitive(self):
        sources = [{"n": 2, "id": "uuid-2"}]
        recs = cw.collect_evidence_citations("[e2]", sources)
        assert recs[0]["evidence_id"] == "uuid-2"

    def test_span_text_captures_context(self):
        sources = [{"n": 1, "id": "uuid-1"}]
        text = "前文" * 50 + "[E1]" + "后文" * 50
        recs = cw.collect_evidence_citations(text, sources)
        assert "[E1]" in recs[0]["span_text"]
        assert len(recs[0]["span_text"]) <= cw.SPAN_RADIUS * 2 + 10


class TestWriteIdempotency:
    def test_second_write_skips_all(self):
        """核心回归：两次写入同一 answer_id，第二次必须全部跳过。"""
        pool = FakePool()
        cites = [{"evidence_id": "uuid-1", "match_status": cw.MATCH_MATCHED,
                  "confidence": 1.0, "span_text": "s", "cited_pmid": None,
                  "cited_doi": None},
                 {"evidence_id": "uuid-2", "match_status": cw.MATCH_MATCHED,
                  "confidence": 1.0, "span_text": "s", "cited_pmid": None,
                  "cited_doi": None}]
        s1 = run(cw.write_citations(pool, "aid-1", cites))
        assert s1["inserted"] == 2 and s1["skipped_existing"] == 0
        s2 = run(cw.write_citations(pool, "aid-1", cites))
        assert s2["inserted"] == 0 and s2["skipped_existing"] == 2
        assert len(pool.store) == 2  # 行数没有翻倍

    def test_different_answer_id_not_skipped(self):
        pool = FakePool()
        cites = [{"evidence_id": "uuid-1", "match_status": cw.MATCH_MATCHED,
                  "confidence": 1.0, "span_text": "s", "cited_pmid": None,
                  "cited_doi": None}]
        run(cw.write_citations(pool, "aid-1", cites))
        s2 = run(cw.write_citations(pool, "aid-2", cites))
        assert s2["inserted"] == 1

    def test_invalid_status_rejected(self):
        pool = FakePool()
        cites = [{"evidence_id": "uuid-1", "match_status": "bogus",
                  "confidence": 1.0, "span_text": "s", "cited_pmid": None,
                  "cited_doi": None}]
        s = run(cw.write_citations(pool, "aid-1", cites))
        assert s["invalid"] == 1 and s["inserted"] == 0

    def test_null_evidence_rows_not_deduped_by_prefetch(self):
        """evidence_id 为空的悬空引用，不应因 prefetch 集合为空而被误跳过。"""
        pool = FakePool()
        cites = [{"evidence_id": None, "match_status": cw.MATCH_MISMATCHED,
                  "confidence": 0.0, "span_text": "s", "cited_pmid": None,
                  "cited_doi": None}]
        s = run(cw.write_citations(pool, "aid-1", cites))
        assert s["inserted"] == 1


class TestAnswerId:
    def test_stable_and_readable(self):
        aid = cw.make_answer_id("二甲双胍的证据等级如何？", "20261114")
        assert aid.startswith("rag-20261114-")
        assert "二甲双胍" in aid

    def test_strips_punctuation(self):
        aid = cw.make_answer_id("NAD+ 前体？是什么！", "20261114")
        assert "？" not in aid and "！" not in aid
