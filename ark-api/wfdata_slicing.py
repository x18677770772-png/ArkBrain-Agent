#!/usr/bin/env python3
"""万方语料「年份切片」检索式构造与分段判据（纯逻辑，无网络、无 I/O）。

【为什么需要这个模块】
万方开放平台对**同一个检索式**的深分页有硬上限：**start >= 6100 时返回
numFound=0 与空数组**（2026-11-15 真机实测，8 个主题逐一验证）。

原抓取器把这当成了「抓完了」（status=done），于是 8 个主题各停在 ~6100 条：
真实命中 91.3 万，只抓到 4.9 万（5.4%），进度文件里却写着「done」。
这是**假性抓尽** —— 不是代码 bug，是平台限制被误读成「没有更多数据」。

突破手段是把检索式**切小**：
  1. **年份切片**：(原式) AND PublishYear:{年}
     实测「肌少症衰弱」31 个年份里 28 个 < 6100，可完整抓完；
  2. 仍超限的年份再按 **CitedCount** 分段，逐层细分，最多 3 层；
     切不动的不静默丢 —— 记进 oversized_slices 交给运维。

【CitedCount 分段必须带「缺失支」—— 2026-11-15 实测打脸】
最直觉的三段法 `CitedCount:[0-5] / [6-20] / [21 TO *]` **会丢数据**：
    (肌少症衰弱) AND PublishYear:2024   基准 numFound = 7,097
        CitedCount:[0 TO 0]   -> 38
        CitedCount:[1 TO 3]   -> 2,952
        CitedCount:[4 TO 10]  -> 2,071
        CitedCount:[11 TO *]  -> 577
        分段合计 = 5,638      **缺 1,459 条**
原因是那 1,459 条文献**CitedCount 字段本身缺失**，被区间条件排除
（区间匹配不命中没有该字段的记录）。正确的切法是：

        CitedCount:[* TO *]      -> 5,638   （有引用数字段）
        NOT CitedCount:[* TO *]  -> 1,459   （字段缺失，必须单独抓）
        合计 = 7,097 = 基准 ✓

「字段缺失的数据被过滤条件静默丢弃」正是「榨干」变假话的典型 ——
所以缺失支是**强制**的，不是可选优化。

【本模块的边界】
只放**纯函数**：检索式构造、区间切分、切片 ID、结束状态判定、页数估算。
不发请求、不读文件、不 import wfdata_client —— 便于单测与复用。
抓取编排（线程、落盘、进度、成本）在 ark-api/wfdata_harvest.py。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 平台深分页上限：start >= 6100 时返回 numFound=0 与空数组（2026-11-15 实测）。
PLATFORM_START_CAP = 6100

#: 年份切片的递归细分深度上限。
#: 深度 0 = 年切片；1 = 有引用支 / 缺失支；2 = 被引分段；3 = 分段再二分。
#: 深度 3 仍超限 -> 记 oversized_slices（终态，不静默丢）。
MAX_SLICE_DEPTH = 3

#: 切片结束状态 —— 「抓完」与「被平台掐断」必须能区分开。
STATUS_DONE = "done"
STATUS_PENDING = "pending"
STATUS_SUBDIVIDED = "subdivided"        # 本片超限、已细分成子片（本身不落数据）
STATUS_OVERSIZED = "oversized"          # 切不动了（终态，记 oversized_slices）
STATUS_NEEDS_SPLIT = "needs_split"      # 已判定超限、待细分（中间态）
STATUS_PLATFORM_CAPPED = "platform_capped"  # 平台深分页上限 —— 不是抓完


@dataclass(frozen=True)
class CitedBand:
    """一个 CitedCount 切片区间。

    三种形态：
      · ``CitedBand(0, 5)``      -> ``CitedCount:[0 TO 5]``   区间
      · ``CITED_HAS``            -> ``CitedCount:[* TO *]``   全部有引用数的记录
      · ``CITED_MISSING``        -> ``NOT CitedCount:[* TO *]`` 引用数字段缺失的记录
    """

    lo: int | None
    hi: int | None
    negated: bool = False

    @property
    def is_missing(self) -> bool:
        return self.negated

    def clause(self) -> str:
        """该区间对应的检索式子句。"""
        if self.negated:
            return "NOT CitedCount:[* TO *]"
        lo_text = "*" if self.lo is None else str(self.lo)
        hi_text = "*" if self.hi is None else str(self.hi)
        return f"CitedCount:[{lo_text} TO {hi_text}]"

    def label(self) -> str:
        """人读标签（同时是切片 ID 的一段）。"""
        if self.negated:
            return "NOTcited[* TO *]"
        lo_text = "*" if self.lo is None else str(self.lo)
        hi_text = "*" if self.hi is None else str(self.hi)
        return f"cited[{lo_text} TO {hi_text}]"


#: 「有引用数」支：全部 CitedCount 字段有值的记录。
CITED_HAS = CitedBand(None, None, False)

#: 「引用数缺失」支：CitedCount 字段**没有值**的记录。
#: 必须单独抓 —— 否则这批（约占超限年份 20%）会被区间条件静默丢弃。
CITED_MISSING = CitedBand(None, None, True)

#: 有引用支的初始分段（覆盖全部非负整数，四段互不重叠）。
#:
#: 前三段沿用实测口径 [0-5] / [6-20] / [21-*]；第四段是把开放上界段
#: [21 TO *] 按阶梯再切一刀（[21 TO 50] / [51 TO *]）——
#: 高被引长尾最集中，先给它一个上界，剩下的 [51 TO *] 若仍超限还能再二分。
CITED_BANDS: tuple[CitedBand, ...] = (
    CitedBand(0, 5), CitedBand(6, 20), CitedBand(21, 50), CitedBand(51, None),
)

#: 开放上界段（[lo TO *]）的阶梯切分上界，按当前深度取。
CITED_OPEN_LADDER: tuple[int, ...] = (50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)


def classify_page_end(num_found: int, start: int) -> str:
    """取完一页后判定这个检索式的状态。

    返回：
      · ``"continue"``        —— 还有数据，继续翻页
      · ``"done"``            —— 这个检索式确实没有命中（或已抓完）
      · ``"platform_capped"`` —— **平台深分页上限**：numFound 归零，但我们已经翻过页

    【为什么必须区分 —— 这是本次修的核心缺陷】
    万方在 start >= 6100 时返回 numFound=0 与空数组，**和「真的没有数据」
    一模一样**。原实现只看「本页 0 条」就置 status=done，于是：
        真实命中 147,406  ->  实际抓到 6,100  ->  状态写着「done」。
    判据必须是 **start 是否已经翻过页**：
      · 第一页就 0 条（start == 0）-> 检索式本身没有命中 -> done
      · 翻过页后归零（start > 0）  -> 平台掐断 -> platform_capped
    """
    if num_found > 0:
        return "continue"
    if start == 0:
        return STATUS_DONE
    return STATUS_PLATFORM_CAPPED


def year_slice_query(base_query: str, year: int) -> str:
    """年切片检索式：(原式) AND PublishYear:{年}。

    实测「肌少症衰弱」按年切片后，31 个年份里 28 个命中 < 6100 —— 可完整抓完。
    """
    return f"({base_query}) AND PublishYear:{year}"


def cited_band_clause(lo: int | None, hi: int | None) -> str:
    """CitedCount 区间子句（便捷函数）：``CitedCount:[0 TO 5]``，开放端用 ``*``。"""
    return CitedBand(lo, hi).clause()


def cited_band_query(base_query: str, lo: int | None, hi: int | None) -> str:
    """在已有检索式后追加一个 CitedCount 区间条件（便捷函数）。"""
    return f"{base_query} AND {cited_band_clause(lo, hi)}"


def build_slice_query(base_query: str, year: int,
                      bands: tuple[CitedBand, ...]) -> str:
    """切片检索式 = 年切片检索式 + 最具体的那一段 CitedCount 条件。

    只需带**最后一段**条件：细分链是「逐步收窄」的，后一段必然蕴含前一段
    （``CitedCount:[0 TO 5] AND CitedCount:[0 TO 2]`` 等价于 ``CitedCount:[0 TO 2]``），
    全带上只是让检索式变长、白占解析开销。
    """
    query = year_slice_query(base_query, year)
    if not bands:
        return query
    return f"{query} AND {bands[-1].clause()}"


def slice_id_for(year: int, bands: tuple[CitedBand, ...]) -> str:
    """切片 ID —— 进度文件 ``slices`` 子结构的键。

    · 年切片      -> ``"2024"``
    · 有引用支    -> ``"2024#cited[* TO *]"``
    · 缺失支      -> ``"2024#NOTcited[* TO *]"``
    · 被引分段    -> ``"2024#cited[* TO *]/cited[0 TO 5]"``

    ID 必须**可复现**：同一份切片计划重跑时 ID 相同，才谈得上断点续抓。
    """
    if not bands:
        return str(year)
    return f"{year}#" + "/".join(band.label() for band in bands)


def split_slice_bands(bands: tuple[CitedBand, ...]
                      ) -> list[tuple[CitedBand, ...]]:
    """把当前切片再切一刀，返回子切片链列表。

    规则：
      · 年切片（bands 为空）-> 两支：``cited[* TO *]`` / ``NOT cited[* TO *]``
      · 有引用支            -> 四段：``[0-5]`` / ``[6-20]`` / ``[21-50]`` / ``[51-*]``
      · 有限区间 ``[lo,hi]``-> 对半切 ``[lo,mid]`` / ``[mid+1,hi]``
      · 开放上界 ``[lo,*]`` -> 阶梯切 ``[lo,TOP]`` / ``[TOP+1,*]``
      · 缺失支 / 退化区间  -> 切不动（返回空列表 = 叶子）

    切不动时返回空列表，调用方据此记 oversized_slices（**不得静默丢弃**）。
    """
    if not bands:
        return [(CITED_HAS,), (CITED_MISSING,)]
    last = bands[-1]
    if last.is_missing:
        return []                                   # 缺失支没有 CitedCount 可切
    if last.lo is None and last.hi is None:
        # 有引用支 -> 固定四段（见 CITED_BANDS 的说明）
        return [bands + (band,) for band in CITED_BANDS]
    if last.hi is not None:
        if last.lo is None or last.hi <= last.lo:
            return []
        mid = (last.lo + last.hi) // 2
        return [bands + (CitedBand(last.lo, mid),),
                bands + (CitedBand(mid + 1, last.hi),)]
    # 开放上界 -> 阶梯切
    index = max(0, min(len(bands) - 1, len(CITED_OPEN_LADDER) - 1))
    top = CITED_OPEN_LADDER[index]
    return [bands + (CitedBand(last.lo, top),),
            bands + (CitedBand(top + 1, None),)]


def estimate_pages(found: int, rows: int) -> int:
    """把 numFound 折算成需要翻多少页（受平台上限截断）。

    上限是 **start < 6100**，不是「条数 < 6100」：6100 条整好能翻完
    （start = 0,100,…,6000 共 61 页），6101 条就多要一个 start=6100 的请求 ——
    而那个请求返回空数组，等于白花钱还拿不到数据。
    """
    if found <= 0 or rows <= 0:
        return 0
    usable = min(found, PLATFORM_START_CAP)
    return (usable + rows - 1) // rows


@dataclass(frozen=True)
class SlicePlanEntry:
    """切片计划里的一项（--dry-run 计划输出用）。"""

    topic_key: str
    label: str
    year: int
    slice_id: str
    query: str
    found: int
    pages: int
    depth: int
    oversized: bool = False
