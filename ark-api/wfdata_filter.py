#!/usr/bin/env python3
"""万方中文医学语料过滤器 —— 基于真机实测的四层精度控制。

【为什么需要这个】
万方「衰老」单关键词会返回农学文献（如《菜薹BrNAP克隆及其在采后叶片衰老中的
功能分析》——"叶片衰老"）。抓回来再清洗比重抓更贵，所以精度要在抓取端解决。

【四层过滤（2026-11-13 真机实测数据）】
  第1层 检索端：query 里加 `MachinedClassCode:R*`（中图分类号 R 类 = 医学）
        · 实测：无限定 29,398 条中首分类为 R 的仅 62/100
        · 加限定后 14,218 条中首分类为 R 的 81/100，任一含 R 的 100/100
  第2层 期刊分类号：PeriodicalClassCode 首元素必须以 R 开头
        · 实测剔除 36%（NQ 8条、TS 6条、S8 4条、S5/NA 各2条等非医学类）
  第3层 标题/刊名黑名单：通知类 + 非医学刊名
  第4层 必须有摘要

【组合效果】100 条样测：原始 100 → 通过 64 → 剔除 36，剔除原因可复核。

注意：`ClassCode` 字段不存在；必须用 `MachinedClassCode`。
`PeriodicalClassCode` 不支持通配 R*（返回 0），但精确值 R6/R71 可用。
"""
from __future__ import annotations

import re
from typing import Any

# ---- 第1层：检索端分类号限定（拼进 query 字符串）----
CLASS_CODE_FILTER = "MachinedClassCode:R*"

# ---- 第2层：期刊分类号必须 R 类 ----
MEDICAL_PCC_PREFIX = "R"

# ---- 第3层黑名单 ----
JUNK_TITLE_WORDS = (
    "通知", "稿约", "启事", "征订", "会议纪要", "勘误", "更正",
    "索引", "目录", "贺词", "简讯", "广告", "消息", "征稿",
)
JUNK_JOURNAL_WORDS = (
    "财会", "油料", "园艺", "作物", "畜牧", "兽医", "水产", "林业", "土壤",
    "食品工业", "精细石油", "农药", "烟草", "商业", "经济", "管理", "法律",
    "教育", "测绘", "建筑", "冶金", "纺织", "煤炭", "公路", "水利",
)

# 核心期刊标记（可选严格模式）
CORE_MARKS = ("PKU", "CSCD", "ISTIC", "SCI", "EI")
STRICT_CORE_MARKS = ("PKU", "CSCD", "SCI")

# 长寿医学主题（每个都自带 R 类限定，避免跨学科污染）
THEMES: dict[str, str] = {
    "anti-aging": f"衰老 AND (抗衰 OR 增龄 OR 老化) AND {CLASS_CODE_FILTER}",
    "epigenetics": f"(表观遗传 OR 甲基化 OR 生物年龄) AND {CLASS_CODE_FILTER}",
    "nad-mito": f"(NAD OR 烟酰胺 OR 线粒体功能) AND {CLASS_CODE_FILTER}",
    "sarcopenia": f"(肌少症 OR 肌肉衰减 OR 衰弱 OR 骨质疏松) AND {CLASS_CODE_FILTER}",
    "metabolic": f"(糖尿病 OR 胰岛素抵抗 OR 代谢综合征) AND {CLASS_CODE_FILTER}",
    "microbiome": f"(肠道菌群 OR 微生物组 OR 益生菌) AND {CLASS_CODE_FILTER}",
    "nutrition": f"(营养干预 OR 膳食补充 OR 蛋白质摄入) AND {CLASS_CODE_FILTER}",
    "cognition": f"(睡眠障碍 OR 认知功能 OR 阿尔茨海默) AND {CLASS_CODE_FILTER}",
}


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else ""
    return value


def classify_junk(record: dict[str, Any], strict_core: bool = False) -> str | None:
    """返回剔除原因字符串；通过则返回 None。

    record 需要是归一化后的扁平结构：
      title / abstract / journal / pcc(期刊分类号list) / core(核心标记list)
    也可直接传万方原始 Periodical 子对象（会自动取字段）。
    """
    # 兼容原始万方结构
    if "PeriodicalClassCode" in record:
        pcc = record.get("PeriodicalClassCode") or []
        core = record.get("CorePeriodical") or []
        title = _first(record.get("Title"))
        journal = _first(record.get("PeriodicalTitle"))
        abstract = _first(record.get("Abstract"))
    else:
        pcc = record.get("pcc") or []
        core = record.get("core") or []
        title = record.get("title") or ""
        journal = record.get("journal") or ""
        abstract = record.get("abstract") or ""

    # 规则1：期刊分类号首选必须 R 类
    first_pcc = str(_first(pcc)).strip()
    if not first_pcc.startswith(MEDICAL_PCC_PREFIX):
        return f"pcc非R类:{first_pcc or '空'}"

    # 规则2：标题排除通知/启事类
    title_s = str(title)
    for word in JUNK_TITLE_WORDS:
        if word in title_s:
            return f"标题通知类:{word}"

    # 规则3：刊名排除非医学
    journal_s = str(journal)
    for word in JUNK_JOURNAL_WORDS:
        if word in journal_s:
            return f"刊名非医学:{word}"

    # 规则4：必须有摘要
    abstract_s = abstract if isinstance(abstract, str) else ""
    if not abstract_s.strip():
        return "无摘要"

    # 可选严格模式：只保留核心期刊
    if strict_core:
        marks = [str(_first([m])) for m in core] if core else []
        if not any(m in STRICT_CORE_MARKS for m in marks):
            return f"非核心期刊:{','.join(marks) or '无标记'}"

    return None


def has_chinese(text: Any) -> bool:
    """判断文本是否含中文字符。"""
    if not isinstance(text, str):
        return False
    return any("\u4e00" <= c <= "\u9fff" for c in text)


def quality_score(record: dict[str, Any]) -> int:
    """粗略质量分：核心期刊>有DOI>有基金>摘要长>被引多。用于后续排序。"""
    if "PeriodicalClassCode" in record:
        core = record.get("CorePeriodical") or []
        doi = record.get("DOI") or ""
        fund = record.get("Fund") or []
        cited = record.get("CitedCount") or 0
        abstract = _first(record.get("Abstract")) or ""
    else:
        core = record.get("core") or []
        doi = record.get("doi") or ""
        fund = record.get("fund") or []
        cited = record.get("cited") or 0
        abstract = record.get("abstract") or ""

    score = 0
    marks = [str(_first([m])) for m in core] if core else []
    if "PKU" in marks:
        score += 40
    if "CSCD" in marks:
        score += 30
    if "ISTIC" in marks:
        score += 20
    if doi:
        score += 10
    if fund:
        score += 10
    alen = len(abstract) if isinstance(abstract, str) else 0
    score += min(alen // 100, 20)
    try:
        score += min(int(cited), 10)
    except (TypeError, ValueError):
        pass
    return score
