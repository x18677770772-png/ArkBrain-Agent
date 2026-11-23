"""跨语言证据转换器的测试。

核心用例全部源自实测：
  · 中文证据被英文压掉（demo 实测：中文 10 条 / 英文 58 条，Top5 全英文）
  · 同一条文献跨主题重复出现 3 次（PMC 1,800 篇里 204 篇重复，11.3%）
  · 语种判定不能信源字段（Europe PMC lang:chi 摘要 100% 英文）
  · year 在多源里既可能是 "2024" 也可能是 2024
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cross_lingual_evidence as cle


def zh_anchor() -> cle.ConceptAnchor:
    return cle.ConceptAnchor(
        concept_id="Q7423605", label_zh="肌少症", label_en="sarcopenia",
        aliases_zh=["肌肉减少症"], aliases_en=["sarcopenic", "muscle wasting"],
        source="wikidata")


def aging_anchor() -> cle.ConceptAnchor:
    return cle.ConceptAnchor(
        concept_id="Q185485", label_zh="衰老", label_en="aging",
        aliases_zh=["老化"], aliases_en=["ageing", "senescence"], source="wikidata")


class TestConceptAnchor:
    def test_query_terms_per_language(self):
        a = zh_anchor()
        assert "肌少症" in a.query_terms("zh")
        assert "sarcopenia" in a.query_terms("en")
        assert "sarcopenia" not in a.query_terms("zh")

    def test_aliases_included(self):
        a = zh_anchor()
        assert "肌肉减少症" in a.query_terms("zh")
        assert "muscle wasting" in a.query_terms("en")


class TestExtractTerms:
    def test_longest_match_first(self):
        """「肌少症」必须整体命中，不能被「肌」抢走。"""
        g = {"肌少症": zh_anchor(), "肌": zh_anchor()}
        assert cle.extract_terms("肌少症的干预", g) == ["肌少症"]

    def test_multiple_terms(self):
        g = {"肌少症": zh_anchor(), "衰老": aging_anchor()}
        assert set(cle.extract_terms("肌少症与衰老", g)) == {"肌少症", "衰老"}

    def test_no_overlap_duplicates(self):
        """包含关系只留长的那个。"""
        g = {"衰老": aging_anchor(), "衰老细胞": aging_anchor()}
        terms = cle.extract_terms("衰老细胞研究", g)
        assert terms == ["衰老细胞"]


class TestScoring:
    def test_concept_density_gives_discrimination(self):
        """实测缺陷：只看「有没有命中」时所有候选 concept_recall 都满分，
        这一维失去区分度（demo 里 5 条 Top 全是 20.0）。
        加入「命中同义词个数」后必须拉开差距。"""
        a = [zh_anchor()]
        low = cle.EvidenceCandidate("d1", "肌少症研究", "肌少症")
        high = cle.EvidenceCandidate(
            "d2", "sarcopenia and sarcopenic obesity: muscle wasting review",
            "sarcopenia muscle wasting")
        s_low = cle.score_candidate(low, a)
        s_high = cle.score_candidate(high, a)
        assert s_high["dims"]["concept_recall"] > s_low["dims"]["concept_recall"]

    def test_design_strength_rct(self):
        c = cle.EvidenceCandidate("d", "A randomized controlled trial of exercise",
                                  "RCT in older adults")
        assert cle.design_strength(c) >= 4

    def test_design_strength_animal_penalized(self):
        c = cle.EvidenceCandidate("d", "Effects in mice", "animal study")
        assert cle.design_strength(c) <= 2

    def test_year_string_defensive(self):
        """万方 year 是 '2024' 字符串，OpenAlex 是 int —— 必须都能处理。"""
        c = cle.EvidenceCandidate("d", "title", "abs", year="2024")
        s = cle.score_candidate(c, [])
        assert s["dims"]["recency"] > 0

    def test_cited_count_string_defensive(self):
        c = cle.EvidenceCandidate("d", "title", "abs", cited_count="120")
        s = cle.score_candidate(c, [])
        assert s["dims"]["impact"] > 0


class TestDedupe:
    def test_same_doc_id_collapsed(self):
        """实测缺陷：同一条文献跨主题重复，Top 里出现 3 次挤掉其它证据。"""
        dup1 = cle.EvidenceCandidate("same", "标题", "摘要一", cited_count=10)
        dup2 = cle.EvidenceCandidate("same", "标题", "摘要一", cited_count=10)
        other = cle.EvidenceCandidate("other", "另一个", "摘要二", cited_count=5)
        ranked = cle.merge_and_rank([dup1, dup2], [other], [], top_k=5)
        ids = [r["doc_id"] for r in ranked]
        assert ids.count("same") == 1

    def test_cross_lingual_pair_by_doi(self):
        """同一文献的中英文版本必须配成一组，不能重复计入证据条数。"""
        zh = cle.EvidenceCandidate("wf:1", "肌少症研究", "中文摘要",
                                   doi="10.1234/x", source="wanfang",
                                   abstract_lang="chi", year=2020)
        en = cle.EvidenceCandidate("epmc:1", "Sarcopenia study", "English abstract here",
                                   doi="10.1234/X", source="europe_pmc",
                                   abstract_lang="eng", year=2020)
        ranked = cle.merge_and_rank([zh], [en], [zh_anchor()], top_k=5)
        total = sum(1 for r in ranked if r["doc_id"] in ("wf:1", "epmc:1"))
        assert total == 1, "DOI 相同的两版应合并为一条"
        assert any(r["other_lang_versions"] for r in ranked)


class TestLanguageQuota:
    def test_chinese_not_squeezed_out(self):
        """实测缺陷：demo 里中文 10 条 / 英文 58 条，Top5 全是英文。
        根因是英文库同时占被引高、年份新、recency 满分三方面优势。
        但中文证据对门店/临床场景是必要的（员工和医生读中文）。"""
        zh = [cle.EvidenceCandidate(f"wf:{i}", "肌少症研究", "中文摘要内容",
                                    year=2016, cited_count=5,
                                    source="wanfang", abstract_lang="chi")
              for i in range(5)]
        en = [cle.EvidenceCandidate(f"pmc:{i}", "Sarcopenia review", "English abstract",
                                    year=2026, cited_count=500,
                                    source="pmc_fulltext", abstract_lang="eng")
              for i in range(20)]
        ranked = cle.merge_and_rank(zh, en, [zh_anchor()], top_k=5)
        langs = [r["abstract_lang"] for r in ranked]
        assert "chi" in langs, f"中文证据被完全压掉: {langs}"
        assert langs.count("chi") >= 2, f"中文槽位不足: {langs}"

    def test_single_language_no_quota_interference(self):
        """只有一个语种时，不应为了配额挤掉正常排序。"""
        en = [cle.EvidenceCandidate(f"pmc:{i}", "Sarcopenia", "abs",
                                    year=2020, cited_count=i,
                                    source="pmc_fulltext", abstract_lang="eng")
              for i in range(10)]
        ranked = cle.merge_and_rank([], en, [zh_anchor()], top_k=5)
        assert all(r["abstract_lang"] == "eng" for r in ranked)
        assert len(ranked) == 5


class TestMissingConceptPenalty:
    """万金油文章不能靠跨领域宽泛词占首位。

    实测事故：查询「肠道菌群 + 老年 + 炎症」时，
    《Visceral Obesity... Role of Mitochondrial Dysfunction and Inflammation》
    同时进了「NAD+线粒体」「肠道菌群老年炎症」「肌少症运动」三个问题的 Top2 ——
    靠 inflammation / mitochondrial 这类跨领域共有宽泛词拿满分。
    医生拿它做方案会被误导，必须在打分上罚掉。
    """

    def test_missing_concept_gets_penalty(self):
        sarc = cle.ConceptAnchor("MESH:D055948", label_zh="肌少症",
                                 label_en="sarcopenia")
        ex = cle.ConceptAnchor("MESH:D015444", label_zh="运动", label_en="exercise")
        # 只命中「炎症」，两个目标概念全缺
        only_infl = cle.EvidenceCandidate(
            "x", "Chronic inflammation in aging",
            "inflammation and inflammaging are central", year=2024,
            relevance_level="high", abstract_lang="eng")
        s = cle.score_candidate(only_infl, [sarc, ex])
        assert s["dims"]["concept_recall"] <= 0.0,             f"缺全部概念却没罚分: {s['dims']['concept_recall']}"
        assert len(s["missing_concepts"]) == 2

    def test_full_hit_beats_partial(self):
        sarc = cle.ConceptAnchor("MESH:D055948", label_zh="肌少症",
                                 label_en="sarcopenia")
        ex = cle.ConceptAnchor("MESH:D015444", label_zh="运动", label_en="exercise")
        both = cle.EvidenceCandidate(
            "both", "Sarcopenia and exercise intervention",
            "sarcopenia treated by exercise training", year=2024,
            relevance_level="high", abstract_lang="eng")
        # ⚠️ 注意别在「只命中一个」的样本里写进另一个概念词 ——
        # 第一版写成 "no sarcopenia"，等于自己命中了 sarcopenia，两篇同分。
        one = cle.EvidenceCandidate(
            "one", "Exercise in older adults",
            "exercise training improves fitness in the aged", year=2024,
            relevance_level="high", abstract_lang="eng")
        assert (cle.score_candidate(both, [sarc, ex])["score"]
                > cle.score_candidate(one, [sarc, ex])["score"])

    def test_all_concepts_missing_excluded_from_top(self):
        """一个概念都不命中的候选必须被剔除，不进证据链。"""
        sarc = cle.ConceptAnchor("MESH:D055948", label_zh="肌少症",
                                 label_en="sarcopenia")
        good = cle.EvidenceCandidate("g", "Sarcopenia review", "sarcopenia",
                                     year=2024, relevance_level="high",
                                     abstract_lang="eng")
        junk = cle.EvidenceCandidate("j", "Deep space exploration", "rockets",
                                     year=2026, relevance_level="high",
                                     abstract_lang="eng")
        ranked = cle.merge_and_rank([], [good, junk], [sarc], top_k=5)
        assert all(r["doc_id"] == "g" for r in ranked), "离题文献进了证据链"


class TestShortTitleNotMerged:
    """实测严重 bug：短标题 + 无 DOI 的不同文献被误合并成一组，
    10 篇候选最终只剩 1 条 —— 直接丢证据。
    证据链里少一条真证据比多一条重复更严重。"""

    def test_short_titles_stay_separate(self):
        en = [cle.EvidenceCandidate(f"pmc:{i}", "Sarcopenia", "abs",
                                    year=2020, cited_count=i,
                                    source="pmc_fulltext", abstract_lang="eng")
              for i in range(10)]
        ranked = cle.merge_and_rank([], en, [zh_anchor()], top_k=5)
        assert len(ranked) == 5, f"短标题被误合并，只剩 {len(ranked)} 条"

    def test_long_titles_with_same_year_still_merge_by_fingerprint(self):
        """长标题（>=20 字符）指纹可靠，同年同标题应视为同一文献。"""
        same = "Sarcopenia and muscle wasting in older adults"
        a = cle.EvidenceCandidate("a", same, "abs1", year=2020, abstract_lang="eng")
        b = cle.EvidenceCandidate("b", same + ".", "abs2 longer content here",
                                  year=2020, abstract_lang="eng")
        ranked = cle.merge_and_rank([a], [b], [], top_k=5)
        assert len(ranked) == 1

    def test_no_doi_no_year_not_merged(self):
        """无 DOI 无年份 —— 无法确定性判定，一律不配对。"""
        c1 = cle.EvidenceCandidate("x", "Aging mechanisms", "abs", abstract_lang="eng")
        c2 = cle.EvidenceCandidate("y", "Aging mechanisms", "abs2", abstract_lang="eng")
        ranked = cle.merge_and_rank([], [c1, c2], [], top_k=5)
        assert len(ranked) == 2


class TestTitleFingerprint:
    def test_strips_pubmed_brackets(self):
        """Europe PMC 的英译标题带方括号，与万方中文标题字面不同。"""
        f1 = cle.title_fingerprint("[Sarcopenia in older adults]")
        f2 = cle.title_fingerprint("Sarcopenia in older adults")
        assert f1 == f2

    def test_case_and_punctuation_insensitive(self):
        assert (cle.title_fingerprint("Aging: Mechanisms & Interventions")
                == cle.title_fingerprint("aging mechanisms interventions"))


class TestPreprintPairedWithPublished:
    """实测 bug（2026-11-19）：同一篇文献的预印本与正式版 DOI 不同，
    只按 DOI 配对 → 不配对 → 同一篇文章在证据链里占两个位置，
    挤掉一条真证据。

    实测样本：正式版 DOI=10.3390/geriatrics11020047，
    预印本 DOI=10.20944/preprints202602.1703.v1，标题只差末尾句号。
    """

    def test_preprint_merges_with_published(self):
        title = "Constipation in Older Adults: Pathophysiology and Management"
        published = cle.EvidenceCandidate(
            "pub", title + ".", "x" * 400, year=2026,
            doi="10.3390/geriatrics11020047", abstract_lang="eng")
        preprint = cle.EvidenceCandidate(
            "ppr", title, "y" * 200, year=2026,
            doi="10.20944/preprints202602.1703.v1", abstract_lang="eng")
        ranked = cle.merge_and_rank([], [published, preprint], [], top_k=5)
        assert len(ranked) == 1, "预印本与正式版未配对"
        # 选优规则是「摘要更长者优先」，不是按分数 —— 分数含语种偏好
        assert ranked[0]["doc_id"] == "pub"

    def test_two_different_published_dois_stay_separate(self):
        """非预印本的两个不同 DOI 就是两篇不同文献，不能凭指纹合并。"""
        title = "Sarcopenia: mechanisms and intervention approaches"
        a = cle.EvidenceCandidate("a", title, "x" * 300, year=2026,
                                  doi="10.1000/journal.a1", abstract_lang="eng")
        b = cle.EvidenceCandidate("b", title, "y" * 200, year=2026,
                                  doi="10.1000/journal.b2", abstract_lang="eng")
        ranked = cle.merge_and_rank([], [a, b], [], top_k=5)
        assert len(ranked) == 2, "不同正式 DOI 被误合并 —— 丢证据"


class TestRequiredConceptsGate:
    """核心概念硬门槛 + 三级降级（2026-11-21 实测新增）。

    事故来源：滕燕方案闭环跑时，
      · T04「同型半胱氨酸×甲基化」Top1 是《DNA甲基化与激素性股骨头坏死》
      · T11「抗阻训练×肌少」Top2 是《帕金森病神经元自噬》
    两篇都只命中一个核心轴，靠 relevance/hallmarks/design 凑分上榜。
    加 all(...) 门槛后过滤正确，但 T03「蛋白质×抗阻」直接归零 ——
    库内两词同现仅 85 条、加分层过滤后为 0。
    空结果会让医生误以为「没有证据」，故必须能区分
    「严格全命中」与「降级才有结果」两种状态。
    """

    @staticmethod
    def _cand(doc_id: str, title: str, abstract: str = "") -> cle.EvidenceCandidate:
        return cle.EvidenceCandidate(
            doc_id=doc_id, title=title, abstract=abstract,
            relevance_level="high", abstract_lang="zh", source="wanfang")

    def test_strict_gate_requires_all_axes(self):
        hcy = cle.ConceptAnchor(concept_id="", label_zh="同型半胱氨酸", aliases_zh=["Hcy"])
        meth = cle.ConceptAnchor(concept_id="", label_zh="甲基化", aliases_zh=["DNA甲基化"])
        both = self._cand("d1", "同型半胱氨酸经甲基化修饰下调基因表达")
        only_one = self._cand("d2", "DNA甲基化与激素性股骨头坏死")
        res = cle.merge_and_rank([both, only_one], [], [hcy, meth],
                                 top_k=5, required_concepts=("同型半胱氨酸", "甲基化"))
        assert all(x["doc_id"] == "d1" for x in res), "只命中单轴的文献必须被挡掉"
        assert res[0]["gate"] == "strict"

    def test_gate_degrades_when_nothing_matches(self):
        """严格门槛全落空 → 降级，且 gate 字段必须如实标出，不能假装是严格结果。"""
        a1 = cle.ConceptAnchor(concept_id="", label_zh="蛋白质摄入", aliases_zh=["蛋白摄入"])
        a2 = cle.ConceptAnchor(concept_id="", label_zh="抗阻训练", aliases_zh=["力量训练"])
        c = self._cand("d1", "蛋白质摄入与肌少症的关系研究")
        res = cle.merge_and_rank([c], [], [a1, a2], top_k=5,
                                 required_concepts=("蛋白质摄入", "抗阻训练"))
        assert res, "降级后必须有结果，不能返回空"
        assert res[0]["gate"] == "relaxed", "实际生效的门槛级别必须可审计"

    def test_gate_none_without_required(self):
        a = cle.ConceptAnchor(concept_id="", label_zh="肌少症", label_en="sarcopenia")
        res = cle.merge_and_rank([self._cand("d1", "肌少症研究进展")], [], [a], top_k=3)
        assert res[0]["gate"] == "none"
