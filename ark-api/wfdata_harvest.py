#!/usr/bin/env python3
"""万方中文医学语料批量抓取器（ark-api/wfdata_harvest.py）。

【用途】
按长寿医学主题，从万方数据开放平台（AI HUB）批量抓中文期刊文献，
落成 corpus/literature-wf/*.jsonl，供 ark-api/evidence_ingest.py 入库
（source_system = 'wanfang_zh'）。

【接口事实（2026-11-13 真机验证）】
  · 认证 Header = X-Ca-AppKey（不是 X-App-Key；用错会误报 AUTH_PAYMENT_FAILED）
  · 检索端点 POST /openwanfang/getQuery，¥0.01/次
  · 单次 rows 上限 100 —— rows>100 返回**空数组**（不是报错，是硬限制）
  · 返回：documents[]，字段在 doc["Periodical"]；统计字段是驼峰 numFound
  · Title / Abstract / PeriodicalTitle 都是数组（中英双语），首元素为中文
  · 摘要可能为空数组，必须判空
  · 分页用 start 参数（实测 start=0 与 start=100 返回不相交的记录集）
  · 详见 ark-api/wfdata_client.py 头注释（含 2026-11-13 修正的 4 处实现缺陷）

【成本护栏】
检索按次计费（¥0.01/次）。本脚本在**发起调用之前**预扣预算：达到
--max-cost 上限立即停止后续调用（平台的扣费发生在调用成功时，事后止损就晚了）。
每次尝试（含失败重试）都计入调用数 —— 成本按上限口径记，宁可高估不低估。

【并发】
不同主题并行（ThreadPoolExecutor，--concurrency 路），同一主题内部**串行**翻页：
万方对同一检索式的高频翻页更敏感，同主题并发会打出乱序页并浪费配额。

【断点续传】
进度写在 <out-dir>/.harvest_progress.json（每页落一次）。重跑同一 out-dir 时：
  · 从各主题的 next_start 继续翻页，不重抓已抓过的页；
  · 去重登记表从已落盘的 jsonl 重建（文件即事实），故中断在页中间也不会重复计数。

用法：
  export WFDATA_APP_KEY=...
  python3 wfdata_harvest.py --limit 50 --topics anti_aging --rows 50   # 小批验证
  python3 wfdata_harvest.py --topics anti_aging epigenetics sarcopenia microbiome \\
      --max-cost 3 --concurrency 4                                       # 批次 1
"""
from __future__ import annotations

import argparse
import http.client
import json
import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import wfdata_client as wf  # noqa: E402  —— 需先注入 sys.path 才能 import
import wfdata_tiering as wt  # noqa: E402  —— A/B 分层判据的唯一真源

REPO_ROOT = HERE.parent
DEFAULT_OUT_DIR = REPO_ROOT / "corpus" / "literature-wf"
PROGRESS_NAME = ".harvest_progress.json"
INDEX_NAME = ".wf_index.json"
#: 被精度过滤剔除的记录（带剔除原因），供人工复核 —— 不静默丢弃。
REJECTED_NAME = "rejected.jsonl"

#: 单次 rows 上限。实测 rows>100 返回空数组（不报错）—— 静默返回 0 条，
#: 不设上限的话调用方会以为「这一页正好没数据」而漏掉整批记录。
MAX_ROWS = 100

#: 每次检索的单价（元/次）—— 与 wfdata_client.PRICE 同源，不另写魔法数。
UNIT_PRICE = wf.PRICE["getQuery"]

#: 中文期刊集合（OpenPeriodicalChi）。语料要的是**真中文**文献，
#: 故不用 OpenPeriodical（混合中英文）。
DEFAULT_COLLECTION = "OpenPeriodicalChi"


@dataclass(frozen=True)
class Topic:
    """一个检索主题。"""

    key: str
    label: str
    query: str
    #: 该检索式的总命中数（2026-11-13 实测 numFound），仅作参考与断点判据。
    expected_found: int = 0


#: 默认 8 个长寿医学主题。检索式与 numFound 均为 2026-11-13 实测值
#: （numFound 是加了 MachinedClassCode:R* 之后的实测值，与用户早期未加限定的
#:  数字不同 —— 后者是加过滤**之前**的命中数，见 .ai/FIX-wfdata-harvest.md）。
#:
#: 【检索式里的 MachinedClassCode:R* —— 服务端过滤，不额外计费】
#: R 类 = 医学（R1 预防医学/R2 中医/R3 基础医学/R5 内科/R6 外科/R7 妇产儿科/
#: R71 妇产/R73 肿瘤/R74 神经/R587 内分泌/R339 人体形态学…）。
#: 不加限定时检索会带出农业/化工/经济类期刊（油菜 BnNAC61、桑叶茶财会月刊…），
#: 与「长寿医学语料」完全无关。加 R* 后同一检索式的命中数下降但精度大幅上升，
#: 等于**在服务端就把沙子筛掉** —— 同样的调用次数换回更多可用记录。
#: 实测（抗衰老）：无限定 numFound 29,398（首分类为 R 仅 62/100）；
#: 加 R* 后同一检索式 numFound 15,858（任一含 R 100/100）。
#: 注意：通配只对 MachinedClassCode 有效，PeriodicalClassCode:R* 返回 0。
#:
#: 【全量抓取的成本量级】
#: 8 主题 numFound 合计 913,128 条 —— 全量抓完需约 9,131 次调用 = ¥91.3，
#: 超过账户余额（¥68）。故实际按批次抓（--limit 控制），不追全量。
CONFIG: dict[str, Topic] = {
    "anti_aging": Topic("anti_aging", "抗衰老",
                         "衰老 AND (抗衰 OR 增龄 OR 老化) AND MachinedClassCode:R*",
                         15_858),
    "epigenetics": Topic("epigenetics", "表观遗传",
                         "(表观遗传 OR 甲基化 OR 生物年龄) AND MachinedClassCode:R*",
                         50_815),
    "nad_mito": Topic("nad_mito", "NAD线粒体",
                      "(NAD OR 烟酰胺 OR 线粒体功能) AND MachinedClassCode:R*",
                      20_913),
    "sarcopenia": Topic("sarcopenia", "肌少症衰弱",
                        "(肌少症 OR 肌肉衰减 OR 衰弱 OR 骨质疏松) AND MachinedClassCode:R*",
                        147_406),
    "metabolic": Topic("metabolic", "糖尿病代谢",
                      "(糖尿病 OR 胰岛素抵抗 OR 代谢综合征) AND MachinedClassCode:R*",
                      496_004),
    "microbiome": Topic("microbiome", "肠道菌群",
                        "(肠道菌群 OR 微生物组 OR 益生菌) AND MachinedClassCode:R*",
                        33_914),
    "nutrition": Topic("nutrition", "营养补充",
                       "(营养干预 OR 膳食补充 OR 蛋白质摄入) AND MachinedClassCode:R*",
                       39_725),
    "cognition": Topic("cognition", "睡眠认知",
                              "(睡眠障碍 OR 认知功能 OR 阿尔茨海默) AND MachinedClassCode:R*",
                              98_485),
}

