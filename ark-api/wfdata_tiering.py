#!/usr/bin/env python3
"""A+B 双层分级 —— 一次抓取，双份输出（不重复花钱）。

【实测依据 2026-11-13，100 条样本】
  PeriodicalClassCode 有值 100/100，首选为 R 类 80
  首选分布：R2×19 R5×10 NQ×9 R3×8 RT×7 R9×7 R16×6 R4×5 R1×4 RA×4 TQ×4
  CorePeriodical  有值 77/100 → ISTIC 69 / PKU 49 / CSCD 12 / NJU 2

【为什么分两层】
  A 层 wanfang_zh       覆盖面广（~80% 通过），用于检索召回
  B 层 wanfang_zh_core  只要北大核心/CSCD/SCI（~50%），用于精准引用与训练
医疗场景下"少而准"比"多而杂"值钱；但只留核心会损失召回，故双层并存、按用途路由。

【关键判据：首选分类号，不是"任一含 R"】
  `MachinedClassCode:R*` 是任一匹配（实测 numFound 50,815，任一含 R 100/100），
  会让《园艺学报》里讲 DNA 甲基化的文章（被归到 R 类）混进来。
  必须用 `PeriodicalClassCode[0].startswith('R')` —— 这是期刊本身的分类，最可靠。
  ※ 2026-11-16 更新：这条判据已废弃（见下方「多学科教训」）。

【多学科教训（2026-11-16，用户裁定后修正）】
  长寿医学是多学科集合：运动学、生活方式、成分学、营养学、心理学、生物化学、
  动物医学的期刊都在产出核心文献。用期刊分类号当门槛会系统性丢弃这些维度的数据。

  实测误剔规模（rejected.jsonl 全量重判）：
    · 总数 21,677 条，原规则剔除其中 17,233 条（pcc 非 R 类）
    · 重判后收回 15,865 条（91.9%），其中 8,645 条是核心期刊（PKU/CSCD/SCI）
    · 典型误剔：《体育研究干教育》的「爬梯运动对 Sarcopenia 小鼠骨骼肌氧化应激」
      pcc=GA、引=6、论文自身 class_codes=R587.1/R711.71/R336 —— 长寿医学核心文献被丢

  现行判据：入口只排「领域错位」（农/林/牧/渔生产、化工方法学、纯科普刊），
  其余全收，按 high/medium/low 打相关性等级 + 金字塔五层 + 12 项衰老标志。
  见 longevity_relevance.py 与「误判档案」第二大脑文档。

【B 层为什么排除 ISTIC】
  ISTIC（科技核心）门槛偏低，覆盖率 69/100；用户要的是能站住脚的引用，
  故只认 PKU(北大核心) / CSCD / SCI / SSCI。ISTIC 仅在 A 层作为质量分参考。
"""
from __future__ import annotations

from typing import Any

# 医学分类号前缀（期刊分类号首选字母）
MEDICAL_PREFIX = "R"

# A 层：宽松 —— 只要是医学期刊即可
TIER_A = "wanfang_zh"
# B 层：严格 —— 再加核心期刊要求
TIER_B = "wanfang_zh_core"

# B 层认可的核心标记（不含 ISTIC，门槛太低）
CORE_STRICT = ("PKU", "CSCD", "SCI", "SSCI", "A&HCI", "NJU")
# A 层用于质量打分的（含 ISTIC）
CORE_ALL = ("PKU", "CSCD", "ISTIC", "SCI", "SSCI", "EI", "NJU")

# 标题黑名单 —— 通知/启事类，无学术内容
JUNK_TITLE_WORDS = (
    "通知", "稿约", "启事", "征订", "会议纪要", "勘误", "更正",
    "索引", "目录", "贺词", "简讯", "广告", "消息", "征稿", "简则",
)

# 刊名黑名单 —— 非医学领域刊物（农学/工学/经管/法律等）
JUNK_JOURNAL_WORDS = (
    # 农学
    "园艺", "作物", "油料", "畜牧", "兽医", "水产", "林业", "土壤",
    "农业", "农学", "植保", "农药", "烟草", "茶叶", "蚕业",
    # 工学
    "测绘", "建筑", "冶金", "纺织", "煤炭", "公路", "水利", "机械",
    "电力", "化工", "材料", "光学", "精密", "仪器",
    # 经管法教
    "财会", "商业", "经济", "管理", "法律", "法学", "教育", "教学参考",
    "统计", "金融", "会计", "审计",
    # 科普/生活（有健康内容但非学术）
    "健康之友", "家庭医学", "大众健康", "生活", "养生",
)


def _first(value: Any) -> Any:
    """万方字段多为数组（中英双语/多次出现），取首元素。"""
    if isinstance(value, list):
        return value[0] if value else ""
    return value


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    if value is None or value == "":
        return []
    return [str(value)]


