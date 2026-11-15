#!/usr/bin/env python3
"""万方语料「年份切片」检索式构造与分段判据（纯逻辑，无网络、无 I/O）。

【为什么需要这个模块】
万方开放平台对**同一个检索式**的深分页有硬上限：**start + rows > 6100 时返回
numFound=0 与空数组**（2026-11-15 真机实测，8 个主题逐一验证）。

原抓取器把这当成了「抓完了」（status=done），于是 8 个主题各停在 ~6100 条：
真实命中 91.3 万，只抓到 4.9 万（5.4%），进度文件里却写着「done」。
这是**假性抓尽** —— 不是代码 bug，是平台限制被误读成「没有更多数据」。

突破手段是把检索式**切小**：
  1. **年份切片**：(原式) AND PublishYear:{年}
     实测「肌少症衰弱」逐年缩小命中集；超限年份进一步细分；
  2. 仍超限的年份再按 **CitedCount** 分段，逐层细分，最多 3 层；
     切不动的不静默丢 —— 记进 oversized_slices 交给运维。

【抓取范围：全量榨干】
用户最终口径：**全量榨干，余额不够可以再充值，不要为省钱放弃数据量**。
  · 年份范围 1995–2025（--year-from / --year-to，默认全覆盖）
  · --min-cited 默认 0（不设被引数门槛）
  · --max-cost 默认 0（不限）—— **由调用时显式传值控制**，不设默认上限；
    实跑时务必显式传 --max-cost，别一个手滑把余额烧光。

【⚠️ 超限年份的二次细分必须带「引用数缺失」支 —— 否则静默丢 ~20%】
不加被引数门槛时，切片里既有「有 CitedCount 值」的记录，也有「CitedCount
字段缺失」的记录。后者**不参与区间匹配**，会被分段条件整批排除：
    (肌少症衰弱) AND PublishYear:2024   基准 = 7,097
        CitedCount:[* TO *]      -> 5,638   （有引用数字段）
        NOT CitedCount:[* TO *]  -> 1,459   （字段缺失，必须单独抓）
        合计 = 7,097 = 基准 ✓
只抓前者就丢 1,459 条（实测这批质量很好：lncRNA 在肌少-骨质疏松症中的作用
机制、铁死亡在肌肉减少症发病机制中的研究进展等，摘要 181–691 字）。
「字段缺失的数据被过滤条件静默丢弃」正是「榨干」变假话的典型，故缺失支强制。

【被引数下限（--min-cited，默认 0）与缺失支的关系 —— 两者互斥】
``CitedCount:[N TO *]`` 是**区间**条件，只匹配**有** CitedCount 字段值的记录；
字段缺失的记录不参与区间匹配。故：
  · min_cited > 0 -> 切片里不可能有「字段缺失」的记录 -> **不需要** NOT 缺失支；
  · min_cited = 0 -> 切片里可能有「字段缺失」的记录 -> **必须**单独抓
    ``NOT CitedCount:[* TO *]``。
按 min_cited 显式区分，绝不靠「记得加」。

【本模块的边界】
只放**纯函数**：检索式构造、区间切分、切片 ID、结束状态判定、页数估算。
不发请求、不读文件、不 import wfdata_client —— 便于单测与复用。
抓取编排（线程、落盘、进度、成本）在 ark-api/wfdata_harvest.py。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 平台深分页上限：start + rows > 6100 时返回 numFound=0 与空数组（2026-11-15 实测）。
PLATFORM_START_CAP = 6100

#: 年份切片的递归细分深度上限。
#: 深度 0 = 年切片；1 = 被引分段；2/3 = 分段再二分。超过即记 oversized_slices。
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

    两种形态：
      · ``CitedBand(0, 5)``   -> ``CitedCount:[0 TO 5]``   区间
      · ``CITED_MISSING``    -> ``NOT CitedCount:[* TO *]`` 引用数字段缺失的记录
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


#: 「引用数缺失」支：CitedCount 字段**没有值**的记录。
#: 只在 min_cited == 0 时需要 —— 带被引数下限时这批记录已被区间条件排除。
CITED_MISSING = CitedBand(None, None, True)

#: 被引分段的边界阶梯：每档给出两个边界 (b1, b2)，末段为开放上界。
#: min_cited=0 固定边界 5 / 20 / 50；正下限沿用下方阶梯。
#: min_cited>0 从下一档起算（被引数下限抬高后，低被引段没有意义）。
CITED_BOUNDARY_LADDER: tuple[tuple[int, int], ...] = (
    (5, 20), (20, 50), (50, 100), (100, 200), (200, 500), (500, 1000),
)


def min_cited_clause(min_cited: int) -> str:
    """被引数下限子句：``CitedCount:[5 TO *]``（min_cited=0 时不用 —— 会漏掉字段缺失的记录）。"""
    return f"CitedCount:[{min_cited} TO *]"


def cited_bands(min_cited: int) -> tuple[CitedBand, ...]:
    """生成被引分段（互不重叠，覆盖 >= min_cited 的全部整数）。

    min_cited = 0（默认，全量口径）-> ``[0,5]`` / ``[6,20]`` / ``[21,50]`` / ``[51,*]``
        （用户 2026-11-15 实测口径：2024 年 3,979 + ~1,300 + ~350 = 5,638，
          加上 NOT 缺失支 1,459 = 7,097 = 基准 ✓）
    min_cited > 0 -> 首段从 min_cited 起，边界取阶梯的下一档：
        min_cited=5 -> ``[5,20]`` / ``[21,50]`` / ``[51,*]``
    """
    if min_cited == 0:
        return (CitedBand(0, 5), CitedBand(6, 20),
                CitedBand(21, 50), CitedBand(51, None))
    ladder = CITED_BOUNDARY_LADDER
    if min_cited > 0:
        ladder = tuple(pair for pair in ladder if pair[0] > min_cited)
        if not ladder:
            return (CitedBand(min_cited, None),)
    for b1, b2 in ladder:
        if min_cited <= b1:
            return (CitedBand(min_cited, b1),
                    CitedBand(b1 + 1, b2),
                    CitedBand(b2 + 1, None))
    return (CitedBand(min_cited, None),)


def classify_page_end(num_found: int, start: int) -> str:
    """取完一页后判定这个检索式的状态。

    返回：
      · ``"continue"``        —— 还有数据，继续翻页
      · ``"done"``            —— 这个检索式确实没有命中（或已抓完）
      · ``"platform_capped"`` —— **平台深分页上限**：numFound 归零，但我们已经翻过页

    【为什么必须区分 —— 这是本次修的核心缺陷】
    万方在 start + rows > 6100 时返回 numFound=0 与空数组，**和「真的没有数据」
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

    超限年份由被引分段继续细分。
    """
    return f"({base_query}) AND PublishYear:{year}"


def cited_band_clause(lo: int | None, hi: int | None) -> str:
    """CitedCount 区间子句（便捷函数）：``CitedCount:[0 TO 5]``，开放端用 ``*``。"""
    return CitedBand(lo, hi).clause()


def cited_band_query(base_query: str, lo: int | None, hi: int | None) -> str:
    """在已有检索式后追加一个 CitedCount 区间条件（便捷函数）。"""
    return f"{base_query} AND {cited_band_clause(lo, hi)}"


def build_slice_query(base_query: str, year: int,
                      bands: tuple[CitedBand, ...], min_cited: int = 0) -> str:
    """切片检索式。

    · 年切片（bands 为空）-> 年份条件 + 被引数下限（min_cited=0 时不加下限 ——
      加了会把「CitedCount 字段缺失」的记录全排掉，那批只能靠 NOT 支捞回来）；
    · 被引分段 -> 年份条件 + 该段区间条件。
      段区间本身就蕴含了被引数下限（段从 min_cited 起算），故**不再叠加**下限条件。
    """
    query = year_slice_query(base_query, year)
    if not bands:
        if min_cited > 0:
            return f"{query} AND {min_cited_clause(min_cited)}"
        return query
    return f"{query} AND {bands[-1].clause()}"


def slice_id_for(year: int, bands: tuple[CitedBand, ...]) -> str:
    """切片 ID —— 进度文件 ``slices`` 子结构的键。

    · 年切片      -> ``"2024"``
    · 被引分段    -> ``"2024#cited[5 TO 20]"``
    · 缺失支      -> ``"2024#NOTcited[* TO *]"``
    · 再分的分段  -> ``"2024#cited[51 TO *]/cited[103 TO *]"``

    ID 必须**可复现**：同一份切片计划重跑时 ID 相同，才谈得上断点续抓。
    """
    if not bands:
        return str(year)
    return f"{year}#" + "/".join(band.label() for band in bands)


def split_slice_bands(bands: tuple[CitedBand, ...], min_cited: int = 0
                      ) -> list[tuple[CitedBand, ...]]:
    """把当前切片再切一刀，返回子切片链列表。

    规则：
      · 年切片（bands 为空）
          -> 被引分段（按固定边界，首段从 min_cited 起算）
          -> min_cited=0 时**额外**加一支 ``NOT CitedCount:[* TO *]``
             （带被引数下限时那批记录已被排除，不需要这一支）
      · 有限区间 ``[lo,hi]`` -> 对半切 ``[lo,mid]`` / ``[mid+1,hi]``
      · 开放上界 ``[lo,*]`` -> 几何切 ``[lo,2*lo]`` / ``[2*lo+1,*]``
      · 缺失支 / 退化区间  -> 切不动（返回空列表 = 叶子）

    切不动时返回空列表，调用方据此记 oversized_slices（**不得静默丢弃**）。
    """
    if not bands:
        children = [(band,) for band in cited_bands(min_cited)]
        if min_cited <= 0:
            children.append((CITED_MISSING,))
        return children
    last = bands[-1]
    if last.is_missing:
        return []                                   # 缺失支没有 CitedCount 可切
    if last.hi is not None:
        if last.lo is None or last.hi <= last.lo:
            return []
        mid = (last.lo + last.hi) // 2
        return [bands + (CitedBand(last.lo, mid),),
                bands + (CitedBand(mid + 1, last.hi),)]
    # 开放上界 -> 几何切（[51 TO *] -> [51 TO 102] / [103 TO *]）
    lo = last.lo if last.lo is not None else 0
    top = max(lo + 1, lo * 2)
    return [bands + (CitedBand(lo, top),),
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