TOPIC_ALIASES = {"diabetes": "metabolic", "sleep_cognition": "cognition"}


# --------------------------------------------------------------------------
# 精度过滤（2026-11-13 精度验收方案）
#
# 【为什么要两层过滤】
#   第一层（服务端）：检索式里的 MachinedClassCode:R* —— 不额外计费、不占流量，
#     在平台侧就把非医学文献挡掉。
#   第二层（本地）：下面 4 条规则 —— 取回数据后再筛一次，抓取阶段就落地，
#     免得入库后再回头清洗（「数据掺进沙子还要去清除浪费时间」）。
#
# 【本地 4 条规则（实测剔除 36%，通过 64%）】
#   规则1 期刊分类号首选必须是 R 类 —— 挡住农业/化工/经济类期刊
#   规则2 标题排除通知类（稿约/启事/勘误…）—— 非研究性内容
#   规则3 刊名排除非医学领域（财会/园艺/畜牧/兽医/林业…）
#   规则4 必须有摘要 —— 无摘要的元数据价值低，先不要
# --------------------------------------------------------------------------

#: 规则1：期刊分类号（PeriodicalClassCode）首选必须以此开头（R = 医学）。
#:
#: 【判据真源是 ark-api/wfdata_tiering.py（commit 6bc0114，真机实测）】
#: 本文件**不另写一套**过滤逻辑 —— 判据只存在于 wfdata_tiering 一处，
#: 避免两处实现漂移（历史上已经漂移过一次：这里原本用的是
#: 「文章分类号任一含 R」，而正确的是「期刊分类号首选含 R」）。
#:
#: 下面几个常量只是 wt 的再导出，方便调用方少打一次包；
#: 真正的判据、剔除原因、黑名单一律走 wt.tier_of() / wt.classify()。
MEDICAL_CLASS_PREFIX = wt.MEDICAL_PREFIX
JUNK_TITLE_WORDS = wt.JUNK_TITLE_WORDS
JUNK_JOURNAL_WORDS = wt.JUNK_JOURNAL_WORDS
CORE_TAGS_STRICT = wt.CORE_STRICT
CORE_TAGS_ALL = wt.CORE_ALL

#: 两层输出的子目录名（与 wfdata_tiering.TIER_A / TIER_B 对应）。
TIER_A_DIR = "a_tier"
TIER_B_DIR = "b_tier"

#: 规则1 的两种口径（--journal-class）：
#:
#: 【journal —— 用户原方案】期刊分类号首选必须是 R 类。
#:   代价（2026-11-13 精度验收实测，100 条样本）：剔除 20 条「非 R 类期刊」的
#:   文章，其中约 11 条**是真实的长寿医学文献** —— 《国外医学（老年医学分册）》
#:   《中国科学（生命科学）》《生物工程学报》《中国组织化学与细胞化学杂志》
#:   《体育科学》《动物医学进展》等综合性/交叉学科刊，期刊主分类是 NQ/S8/G8/NT，
#:   但文章自身分类号是 R 类（且相当相关，如 SIRT6 抗衰老、Sarcopenia 增龄性变化）。
#:
#: 【article —— 放宽口径】文章自身分类号含 R 类即可。
#:   这与检索式里的服务端过滤 MachinedClassCode:R* 同源，等于把规则1 交给服务端做。
#:   代价：约 5% 的真垃圾会漏进来（《广东化工》野生枸杞多糖提取、
#:   《内蒙古林业》饮茶的学问、《商品与质量》防晒霜SPF值、《日用化学工业》
#:   抗衰老化妆品等 —— 这些刊的文章分类号里也混进了 R28 之类的营养类号）。
#:
#: 默认 journal（用户原方案）。两种口径的实测对比见 .ai/FIX-wfdata-harvest.md，
#: 改口径只需 --journal-class article，无需改代码。
JOURNAL_CLASS_JOURNAL = "journal"
JOURNAL_CLASS_ARTICLE = "article"


class BudgetExhausted(RuntimeError):
    """成本护栏触发：预算用尽，不再发起任何调用。"""


class FetchFailed(RuntimeError):
    """一页在重试若干次后仍失败。"""


class CostMeter:
    """调用计次 + 成本护栏（线程安全）。

    attempts 计**发起的调用尝试次数**（含失败重试）—— 失败重试同样打到了
    平台，理论上同样可能被计费，故按上限口径记成本，宁可高估不低估。
    successes 计成功返回的次数。
    """

    def __init__(self, max_cost: float, base_attempts: int = 0) -> None:
        if not math.isfinite(max_cost) or max_cost < 0 or base_attempts < 0:
            raise ValueError("成本上限须为有限非负数，历史调用数不得为负")
        self._lock = threading.Lock()
        self.max_cost = max_cost
        #: 本次运行的调用次数
        self.attempts = 0
        self.successes = 0
        self.stopped_by_guard = False
        #: 此前各次运行累计的调用次数（从进度文件读入）。
        #: 跨多次运行的成本口径必须是累计值 —— 分次报告会让总账对不上。
        self.base_attempts = base_attempts

    @property
    def cumulative_attempts(self) -> int:
        return self.base_attempts + self.attempts

    @property
    def cumulative_spent(self) -> float:
        return round(self.cumulative_attempts * UNIT_PRICE, 4)

    def reserve(self) -> bool:
        """预扣一次调用的预算。返回 False = 预算耗尽，调用方应立即停止。"""
        with self._lock:
            if self.max_cost > 0 and (self.cumulative_attempts + 1) * UNIT_PRICE > self.max_cost + 1e-9:
                self.stopped_by_guard = True
                return False
            self.attempts += 1
            return True

    def note_success(self) -> None:
        with self._lock:
            self.successes += 1

    @property
    def spent(self) -> float:
        return round(self.attempts * UNIT_PRICE, 4)


