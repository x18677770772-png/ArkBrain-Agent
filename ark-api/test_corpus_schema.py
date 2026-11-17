"""统一语料 schema 的回归测试。

关键用例全部来自**真实事故**，不是虚构：
  1. OpenAlex 丢弃 abstract_inverted_index → 18,400 条 0 摘要
  2. Europe PMC 刊名搬到 journalInfo.journal.title → 98,822 条 journal 全空
  3. Europe PMC lang:chi 的摘要 100% 是英文 → 下游中文检索静默归零
  4. 语种必须由摘要正文判定，不能信源 language 字段
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import corpus_schema as cs


# ============================================================
# 一、语种判定
# ============================================================

class TestDetectTextLanguage:
    """语种必须由摘要正文判定 —— 这是历史事故的直接教训。"""

    def test_chinese_abstract(self):
        t = "本研究探讨了二甲双胍对老年小鼠线粒体功能的影响机制"
        assert cs.detect_text_language(t) == "chi"

    def test_english_abstract(self):
        t = ("Aging is accompanied by mitochondrial dysfunction and "
             "accumulation of senescent cells in multiple tissues.")
        assert cs.detect_text_language(t) == "eng"

    def test_europepmc_chinese_journal_returns_english_abstract(self):
        """真实事故：Europe PMC 对 lang:chi 的中国医学期刊，
        abstractText 是**英文翻译版**。实测 98,822 条里只有 2 条中文摘要。
        所以必须判摘要本身，不能信 language='chi'。"""
        rec = cs.from_europe_pmc({
            "title": "[Expert consensus on testosterone supplementation]",
            "language": "chi",                      # ← 源字段说中文
            "abstractText": ("Aging is frequently accompanied by a variety of "
                             "symptoms that impair men's quality of life."),
        })
        assert rec.source_language == "chi"     # 源字段保留
        assert rec.abstract_lang == "eng"       # 实际是英文 —— 这才是下游要的

    def test_empty_abstract_is_unknown(self):
        assert cs.detect_text_language("") == "unknown"
        assert cs.detect_text_language("   ") == "unknown"

    def test_chinese_ratio_threshold(self):
        """CJK 占比 <10% 判英文 —— 英文摘要里偶尔有「衰老」这种中文词。"""
        t = ("A study of 衰老 mechanisms in aging mice with mitochondrial "
             "dysfunction and proteostasis loss across tissues.")
        assert cs.detect_text_language(t) == "eng"


# ============================================================
# 二、Europe PMC 双形状兼容（字段搬家的防护）
# ============================================================

class TestEuropePmcShapeCompat:
    """真实事故：刊名从平铺 journalTitle 搬到 journalInfo.journal.title，
    旧代码只读平铺 → 98,822 条 journal 100% 为空且不报错。"""

    def test_flat_shape(self):
        rec = cs.from_europe_pmc({
            "title": "T",
            "journalTitle": "Zhonghua Yi Xue Za Zhi",
            "journalIssn": "0376-2491",
            "pubYear": "2024",
            "abstractText": "English abstract.",
        })
        assert rec.journal == "Zhonghua Yi Xue Za Zhi"
        assert rec.issn == "0376-2491"
        assert rec.year == 2024

    def test_nested_shape(self):
        """现在的返回形状 —— 不兼容这个会全空。"""
        rec = cs.from_europe_pmc({
            "title": "T",
            "journalInfo": {
                "journal": {"title": "Zhonghua yi xue za zhi",
                            "issn": "0376-2491"},
                "yearOfPublication": 2025,
            },
            "abstractText": "English abstract.",
        })
        assert rec.journal == "Zhonghua yi xue za zhi"
        assert rec.issn == "0376-2491"
        assert rec.year == 2025

    def test_falls_back_to_abbreviation(self):
        rec = cs.from_europe_pmc({
            "title": "T",
            "journalInfo": {"journal": {"medlineAbbreviation": "Zhonghua Yi Xue Za Zhi"}},
        })
        assert rec.journal == "Zhonghua Yi Xue Za Zhi"

    def test_abstract_dict_shape(self):
        """abstractText 可能是 dict 包层。"""
        rec = cs.from_europe_pmc({
            "title": "T",
            "abstractText": {"abstractText": [{"text": "Part one."},
                                              {"text": "Part two."}]},
        })
        assert "Part one." in rec.abstract
        assert "Part two." in rec.abstract


# ============================================================
# 三、doc_id 全局唯一
# ============================================================

class TestDocId:
    def test_prefix_by_source(self):
        rec = cs.from_openalex({"source_id": "W123", "title": "T"})
        assert rec.doc_id == "openalex:W123"

    def test_wanfang_uses_doc_id(self):
        rec = cs.from_wanfang({"doc_id": "yxyjtx201305011", "title": "T"})
        assert rec.doc_id == "wanfang:yxyjtx201305011"

    def test_pmc_uses_pmcid(self):
        rec = cs.from_pmc_fulltext({"pmcid": "PMC123", "title": "T"})
        assert rec.doc_id == "pmc_fulltext:PMC123"

    def test_no_source_id_gives_empty_doc_id(self):
        rec = cs.from_openalex({"title": "T"})
        assert rec.doc_id == ""


# ============================================================
# 四、中英双语题录
# ============================================================

class TestBilingualTitle:
    """万方是中英双语题录的基准样本，必须成对保留。"""

    def test_wanfang_title_and_title_en(self):
        rec = cs.from_wanfang({
            "doc_id": "x1",
            "title": "MTH2和MTH3蛋白在快速老化模型鼠SAMP8胸腺中增龄性改变",
            "title_en": "Change of MTH2 and MTH3 Expression with Aging in Thymus",
            "journal": "老年医学与保健",
            "journal_en": "Geriatrics & Health Care",
            "abstract": "目的：探讨MTH2和MTH3蛋白在衰老过程中的表达变化。",
        })
        assert "MTH2" in rec.title
        assert "MTH2" in rec.title_en
        assert rec.journal == "老年医学与保健"
        assert rec.journal_en == "Geriatrics & Health Care"
        assert rec.abstract_lang == "chi"

    def test_missing_title_en_recorded(self):
        rec = cs.from_wanfang({"doc_id": "x2", "title": "仅有中文题", "abstract": "中文摘要"})
        assert "title_en" in rec.missing


# ============================================================
# 五、覆盖率审计 —— 防「静默丢字段」
# ============================================================

class TestAuditCoverage:
    """这个审计就是防止「跑完了、不报错、字段全空」的机制。"""

    def _recs(self, n_abs: int, n: int = 10) -> list[dict]:
        return [
            {"title": "T", "journal": "J", "year": 2024,
             "abstract": ("摘要" if i < n_abs else ""),
             "abstract_lang": "chi"}
            for i in range(n)
        ]

    def test_alarm_when_abstract_all_empty(self):
        """复刻 OpenAlex 事故：18,400 条 0 摘要，当时没任何告警。"""
        rep = cs.audit_coverage(self._recs(0), "openalex")
        assert any("abstract" in a for a in rep["alarms"]), rep

    def test_alarm_when_journal_all_empty(self):
        """复刻 Europe PMC 事故：98,822 条 journal 全空。"""
        recs = [{"title": "T", "abstract": "a", "year": 2024,
                 "abstract_lang": "eng"} for _ in range(10)]
        rep = cs.audit_coverage(recs, "europe_pmc")
        assert any("journal" in a for a in rep["alarms"]), rep

    def test_no_alarm_when_healthy(self):
        rep = cs.audit_coverage(self._recs(10), "healthy")
        assert rep["alarms"] == []

    def test_reports_abstract_language_distribution(self):
        """中文库里摘要全英文是历史事故，必须能看见。"""
        recs = [{"title": "T", "abstract": "English text", "journal": "J",
                 "year": 2024, "abstract_lang": "eng"} for _ in range(10)]
        rep = cs.audit_coverage(recs, "cn_corpus")
        assert rep["abstract_lang"].get("eng") == 100.0

    def test_empty_input(self):
        rep = cs.audit_coverage([], "empty")
        assert rep["alarms"]


# ============================================================
# 六、四源映射器齐备
# ============================================================

def test_all_four_mappers_registered():
    assert set(cs.MAPPERS) == {"wanfang", "openalex", "europe_pmc", "pmc_fulltext"}


def test_every_mapper_returns_corpus_record():
    samples = {
        "wanfang": {"doc_id": "a", "title": "T"},
        "openalex": {"source_id": "W1", "title": "T"},
        "europe_pmc": {"pmid": "1", "title": "T"},
        "pmc_fulltext": {"pmcid": "PMC1", "title": "T"},
    }
    for name, raw in samples.items():
        rec = cs.MAPPERS[name](raw)
        assert isinstance(rec, cs.CorpusRecord)
        assert rec.source == name


def test_no_mapper_silently_drops_abstract():
    """四个映射器都必须把摘要带出来 —— 这是最核心的防复发检查。"""
    for name, raw in {
        "wanfang": {"title": "T", "abstract": "摘要内容"},
        "openalex": {"title": "T", "abstract": "Abstract content"},
        "europe_pmc": {"title": "T", "abstractText": "Abstract content"},
        "pmc_fulltext": {"title": "T", "abstract": "Abstract content"},
    }.items():
        rec = cs.MAPPERS[name](raw)
        assert rec.abstract, f"{name} 映射器把摘要丢了"
