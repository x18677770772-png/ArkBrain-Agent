"""rag_qa / zh_retriever 的单元测试。

覆盖：
- 关键词抽取（领域词优先、虚词剔除、英数 token）
- 多路召回 SQL 结构（占位符数量、不限 doc_type）
- 引用解析（[En] 与 ^[n]^ 必须可区分）
- 度量口径（机制类问题不进冲突声明分母）
- 免责声明的全文检索（不受 max_tokens 截断影响）
- 证据块格式化（[E1] 编号、超长截断）
- 异常路径（检索为空、网关失败不抛异常）
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rag_qa  # noqa: E402
import zh_retriever as zr  # noqa: E402


# ---------------------------------------------------------------- 关键词抽取
class TestExtractKeywords:
    def test_domain_term_priority_over_substring(self):
        """「表观遗传」是领域词，不应被「遗传」这类子串抢先。"""
        kws = zr.extract_keywords("表观遗传时钟与衰老的关系")
        assert "表观遗传" in kws

    def test_removes_interrogatives(self):
        """疑问/空泛词不得进入召回关键词（实测曾抽出「什么关系」）。"""
        kws = zr.extract_keywords("衰老与长寿有什么关系？")
        for bad in ("什么关系", "么关系", "什么关", "么关"):
            assert bad not in kws

    def test_removes_function_word_bigrams(self):
        """虚词跨界二元组（「老与」「与长」）不得进入关键词。"""
        kws = zr.extract_keywords("衰老与长寿的关系")
        assert "老与" not in kws
        assert "与长" not in kws

    def test_keeps_english_tokens(self):
        """NAD / omega-3 这类英数 token 原样保留。"""
        kws = zr.extract_keywords("NAD+前体与 omega-3 的作用")
        assert any("NAD" in k for k in kws)
        assert any("omega-3" in k for k in kws)

    def test_respects_max_terms(self):
        assert len(zr.extract_keywords("肌少症 营养 干预 蛋白质 维生素 运动 评估", max_terms=3)) <= 3

    def test_empty_question(self):
        assert zr.extract_keywords("") == []
        assert zr.extract_keywords(None) == []


# ---------------------------------------------------------------- SQL 构建
class TestMultiRouteSql:
    def test_placeholder_count_matches_keywords(self):
        sql = zr.build_multi_route_sql(4)
        # $1 tenant_id, $2 limit, $3..$6 关键词
        for i in range(1, 7):
            assert f"${i}" in sql
        assert "$7" not in sql

    def test_doc_type_filter_embedded_not_placeholder(self):
        """doc_type 用字面量嵌入，避免调用侧占位符错位。"""
        sql = zr.build_multi_route_sql(3, doc_type="literature")
        assert "d.doc_type = 'literature'" in sql
        assert "$4" in sql  # 仍是关键词起点

    def test_only_active_rows(self):
        sql = zr.build_multi_route_sql(2)
        assert "d.status = 'active'" in sql

    def test_rejects_zero_keywords(self):
        with pytest.raises(ValueError):
            zr.build_multi_route_sql(0)


# ---------------------------------------------------------------- 引用解析
class TestParseCitations:
    def test_distinguishes_two_sources(self):
        text = "库内材料 [E1] 显示…，检索结果 ^[2]^ 显示…"
        cites = rag_qa.parse_citations(text)
        sources = {c.source for c in cites}
        assert sources == {"arkbrain", "baichuan"}

    def test_case_insensitive_e_mark(self):
        text = "见 [e3] 与 [E4]"
        nums = {c.ref_num for c in rag_qa.parse_citations(text) if c.source == "arkbrain"}
        assert nums == {3, 4}

    def test_no_citations(self):
        assert rag_qa.parse_citations("没有任何引用") == []

    def test_ignores_out_of_range_e(self):
        """[E99] 超出注入条数时不算采纳。"""
        m = rag_qa.analyze("引用 [E99]", injected=3, question="证据")
        assert m["evidence_used"] == []
        assert m["evidence_unused"] == [1, 2, 3]


# ---------------------------------------------------------------- 度量口径
class TestAnalyze:
    def test_mechanism_question_excluded_from_conflict_denominator(self):
        """机制类问题不应被算入冲突声明分母（否则系统性低估）。"""
        m = rag_qa.analyze("NAD+通过SIRT1通路起作用 [E1]", injected=2,
                           question="NAD+的作用机制是什么？")
        assert m["_question_is_mechanism"] is True
        assert m["_question_is_evidence"] is False

    def test_evidence_question_flagged(self):
        m = rag_qa.analyze("证据等级不足 [E1]", injected=1,
                           question="二甲双胍的证据等级如何？")
        assert m["_question_is_evidence"] is True

    def test_disclaimer_found_mid_text_not_only_tail(self):
        """免责声明出现在正文中部也应被检出（实测曾被 max_tokens 截断）。"""
        text = "…分析如下。需医学顾问审核。后续还有一段很长的建议文本……"
        m = rag_qa.analyze(text, injected=1, question="证据")
        assert m["has_medical_disclaimer"] is True

    def test_conflict_declaration_detected(self):
        m = rag_qa.analyze("⚠️ 证据冲突：库内材料[E1]显示A，检索显示B", injected=1,
                           question="是否推荐")
        assert m["has_conflict_declaration"] is True

    def test_adoption_rate(self):
        m = rag_qa.analyze("用了 [E1] 和 [E3]", injected=4, question="证据")
        assert m["evidence_used"] == [1, 3]
        assert m["evidence_adoption_rate"] == pytest.approx(0.5)

    def test_study_design_detection(self):
        for kw in ("RCT", "随机对照", "队列研究", "病例对照", "动物实验", "荟萃分析"):
            m = rag_qa.analyze(f"该研究为{kw}", injected=1, question="证据")
            assert m["distinguishes_study_design"] is True, kw


# ---------------------------------------------------------------- 证据格式化
class TestFormatEvidence:
    def test_numbers_evidence_blocks(self):
        hits = [{"title": "标题一", "content_text": "正文一",
                 "source_system": "wanfang_zh", "payload": {"journal": "期刊", "year": 2025}},
                {"title": "标题二", "content_text": "正文二",
                 "source_system": "wanfang_zh", "payload": {}}]
        ctx, n = rag_qa.format_evidence(hits, per_doc=100, max_chars=1000)
        assert n == 2
        assert "[E1] 标题一" in ctx
        assert "[E2] 标题二" in ctx

    def test_char_budget_truncates(self):
        hits = [{"title": f"标题{i}", "content_text": "x" * 500,
                 "source_system": "s", "payload": {}} for i in range(10)]
        ctx, n = rag_qa.format_evidence(hits, per_doc=500, max_chars=600)
        assert n < 10

    def test_empty_hits(self):
        ctx, n = rag_qa.format_evidence([], )
        assert ctx == "" and n == 0

    def test_body_whitespace_collapsed(self):
        hits = [{"title": "t", "content_text": "a\n\n  b\tc",
                 "source_system": "s", "payload": {}}]
        ctx, _ = rag_qa.format_evidence(hits, per_doc=100)
        assert "\n\n  " not in ctx


# ---------------------------------------------------------------- 异常路径
class TestErrorPaths:
    def test_no_evidence_returns_status_not_exception(self):
        import asyncio

        class FakePool:
            async def fetch(self, *a, **kw):
                return []

        class FakeClient:
            async def post(self, *a, **kw):
                raise AssertionError("不应调用网关")

        a = asyncio.run(rag_qa.answer_one(
            FakePool(), FakeClient(), "tok", "无结果的问题", k=3))
        assert a.status == "no_evidence_retrieved"
        assert a.evidence_injected == 0

    def test_gateway_failure_captured(self):
        import asyncio

        class FakePool:
            async def fetch(self, *a, **kw):
                return [{"id": "1", "title": "t", "content_text": "c" * 200,
                         "source_system": "s", "doc_type": "literature",
                         "evidence_grade": "low", "doi_pmid": None, "payload": {}}]

        class FakeClient:
            async def post(self, *a, **kw):
                raise RuntimeError("boom")

        # 问题必须能抽出关键词，否则 retrieve 会先短路成 no_evidence_retrieved，
        # 走不到网关调用（这是检索层的正确行为，不是缺陷）。
        a = asyncio.run(rag_qa.answer_one(
            FakePool(), FakeClient(), "tok", "肌少症的营养干预策略有哪些？", k=3))
        assert a.status.startswith("gateway_failed")
        assert a.evidence_injected >= 1


class TestDisclaimerFallback:
    """免责声明兜底：医疗场景下不能依赖模型自觉。"""

    @staticmethod
    def _run(answer_text):
        import asyncio

        class FakePool:
            async def fetch(self, *a, **kw):
                return [{"id": "1", "title": "t", "content_text": "c" * 200,
                         "source_system": "s", "doc_type": "literature",
                         "evidence_grade": "low", "doi_pmid": None,
                         "payload": {}}]

        class FakeClient:
            async def post(self, *a, **kw):
                class R:
                    def raise_for_status(self): pass
                    def json(self_inner):
                        return {"choices": [{"message": {"content": answer_text}}],
                                "usage": {"prompt_tokens": 100,
                                          "completion_tokens": 50,
                                          "search_count": 1}}
                return R()

        return asyncio.run(rag_qa.answer_one(
            FakePool(), FakeClient(), "tok", "肌少症的营养干预策略有哪些？", k=3))

    def test_appends_when_model_omits(self):
        a = self._run("这是回答，但没写免责。")
        assert a.disclaimer_appended is True
        assert a.has_medical_disclaimer is True
        assert "需医学顾问审核" in a.answer_text

    def test_does_not_append_when_model_wrote_it(self):
        a = self._run("这是回答。需医学顾问审核。")
        assert a.disclaimer_appended is False
        assert a.has_medical_disclaimer is True
        # 不应重复追加
        assert a.answer_text.count("需医学顾问审核") == 1