class Registry:
    """全局去重登记表 + 记录配额（线程安全）。

    去重键 = 万方文献原生 id（Periodical.Id）。跨主题重复的文献只保留**首次**
    出现的那一条（后续主题不再重复落盘），但会把主题归属记进索引 ——
    「一篇文献同时命中抗衰老与线粒体」本身是有价值的信息，丢掉可惜。

    两道配额：
      · raw_limit（--max-raw）—— 抓回来的**原始**条数上限（精度验收用：
        「抓 100 条原始记录，看过滤后剩多少」）。
      · limit（--limit）—— **通过过滤后**落盘的记录数上限，跨主题共享。
    任一配额用尽即置 exhausted，各主题线程随即停止翻页。
    """

    def __init__(self, limit: int | None, raw_limit: int | None = None) -> None:
        self._lock = threading.Lock()
        self.limit = limit
        self.raw_limit = raw_limit
        self.seen: dict[str, str] = {}            # doc_id -> 首次命中的主题 key
        self.topics_of: dict[str, set[str]] = {}  # doc_id -> 命中过的全部主题
        self.tier_of_doc: dict[str, str] = {}     # doc_id -> 所属层（A/B）
        self.written = 0                          # A 层落盘条数
        self.written_core = 0                     # B 层落盘条数
        self.raw_fetched = 0
        self.duplicates = 0
        self.rejected_by_reason: dict[str, int] = {}
        self.rejected_by_reason_a: dict[str, int] = {}
        self.rejected_by_reason_b: dict[str, int] = {}
        self.core_tag_hist: dict[str, int] = {}
        self.exhausted = False

    def admit(self, doc_id: str, topic_key: str) -> bool:
        """这条记录该不该落盘？返回 True = 落盘（首次见到）。"""
        with self._lock:
            if doc_id in self.seen:
                self.topics_of.setdefault(doc_id, set()).add(topic_key)
                self.duplicates += 1
                return False
            if self.limit is not None and self.written >= self.limit:
                self.exhausted = True
                return False
            self.seen[doc_id] = topic_key
            self.topics_of[doc_id] = {topic_key}
            self.written += 1
            return True

    def claim(self, doc_id: str, topic_key: str) -> bool:
        """首次见到该文献？返回 False = 之前已见过（跨主题重复，剔除统计也不重复计）。"""
        with self._lock:
            if doc_id in self.seen:
                self.topics_of.setdefault(doc_id, set()).add(topic_key)
                self.duplicates += 1
                return False
            self.seen[doc_id] = topic_key
            self.topics_of[doc_id] = {topic_key}
            return True

    def note_admitted_core(self) -> None:
        with self._lock:
            self.written_core += 1

    def note_tier(self, doc_id: str, tier: str) -> None:
        """记下该文献所属层（B 层同时属 A 层，索引里标 B —— 更严的那层）。"""
        with self._lock:
            self.tier_of_doc[doc_id] = {"A": wt.TIER_A, "B": wt.TIER_B}.get(tier, tier)

    def note_core_tags(self, tags: list[str]) -> None:
        with self._lock:
            for tag in tags:
                self.core_tag_hist[tag] = self.core_tag_hist.get(tag, 0) + 1

    def reserve_raw(self, count: int) -> int:
        """从原始抓取配额里取最多 count 个名额，返回实际可取数（0 = 配额用尽）。"""
        with self._lock:
            if self.raw_limit is None:
                self.raw_fetched += count
                return count
            remain = self.raw_limit - self.raw_fetched
            take = max(0, min(count, remain))
            self.raw_fetched += take
            if take == 0:
                self.exhausted = True
            return take

    def raw_remaining(self) -> int:
        """原始配额还剩多少（None = 不限）。

        翻页**之前**先问这个：配额刚好用完时再抓一页就是白花钱
        （reserve_raw 只能在拿到数据后才知道超没超，而钱已经花了）。
        """
        with self._lock:
            if self.raw_limit is None:
                return 1 << 30
            return max(0, self.raw_limit - self.raw_fetched)

    def note_reject(self, reason: str, tier: str = "A") -> None:
        """记一条剔除（按原因 + 层计数）。"""
        with self._lock:
            self.rejected_by_reason[reason] = self.rejected_by_reason.get(reason, 0) + 1
            bucket = (self.rejected_by_reason_a if tier == "A"
                      else self.rejected_by_reason_b)
            bucket[reason] = bucket.get(reason, 0) + 1

    def restore(self, doc_id: str, topic_key: str) -> None:
        """从已落盘文件重建登记表（断点续传用）。"""
        with self._lock:
            if doc_id not in self.seen:
                self.seen[doc_id] = topic_key
                self.topics_of[doc_id] = {topic_key}
                self.written += 1

    def topic_lists(self) -> dict[str, list[str]]:
        with self._lock:
            return {doc_id: sorted(tops) for doc_id, tops in self.topics_of.items()}

    def mark_exhausted_if_full(self) -> None:
        """续传时若已落盘条数已达上限，直接置位 exhausted —— 省掉一次白跑的调用。"""
        with self._lock:
            if self.limit is not None and self.written >= self.limit:
                self.exhausted = True


def _first_text(value: Any) -> str:
    """万方多值字段取首元素文本（与 wfdata_client._first 同语义）。"""
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    return str(value).strip() if value else ""


def record_class_codes(item: dict[str, Any]) -> dict[str, Any]:
    """从原始字段里取分类号与核心期刊标记。

    · class_codes            —— MachinedClassCode（本文中图分类号，可能多个）
    · periodical_class_code  —— PeriodicalClassCode[0]（**期刊**分类号，规则1 判据）
    · core_tags              —— CorePeriodical（ISTIC/PKU/CSCD/SCI/NJU/AMI… 完整集）
    · is_core_journal        —— 是否带**严格**核心标记（PKU/CSCD/SCI）—— B 层判据
    · is_core_journal_loose  —— 是否带任一核心标记（含 ISTIC）—— 只作统计参考

    【PeriodicalClassCode 实测有值（2026-11-13，10 条抽样零缺失）】
    规则1 用的是**期刊**分类号首选，而检索式里的 MachinedClassCode:R* 是
    **文章**分类号的「任一匹配」—— 两者不是一回事：
      · 一篇文章有 3~5 个分类号，只要其中一个是 R 就被服务端放行；
      · 故《园艺学报》的《果实成熟过程中的DNA甲基化调控研究进展》
        （文章分类号含 R，实测含 D919.2 法律类）能混进结果集。
    规则1 用期刊首选分类，正是为了堵这个漏洞。
    """
    raw = item.get("raw") or {}
    codes = raw.get("MachinedClassCode") or []
    if not isinstance(codes, list):
        codes = [codes]
    core = raw.get("CorePeriodical") or []
    if not isinstance(core, list):
        core = [core]
    core_tags = [str(c) for c in core]
    return {
        "class_codes": [str(c) for c in codes],
        "periodical_class_code": _first_text(raw.get("PeriodicalClassCode")),
        "core_tags": core_tags,
        "is_core_journal": any(c in CORE_TAGS_STRICT for c in core_tags),
        "is_core_journal_loose": any(c in CORE_TAGS_ALL for c in core_tags),
    }


