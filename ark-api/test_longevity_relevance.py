"""长寿医学相关性判据的回归测试。

【为什么需要这些测试】
这套判据改了 7 轮，前 6 轮每轮都修好一处、误伤另一处。
下面每个测试用例都对应一次**真实的误判**，是从 rejected.jsonl 里取出来的真数据，
目的是防止以后调规则时把踩过的坑再踩一遍。

【核心教训】
关键词匹配无法表达语义，所以判据设计成「入口宽 + 分层细」：
入口只排领域错位，精度交给 relevance_level / pyramid / hallmark 三级标签。
这些测试锁住的是"入口不能误伤"，而不是"分级必须完美"。
"""
from __future__ import annotations

import pytest

import longevity_relevance as lr


def rec(title: str, journal: str, abstract: str = "研究摘要内容",
        keywords: list[str] | None = None) -> dict:
    """构造一条归一化记录（与 rejected.jsonl 同构）。"""
    return {
        "title": title,
        "journal": journal,
        "abstract": abstract,
        "keywords": keywords or [],
    }


# ============================================================
# 一、入口不能误伤（回归：这些真实文献曾被错误剔除）
# ============================================================
class TestMisdomainedJournalOnly:
    """入口只应排除领域错位刊物，不因刊名含宽泛词而误伤。"""

    @pytest.mark.parametrize("journal,title", [
        # 曾因刊名含"教育"被误剔
        ("体育研究与教育", "爬梯运动对Sarcopenia小鼠骨骼肌氧化应激状态的影响"),
        # 曾因"茶"被判农业
        ("食品工业科技", "茶多酚-淀粉复合体系对D-半乳糖所致衰老小鼠的保护作用"),
        # 体育类期刊上的衰老/线粒体研究（多学科重点）
        ("体育科学", "线粒体DNA修复与运动应激的研究进展与展望"),
        # 动物营养期刊上的线粒体研究
        ("动物营养学报", "DNA甲基化与去甲基化调控肌肉发育研究进展"),
        # 生物化学类期刊
        ("中国生物化学与分子生物学报", "Sirt1与心肌保护"),
    ])
    def test_not_rejected_by_journal_name(self, journal, title):
        r = rec(title, journal)
        assert lr.classify(r) is None, f"《{journal}》被误剔：{title}"

    @pytest.mark.parametrize("journal", [
        "中国林业", "园艺学报", "作物学报", "中国糖料", "棉花学报",
        "中国油料作物学报", "水产学报", "渔业科学进展", "饲料研究",
        "山东化工", "分析化学", "家庭百事通", "决策探索", "绿色中国",
        "知识就是力量", "祝您健康",
    ])
    def test_misdomained_journals_rejected(self, journal):
        r = rec("某研究", journal)
        reason = lr.classify(r)
        assert reason is not None, f"《{journal}》应被判领域错位"
        assert "领域错位" in reason


# ============================================================
# 二、相关性分级正确性
# ============================================================
class TestRelevanceLevel:

    def test_sarcopenia_mouse_is_high(self):
        """Sarcopenia 小鼠研究 = 长寿医学核心，必须 high。"""
        r = rec("爬梯运动对Sarcopenia小鼠骨骼肌氧化应激状态的影响", "体育研究与教育")
        assert lr.relevance_level(r) == "high"

    def test_aging_mouse_is_high(self):
        r = rec("茶多酚对D-半乳糖所致衰老小鼠的保护作用", "食品工业科技")
        assert lr.relevance_level(r) == "high"

    def test_older_adult_cohort_is_high(self):
        r = rec("老年人肌少症患病率及危险因素分析", "中华老年医学杂志")
        assert lr.relevance_level(r) == "high"

    def test_model_context_is_medium(self):
        """有动物/细胞模型语境但主题非衰老 → medium。"""
        r = rec("某提取物对小鼠心肌氧化损伤的机制", "食品科学")
        assert lr.relevance_level(r) == "medium"

    def test_neither_is_low(self):
        """无衰老信号、无模型语境 → low（不剔除，只降级）。"""
        r = rec("线粒体蛋白质编码基因易位及系统演化关系分析", "海洋学报")
        assert lr.relevance_level(r) == "low"

    def test_low_is_not_rejected(self):
        """low 也应被收录——入口宽是设计原则，精度靠分级。"""
        r = rec("线粒体蛋白质编码基因易位分析", "海洋学报")
        assert lr.classify(r) is None
        assert lr.relevance_level(r) == "low"


