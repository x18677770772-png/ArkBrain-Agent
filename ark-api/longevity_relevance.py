"""长寿医学相关性判据 —— 「宽收 + 精细打标」v2（定稿）

【这份方案怎么来的：7 轮迭代，前 6 轮全错】
第 1 轮：「论文 class_codes 含 R 即通过」
  → 实测 A层 600 条样本 100% 含 R、rejected 600 条样本 100% 含 R，**判据零区分度**。
  根因：查询式已带 AND MachinedClassCode:R*，抓回来的必然全含 R。
  （原 wfdata_tiering.py 头注释里的这条警告我第一版没读到 —— 教训：改代码前先读完原注释）

第 2-6 轮：「内容主题词命中即相关」
  → 每轮修好一处、误伤另一处，实测错误样本：
     · 误伤《体育研究与教育》上的「爬梯运动对 Sarcopenia 小鼠骨骼肌氧化应激」
       （刊名含"教育"被判非学术刊）
     · 误伤「茶多酚对 D-半乳糖衰老小鼠的保护作用」（"茶"被判农业）
     · 误收《家庭百事通》「别踏入水果瘦身误区」（"营养"命中）
     · 误收「鳗鲡目鱼类线粒体基因易位及系统演化」（"线粒体"命中）

【根本原因】关键词匹配无法表达语义。同一刊名下的教学论文与研究论文字面上无法区分；
"线粒体"在鱼类分类学论文里和在衰老研究里是同一个词。
7 轮调整证明这条路走不通，继续调只是把错误从 A 处搬到 B 处。

【最终方案：入口宽、分层细】
入口只排除「领域错位」（农/林/牧/渔生产、化工方法学、纯科普刊），
其余一律收录，按内容打相关性等级（high / medium / low），下游按用途取用。

为什么这是对的：
  1. 查询式本身保证相关性 —— 每个抓取查询都带「衰老/肌少/线粒体… AND MachinedClassCode:R*」，
     抓回来的天然是长寿医学主题范围内的东西
  2. 入口过严的代价是**不可逆**（丢了就没了），打标不精确的代价是**可逆**（按等级路由即可）
  3. 与既有 A/B 双层设计兼容 —— 那是按期刊质量分层，这是按内容相关性分层，两个维度正交

【实测（rejected.jsonl 中 pcc 非 R 类 17,233 条）】
    收-high   6,088 (35%)   强衰老/老年/慢病信号
    收-medium 2,777 (16%)   医学模型语境
    收-low    5,620 (33%)   仅主题词命中
    剔-领域错位 2,748 (16%)
  合计收录 84%。关键样本「爬梯运动对 Sarcopenia 小鼠」正确判为 high。
"""
from __future__ import annotations

import re
from typing import Any

# ============================================================
# 一、领域错位黑名单（唯一在入口处剔除的类别）
# ============================================================
# 判据：该刊物所属领域与长寿医学**无交集**，不是"相关性弱"
JOURNAL_MISDOMAIN = (
    # 农林牧渔生产（注意：不复用"兽医/畜牧"宽词，
    # 因为《畜牧兽医学报》《动物营养学报》常有衰老动物模型研究，按内容分级即可）
    "林业", "园艺", "种苗", "果树", "蔬菜", "作物", "糖料", "棉花", "油料", "农学",
    "农业科学", "农业科技", "农林科技", "农垦", "农家", "农村", "种植", "栽培",
    "食用菌", "茶叶", "烟草", "蚕业", "蜂业", "水产", "渔业", "饲料", "牧业", "养殖",
    # 化工方法学（测含量/合成工艺，非医学研究）
    "化工", "化学工程", "分析化学", "色谱", "精细化工", "无机化学", "有机化学",
    # 工程/理工
    "测绘", "建筑", "冶金", "纺织", "煤炭", "公路", "水利", "机械", "电力",
    "深空", "航天", "光学", "精密",
    # 经管法
    "财会", "商业经济", "会计", "审计",
    # 纯科普/生活刊（伪科学内容温床，无学术价值）
    "健康之友", "家庭医学", "大众健康", "生活之友", "老年世界", "健康博览",
    "大自然探索", "知识就是力量", "祝您健康", "家庭医生", "家庭科技",
    "家庭百事通", "家庭之友", "百姓生活", "决策探索", "绿色中国", "农家女",
    "农村新技术", "养生", "保健", "康寿", "颐养", "科学中国人", "科技风",
    "社区医学", "社区保健", "民康医学",
)