def filter_tier_a(item: dict[str, Any],
                  journal_class: str = JOURNAL_CLASS_JOURNAL) -> str:
    """A 层（宽松）判据 —— **委托 wfdata_tiering.classify()**。

    返回剔除原因；空串 = 通过。判据真源在 wfdata_tiering（commit 6bc0114）。
    """
    if journal_class == JOURNAL_CLASS_ARTICLE:
        # 可选放宽口径（文章分类号含 R 即算医学，与服务端 R* 过滤同源）。
        # 默认不走 —— 用户已定稿「期刊分类号首选含 R」，实测最可靠。
        codes = record_class_codes(item)
        if not any(c.startswith(MEDICAL_CLASS_PREFIX) for c in codes["class_codes"]):
            return "pcc非R类:文章分类号无R类"
        return wt.classify(item.get("raw") or item) or ""
    return wt.classify(item.get("raw") or item) or ""


def filter_tier_b(item: dict[str, Any]) -> str:
    """B 层（严格）判据 —— **委托 wfdata_tiering.tier_of()**。

    返回剔除原因；空串 = 通过（属 B 层）。
    B 层 = A 层 + 核心期刊（PKU/CSCD/SCI/SSCI/A&HCI/NJU，**不含 ISTIC**）。
    """
    tier, reason = wt.tier_of(item.get("raw") or item)
    if tier is None:
        return reason or "未通过分层判据"
    if tier != wt.TIER_B:
        return "非核心期刊"
    return ""


def tier_of(item: dict[str, Any]) -> tuple[str | None, str | None]:
    """分层判定（委托 wfdata_tiering.tier_of）：返回 (层, 剔除原因)。"""
    return wt.tier_of(item.get("raw") or item)


def build_record(item: dict[str, Any], collection: str) -> dict[str, Any]:
    """一条万方文献 -> 落盘记录。

    【只放源派生字段】不放抓取时间戳、不放主题归属 ——
      · 时间戳会让同一篇文献每次抓取产出不同 checksum，入库即被冻结契约
        判为「内容已变」而跳过；
      · 主题归属（跨主题命中的第一方/第二方随并发调度变化）同理，
        故放 .wf_index.json，不放记录里。
    """
    abstract = (item.get("abstract") or "").strip()
    record: dict[str, Any] = {
        "doc_id": str(item.get("id") or ""),
        "title": (item.get("title") or "").strip(),
        "title_en": (item.get("title_en") or "").strip(),
        "abstract": abstract,
        "has_abstract": bool(abstract),
        "journal": (item.get("journal") or "").strip(),
        "journal_en": (item.get("journal_en") or "").strip(),
        "year": item.get("year"),
        "doi": (item.get("doi") or "").strip(),
        "authors": list(item.get("authors") or []),
        "keywords": list(item.get("keywords") or []),
        "language": (item.get("language") or "").strip(),
        "cited_count": item.get("cited_count") or 0,
        "has_fulltext": bool(item.get("has_fulltext")),
        "collection": collection,
        "source": "wanfang",
    }
    # 分类号与核心期刊标记入库保留 —— 后续训练/筛选时可按核刊再收窄，
    # 现在就把非核刊全丢了可惜（有些非核刊文章质量并不差）。
    record.update(record_class_codes(item))
    # 质量分（wfdata_tiering.quality_score）：PKU/CSCD/SCI/ISTIC + DOI + 基金
    # + 摘要长度 + 被引数。供后续按质量排序挑选训练样本。
    record["quality_score"] = wt.quality_score(item.get("raw") or item)
    return record


def _safe_error(exc: Exception) -> str:
    """错误可持久化，但上游可能回显认证值，必须在本边界去除。"""
    message = str(exc)
    if wf.APP_KEY:
        message = message.replace(wf.APP_KEY, "[REDACTED]")
    return f"{type(exc).__name__}: {message}"


def _fetch_page(topic: Topic, rows: int, start: int, collection: str,
                meter: CostMeter, retries: int, backoff: float,
                on_attempt: Callable[[], None] | None = None,
                on_failure: Callable[[str, int], None] | None = None
                ) -> tuple[list[dict], int]:
    """取一页；调用前记账，网络/解码失败重试，耗尽后保持该页游标。"""
    last_error = ""
    for attempt in range(1, retries + 1):
        if not meter.reserve():
            raise BudgetExhausted(f"累计成本护栏触发：上限 {meter.max_cost} 元")
        if on_attempt:
            on_attempt()
        try:
            res = wf.search_page(topic.query, collection=collection,
                                 rows=rows, start=start)
            meter.note_success()
            return res["items"], res["num_found"]
        except (wf.WfdataError, OSError, json.JSONDecodeError,
                UnicodeError, http.client.HTTPException) as exc:
            last_error = _safe_error(exc)
            if on_failure:
                on_failure(last_error, attempt)
            if attempt < retries:
                delay = backoff * (2 ** (attempt - 1))
                print(f"  [重试] {topic.label} start={start} 第 {attempt}/{retries} 次失败: "
                      f"{last_error}；{delay:.0f}s 后重试", file=sys.stderr, flush=True)
                time.sleep(delay)
    raise FetchFailed(f"{topic.label} start={start} 重试 {retries} 次仍失败: {last_error}")


def _store_page(topic: Topic, state: dict[str, Any], items: list[dict],
                args: argparse.Namespace, registry: Registry,
                a_fh: Any, b_fh: Any, out_dir: Path) -> tuple[int, int]:
    """调用方持有共享落盘锁；配额、文件和游标按实际消费记录同步推进。"""
    allowed = registry.reserve_raw(len(items))
    wrote_a = wrote_b = processed = 0
    rejected = []
    for item in items[:allowed]:
        if registry.exhausted or (args.topic_limit and state["written"] + wrote_a >= args.topic_limit):
            break
        doc_id = str(item.get("id") or "")
        if not doc_id:
            state["skipped_no_id"] += 1
            processed += 1
            continue
        record = build_record(item, args.collection)
        tier, reason = tier_of(item)
        admitted = (registry.claim(doc_id, topic.key) if tier is None
                    else registry.admit(doc_id, topic.key))
        if not admitted:
            if registry.exhausted:
                break
            processed += 1
            continue
        processed += 1
        if tier is None:
            reason = reason or "未通过分层判据"
            rejected.append({**record, "tier": None, "topic": topic.key, "reject_reason": reason})
            registry.note_reject(reason)
            continue
        a_fh.write(json.dumps({**record, "tier": wt.TIER_A}, ensure_ascii=False) + "\n")
        wrote_a += 1
        registry.note_core_tags(record.get("core_tags") or [])
        registry.note_tier(doc_id, tier)
        if tier == wt.TIER_B:
            b_fh.write(json.dumps({**record, "tier": wt.TIER_B}, ensure_ascii=False) + "\n")
            wrote_b += 1
            registry.note_admitted_core()
        registry.mark_exhausted_if_full()
    a_fh.flush()
    b_fh.flush()
    if rejected:
        with (out_dir / REJECTED_NAME).open("a", encoding="utf-8") as rfh:
            rfh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rejected)
    state["written"] += wrote_a
    state["written_core"] += wrote_b
    state["raw"] += allowed
    state["rejected"] += len(rejected)
    state["next_start"] += processed
    return wrote_a, wrote_b


