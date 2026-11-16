"""检索式守卫的回归测试。

这些用例全部来自**真实事故**，不是虚构的：
  · 团队服务器 4 个主题缺衰老约束 → 75.2% 离题
  · OpenAlex 用全文检索 → senescence 主题 78.6% 离题
  · 短缩写裸子串 → H01 虚高 40 倍（这条由 longevity_relevance 的测试覆盖）
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import query_guard as qg


class TestAgingAnchor:
    """① 领域约束：必须 AND 衰老语境。"""

    def test_nutrition_without_aging_is_rejected(self):
        """真实事故：`lang:chi AND (nutrition OR diet OR ...)` 抓到 34,502 条，
        加衰老约束后只剩 360 条 —— 99% 是「所有营养论文」，不是「营养与衰老」。"""
        probs = qg.check_query(
            'lang:chi AND (nutrition OR diet OR supplement OR vitamin)',
            topic="nutrition",
        )
        assert probs, "缺衰老约束必须被拦截"
        assert "衰老约束" in probs[0]

    def test_tcm_without_aging_is_rejected(self):
        """真实事故：tcm 主题 30,589 条中 81.1% 离题（含蜂类生物学、虾类繁殖）。"""
        probs = qg.check_query("lang:chi AND (TCM OR acupuncture)", topic="tcm")
        assert probs

    def test_chronic_without_aging_is_rejected(self):
        probs = qg.check_query(
            'lang:chi AND ("chronic disease" OR diabetes OR hypertension)',
            topic="chronic",
        )
        assert probs

    def test_exercise_without_aging_is_rejected(self):
        probs = qg.check_query(
            'lang:chi AND (exercise OR "physical activity" OR muscle)',
            topic="exercise",
        )
        assert probs

    def test_nutrition_with_aging_passes(self):
        probs = qg.check_query(
            'lang:chi AND TITLE_ABS:nutrition AND '
            '(TITLE_ABS:aging OR TITLE_ABS:elderly)',
            topic="nutrition",
        )
        assert probs == []

    def test_english_and_chinese_anchors_both_work(self):
        assert qg.check_query("aging AND telomere") == []
        assert qg.check_query("TITLE_ABS:衰老 AND TITLE_ABS:营养") == []

    def test_longevity_anchor_counts(self):
        """longevity 本身就是衰老语境词，不需再加 aging。"""
        assert qg.check_query("longevity AND sirtuin") == []


class TestFulltextField:
    """② 字段约束：不用全文检索。"""

    def test_default_search_is_rejected(self):
        """真实事故：OpenAlex `default.search` 精度仅 29%；
        `title_and_abstract.search` 27–85%；`title.search` 恒为 100%。"""
        probs = qg.check_query('default.search:"cellular senescence"')
        assert probs
        assert "全文检索" in probs[0]

    def test_title_search_passes(self):
        assert qg.check_query("title.search:senescence") == []

    def test_fulltext_can_be_explicitly_allowed(self):
        """刻意的宽召回场景可豁免，但必须显式声明。"""
        assert qg.check_query("default.search:aging", allow_fulltext=True) == []


class TestGuardError:
    """守卫应抛异常，抓取器在启动前调用。"""

    def test_assert_query_raises_on_bad_query(self):
        try:
            qg.assert_query("lang:chi AND nutrition", topic="nutrition")
        except qg.QueryGuardError as exc:
            assert "衰老约束" in str(exc)
        else:
            raise AssertionError("应当抛出 QueryGuardError")

    def test_assert_query_silent_on_good_query(self):
        qg.assert_query("lang:chi AND nutrition AND aging")

    def test_error_message_carries_real_numbers(self):
        """报错信息要带实测数字，让后来人知道为什么这条规则存在。"""
        probs = qg.check_query("lang:chi AND nutrition", topic="nutrition")
        assert "34,502" in probs[0] or "34502" in probs[0]


class TestMultipleProblems:
    """多个问题应一次全报，不要只报第一个。"""

    def test_reports_both_aging_and_fulltext(self):
        probs = qg.check_query("default.search:nutrition", topic="nutrition")
        assert len(probs) == 2, f"应同时报两个问题，实际 {len(probs)}: {probs}"