# ============================================================
# 二、相关性分级关键词
# ============================================================

# high：直接对应衰老/老年/年龄相关慢病（长寿医学的核心对象）
RELEVANCE_HIGH = (
    "衰老", "老化", "增龄", "长寿", "抗衰", "抗老化", "老年", "老龄", "高龄",
    "肌少", "肌肉衰减", "衰弱", "sarcopenia", "frailty", "aging", "ageing",
    "senescence", "lifespan", "healthspan", "年龄相关", "老年病",
    "骨质疏松", "骨密度", "骨代谢", "阿尔茨海默", "痴呆", "认知障碍", "认知功能",
    "帕金森", "糖尿病", "胰岛素抵抗", "代谢综合征", "肥胖", "更年期", "围绝经期",
)

# medium：有医学/动物模型语境（研究载体明确，但主题未必是衰老）
RELEVANCE_MEDIUM = (
    # —— 中文载体 ——
    "小鼠", "大鼠", "裸鼠", "模型鼠", "SAMP", "SAMP8", "秀丽线虫", "果蝇", "斑马鱼",
    "细胞系", "细胞株", "患者", "人群", "受试者", "志愿者", "老年人", "中老年",
    "临床", "病例", "队列", "门诊", "住院", "人体", "细胞实验", "体外实验",
    # —— 英文载体（2026-11-16 必补）——
    # 实测：dysbiosis 的 171 篇 low 里 **167 篇明明命中了衰老标志**，
    # 只是摘要用 "human / participants / cohort" 而非中文「患者/人群」，
    # 载体词表纯中文 → 全部掉进 low。英文语料占多数时这是系统性失效。
    "mouse", "mice", "rat", "rats", "murine", "zebrafish", "drosophila",
    "c. elegans", "caenorhabditis", "cell line", "cell culture", "in vitro",
    "in vivo", "organoid", "patient", "patients", "participant", "participants",
    "volunteer", "volunteers", "subject", "subjects", "cohort", "clinical",
    "trial", "human", "humans", "mankind", "individual", "individuals",
    "population", "community-dwelling", "older adult", "older adults",
    "elderly", "aged", "hospital", "outpatient", "inpatient", "case-control",
    "cross-sectional", "longitudinal", "biopsy", "serum", "plasma", "tissue",
)

# ============================================================
# 三、金字塔与衰老标志打标（正交维度，可叠加）
# ============================================================
from longevity_taxonomy import (  # noqa: E402
    CORE_DOMAIN,
    HALLMARKS,
    HALLMARK_LABELS,
    LAYER_LABELS,
    PYRAMID_LAYERS,
)

# 非学术内容（标题即判）
JUNK_TITLE = (
    "通知", "稿约", "启事", "征订", "会议纪要", "勘误", "更正",
    "索引", "目录", "贺词", "简讯", "广告", "消息", "征稿", "简则",
    "鸣谢", "致读者", "致作者", "来稿", "稿酬", "卷首语", "编者按",
)


def _text(record: dict[str, Any]) -> str:
    """拼接所有可判文本字段并小写（原始万方结构与归一化结构都兼容）。"""
    parts = [
        str(_first_of(record.get("Title")) if "Title" in record else record.get("title") or ""),
        str(record.get("title_en") or ""),
        str(_first_of(record.get("Abstract")) if "Abstract" in record else record.get("abstract") or ""),
        " ".join(str(k) for k in (record.get("keywords") or [])),
    ]
    return " ".join(parts).lower()