# ============================================================
# 三、金字塔分层打标
# ============================================================
class TestPyramidTagging:

    def test_exercise_hits_lifestyle_layer(self):
        r = rec("抗阻训练对老年人肌力的影响", "中国运动医学杂志")
        assert "L2_lifestyle" in lr.tag_pyramid(r)

    def test_supplement_hits_supplement_layer(self):
        r = rec("NMN补充对衰老小鼠NAD水平的影响", "食品科学")
        assert "L3_supplements" in lr.tag_pyramid(r)

    def test_drug_hits_pharmacological_layer(self):
        r = rec("二甲双胍对老年2型糖尿病患者的影响随机对照研究", "中华内科杂志")
        assert "L4_pharmacological" in lr.tag_pyramid(r)

    def test_biomarker_hits_diagnostics_layer(self):
        r = rec("生物年龄评估与表观遗传时钟的临床应用", "中华检验医学杂志")
        assert "L1_diagnostics" in lr.tag_pyramid(r)

    def test_stem_cell_hits_experimental_layer(self):
        r = rec("干细胞治疗延缓组织衰老的研究进展", "中国细胞生物学学报")
        assert "L5_experimental" in lr.tag_pyramid(r)

    def test_multi_layer_allowed(self):
        """一篇文献可以同时命中多层（金字塔不是互斥分类）。"""
        r = rec("运动联合维生素D补充对老年肌少症的影响", "中国老年学杂志")
        layers = lr.tag_pyramid(r)
        assert "L2_lifestyle" in layers
        assert "L3_supplements" in layers


# ============================================================
# 四、12 项衰老标志打标
# ============================================================
class TestHallmarkTagging:

    def test_mitochondria(self):
        r = rec("线粒体功能障碍与衰老", "生命科学")
        assert "H07_mitochondria" in lr.tag_hallmarks(r)

    def test_dysbiosis(self):
        r = rec("肠道菌群失衡与免疫衰老", "中国微生态学杂志")
        assert "H12_dysbiosis" in lr.tag_hallmarks(r)

    def test_inflammation(self):
        r = rec("慢性炎症与炎性衰老机制", "中华老年医学杂志")
        assert "H11_inflammation" in lr.tag_hallmarks(r)

    def test_epigenetic(self):
        r = rec("DNA甲基化与表观遗传时钟", "遗传")
        assert "H03_epigenetic" in lr.tag_hallmarks(r)

    def test_telomere(self):
        r = rec("端粒长度与端粒酶活性研究", "中国细胞生物学学报")
        assert "H02_telomere" in lr.tag_hallmarks(r)

    def test_senescence(self):
        r = rec("细胞衰老与p16INK4A表达", "中国老年学杂志")
        assert "H08_senescence" in lr.tag_hallmarks(r)

    def test_twelve_hallmarks_defined(self):
        """12 项标志必须齐（López-Otín 2023 定义）。"""
        from longevity_taxonomy import HALLMARKS
        assert len(HALLMARKS) == 12, f"衰老标志应为 12 项，实际 {len(HALLMARKS)}"
        assert len(hallmark_keys()) == 12

    def test_five_pyramid_layers_defined(self):
        from longevity_taxonomy import PYRAMID_LAYERS
        assert len(PYRAMID_LAYERS) == 5


def hallmark_keys():
    from longevity_taxonomy import HALLMARKS
    return list(HALLMARKS)


# ============================================================
# 五、主判据的其他规则（保留旧行为）
# ============================================================
class TestClassifyOtherRules:

    def test_junk_title_rejected(self):
        r = rec("《中国老年学杂志》征稿启事", "中华老年医学杂志")
        reason = lr.classify(r)
        assert reason is not None
        assert "标题通知类" in reason

    def test_no_abstract_rejected(self):
        r = rec("某研究", "中华老年医学杂志", abstract="   ")
        reason = lr.classify(reason_none(r))
        assert reason is not None

    def test_raw_wanfang_structure_supported(self):
        """原始万方结构（Title/PeriodicalTitle/Abstract 为数组）也要能判。"""
        raw = {
            "Title": ["爬梯运动对Sarcopenia小鼠骨骼肌的影响"],
            "PeriodicalTitle": ["体育研究与教育"],
            "Abstract": ["探讨爬梯运动对衰老小鼠骨骼肌的影响。"],
        }
        assert lr.classify(raw) is None
        assert lr.relevance_level(raw) == "high"

    def test_journal_blacklist_on_raw_structure(self):
        raw = {
            "Title": ["甜菜 NADP-ME 基因家族分析"],
            "PeriodicalTitle": ["中国糖料"],
            "Abstract": ["基因组分析。"],
        }
        assert lr.classify(raw) is not None


def reason_none(r: dict) -> dict:
    return r


# ============================================================
# 六、标签产出完整性
# ============================================================
class TestLabelRecord:

    def test_label_record_shape(self):
        r = rec("运动干预对老年肌少症患者线粒体功能的影响", "中国老年学杂志")
        lab = lr.label_record(r)
        assert set(lab) >= {"relevance", "in_core_domain", "pyramid_layers",
                            "pyramid_labels", "hallmarks", "hallmark_labels"}
        assert lab["relevance"] in ("high", "medium", "low")
        assert isinstance(lab["pyramid_layers"], list)
        assert len(lab["pyramid_labels"]) == len(lab["pyramid_layers"])
        assert len(lab["hallmark_labels"]) == len(lab["hallmarks"])

    def test_in_core_domain(self):
        assert lr.in_core_domain(rec("老年肌少症研究", "某刊"))
        assert not lr.in_core_domain(rec("钢铁冶炼工艺优化", "某刊"))