def harvest_topic(topic: Topic, state: dict[str, Any], states: dict[str, dict[str, Any]],
                  args: argparse.Namespace, meter: CostMeter, registry: Registry,
                  out_dir: Path, lock: threading.Lock) -> None:
    """主题内串行请求；跨主题并发请求，页落盘串行，B 同时属于 A。"""
    a_path = out_dir / TIER_A_DIR / f"{topic.key}.jsonl"
    b_path = out_dir / TIER_B_DIR / f"{topic.key}.jsonl"
    started = time.monotonic()

    def checkpoint() -> None:
        with lock:
            write_index(out_dir, registry, list(CONFIG.values()))
            save_progress(out_dir, args, states, meter, registry)

    def failed_attempt(error: str, attempt: int) -> None:
        with lock:
            state["failed_pages"].append({"start": state["next_start"],
                "attempt": attempt, "error": error, "recovered": False})
            save_progress(out_dir, args, states, meter, registry)

    try:
        a_path.parent.mkdir(parents=True, exist_ok=True)
        b_path.parent.mkdir(parents=True, exist_ok=True)
        with a_path.open("a", encoding="utf-8") as a_fh, b_path.open("a", encoding="utf-8") as b_fh:
            while True:
                if registry.exhausted:
                    state["status"] = "limit_reached"
                    break
                if args.topic_limit and state["written"] >= args.topic_limit:
                    state["status"] = "topic_limit_reached"
                    break
                if registry.raw_remaining() <= 0:
                    state["status"] = "raw_limit_reached"
                    break
                start = state["next_start"]
                if state["found"] and start >= state["found"]:
                    state["status"] = "done"
                    break
                try:
                    items, num_found = _fetch_page(topic, min(args.rows, registry.raw_remaining()),
                        start, args.collection, meter, args.retries, args.backoff,
                        checkpoint, failed_attempt)
                except BudgetExhausted:
                    state["status"] = "budget_stopped"
                    break
                except FetchFailed as exc:
                    state["status"] = "failed"
                    print(f"  [失败] {exc}", file=sys.stderr, flush=True)
                    break
                with lock:
                    state["pages"] += 1
                    state["calls"] += 1
                    state["found"] = num_found
                    for failure in state["failed_pages"]:
                        if failure["start"] == start:
                            failure["recovered"] = True
                    wrote_a, wrote_b = _store_page(topic, state, items, args,
                        registry, a_fh, b_fh, out_dir)
                    write_index(out_dir, registry, list(CONFIG.values()))
                    save_progress(out_dir, args, states, meter, registry)
                    print(f"[{topic.label}] 第 {state['pages']} 页 | start={start} "
                        f"| 本页 {len(items)} | A层 {wrote_a} B层 {wrote_b} "
                        f"| 累计 A {state['written']} B {state['written_core']} "
                        f"| 总耗时 {time.monotonic() - started:.0f}s "
                        f"| 总命中 {num_found}", flush=True)
                if not items:
                    state["status"] = "done"
                    break
    except Exception as exc:
        state["status"] = "error"
        error = _safe_error(exc)
        state["failed_pages"].append({"start": state["next_start"], "error": error})
        print(f"  [异常] {topic.label}: {error}", file=sys.stderr, flush=True)
    finally:
        checkpoint()


def save_progress(out_dir: Path, args: argparse.Namespace,
                  states: dict[str, dict[str, Any]] | None = None,
                  meter: CostMeter | None = None,
                  registry: Registry | None = None) -> None:
    """进度落盘（每页一次）。states/meter/registry 为 None 时只更新 totals。"""
    path = out_dir / PROGRESS_NAME
    data: dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    data.setdefault("version", 1)
    data.setdefault("topics", {})
    if states is not None:
        for key, state in states.items():
            data["topics"][key] = state
        for legacy, canonical in TOPIC_ALIASES.items():
            if canonical in data["topics"]:
                data["topics"].pop(legacy, None)
    totals = data.setdefault("totals", {})
    if meter is not None:
        totals["api_attempts"] = meter.attempts
        totals["api_successes"] = meter.successes
        totals["cost_cny"] = meter.spent
        # 跨运行累计口径（分次报告会让总账对不上）
        totals["cumulative_attempts"] = meter.cumulative_attempts
        totals["cumulative_cost_cny"] = meter.cumulative_spent
    if registry is not None:
        totals["written"] = registry.written
        totals["written_core"] = registry.written_core
        totals["rejected_by_reason"] = dict(registry.rejected_by_reason)
        totals["duplicates_skipped"] = registry.duplicates
        data["rejected_topics"] = {
            doc_id: {"primary_topic": registry.seen[doc_id], "topics": topics}
            for doc_id, topics in registry.topic_lists().items()
            if doc_id not in registry.tier_of_doc}
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_states(out_dir: Path, topics: list[Topic]) -> dict[str, dict[str, Any]]:
    """读进度文件；没有就为每个主题建一个空状态。"""
    path = out_dir / PROGRESS_NAME
    saved: dict[str, Any] = {}
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8")).get("topics", {})
        except json.JSONDecodeError:
            saved = {}
    states: dict[str, dict[str, Any]] = {}
    for topic in topics:
        legacy = next((k for k, v in TOPIC_ALIASES.items() if v == topic.key), topic.key)
        prev = saved.get(topic.key, saved.get(legacy, {}))
        states[topic.key] = {
            "key": topic.key,
            "label": topic.label,
            "query": topic.query,
            "next_start": int(prev.get("next_start", 0)),
            "pages": int(prev.get("pages", 0)),
            "found": int(prev.get("found", 0)),
            "written": int(prev.get("written", 0)),
            "written_core": int(prev.get("written_core", 0)),
            "calls": int(prev.get("calls", 0)),
            "raw": int(prev.get("raw", 0)),
            "rejected": int(prev.get("rejected", 0)),
            "skipped_no_id": int(prev.get("skipped_no_id", 0)),
            "status": prev.get("status", "pending"),
            "failed_pages": list(prev.get("failed_pages", [])),
        }
    return states


