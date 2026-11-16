"""检索式守卫 —— 抓取前强制校验每个检索式是否约束了领域。

## 为什么需要这个模块

同一个错误已经犯了**五次**：

1. **期刊分类号当领域边界** —— 「R 类即相关」，实测 A 层与 rejected 都 100% 含 R，零区分度
2. **学科名当检索词** —— `search=` 全文检索精度 16%（`title.search` 100%）
3. **刊名裸子串** —— `"保健" in "老年医学与保健"` 误杀北大核心整刊 42 条
4. **短缩写裸子串** —— `"ATM" in "treatment"`、`"ROS" in "fibrosis"`，H01 虚高 40 倍
5. **检索式缺衰老约束** —— `lang:chi AND (nutrition OR diet OR ...)`
   变成「所有营养论文」，4 个主题 98.2% 是白抓的（75.2% 离题）

前四次靠「写在注释里」防，全部失效。所以这次做成**代码级强制校验**：
检索式不满足必要条件 → 抓取器直接拒绝启动。

## 三个必要条件

```
① 领域约束：必须 AND 衰老语境
② 字段约束：优先 TITLE_ABS，不用全文
③ 语言约束：由调用方决定（lang:chi 等）
```

缺 ① → 变成「所有<学科>论文」
缺 ② → 全文提过一次就进来
"""
from __future__ import annotations

import re

#: 衰老语境词 —— 检索式里**必须至少出现一个**
AGING_ANCHORS = (
    "aging", "ageing", "senescence", "senescent", "elderly",
    "longevity", "geriatric", "older adult", "older adults",
    "anti-aging", "antiaging", "inflammaging",
    "衰老", "老年", "长寿", "抗衰", "年龄相关",
)

#: 学科名 —— 单独出现**不算**领域约束（它们不表达衰老）
DISCIPLINE_ONLY = (
    "nutrition", "diet", "supplement", "vitamin",
    "exercise", "physical activity", "muscle",
    "chronic disease", "diabetes", "hypertension",
    "tcm", "traditional chinese medicine", "acupuncture",
    "microbiome", "gut microbiota", "inflammation",
    "mitochondria", "telomere", "autophagy", "sirtuin",
    "mTOR", "AMPK", "stem cell", "epigenetic", "proteostasis",
    "营养", "运动", "慢病", "糖尿病", "中医", "针灸",
    "菌群", "炎症", "线粒体", "端粒", "自噬",
)

#: 全文检索字段 —— 精度过低，不允许用于抓库
FULLTEXT_FIELDS = ("default.search", "fulltext:", "abstract:")


class QueryGuardError(ValueError):
    """检索式未通过守卫。"""


def _has_aging_anchor(q: str) -> bool:
    ql = q.lower()
    return any(a.lower() in ql for a in AGING_ANCHORS)


def _uses_fulltext(q: str) -> str | None:
    ql = q.lower()
    for f in FULLTEXT_FIELDS:
        if f in ql:
            return f
    return None


def validate_query(query: str, *, topic: str = "",
                   allow_fulltext: bool = False) -> None:
    """校验检索式；不合规抛 QueryGuardError。

    Args:
        query: 完整检索式字符串
        topic: 主题名（仅用于报错定位）
        allow_fulltext: 显式豁免全文检索限制（仅用于刻意的宽召回场景）

    Raises:
        QueryGuardError: 缺衰老约束，或使用了全文检索字段
    """
    assert_query(query, topic=topic, allow_fulltext=allow_fulltext)


def check_query(query: str, *, topic: str = "",
                allow_fulltext: bool = False) -> list[str]:
    """校验检索式，返回问题清单（空列表 = 合规）。

    不抛异常，便于调用方决定是拒绝还是只告警。
    """
    problems: list[str] = []
    where = f"[{topic}] " if topic else ""

    if not _has_aging_anchor(query):
        problems.append(
            f"{where}检索式缺衰老约束（必须有 {'/'.join(AGING_ANCHORS[:6])} 等之一）。"
            f"不加衰老约束会把「所有学科论文」抓进来 —— 实测 nutrition 主题"
            f"这样写抓到 34,502 条，加约束后只剩 360 条（1.0%）。\n"
            f"  当前：{query}"
        )

    ft = _uses_fulltext(query)
    if ft and not allow_fulltext:
        problems.append(
            f"{where}使用了全文检索字段 `{ft}` —— 精度过低。"
            f"实测 default.search 精度 29%、title_and_abstract.search 27-85%，"
            f"而 title.search 恒为 100%。应改用 TITLE_ABS: 或 TITLE: 限定。\n"
            f"  当前：{query}"
        )
    return problems


def assert_query(query: str, *, topic: str = "",
                 allow_fulltext: bool = False) -> None:
    """校验检索式；有问题直接抛异常，抓取器应在启动前调用。"""
    problems = check_query(query, topic=topic, allow_fulltext=allow_fulltext)
    if problems:
        raise QueryGuardError(
            "检索式未通过守卫：\n" + "\n".join(f"  - {p}" for p in problems)
        )