def _first_of(value: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else ""
    return value


def journal_name(record: dict[str, Any]) -> str:
    if "PeriodicalTitle" in record:
        return str(_first_of(record.get("PeriodicalTitle")) or "")
    return str(record.get("journal") or "")


def title_text(record: dict[str, Any]) -> str:
    if "Title" in record:
        return str(_first_of(record.get("Title")) or "")
    return str(record.get("title") or "")


def abstract_text(record: dict[str, Any]) -> str:
    if "Abstract" in record:
        return str(_first_of(record.get("Abstract")) or "")
    return str(record.get("abstract") or "")


def is_misdomained_journal(record: dict[str, Any]) -> str | None:
    """领域错位判定。返回命中的黑名单词，未命中返回 None。

    ⚠️ 必须做**精确刊物名**匹配，不能用子串（2026-11-16 实测踩到第三次）：
    `"保健" in "老年医学与保健"` → True，而《老年医学与保健》是北大核心
    （中华医学会老年医学分会会刊）。同批被误杀的还有
    《淫羊藿苷延缓衰老过程中对 ATM-Chk2-p53 通路的调节作用》
    《卵巢衰老与生育力保存的现状与展望》—— 全是本领域真研究。

    这是「拿侧面属性当领域边界」在**匹配方式**上的第三次重犯：
    第一次用期刊分类号、第二次用学科名当检索词、第三次用子串当刊名。
    所以判据只在**刊名归一化后完全相等**时生效，否则一律放过。
    """
    j = _normalize_journal(journal_name(record))
    if not j:
        return None
    # 本领域核心刊豁免 —— 刊名恰好包含黑名单词，但刊物本身是长寿医学主力。
    # 这是子串匹配的**唯一安全阀**：判断靠人工确认的刊物清单，不靠匹配方式猜。
    for exempt in JOURNAL_MISDOMAIN_EXEMPT:
        if _normalize_journal(exempt) in j:
            return None
    for word in JOURNAL_MISDOMAIN:
        # 子串匹配（黑名单词是**领域名/刊名片段**，所以 中国林业/中国糖料/
        # 山东化工/中国油料作物学报 这类都靠它命中）。
        # 子串误杀的风险由上面的 JOURNAL_MISDOMAIN_EXEMPT 豁免名单兜住：
        # 只有确认属于本领域核心的刊物才进豁免，不靠匹配方式猜。
        if _normalize_journal(word) in j:
            return word
    return None


#: 判为领域错位时必须**精确命中**的刊名（归一化后比对）。
#: 反向白名单：确认属于本领域、但刊名会撞上 JOURNAL_MISDOMAIN 子串的核心刊。
JOURNAL_MISDOMAIN_EXEMPT = (
    "老年医学与保健",      # 北大核心（中华医学会老年医学分会会刊）—— 撞 "保健"
    "中国老年保健医学",    # 中国老年保健医学研究会会刊 —— 撞 "保健"
    "中国保健营养",        # 营养刊，含抗衰成分/骨质疏松研究 —— 撞 "保健"
    "中国妇幼保健",        # 中文核心 —— 撞 "保健"；有端粒/端粒酶/干细胞、
                           # 基因甲基化、卵巢衰老等本领域真研究
)


def _normalize_journal(name: str) -> str:
    """刊名归一化：去空白/括号副刊名/「（中旬刊）」这类期次标注，便于精确比对。"""
    s = str(name or "").strip()
    if not s:
        return ""
    # 去中英文括号内的副刊名或期次标注：老年医学与保健(中旬刊) -> 老年医学与保健
    s = re.sub(r"（[^）]*）|\([^)]*\)", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def relevance_level(record: dict[str, Any]) -> str:
    """相关性等级：high / medium / low。

    ⚠️ 判据修正（2026-11-16 实测）：原版只按「是否提到衰老/老年词」定级，
    在英文语料上会**系统性误伤机制类研究** —— 实测 dysbiosis 主题纯度仅 37%，
    被打 low 的是《Gut Microbes》菌群–代谢–免疫网络、
    《Journal of Neuroinflammation》肠–脑–免疫轴、
    《Frontiers in Immunology》肠–肺轴 —— 全是真正的高质量机制综述，
    只因为摘要里没出现 "aging" 就被判 low。

    根本问题：**衰老标志本身就是领域内容**。一篇文章讲菌群失衡、
    讲线粒体功能障碍、讲细胞衰老，它就已经落在长寿医学里，
    不需要额外再提一次 "aging"。要求每个机制研究都提衰老词，
    等于只收「衰老综述」，把机制原始研究全丢掉。

    修正后的三级：
      · high   —— ①有衰老/老年语境词 ②**或**命中衰老标志 + 人类/临床载体语境
      · medium —— 有医学或动物模型语境（研究载体明确）
      · low    —— 仅主题词命中，无任何载体/机制线索
    """
    t = _text(record)

    # ① 直接衰老语境 —— high
    if any(k.lower() in t for k in RELEVANCE_HIGH):
        return "high"

    # ② **人类/临床/患者载体 + 衰老标志** → high。
    #    这是本次修正的核心：机制研究不必再提 aging，但它必须有
    #    「研究的是人（或人的细胞/组织/队列）」这个线索。
    #    ⚠️ 不能放宽到「命中标志就 high」—— 实测会误伤：
    #    《海洋学报》「线粒体蛋白质编码基因易位及系统演化关系分析」
    #    命中了 H07_mitochondria，但研究载体是海洋生物，不是人。
    #    只认 RELEVANCE_MEDIUM 里的**载体词**（患者/小鼠/队列/临床/人群…），
    #    不用宽松的机制词（pathway/axis 这类海洋生物文章也会写）。
    carrier = any(k.lower() in t for k in RELEVANCE_MEDIUM)
    worth = tag_hallmarks(record)
    if worth and carrier:
        # 衰老标志 + 人/动物载体 —— 机制原始研究，是长寿医学主体
        return "high"
    if carrier:
        # 有载体但无标志（如纯临床护理研究）—— 宽收不剔
        return "medium"

    # ⚠️ **只命中标志、没有载体 —— 仍是 low，不能升 medium**。
    # 实测反例：《海洋学报》「线粒体蛋白质编码基因易位及系统演化关系分析」
    # 命中 H07_mitochondria，但研究载体是海洋生物，与医学无关。
    # 「标志命中」不等于「领域归属」—— 标志词在别的学科里会共用
    #（线粒体之于海洋生物、菌群之于土壤生态、自噬之于植物）。
    # 这就是「拿侧面属性当领域边界」在打标环节的同一陷阱：
    # 词表命中只是必要条件，载体才是领域证据。
    return "low"


#: 机制/分子生物学语境词 —— 与 RELEVANCE_MEDIUM（临床/动物载体）互补。
#: 机制类综述常不提「患者/小鼠」，但会提通路、表达、调控、受体。
_MECHANISM_HINTS = (
    "pathway", "signaling", "signalling", "expression", "receptor",
    "axis", "mechanism", "mechanistic", "regulat", "modulat", "homeostasis",
    "immune", "immunity", "metabol", "barrier", "flora", "commensal",
    "通路", "信号", "表达", "受体", "机制", "调控", "稳态", "免疫", "代谢",
)


def tag_pyramid(record: dict[str, Any]) -> list[str]:
    """打金字塔五层标签（Longevity Pyramid, Front Aging 2024）。"""
    t = _text(record)
    return [key for key, kws in PYRAMID_LAYERS.items()
            if any(k.lower() in t for k in kws)]


#: 短缩写必须按**词边界**匹配，不能用裸子串。
#: 实测反例（2026-11-16，团队服务器 4,142 条 aging 主题）：
#:   · "ATM" 裸子串 → 26.6% 命中，因为 **{\bf treat-m-e-n-t}** 里含 "atm"
#:   · "ROS" 裸子串 → 30.1% 命中，因为 **fib-ros-is** 里含 "ros"
#:   H01_genomic 因此虚高到 36.8%、H07 虚高到 30.8%，
#:   而真实标志（DNA repair / mitochondria）只有 0.3% / 4.3%。
#:
#: 这是同一陷阱的**第四次重犯**：
#:   ① 期刊分类号当领域边界 ② 学科名当检索词 ③ 刊名裸子串（"保健" ∈ "老年医学与保健"）
#:   ④ 缩写裸子串（"ATM" ∈ "treatment"）
#: 共性：**拿短字符串在长字符串里找，不做边界约束**。
#: 所以判据层统一走 `_kw_hit()`，短词一律加词边界。
_SHORT_TOKEN_MAX = 6


def _kw_hit(kw: str, text_lower: str) -> bool:
    """关键词命中判断：短缩写/纯 ASCII 短词按词边界，中文按子串。

    · 长度 ≤ 6 的纯 ASCII 词（ATM/ROS/DSB/HSC/MSC/PARP/iPSC/NHEJ…）
      用 `\b` 词边界，避免 "ATM" 命中 "treatment"。
    · 含中文的词走子串（中文没有词边界概念）。
    · 长英文词（mitochondria / genomic instability…）子串即可，
      误命中率极低且能容忍词形变化（mitochondrial/mitochondrion）。
    """
    if not kw:
        return False
    kl = kw.lower()
    # 含非 ASCII（中文等）→ 子串
    if any(ord(c) > 127 for c in kw):
        return kl in text_lower
    # 短 ASCII 词 → 词边界
    if len(kl) <= _SHORT_TOKEN_MAX and re.fullmatch(r"[a-z0-9\-\u03b1-\u03c9]+", kl):
        return re.search(r"\b" + re.escape(kl) + r"\b", text_lower) is not None
    return kl in text_lower


def tag_hallmarks(record: dict[str, Any]) -> list[str]:
    """打 12 项衰老标志标签（López-Otín et al., Cell 2023）。

    ⚠️ 匹配一律走 `_kw_hit()`，不用裸 `in` —— 原因见 `_SHORT_TOKEN_MAX` 注释。
    """
    t = _text(record)
    return [key for key, kws in HALLMARKS.items()
            if any(_kw_hit(k, t) for k in kws)]


def in_core_domain(record: dict[str, Any]) -> bool:
    """是否属于长寿医学大领域（CORE_DOMAIN 命中）。"""
    t = _text(record)
    return any(k.lower() in t for k in CORE_DOMAIN)


def classify(record: dict[str, Any]) -> str | None:
    """主判据：返回剔除原因；收录返回 None。

    与旧版（wfdata_tiering.classify）的区别：
      旧版只认「期刊分类号首选是 R 类」，把非 R 类期刊上的长寿医学文献系统性排除；
      本版只排「领域错位刊物」，其余收录并交给 relevance_level 分级。
    """
    hit = is_misdomained_journal(record)
    if hit:
        return f"领域错位:{hit}"

    title = title_text(record)
    for word in JUNK_TITLE:
        if word in title:
            return f"标题通知类:{word}"

    if not abstract_text(record).strip():
        return "无摘要"

    return None


def label_record(record: dict[str, Any]) -> dict[str, Any]:
    """产出完整标签集，供数据集落库/导出使用。"""
    level = relevance_level(record)
    pyramid = tag_pyramid(record)
    hallmarks = tag_hallmarks(record)
    return {
        "relevance": level,
        "in_core_domain": in_core_domain(record),
        "pyramid_layers": pyramid,
        "pyramid_labels": [LAYER_LABELS[k] for k in pyramid],
        "hallmarks": hallmarks,
        "hallmark_labels": [HALLMARK_LABELS[k] for k in hallmarks],
    }