def _jsonl_records(path: Path):
    """语料损坏须显式报错，不静默丢行。"""
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def _topic_paths(out_dir: Path, tier_dir: str, topic_key: str) -> list[Path]:
    keys = [topic_key] + [old for old, new in TOPIC_ALIASES.items() if new == topic_key]
    return [p for k in keys if (p := out_dir / tier_dir / f"{k}.jsonl").exists()]


def _sync_state_counts(out_dir: Path, states: dict[str, dict[str, Any]], registry: Registry) -> None:
    """落盘先于游标持久化；崩溃后按文件恢复配额，避免主题计数落后。"""
    for key, state in states.items():
        for tier_dir, count_key in ((TIER_A_DIR, "written"), (TIER_B_DIR, "written_core")):
            state[count_key] = len({str(r["doc_id"]) for path in _topic_paths(out_dir, tier_dir, key)
                                    for r in _jsonl_records(path) if r.get("doc_id")})
    rejected_path = out_dir / REJECTED_NAME
    counts = {key: 0 for key in states}
    legacy_owners = [key for key, state in states.items() if state["rejected"]]
    seen: set[str] = set()
    if rejected_path.exists():
        for record in _jsonl_records(rejected_path):
            doc_id = str(record.get("doc_id") or "")
            if not doc_id or doc_id in seen:
                continue
            seen.add(doc_id)
            owner = record.get("topic") or registry.seen.get(doc_id, "unknown")
            owner = TOPIC_ALIASES.get(owner, owner)
            if owner == "unknown":
                if len(legacy_owners) != 1:
                    raise ValueError("旧 rejected 缺少主题且无法唯一恢复归属，须先人工核对")
                owner = legacy_owners[0]
                registry.seen[doc_id] = owner
                registry.topics_of[doc_id].discard("unknown")
                registry.topics_of[doc_id].add(owner)
            if owner in counts:
                counts[owner] += 1
    for key, count in counts.items():
        states[key]["rejected"] = count


def restore_registry(out_dir: Path, topics: list[Topic], registry: Registry) -> int:
    """以所有已落盘 A/B/rejected 为事实，索引补回跨主题归属。"""
    expected_core: set[str] = set()
    for path in sorted((out_dir / TIER_A_DIR).glob("*.jsonl")):
        topic_key = TOPIC_ALIASES.get(path.stem, path.stem)
        for record in _jsonl_records(path):
            doc_id = str(record.get("doc_id") or "")
            if not doc_id:
                continue
            if any(tag in wt.CORE_STRICT for tag in record.get("core_tags", [])):
                expected_core.add(doc_id)
            if doc_id not in registry.seen:
                registry.restore(doc_id, topic_key)
                registry.note_core_tags(record.get("core_tags") or [])
                registry.note_tier(doc_id, wt.TIER_A)
            registry.topics_of[doc_id].add(topic_key)
    for path in sorted((out_dir / TIER_B_DIR).glob("*.jsonl")):
        for record in _jsonl_records(path):
            doc_id = str(record.get("doc_id") or "")
            if doc_id not in registry.tier_of_doc:
                raise ValueError(f"B 层记录不在 A 层: {doc_id}")
            if registry.tier_of_doc[doc_id] != wt.TIER_B:
                registry.note_admitted_core()
                registry.note_tier(doc_id, wt.TIER_B)
    missing_core = expected_core - {doc_id for doc_id, tier in registry.tier_of_doc.items()
                                    if tier == wt.TIER_B}
    if missing_core:
        raise ValueError(f"B 层缺少 {len(missing_core)} 条已落 A 层的核心文献，须从备份修复后再续传")
    index_path = out_dir / INDEX_NAME
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    memberships = index.get("doc_topics", {})
    progress_path = out_dir / PROGRESS_NAME
    progress = json.loads(progress_path.read_text(encoding="utf-8")) if progress_path.exists() else {}
    rejected_topics = progress.get("rejected_topics", {})
    rejected_path = out_dir / REJECTED_NAME
    if rejected_path.exists():
        for record in _jsonl_records(rejected_path):
            doc_id = str(record.get("doc_id") or "")
            if doc_id in registry.tier_of_doc:
                raise ValueError(f"A 层与 rejected 重叠: {doc_id}，须先清理旧错误输出")
            saved = memberships.get(doc_id, {})
            saved_rejected = rejected_topics.get(doc_id, {})
            topic_key = (record.get("topic") or saved_rejected.get("primary_topic")
                         or next(iter(saved.get("topics", [])), "unknown"))
            topic_key = TOPIC_ALIASES.get(topic_key, topic_key)
            if doc_id and registry.claim(doc_id, topic_key):
                registry.note_reject(record.get("reject_reason") or "未通过分层判据")
            if doc_id:
                registry.topics_of[doc_id].update(TOPIC_ALIASES.get(t, t)
                                                for t in saved_rejected.get("topics", []))
    for doc_id, saved in memberships.items():
        if doc_id in registry.seen:
            registry.topics_of[doc_id].update(TOPIC_ALIASES.get(t, t) for t in saved.get("topics", []))
    return registry.written


def write_index(out_dir: Path, registry: Registry, topics: list[Topic]) -> int:
    """仅索引已通过 A 层的文献；层名使用 wt 常量，保留全部主题归属。"""
    tiers = dict(registry.tier_of_doc)
    docs = {doc_id: {"topics": tops, "tier": tiers[doc_id]}
            for doc_id, tops in registry.topic_lists().items() if doc_id in tiers}
    payload = {"version": 3, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "topics": {t.key: t.label for t in topics}, "doc_topics": docs}
    path = out_dir / INDEX_NAME
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)
    return len(docs)


