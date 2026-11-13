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
    """规则1：期刊分类号首选必须 R 类（不是"任一含 R"）。"""
    return journal_class(record).startswith(MEDICAL_PREFIX)


def classify(record: dict[str, Any]) -> str | None:
    """通用剔除判断（A/B 共用部分）。返回剔除原因，通过返回 None。"""
    if not is_medical_journal(record):
        return "pcc非R类:" + (journal_class(record) or "空")

    title = str(_first(record.get("Title")) if "Title" in record
                else record.get("title") or "")
    for word in JUNK_TITLE_WORDS:
        if word in title:
            return "标题通知类:" + word

    journal = str(_first(record.get("PeriodicalTitle")) if "PeriodicalTitle" in record
                  else record.get("journal") or "")
    for word in JUNK_JOURNAL_WORDS:
        if word in journal:
            return "刊名非医学:" + word

    abstract = (_first(record.get("Abstract")) if "Abstract" in record
                else record.get("abstract") or "")
    if not isinstance(abstract, str) or not abstract.strip():
        return "无摘要"

    return None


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
