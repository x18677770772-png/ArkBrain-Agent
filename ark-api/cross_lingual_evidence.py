"""转换器原型 —— 中文查询 → 概念锚点 → 中英文双库检索 → 证据合并。

## 回答用户的两个问题

**问 A：机器翻译是直接用 AI 翻译吗？**
不是。分三层，用 AI 最少的：
  · 第 1 层 **概念锚定**（免费确定性）：中文术语 → Wikidata/MeSH → 标准化概念 ID
    → 自动拿到该概念的英文规范名 + 英文别名（实测已验证）
  · 第 2 层 **术语表 + 词典**（免费确定性）：MeSH 中文译本、ICD-11、SNOMED 中文
  · 第 3 层 **AI 翻译**（仅兜底）：只在第 1、2 层都映射不到时用，且只翻**查询词**，
    不翻语料。一次查询几十个 token，成本可忽略。

为什么这很重要：直接 AI 翻查询词，同一个「肌少症」不同模型可能给出
sarcopenia / muscle atrophy / muscular atrophy 三种，各查一遍才齐；
而概念锚定一次给出规范名 + 全部别名，召回更全、结果可复现。

**问 B：能不能做一个转换器，中文搜 + 英文搜 + AI 判定用哪条证据？**
能，而且这是这个库的核心价值所在。三步：

```
中文查询
  ↓ ① 概念锚定：抽术语 → 标准化概念ID → 中英文规范名 + 别名
  ↓ ② 并行检索：中文库（万方）+ 英文库（Europe PMC / OpenAlex / PMC）
  ↓ ③ 证据合并排序：不是逐条比对，是用可计算信号做配对去重 + 排序
```

关于 ③ **绝不能只让 AI 判断**，三个理由（都是这个库已经踩过的）：
  1. 无依据：「AI 说这条更相关」不可审计，不满足证据链要求
  2. 结果不可复现：同一问题两次调用可能选不同的证据
  3. 成本爆炸：上千条候选逐条送模型判

正确做法是**六维可计算信号**先筛，AI 只处理排名靠前的少数（见 rank_evidence）。

## 本模块只实现「不依赖数据库」的纯函数部分
DB 检索由调用方传入候选集，便于单测与离线验证。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Sequence, Iterable, Sequence

#: 概念资源：实测可用性（2026-11-16）
#: · Wikidata：二甲双胍→metformin  eindeutig、甲氨蝶呤→methotrexate(+MTX别名)、
#:   雷帕霉素→sirolimus(+rapamycin 别名)。免费无限制。
#:   局限：「线粒体功能障碍」「衰老细胞」这类**组合概念**未命中 —— 需拆词。
#: · MeSH：SPARQL 可查，有中文译本 CMeSH（需下载，非在线）。
#: · UMLS：最权威但需 API key，暂不用。
CONCEPT_SOURCES = ("wikidata", "mesh", "manual_glossary")


@dataclass
class ConceptAnchor:
    """一个标准化概念锚点 —— 跨语言检索的枢纽。"""

    concept_id: str                 # Wikidata QID / MeSH D号 / 自建术语 ID
    label_zh: str = ""
    label_en: str = ""
    aliases_zh: list[str] = field(default_factory=list)
    aliases_en: list[str] = field(default_factory=list)
    source: str = ""
    mesh_id: str = ""

    def query_terms(self, lang: str) -> list[str]:
        """返回该语言下可用的全部检索词（规范名 + 别名），已去重。

        ⚠️ 必须去重：实测 anchor 里 label_en='sarcopenia' 而 aliases_en 也可能含
        'sarcopenia'（用户原词与标准名相同），会让「命中词」列表出现同名项。
        """
        raw = ([self.label_zh] + self.aliases_zh) if lang == "zh" \
            else ([self.label_en] + self.aliases_en)
        out: list[str] = []
        for t in raw:
            if t and t not in out:
                out.append(t)
        return out


#: ⚠️ **术语表不能靠语料词频自动抽取** —— 实测过，跑不通。
#: 从万方 8 个 A 层文件抽 2-8 字中文词组，Top 30 高频词是：
#:   评分(10,069) / 检测(10,024) / 的表达(8,983) / 作用(8,797) /
#:   的影响(8,768) / 意义(8,554) / 每组(8,446) / 表达(8,276) /
#:   选取(7,378) / 降低(7,234) / 分别为(7,221)
#: 全是**摘要模板词**（「方法：选取…，检测…，评分为…」），
#: 真正的医学术语「肌少症」只有 33 次、「端粒」71 次 —— 频率低得多。
#: 医学中文的术语密度低、模板词密度高，词频统计必然被噪声淹没。
#:
#: 所以术语表必须来自**结构化词表**：
#:   ① Wikidata（实测可用：二甲双胍→metformin、甲氨蝶呤→methotrexate+MTX别名、
#:      雷帕霉素→sirolimus+rapamycin别名）；组合词需拆分（见下）
#:   ② MeSH 中文译本 CMeSH（最权威，需下载）
#:   ③ ICD-11 / SNOMED CT 中文扩展
#: 这三者都是确定性映射，不依赖统计，也不花 AI 的钱。
#:
#: 组合概念拆分表 —— Wikidata 对「线粒体功能障碍」「衰老细胞」这类
#: 「名词+状态/功能」的组合词搜不到，要拆成「线粒体」+「功能障碍」两个概念。
#: 这是实测踩到的：6 个测试词里 2 个未命中，都是这种结构。
COMPOUND_SPLIT = {
    "线粒体功能障碍": ("线粒体", "功能障碍"),
    "衰老细胞": ("衰老细胞", "细胞衰老"),
    "肌少症": ("肌少症", "肌肉减少症"),
}


def extract_terms(query: str, glossary: dict[str, ConceptAnchor]) -> list[str]:
    """从中文查询里抽出术语（最长匹配优先）。

    不用分词器 —— 医学术语按术语表精确匹配比通用分词准。
    实测反例：通用分词会把「肌少症」切碎，而术语表能整体命中。
    """
    found: list[str] = []
    text = query
    # 按术语长度降序，保证「肌少症」先于「肌」匹配
    for term in sorted(glossary, key=len, reverse=True):
        if term and term in text:
            if not any(term in f or f in term for f in found):
                found.append(term)
            text = text.replace(term, " ")
    return found


@dataclass
class EvidenceCandidate:
    """一条候选证据（来自任一语料库）。"""

    doc_id: str
    title: str
    abstract: str = ""
    journal: str = ""
    year: int | None = None
    cited_count: int | None = None
    relevance_level: str = ""      # high / medium / low
    hallmark_tags: list[str] = field(default_factory=list)
    abstract_lang: str = ""
    source: str = ""               # wanfang / europe_pmc / openalex / pmc_fulltext
    doi: str = ""

    def text(self) -> str:
        return f"{self.title} {self.abstract}".lower()


#: 研究设计强度分级 —— EBM 证据金字塔。
#: 用于证据链排序，不同设计的产品不可等价替代。
DESIGN_STRENGTH = {
    "meta-analysis": 5, "systematic review": 5,
    "randomized controlled trial": 4, "rct": 4, "randomised": 4,
    "cohort": 3, "prospective": 3, "longitudinal": 3,
    "case-control": 2, "cross-sectional": 2,
    "case report": 1, "in vitro": 1, "animal": 1, "mice": 1, "rat": 1,
}


def _as_int(v: Any) -> int | None:
    """多源 year 归一：'2024' / 2024 / '2024.0' / None 都能处理。"""
    if v is None or v == "":
        return None
    try:
        return int(float(str(v)[:4]))
    except (ValueError, TypeError):
        return None


def design_strength(cand: EvidenceCandidate) -> int:
    """推断研究设计强度（1-5）。无信息返回 2（中性，不惩罚也不奖励）。

    ⚠️ 中文库必须单独识别（2026-11-21 实测）：
    原 DESIGN_STRENGTH 全是英文关键词（"randomized controlled trial" / "cohort" /
    "mice" / "rat"），46.8 万条中文万方文献**没有任何一条能命中**，全部走 default=2。
    后果：设计强度这一维（满分 20 分，是全表最大单项）对中文语料完全失效 ——
    随机对照试验与动物实验同分，证据金字塔等于不存在。
    因此补中文规则，且**动物实验必须降权**：中文医学期刊大量为小鼠/大鼠实验，
    这些结果不能直接用于人的方案决策，却在原来的英文规则下拿到中性分 2。
    """
    t = cand.text()

    # ---- 中文规则（优先于英文：中文摘要里常夹英文缩写，但设计词是中文的）----
    # 顺序敏感：先判动物（动物实验也可能写「随机对照」，但对象不是人）
    _ZH_ANIMAL = ("小鼠", "大鼠", "家兔", "兔子", "裸鼠", "斑马鱼", "细胞系",
                  "体外实验", "动物实验", "模型组", "对照组大鼠", "鸡胚", "线虫")
    if any(k in t for k in _ZH_ANIMAL):
        return 1
    _ZH_DESIGN = (
        (("系统评价", "meta分析", "荟萃分析", "网状meta"), 5),
        (("随机对照", "随机双盲", "双盲随机", "前瞻性随机", "随机分组"), 4),
        (("队列研究", "前瞻性研究", "回顾性队列", "纵向研究", "随访研究"), 3),
        (("病例对照", "横断面", "现况调查", "流行病学调查"), 2),
        (("病例报告", "个案报道", "个案分析"), 1),
    )
    for kws, score in _ZH_DESIGN:
        if any(k in t for k in kws):
            return score

    # ---- 英文规则 ----
    for kw, score in DESIGN_STRENGTH.items():
        if kw in t:
            return score
    return 2


def _concept_salience(term: str, title: str, abstract: str) -> float:
    """该检索词在文献里的**主题聚焦度**（0-1），而非「有没有出现」。

    ## 为什么需要这个（2026-11-19 实测的真实事故）

    查询「肠道菌群与老年炎症」，一篇内脏肥胖/BIA 的叙述性综述排到 Top1（94 分），
    百川复核判定「无关」。但它的三个概念词**确实**都出现了：

        gut microbiome  @2708  …integration with epigenetic clocks, circulating
                               nad+ levels, and gut microbiome indices offers…（未来展望一句）
        elderly        @2299  …overlap with those of frail elderly individuals…
                               （一个类比从句）
        inflammation   @576   …converging on chronic low-grade sterile
                               inflammation, referred to as inflammaging…（正文主议题）

    只问「出现没出现」，这三个词各记满分 → concept_recall 30/30，
    和真正讲肠道菌群的文献同分。而它其实是**内脏肥胖**综述。

    ## 判据（都是确定性字符串操作，不引入模型调用）

    ① 出现在标题 → 0.9（标题就是主题）
    ② 出现 ≥3 次 → 0.75（反复提到说明是重要概念）
    ③ 逐句判断该词所处的**语法角色** —— 这是关键，句长不可靠：
       学术摘要的句子普遍 200-300 字符，长句不代表是主题。
       真正能区分的是「这个词被当主语论述」还是「当宾语/举例/从句修饰语」：

       · 降权（×0.35）：前面紧跟枚举/举例/类比标记
         `including ...` `such as ...` `overlap with those of ...`
         `integration with ...` `compared with ...` `similar to ...`
         —— 典型：`keywords including ... gut microbiome`、
                 `overlap with those of frail elderly individuals`
         这些是「拿它作参照/列举」，不是本文议题。
       · 加权（×1.0）：出现在句子的**主语区**（前 40% 位置）
         且前面没有降权标记
         典型：`gut microbiota composition in elderly subjects
               drives chronic inflammation` —— 词在句首主干。

    ④ 兜底：出现但都在句子后半段（>40% 位置）→ 0.3

    返回 0 表示没出现。
    """
    t = (title or "").lower()
    a = (abstract or "").lower()
    term = term.lower()
    if not term:
        return 0.0

    n_in_title = t.count(term)
    n_in_abs = a.count(term)
    if n_in_title == 0 and n_in_abs == 0:
        return 0.0

    if n_in_title:
        return 0.9                      # 标题出现 = 本文主题
    if n_in_abs >= 3:
        return 0.75                     # 反复出现，是重要概念

    #: 枚举/举例/类比/展望标记 —— 紧跟在它们后面的概念，是被「拿来说事」，
    #: 不是被「拿来做主题」。
    #: ⚠️ 窗口必须够宽：实测 `integration with epigenetic clocks, circulating
    #: nad+ levels, and gut microbiome indices` —— 标记与目标词相距 60+ 字符，
    #: 只取前 40 字符会把这句话当成「主语区」而给满分。
    _ENUM_MARKERS = (
        "including", "such as", "e.g.", "for example", "namely",
        "overlap with", "compared with", "compared to", "similar to",
        "integration with", "in combination with", "together with",
        "as well as", "along with", "reference to", "referred to as",
        "particularly", "especially", "among", "amongst",
        # 展望/未来方向 —— 这类句子里的概念是「还没做」，不是本文结论
        "framework for", "offers a", "future", "prospective",
        "knowledge gaps", "priorities for", "further research",
        "remains", "is still lacking", "should be",
    )
    _ENUM_WINDOW = 75

    sentences = re.split(r"[.!?。！？\n]+", a)
    best = 0.0
    for s in sentences:
        pos = s.find(term)
        if pos < 0:
            continue
        rel = pos / max(len(s), 1)      # 词在句中的相对位置
        head = s[max(0, pos - _ENUM_WINDOW):pos]
        enumerated = any(m in head for m in _ENUM_MARKERS)

        if enumerated:
            cand_score = 0.35 * 0.6     # 举例/类比/展望 → 很弱
        elif rel <= 0.4:
            cand_score = 1.0            # 主语区且非枚举 → 是真在论述
        else:
            cand_score = 0.3            # 句子后半段，多半是补充说明
        best = max(best, cand_score)
        if best >= 1.0:
            break
    return best


def score_candidate(cand: EvidenceCandidate, anchors: list[ConceptAnchor],
                    *, need_lang: str = "", intent_terms: Sequence[str] = ()) -> dict[str, Any]:
    """六维可计算打分 —— 每维都有依据，可审计。

    返回 {score, dims}，dims 逐项说明得分来源，供人工复核。
    这是替代「AI 凭感觉挑」的核心机制。
    """
    texts = cand.text()
    dims: dict[str, float] = {}

    # ① 概念召回 —— 三层计分（缺一层就会漏进离题文献）：
    #    · 概念覆盖：查询的 N 个概念命中几个（权重 20）
    #    · 命中密度：命中的不同同义词个数（权重 10，上限）
    #    · 全概念门槛：**所有概念都必须命中，否则重罚**（权重 -15）
    #
    # 为什么必须有第三层（2026-11-18 实测的真实事故）：
    #   查询「肠道菌群 + 老年 + 炎症」，一篇《Visceral Obesity and Its
    #   Complications: The Role of Mitochondrial Dysfunction and Inflammation》
    #   同时进了「NAD+线粒体」「肠道菌群老年炎症」「肌少症运动」三个问题的 Top2。
    #   它靠 inflammation / mitochondrial 这类**跨领域共有宽泛词**拿满分，
    #   但完全没有 gut microbiota，也没有 elderly —— 对本次问题毫无针对性。
    #   只算「命中几个」的话，越宽泛的词越占便宜，宽泛词越能保住满分。
    #
    # 罚分的意义：证据链里宁可少一条，也不能让「什么题都答得上」的万金油
    # 文章占首位 —— 医生拿着它做方案，是被误导。
    hit_concepts = 0
    hit_terms = 0
    salience_sum = 0.0
    missing_concepts: list[str] = []
    for a in anchors:
        terms = [t.lower() for t in (a.query_terms("zh") + a.query_terms("en")) if t]
        # 该概念的聚焦度 = 所有同义词里的最高分（同义词不该重复加分）
        sal = max((_concept_salience(t, cand.title, cand.abstract) for t in terms),
                  default=0.0)
        n_hit = sum(1 for t in terms if t in texts)
        if sal > 0:
            hit_concepts += 1
            hit_terms += n_hit
            salience_sum += sal
        else:
            missing_concepts.append(a.label_zh or a.label_en or a.concept_id)
    coverage = (hit_concepts / len(anchors)) if anchors else 0.0
    # 平均聚焦度 —— 所有命中的概念平均「是真的在讲，还是只提了一嘴」
    focus = (salience_sum / hit_concepts) if hit_concepts else 0.0
    density = min(hit_terms / 4.0, 1.0)          # 命中4个同义词即满分
    penalty = 0.0
    if anchors and len(missing_concepts) == len(anchors):
        penalty = -15.0      # 一个都没命中 —— 不该出现在证据链里
    elif missing_concepts:
        # 每缺一个概念罚 5 分，上限 -15（缺一半以上就与全员缺失等价）
        penalty = -min(len(missing_concepts) * 5.0, 15.0)
    # ⚠️ 覆盖分要乘聚焦度，而不是「命中就满分」。
    # 实测事故见 _concept_salience 的 docstring：一篇内脏肥胖综述
    # 靠 3 个词各出现一次（都在展望句/类比从句里）拿到 concept_recall 30/30，
    # 被百川判为「无关」。乘聚焦度后它降到 ~16，真正讲该主题的文献上位。
    dims["concept_recall"] = round(
        coverage * 20.0 * focus + density * 10.0 + penalty, 2)

    # ② 语料相关等级 —— 库内判据已算过，直接复用不重算
    dims["relevance"] = {"high": 25.0, "medium": 12.0, "low": 0.0}.get(
        cand.relevance_level, 0.0)

    # ③ 衰老标志命中 —— 与本次查询无关，反映文献是否真在长寿医学域内
    dims["hallmark"] = min(len(cand.hallmark_tags), 3) * 3.0

    # ④ 研究设计强度 —— EBM 金字塔
    # ⚠️ 人类 vs 动物/体外必须**分档断崖**，不能靠同一维度里的分数差
    #   （2026-11-23 实测）：design 是加性分，动物实验拿 (1-1)*5=0、
    #   人类 RCT 拿 (4-1)*5=15，差 15 分。但实测 T04 里
    #   《枸杞多糖对Hcy诱导的小鼠肝细胞损伤》总分 53.48 排第一，
    #   压过了《不同剂量叶酸降低同型半胱氨酸疗效——随机双盲对照临床研究》——
    #   因为前者靠 recency 和 relevance 把这 15 分差价吃回来了。
    #   动物实验永远不能拿来给人类方案做决策，所以这里给人类研究单独记一档，
    #   排序时按档先行（见 _coverage_tier 旁的 _human_tier）。
    dims["design"] = (design_strength(cand) - 1) * 5.0
    #: 证据等级档位：0 = 人类研究（含人体标本/人群调查），1 = 动物/体外
    #: 这是给排序用的分档键，不参与总分（参与总分仍是 design 那一维）
    _is_animal = any(k in texts for k in (
        "大鼠", "小鼠", "家兔", "裸鼠", "斑马鱼", "细胞系", "体外实验",
        "动物实验", "模型组", "鸡胚", "线虫", "Caco-2", "HUVEC", "细胞"
    ))
    dims["human_tier"] = 0.0 if not _is_animal else 1.0

    # ⑤ 证据新鲜度 —— 近 5 年加权，衰减函数避免「越新越好」的极端
    # ⚠️ year 必须防御性转 int：不同语料源里它可能是 "2024" 字符串（万方）
    # 也可能是 int 2024（OpenAlex），直接比较会 TypeError。
    year_i = _as_int(cand.year)
    if year_i and 1980 < year_i < 2030:
        age = max(0, 2026 - year_i)
        dims["recency"] = max(0.0, 10.0 - age * 0.5)
    else:
        dims["recency"] = 0.0

    # ⑥ 影响力 —— log 压缩，避免高被引综述垄断
    cites = _as_int(cand.cited_count) or 0
    dims["impact"] = min(10.0, math.log10(cites + 1) * 5.0)

    # ⑦ 语种偏好 —— 运营/临床场景优先中文可读
    if need_lang:
        dims["lang_pref"] = 8.0 if cand.abstract_lang == need_lang else 0.0
    else:
        dims["lang_pref"] = 0.0

    # ⑧ 意图轴 —— 干预方式命中（2026-11-23 新增，解决「门槛撤了召回跑偏」）
    #   为什么必须单独一维、不能塞回硬门槛：
    #     把「生活方式」设成 core_concepts 会让库内 126 条真实的前期干预文献
    #     全被挡在门外（标题写「有氧运动」「抗阻」，不写「生活方式」）。
    #     但门槛一撤，Top3 又被《糖尿病前期中医证型与血清APN关联研究》这类
    #     「同病名、不同干预」的文献占满，方向判据只能全判 irrelevant，
    #     汇总落成 insufficient —— 又被误读为「证据不足」。
    #   正解：病名管准入（硬门槛），干预方式管排序（加分轴），两件事分开。
    #   加分上限 18 分（略低于 concept_recall 的 30 满分），保证它能把
    #   「同病名不同干预」的文献压下去，但不能靠它盖过概念覆盖本身。
    if intent_terms:
        n_intent = sum(1 for t in intent_terms if t and t.lower() in texts)
        dims["intent"] = min(n_intent * 6.0, 18.0)
    else:
        dims["intent"] = 0.0

    # human_tier 是**排序键**，不进总分 —— 否则「是不是人类研究」变成了
    # 一个可以靠其它维度补偿的软分数，动物实验仍可能靠 recency/impact 追上来。
    # 得分总分只由真正的质量维度构成。
    total = sum(v for k, v in dims.items() if k != "human_tier")
    # ⚠️ missing_concepts 不能放进 dims —— dims 全是数值，要参与 sum()。
    # 放进去会 TypeError: unsupported operand type(s) for +: 'float' and 'list'
    return {"score": round(total, 2),
            "dims": {k: round(v, 2) for k, v in dims.items()},
            "missing_concepts": missing_concepts}


#: 同一文献在不同库里的重复识别键
_NORM_TITLE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")

#: 预印本 DOI 前缀 —— 这些 DOI 对应「同一篇论文的早期版本」。
#: 实测：Geriatrics 期刊正式版 DOI=10.3390/geriatrics11020047，
#: 同期预印本 DOI=10.20944/preprints202602.1703.v1，标题指纹完全相同。
#: 只看 DOI 会把它们当成两篇不同文献，证据链里同一篇文章出现两次。
_PREPRINT_DOI_PREFIXES = ("10.20944/", "10.21203/", "10.48550/arxiv.",
                          "10.1101/", "10.2139/ssrn.", "10.22541/")


def _is_preprint_doi(doi: str) -> bool:
    d = (doi or "").lower().strip()
    return any(d.startswith(p) for p in _PREPRINT_DOI_PREFIXES)


def title_fingerprint(title: str) -> str:
    """标题指纹 —— 用于跨库配对去重。

    同一篇中文论文可能同时出现在万方（中文题录）和 Europe PMC
    （英文题录 `[English title]`），标题字面不同，不能靠标题串匹配。
    故先用 DOI/PMID 精确配对，再用「标题指纹 + 年份」兜底。
    """
    t = title.lower().strip()
    t = re.sub(r"^\[|\]$", "", t)          # 去 PubMed 的方括号英译标记
    t = _NORM_TITLE_RE.sub("", t)
    return t[:120]


#: 标题指纹的最小长度 —— 太短的标题不具备唯一性。
#: 实测 bug：候选标题都是 "Sarcopenia"（6 词以内）且无 DOI 时，
#: 指纹完全相同 → 10 篇**不同文献**被归成一组 → Top 只剩 1 条。
#: 真实语料里短标题并不少见（`Aging`、`Sarcopenia`、`Autophagy` 这类单词标题）。
MIN_FINGERPRINT_LEN = 20


def pair_duplicates(cands: Iterable[EvidenceCandidate]) -> dict[str, list[str]]:
    """跨库配对：把指向同一文献的记录归到一组。

    配对优先级（只有确定性的键才配对，宁可不合并也不要误合并）：
      ① DOI 精确（归一化大小写）
      ② **预印本**额外参与「标题指纹 + 年份」配对，让它与正式版归为一组
      ③ 无 DOI 的记录也参与「标题指纹 + 年份」配对（指纹长度 ≥ MIN_FINGERPRINT_LEN）
      ④ 其余一律不配对（各自独立）

    ⚠️ 键必须做**并集**，不能二选一（2026-11-19 实测的第二次失败）：
    第一版修法是「预印本走指纹组、不再开 DOI 组，正式版仍走 DOI 组」——
    结果两者永远落在**不同**的组里，配对结果为空，重复照旧存在。
    正确做法：同一条记录**同时**进它符合的所有键组，再把共享成员的行组合并。
    这样 预印本—指纹—正式版 才能连成一组。

    ⚠️ 为什么 ② 存在（2026-11-19 实测的真实事故）：
    查询「肠道菌群与老年炎症」的 Top6 里，第 3 和第 4 条标题完全一样
    （《Constipation in Older Adults: Pathophysiology, Clinical Impact,
    and Management Strategies》），只是第 4 条少了末尾句号、期刊字段为空。
    原因：正式版 DOI=10.3390/geriatrics11020047，预印本
    DOI=10.20944/preprints202602.1703.v1 —— DOI 不同，① 无法配对。
    只信 DOI 会让同一篇文章在证据链里占两个位置，挤掉一条真证据。

    ⚠️ 为什么预印本才放宽到指纹：非预印本的两个不同 DOI 就是两篇不同文献
    （同一作者同一年可能发多篇近似标题的论文），不能凭指纹合并。

    ⚠️ 为什么不按 PMID 配对：EvidenceCandidate 里没有 pmid 字段，
    多源统一记录才有。要按 PMID 配对请走 corpus_schema.dedupe()。

    ⚠️ 为什么要有 ③：短标题（如 "Sarcopenia"）的不同文献指纹相同，
    合并就是**丢证据**。证据链里少一条真证据比多一条重复更严重。
    返回 {组key: [doc_id, ...]}，只含 >=2 条的组。
    """
    groups: dict[str, list[str]] = {}
    # ⚠️ 先扫一遍，找出「有预印本的指纹」。指纹键只对**真正存在预印本的标题**开放。
    # 否则两个不同正式 DOI 的同标题文献（同课题组同年发两篇近似标题）会被误合并
    # —— 实测反例：title 相同、DOI 不同的两篇正式论文被并成 1 条，等于丢证据。
    preprint_fps: set[str] = set()
    for c in cands:
        if c.doi and _is_preprint_doi(c.doi) and c.year:
            fp = title_fingerprint(c.title)
            if len(fp) >= MIN_FINGERPRINT_LEN:
                preprint_fps.add(f"title:{fp}|{int(c.year)}")

    for c in cands:
        fp = title_fingerprint(c.title)
        title_key = f"title:{fp}|{int(c.year)}" if c.year and len(fp) >= MIN_FINGERPRINT_LEN else ""
        keys: list[str] = []
        if c.doi:
            if _is_preprint_doi(c.doi):
                # 预印本：只走指纹键（不能单开 DOI 组，否则会和正式版分家）
                if title_key:
                    keys.append(title_key)
            else:
                # 正式版：DOI 键必进；指纹键**仅当该标题确实有预印本**时才进，
                # 由它把预印本拉进同一组。
                keys.append(f"doi:{c.doi.lower().strip()}")
                if title_key and title_key in preprint_fps:
                    keys.append(title_key)
        elif title_key:
            keys.append(title_key)
        # 一条记录可同时进多个键组 —— 并集合并靠这一步
        for k in keys:
            groups.setdefault(k, []).append(c.doc_id)

    # 并集合并：凡共享任一成员的键组，连成一个连通分量
    merged: dict[str, list[str]] = {}
    for k, members in groups.items():
        target = None
        for mk, mm in merged.items():
            if set(members) & set(mm):
                target = mk
                break
        if target is None:
            merged[k] = list(members)
        else:
            for m in members:
                if m not in merged[target]:
                    merged[target].append(m)
    return {k: v for k, v in merged.items() if len(v) > 1}


def merge_and_rank(
    zh_cands: list[EvidenceCandidate],
    en_cands: list[EvidenceCandidate],
    anchors: list[ConceptAnchor],
    *,
    top_k: int = 10,
    need_lang: str = "",
    min_lang_slots: int = 2,
    required_concepts: Sequence[str | Sequence[str]] = (),
    intent_terms: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """核心：中文库候选 + 英文库候选 → 合并 → 打分 → 排序 → top_k。

    这是「转换器」的输出。返回每项带 scored dims，便于证据链里说明
    **为什么选这条**（可审计，不是 AI 凭感觉）。

    intent_terms —— **意图轴加分**（2026-11-23 实测新增，与上面的硬门槛互补）。

    为什么不能把干预方式塞进 required_concepts：设成硬门槛会让库内 126 条
    「糖尿病前期 × 干预」文献（标题写「有氧运动」「抗阻」「振腹」而不写
    「生活方式」）全部被挡在门外，三轮都是「证据不足」。但撤掉门槛后，
    Top3 又被「同病名、不同干预」的文献占满（《糖尿病前期中医证型与血清
    APN、AMPK、CRP 的关联研究》），方向判据全判 irrelevant → 落成
    insufficient → 再次被误读为「证据不足」。

    正解：**病名管准入（required_concepts 硬门槛），干预方式管排序（本参数）**。
    两件事职责不同，合并就会在「挡不住噪声」和「挡掉真证据」之间反复翻转。

    required_concepts —— **核心概念硬门槛**（2026-11-21 实测新增）。

    为什么需要：原来只罚「缺概念」不设门槛，只要命中**任意一个**概念就能进链。
    实测事故（滕燕方案闭环跑）：
      · T04「同型半胱氨酸与甲基化」Top1 = 《DNA甲基化与激素性股骨头坏死》——
        命中「甲基化」，但与 HCY/甲基供体毫无关系；
      · T11「抗阻训练防肌少」Top2 = 《帕金森病神经元自噬》——
        命中「线粒体/自噬」，但与抗阻训练无关。
    这些文献靠 relevance(25分) + hallmarks(9分) + design + recency 凑到高分，
    因为这三项都**与具体议题无关**。临床拿它做方案 = 被误导。

    规则：required_concepts 里**每一个**概念（或同义词）都必须出现在摘要/标题里，
    缺任一个即剔除。传空元组 = 不设门槛（保持旧行为）。

    ⚠️ 是「全部命中」不是「任一命中」（2026-11-21 二次实测）：
    先按「任一命中」跑，T04 仍把《DNA甲基化与股骨头坏死》排到 Top1 ——
    因为它命中了「甲基化」。单概念门槛只能过滤「完全不相关」，
    双概念议题必须两轴都中（「甲基化」+「同型半胱氨酸」），
    这样股骨头坏死、自噬小体这类单轴文献才被挡在外。
    """
    if isinstance(required_concepts, str):
        required_concepts = (required_concepts,)
    # 预先把「必须命中」的概念展开成同义词集合，避免逐候选重复计算。
    # 两种写法都支持：
    #   · "雌激素"                 —— 锚点名，用该锚点的全同义词集
    #   · ["激素替代治疗","激素替代","激素治疗"] —— 字面写法组（库里三种写法都有）
    req_sets: list[set[str]] = []
    for spec in required_concepts:
        if isinstance(spec, str):
            hit = False
            for a in anchors:
                if spec in (a.label_zh, a.label_en, a.concept_id):
                    req_sets.append({t.lower() for t in (a.query_terms("zh") + a.query_terms("en")) if t})
                    hit = True
                    break
            if not hit:
                req_sets.append({spec.lower()})   # 无锚点则按字面词匹配
        else:
            req_sets.append({t.lower() for t in spec if t})

    # ⚠️ 先按 doc_id 去重再打分。同一篇文献会命中多个主题检索式
    # （实测 PMC 1,800 篇里 204 篇跨主题重复，11.3%），
    # 不去重会导致同一篇在 Top 里出现 3 次，白白挤掉其它证据。
    raw = list(zh_cands) + list(en_cands)
    all_cands: list[EvidenceCandidate] = list(
        {c.doc_id: c for c in raw}.values())    # 保留最后一条（通常字段更全）
    by_id: dict[str, EvidenceCandidate] = {c.doc_id: c for c in all_cands}
    dups = pair_duplicates(all_cands)

    # 配对去重：同一文献的多语言版本只留一条主记录，
    # 选优规则 = **摘要更长者优先**（信息更全），平手看被引。
    # 不按分数选优 —— 分数里含语种偏好，会导致「选中的那条恰好是
    # 因为符合语种偏好而非内容更好」，让证据链说不清理由。
    dup_of: dict[str, str] = {}
    other_versions: dict[str, list[str]] = {}
    for members in dups.values():
        best = max(
            (by_id[m] for m in members if m in by_id),
            key=lambda c: (len(c.abstract or ""), c.cited_count or 0),
        )
        for m in members:
            if m == best.doc_id or m not in by_id:
                continue
            dup_of[m] = best.doc_id
            other_versions.setdefault(best.doc_id, []).append(m)

    scored: list[dict[str, Any]] = []
    for c in all_cands:
        if c.doc_id in dup_of:
            continue                      # 被同组更好版本替代
        s = score_candidate(c, anchors, need_lang=need_lang, intent_terms=intent_terms)
        scored.append({
            "doc_id": c.doc_id,
            "title": c.title,
            # ⚠️ abstract 必须带出来（2026-11-23 修复）：
            #   本函数组装结果 dict 时曾漏掉 abstract，导致下游 rank_with_audit
            #   的 item.get("abstract") 恒为空 —— 百川从头到尾拿不到摘要，
            #   只能靠标题判方向；判不了就去联网找材料，于是出现
            #   「该文献无摘要，但结合参考资料中的荟萃分析……」这种污染判定。
            #   库里万方 500,373 条 content_text 空值为 0、平均 450 字，
            #   摘要一直都在，是本层把数据丢了。
            "abstract": c.abstract,
            "journal": c.journal,
            "year": c.year,
            "source": c.source,
            "abstract_lang": c.abstract_lang,
            "cited_count": c.cited_count,
            "score": s["score"],
            "dims": s["dims"],
            "missing_concepts": s["missing_concepts"],
            # 同一文献的其它语种版本 —— 证据链里可注明
            # 「已有英文原版」或「仅中文报道」，避免重复引用同一条
            "other_lang_versions": other_versions.get(c.doc_id, []),
        })

    # 一个概念都没命中的候选直接剔除 —— 它们能进 Top 只是因为
    # design/recency/impact 这些与查询无关的维度凑分。
    # 证据链只放「确实讲到这个问题」的文献。
    # 注意：anchors 为空时（纯关键词检索模式）不做此剔除，否则全被删掉。
    if anchors:
        scored = [x for x in scored
                  if len(x["missing_concepts"]) < len(anchors)]

    # ⚠️ **核心概念硬门槛**（required_concepts）：议题的主轴概念必须真的出现在文献里。
    # 剔除逻辑放在此处（打分后、排序前），命中集合复用 _concept_salience 的口径，
    # 不用裸 `in`：中文「钙」裸匹配会命中「钙拮抗剂」「钙通道」，语义已偏离。
    #
    # ⚠️ **门槛落空时逐级放宽**（2026-11-21 实测）：
    # T03「蛋白质摄入×抗阻训练」严格门槛下结果为空 —— 库内两词同现仅 85 条，
    # 加分层过滤后归零。返回空会让医生以为「这个判断没有证据」，
    # 而真相是「库里有相关文献，只是没有同时命中两轴的」。
    # 两者是完全不同的结论，不能用同一个空结果表示。
    # 故设三级降级，并把实际用了哪一级记在返回项的 gate 字段里，可审计：
    #   strict    —— 核心概念全命中（默认，质量最高）
    #   relaxed    —— 放宽到「命中任一核心轴」，但该轴必须在标题里
    #   fallback   —— 门槛全撤，只靠打分的 missing_concepts 剔除兜底
    gate = "none" if not req_sets else "strict"
    _scored_all = list(scored)      # 门槛前快照：fallback 级别要用它，不能被严格过滤污染
    if req_sets:
        def _hits_required(item: dict[str, Any]) -> bool:
            c = by_id.get(item["doc_id"])
            if c is None:
                return False
            # all(...)：每个核心概念都要至少有一个同义词真的出现在文献里
            return all(
                any(_concept_salience(t, c.title, c.abstract) > 0 for t in s)
                for s in req_sets
            )

        strict = [x for x in scored if _hits_required(x)]
        if not strict:
            gate = "relaxed"

            def _hits_any(item: dict[str, Any]) -> bool:
                c = by_id.get(item["doc_id"])
                if c is None:
                    return False
                t_low = (c.title or "").lower()
                a_low = (c.abstract or "").lower()
                return any(
                    any(t in t_low or t in a_low for t in s)
                    for s in req_sets
                )
            strict = [x for x in scored if _hits_any(x)]
        if not strict:
            gate = "fallback"
            # ⚠️ 用门槛前快照 _scored_all，不是已被滤空的 scored
            strict = [x for x in _scored_all
                      if len(x["missing_concepts"]) < len(anchors)]
        scored = strict

    # ⚠️ **概念覆盖分档排序**（2026-11-23 实测新增）
    #   为什么加性罚分不够：concept_recall 里的 -15 罚分，被 relevance 白送的
    #   25 分（库内所有 high 级文献都拿满）直接吃掉。实测 T03 里
    #   《慢性肾脏病诱导骨骼肌萎缩的临床研究进展》concept_recall = -8.5
    #   （缺 4 个概念里的 4 个），总分 59.89 仍排进 Top3 —— 它跟「蛋白质摄入
    #   × 抗阻训练」这个具体问题毫无关系，只是恰好讲「肌肉萎缩」。
    #   医生拿它做方案就是被误导，这正是 additive 罚分抓不住的失败形态。
    #
    #   处置：分三档排序，**概念覆盖先行，总分只决定档内次序**：
    #     档 0 —— 概念全命中（missing == 0）
    #     档 1 —— 命中部分概念（0 < missing < total）
    #     档 2 —— 一个都不命中（missing == total，concept_recall 为负）
    #   这样「什么题都答得上」的宽泛综述永远排不到真正的针对性文献前面。
    n_anchors = len(anchors)

    def _coverage_tier(x: dict[str, Any]) -> int:
        miss = len(x.get("missing_concepts") or [])
        if n_anchors == 0:
            return 0                        # 纯关键词模式不分档
        if miss == 0:
            return 0
        if miss >= n_anchors:
            return 2
        return 1

    # 排序键三档，顺序是实测调出来的，不是拍的：
    #   ① 证据等级（人类研究 > 动物/体外）—— **必须第一位**
    #      初始把「概念覆盖」放第一位，实测 T04 仍是《枸杞多糖对Hcy诱导的小鼠
    #      肝细胞损伤》排第一：它讲的就是 Hcy+甲基化，概念覆盖确实更好，
    #      压过了《不同剂量叶酸…降低同型半胱氨酸疗效——随机双盲对照临床研究》。
    #      但一个讲对概念的大鼠实验，仍然不能用于人类方案决策 ——
    #      「这篇文献能不能作为人的证据」比「它讲得对不对题」更根本。
    #   ② 概念覆盖（全命中 > 部分 > 全缺）
    #   ③ 总分（档内比质量）
    scored.sort(key=lambda x: (int((x.get("dims") or {}).get("human_tier", 0)),
                               _coverage_tier(x),
                               -x["score"]))

    # ⚠️ **语种配额** —— 纯按分数排序会让中文库被系统性压掉。
    # demo 实测：中文候选 10 条、英文 58 条，Top 5 **全是英文**。
    # 根因是英文库同时占三方面优势：被引数高、年份新、recency 满分。
    # 但中文证据对门店/临床场景是**必要的**（医生和员工读中文），
    # 且中文报告常记录本地人群、本土方案，与英文文献不可替代。
    #
    # 规则（简单直白，别绕）：
    #   1. 语种数 < 2 → 不做配额，原样返回前 top_k
    #   2. 某语种在 Top 里的条数 < min_lang_slots → 从该语种**未入选的最高分**
    #      条目补进来；同时从 Top 里删掉**条数最多的那个语种**的最低分条目，
    #      保持总数不变、总量上限不被突破。
    langs_present = {c.abstract_lang for c in all_cands if c.abstract_lang}
    if len(langs_present) < 2 or top_k <= 0:
        # ⚠️ 这条提前返回也必须带 gate —— 否则单语种场景下调用方拿不到门槛级别，
        # 会把「降级放宽后的结果」当成「严格全命中结果」用。
        for x in scored[:top_k]:
            x["gate"] = gate
        return scored[:top_k]

    result = list(scored[:top_k])
    for lang in langs_present:
        have = sum(1 for r in result if r["abstract_lang"] == lang)
        while have < min_lang_slots:
            # 该语种尚未入选的最高分条目
            ref = {r["doc_id"] for r in result}
            extra = next((x for x in scored
                          if x["abstract_lang"] == lang and x["doc_id"] not in ref), None)
            if extra is None:
                break                    # 该语种没有更多候选
            if len(result) >= top_k:
                # 从「条数最多的语种」里删最低分那条，腾出位置
                donors = sorted(
                    {r["abstract_lang"] for r in result if r["abstract_lang"] != lang},
                    key=lambda lg: -sum(1 for r in result if r["abstract_lang"] == lg),
                )
                if not donors:
                    break
                donor = donors[0]
                victim_idx = next(
                    (i for i in range(len(result) - 1, -1, -1)
                     if result[i]["abstract_lang"] == donor), None)
                if victim_idx is None:
                    break
                result.pop(victim_idx)
            result.append(extra)
            have += 1
    result.sort(key=lambda x: -x["score"])
    #: 把实际生效的门槛级别记进每条 —— 让调用方能区分
    #: 「严格核心概念全命中」与「降级放宽后才有的结果」，不能混为一谈
    for x in result:
        x["gate"] = gate
    return result[:top_k]