def print_summary(states: dict[str, dict[str, Any]], meter: CostMeter,
                  registry: Registry, out_dir: Path, elapsed: float) -> None:
    """结束统计：原始/通过/剔除条数、A/B 两层、剔除原因分布、核心标记分布、调用与成本。"""
    total_a = 0
    total_b = 0
    with_abstract = 0
    core_strict = 0
    core_loose = 0
    for tier_dir, is_core in ((TIER_A_DIR, False), (TIER_B_DIR, True)):
        for state in states.values():
            for path in _topic_paths(out_dir, tier_dir, state["key"]):
                for record in _jsonl_records(path):
                    if is_core:
                        total_b += 1
                    else:
                        total_a += 1
                        if record.get("has_abstract"):
                            with_abstract += 1
                        if record.get("is_core_journal"):
                            core_strict += 1
                        if record.get("is_core_journal_loose"):
                            core_loose += 1

    raw_total = sum(s["raw"] for s in states.values())
    rejected_total = sum(s["rejected"] for s in states.values())

    print("\n" + "=" * 70)
    print("=== 万方中文语料抓取统计（A+B 双层）===")
    print("=" * 70)
    print(f"{'主题':<13}{'原始':>7}{'A层':>7}{'B层':>7}{'剔除':>7}{'页':>5}{'调用':>6}{'总命中':>9}  状态")
    for state in states.values():
        print(f"{state['label']:<13}{state['raw']:>7}{state['written']:>7}"
              f"{state['written_core']:>7}{state['rejected']:>7}{state['pages']:>5}"
              f"{state['calls']:>6}{state['found']:>9}  {state['status']}")
    print("-" * 70)
    print(f"原始条数            : {raw_total}")
    print(f"A 层条数（宽松）    : {total_a}   -> wanfang_zh")
    print(f"B 层条数（严格）    : {total_b}   -> wanfang_zh_core")
    if raw_total:
        print(f"A 层过滤通过率      : {total_a / raw_total * 100:.1f}%")
        if total_a:
            print(f"B 层占 A 层比例     : {total_b / total_a * 100:.1f}%")
    print(f"剔除条数（未通过 A 层）: {rejected_total}")
    print(f"跨主题重复跳过      : {registry.duplicates}")
    if registry.rejected_by_reason_a:
        print("A 层剔除原因分布    :")
        for reason, count in sorted(registry.rejected_by_reason_a.items(),
                                    key=lambda kv: -kv[1]):
            share = (count / raw_total * 100) if raw_total else 0.0
            print(f"    {reason:<14} {count:>6}  ({share:.1f}%)")
    ratio = (with_abstract / total_a * 100) if total_a else 0.0
    print(f"A 层有摘要 / 比例   : {with_abstract} / {ratio:.1f}%")
    strict_ratio = (core_strict / total_a * 100) if total_a else 0.0
    loose_ratio = (core_loose / total_a * 100) if total_a else 0.0
    print(f"A 层严格核心 / 比例 : {core_strict} / {strict_ratio:.1f}%  (PKU/CSCD/SCI)")
    print(f"A 层宽松核心 / 比例 : {core_loose} / {loose_ratio:.1f}%  (含 ISTIC 等)")
    if registry.core_tag_hist:
        print("核心标记分布        :")
        for tag, count in sorted(registry.core_tag_hist.items(),
                                 key=lambda kv: -kv[1]):
            print(f"    {tag:<14} {count:>6}")
    print(f"无 id 丢弃          : {sum(s['skipped_no_id'] for s in states.values())}")
    print(f"实际调用次数        : {meter.attempts}"
          f"（成功 {meter.successes}，失败重试 {meter.attempts - meter.successes}）")
    print(f"实际成本            : ¥{meter.spent:.2f}（¥{UNIT_PRICE}/次 × {meter.attempts} 次）")
    if meter.base_attempts:
        print(f"累计调用次数        : {meter.cumulative_attempts} 次"
              f"（含此前各次运行 {meter.base_attempts} 次）")
        print(f"累计成本            : ¥{meter.cumulative_spent:.2f}")
    if meter.stopped_by_guard:
        print(f"⚠ 成本护栏触发：已达上限 ¥{meter.max_cost}")
    print(f"总耗时              : {elapsed:.0f}s")
    failures = [(s['label'], f) for s in states.values() for f in s['failed_pages']]
    if failures:
        print(f"\n⚠ 失败页 {len(failures)} 个（已记入 {PROGRESS_NAME}，重跑会从此重试）：")
        for label, f in failures:
            print(f"   {label} start={f['start']}: {f['error'][:90]}")
    print("=" * 70)


def print_titles(out_dir: Path, topics: list[Topic], count: int,
                 tier_dir: str = TIER_A_DIR) -> None:
    """打印通过过滤的**标题清单**（人工核对相关性用）。

    精度验收要看的是「留下来的这些是不是真的长寿医学文献」，
    所以标题 + 期刊 + 年份 + 核心标记列在一起，比翻整条记录快。
    """
    print(f"\n=== {tier_dir} 通过过滤的标题清单（最多 {count} 条）===")
    shown = 0
    for topic in topics:
        path = out_dir / tier_dir / f"{topic.key}.jsonl"
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if shown >= count:
                    print(f"  ...（其余标题见 {out_dir}/{tier_dir}/<主题>.jsonl）")
                    return
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                shown += 1
                core = "核刊" if record.get("is_core_journal") else "    "
                print(f"{shown:>3}. [{record.get('journal') or '—'} "
                      f"{record.get('year') or '—'} {core}] {record.get('title')}")


def print_samples(out_dir: Path, topics: list[Topic], count: int) -> None:
    """打印样例记录（人工核对中文摘要用）。"""
    print(f"\n=== 样例（最多 {count} 条）===")
    shown = 0
    for topic in topics:
        path = out_dir / TIER_A_DIR / f"{topic.key}.jsonl"
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if shown >= count:
                    return
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                shown += 1
                abstract = record.get("abstract") or ""
                print(f"\n[{shown}] {record.get('title')}")
                print(f"    doc_id  : {record.get('doc_id')}")
                print(f"    期刊    : {record.get('journal')} ({record.get('year')})")
                print(f"    DOI     : {record.get('doi') or '—'}")
                print(f"    主题    : {record.get('collection')}")
                print(f"    有摘要  : {record.get('has_abstract')}（{len(abstract)} 字）")
                if abstract:
                    print(f"    摘要    : {abstract[:160]}…")
                if record.get("keywords"):
                    print(f"    关键词  : {record['keywords'][:6]}")