def journal_class(record: dict[str, Any]) -> str:
    """取期刊分类号首选值（原始万方 Periodical 子对象或归一化记录均可）。"""
    if "PeriodicalClassCode" in record:
        return str(_first(record.get("PeriodicalClassCode")) or "").strip()
    return str(record.get("periodical_class_code") or "").strip()


def core_tags(record: dict[str, Any]) -> list[str]:
    """取核心期刊标记列表。"""
    if "CorePeriodical" in record:
        return _as_list(record.get("CorePeriodical"))
    return _as_list(record.get("core_tags"))


def is_medical_journal(record: dict[str, Any]) -> bool:
    """【2026-11-16 已废弃】原规则：「期刊分类号首选必须 R 类」。

    废弃原因（实测证据）：长寿医学是多学科集合，运动学、食品/成分学、
    动物医学、心理学、生物化学的期刊大量发表于非 R 类期刊。
    该规则把 17,233 条文献中 15,865 条（含 8,645 条核心期刊）误判为剔除，
    其中包括《体育研究与教育》上的「爬梯运动对 Sarcopenia 小鼠骨骼肌氧化应激」
    这类长寿医学核心文献 —— 因其刊名分类号为 GA/G8（体育），被全数丢弃。

    改用 longevity_relevance.classify()：入口只排「领域错位」，精度交给三级打标。
    此函数保留仅为向后兼容（旧测试/脚本可能引用），恒返回 True。
    """
    return True


def classify(record: dict[str, Any]) -> str | None:
    """通用剔除判断（A/B 共用）。返回剔除原因，通过返回 None。

    【2026-11-16 改为委托 longevity_relevance.classify()】
    旧版本这里用上面那两张黑名单表，其中「教育/管理/生活/农业/茶叶」等宽泛词
    造成了严重误伤（体育期刊上的 Sarcopenia 小鼠研究因刊名含"教育"被剔、
    食品期刊上的白藜芦醇抗衰老研究因"茶叶"被剔）。
    新判据只排「领域错位」，宽泛词替换为精确刊物名，精度交给三级打标。
    """
    _lr = _relevance_module()
    if _lr is not None:
        return _lr.classify(record)

    # 兜底：longevity_relevance 不可用时退回旧逻辑（已废弃的 R 类规则返回 True）
    title = str(_first(record.get("Title")) if "Title" in record
                else record.get("title") or "")
    for word in JUNK_TITLE_WORDS:
        if word in title:
            return "标题通知类:" + word

    abstract = (_first(record.get("Abstract")) if "Abstract" in record
                else record.get("abstract") or "")
    if not isinstance(abstract, str) or not abstract.strip():
        return "无摘要"

    return None


def _relevance_module():
    """惰性导入 longevity_relevance，避免循环依赖与旧调用点被破坏。"""
    try:
        import longevity_relevance as _lr
    except ImportError:
        return None
    return _lr


def relevance_of(record: dict[str, Any]) -> str:
    """相关性等级 high/medium/low（供入库与导出打标）。"""
    _lr = _relevance_module()
    return _lr.relevance_level(record) if _lr else "low"


def tier_of(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """返回 (所属层, 剔除原因)。通过返回 (tier, None)，不通过返回 (None, reason)。

    A 层通过 = 通用规则全过。
    B 层通过 = 通用规则全过 且 属核心期刊。
    一条记录若属 B 层，同时也属 A 层（B ⊂ A）。
    """
    reason = classify(record)
    if reason:
        return None, reason
    tags = core_tags(record)
    if any(t in CORE_STRICT for t in tags):
        return TIER_B, None
    return TIER_A, None


def quality_score(record: dict[str, Any]) -> int:
    """质量打分，用于排序优先训练哪些。"""
    tags = core_tags(record)
    score = 0
    if "PKU" in tags:
        score += 40
    if "CSCD" in tags:
        score += 30
    if "SCI" in tags:
        score += 50
    if "ISTIC" in tags:
        score += 15

    doi = str(_first(record.get("DOI")) if "DOI" in record
              else record.get("doi") or "").strip()
    if doi:
        score += 10

    fund = _as_list(record.get("Fund")) if "Fund" in record else _as_list(record.get("fund"))
    if fund:
        score += 10

    abstract = (_first(record.get("Abstract")) if "Abstract" in record
                else record.get("abstract") or "")
    if isinstance(abstract, str):
        score += min(len(abstract) // 100, 20)

    try:
        raw_cited = record.get("CitedCount") if "CitedCount" in record \
            else record.get("cited_count")
        cited = int(raw_cited) if raw_cited else 0
    except (TypeError, ValueError):
        cited = 0
    score += min(cited, 10)

    return score