def _clamp_rows(value: str) -> int:
    """把 --rows 钳到 [1, MAX_ROWS]。

    钳在 **argparse 的 type 层**（而不是 main 里）：rows>100 会被平台**静默**返回
    空数组（不报错），一旦绕过钳制就表现为「这一页正好没数据」—— 整批记录凭空
    消失且没有任何错误提示。放在解析层，任何调用入口都绕不过去。
    """
    try:
        rows = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--rows 必须是整数，收到 {value!r}") from None
    return max(1, min(rows, MAX_ROWS))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="万方中文医学语料批量抓取器（成本护栏 + 断点续传 + 跨主题去重）")
    parser.add_argument("--topics", nargs="*", type=lambda k: TOPIC_ALIASES.get(k, k), choices=sorted(CONFIG),
                        help="只抓指定主题（默认全部 8 个）")
    parser.add_argument("--topic-limit", type=int, default=0,
                        help="每个主题 A 层目标条数（含既有落盘，0 = 不限）")
    parser.add_argument("--limit", type=int, default=0,
                        help="通过过滤后落盘的记录数上限，跨主题共享（0 = 不限）")
    parser.add_argument("--max-raw", type=int, default=0,
                        help="抓回来的原始记录数上限（0 = 不限）。精度验收用："
                             "抓固定样本量（如 100 条原始记录）看过滤通过率")
    parser.add_argument("--strict-core", action="store_true",
                        help="严格模式：只要核心期刊（PKU/CSCD/ISTIC/EI/SCI 标记）")
    parser.add_argument("--journal-class", choices=[JOURNAL_CLASS_JOURNAL,
                                                    JOURNAL_CLASS_ARTICLE],
                        default=JOURNAL_CLASS_JOURNAL,
                        help="规则1 口径：journal=期刊分类号首选须为 R 类（默认）；"
                             "article=文章分类号含 R 类即可（与服务端 R* 过滤同源，召回更高）")
    parser.add_argument("--rows", type=_clamp_rows, default=MAX_ROWS,
                        help=f"每页条数（上限 {MAX_ROWS}；超过会被平台静默返回空数组）")
    parser.add_argument("--max-cost", type=float, default=10.0,
                        help="成本护栏：本次运行最多花多少钱（元，0 = 不限）")
    parser.add_argument("--concurrency", type=int, default=3,
                        help="并发主题数（同一主题内部始终串行翻页）")
    parser.add_argument("--retries", type=int, default=5,
                        help="单页失败重试次数")
    parser.add_argument("--backoff", type=float, default=1.0,
                        help="重试退避基数秒（指数退避）")
    parser.add_argument("--collection", default=DEFAULT_COLLECTION,
                        help=f"文献库（默认 {DEFAULT_COLLECTION}）")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR),
                        help=f"输出目录（默认 {DEFAULT_OUT_DIR}）")
    parser.add_argument("--samples", type=int, default=0,
                        help="结束后打印多少条样例记录")
    parser.add_argument("--titles", type=int, default=0,
                        help="结束后打印多少条通过过滤的标题（人工核对相关性）")
    parser.add_argument("--reset", action="store_true",
                        help="清空进度与已抓文件，从零开始")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印计划，不发任何请求")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.concurrency < 1:
        args.concurrency = 1
    if min(args.limit, args.topic_limit, args.max_raw, args.backoff) < 0 or args.retries < 1:
        raise ValueError("配额/退避不得为负，retries 必须至少为 1")
    if not math.isfinite(args.max_cost) or args.max_cost < 0:
        raise ValueError("max-cost 必须为有限非负数")
    topics = [CONFIG[k] for k in dict.fromkeys(args.topics or CONFIG)]

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.reset:
        for tier_dir in (TIER_A_DIR, TIER_B_DIR):
            for topic in topics:
                # 用别名映射同时清理新旧文件名（diabetes/metabolic、sleep_cognition/cognition），
                # 否则旧文件残留会被 restore_registry() 重新载入，--reset 形同虚设。
                for key in [topic.key] + [old for old, new in TOPIC_ALIASES.items()
                                          if new == topic.key]:
                    (out_dir / tier_dir / f"{key}.jsonl").unlink(missing_ok=True)
        (out_dir / PROGRESS_NAME).unlink(missing_ok=True)
        (out_dir / INDEX_NAME).unlink(missing_ok=True)
        (out_dir / REJECTED_NAME).unlink(missing_ok=True)
        print(f"[重置] 已清空 {out_dir} 下的进度与抓取文件")

    if args.dry_run:
        est_calls = 0
        for topic in topics:
            pages = (topic.expected_found + args.rows - 1) // args.rows
            est_calls += pages
        print(f"主题数     : {len(topics)}")
        for topic in topics:
            print(f"  {topic.label:<12} {topic.query}  (实测命中 {topic.expected_found:,})")
        print(f"每页条数   : {args.rows}")
        print(f"预计满量调用: {est_calls} 次 ≈ ¥{est_calls * UNIT_PRICE:.2f}")
        print(f"成本护栏   : ¥{args.max_cost}（最多 {int(args.max_cost / UNIT_PRICE) if args.max_cost > 0 else '∞'} 次调用）")
        print(f"输出目录   : {out_dir}")
        return 0

    if not wf.APP_KEY:
        print("✗ 未配置 WFDATA_APP_KEY", file=sys.stderr)
        print("  export WFDATA_APP_KEY=\"...\"  # 格式：应用ID_随机串_校验码",
              file=sys.stderr)
        return 1

    states = load_states(out_dir, topics)
    registry = Registry(limit=args.limit or None, raw_limit=args.max_raw or None)
    restored = restore_registry(out_dir, topics, registry)
    _sync_state_counts(out_dir, states, registry)
    registry.mark_exhausted_if_full()
    if restored:
        print(f"[续传] 从已落盘文件恢复 {restored} 条去重登记，"
              f"各主题从记录的 next_start 继续")
    # 跨运行累计成本：从进度文件取此前各次的调用次数
    prior_attempts = 0
    progress_path = out_dir / PROGRESS_NAME
    if progress_path.exists():
        try:
            prior_attempts = int(json.loads(
                progress_path.read_text(encoding="utf-8")
            ).get("totals", {}).get("cumulative_attempts", 0))
        except (json.JSONDecodeError, TypeError, ValueError):
            prior_attempts = 0
    meter = CostMeter(max_cost=args.max_cost, base_attempts=prior_attempts)
    if prior_attempts:
        print(f"[累计] 此前各次运行已用 {prior_attempts} 次调用 "
              f"（¥{prior_attempts * UNIT_PRICE:.2f}）")
    lock = threading.Lock()
    started = time.monotonic()

    print(f"主题 {len(topics)} 个 | 并发 {args.concurrency} | 每页 {args.rows} "
          f"| 记录上限 {args.limit or '不限'} | 成本上限 ¥{args.max_cost}")
    print("-" * 66)

    save_progress(out_dir, args, states, meter, registry)
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = {
            pool.submit(harvest_topic, topic, states[topic.key], states, args, meter,
                        registry, out_dir, lock): topic
            for topic in topics
        }
        for future in futures:
            future.result()

    elapsed = time.monotonic() - started
    save_progress(out_dir, args, states, meter, registry)
    index_size = write_index(out_dir, registry, topics)
    print_summary(states, meter, registry, out_dir, elapsed)
    print(f"索引: {out_dir / INDEX_NAME}（{index_size} 篇文献的主题归属）")
    print(f"进度: {out_dir / PROGRESS_NAME}")

    if args.samples:
        print_samples(out_dir, topics, args.samples)
    if args.titles:
        print_titles(out_dir, topics, args.titles)

    failed = any(s["status"] in ("failed", "error") for s in states.values())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
