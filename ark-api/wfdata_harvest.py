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
import os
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
import wfdata_slicing as ws  # noqa: E402  —— 年份切片的纯逻辑（检索式构造/分段/判定）
import wfdata_tiering as wt  # noqa: E402  —— A/B 分层判据的唯一真源

REPO_ROOT = HERE.parent


def _main_repo_root() -> Path | None:
    """worktree 里定位**主仓**根目录（.git 文件 -> gitdir -> common dir）。

    worktree 的 .git 是一个文件，内容形如 'gitdir: <main>/.git/worktrees/<name>'。
    由它可推出主仓根目录 —— 语料必须落在主仓，不能落在 worktree 里：
    corpus/ 被 gitignore，worktree 一清理语料连同去重索引一起消失，
    而且和主仓已有的 39,446 条无法合并去重。

    （与 wfdata_client._main_repo_root 同逻辑；客户端那份不动 ——
      本任务要求不改 wfdata_client.py 的既有行为。）
    """
    dot_git = REPO_ROOT / ".git"
    try:
        if dot_git.is_file():
            for line in dot_git.read_text(encoding="utf-8").splitlines():
                if line.startswith("gitdir:"):
                    gitdir = Path(line.split(":", 1)[1].strip())
                    common = gitdir.parent.parent      # <main>/.git
                    if common.name == ".git":
                        return common.parent            # <main>
    except OSError:
        pass
    return None


#: 语料输出目录 —— **主仓**的 corpus/literature-wf（worktree 里没有那份语料）。
DEFAULT_OUT_DIR = ((_main_repo_root() or REPO_ROOT) / "corpus" / "literature-wf")
PROGRESS_NAME = ".harvest_progress.json"
INDEX_NAME = ".wf_index.json"
#: 被精度过滤剔除的记录（带剔除原因），供人工复核 —— 不静默丢弃。
REJECTED_NAME = "rejected.jsonl"

#: 单次 rows 上限。实测 rows>100 返回空数组（不报错）—— 静默返回 0 条，
#: 不设上限的话调用方会以为「这一页正好没数据」而漏掉整批记录。
MAX_ROWS = 100

#: 每抓多少页重写一次**全量** .wf_index.json。
#: 实测（2026-11-16）：索引 267,063 条（17.81MB），
#:   json.load 0.92s + dumps 0.68s + Registry 全量拷贝 ≈ 每次 write_index 2-3s。
#: 最初每页写一次 → 进程 98.5% CPU、吞吐 0.2 次/秒（网络其实早返回了，卡在 CPU）。
#: 改成每页**追加**增量 journal（O(新增条数)），每 INDEX_SAVE_EVERY 页才做一次
#: 全量重写。全量重写放到结束/异常/显式 checkpoint 时做。
#: 索引只记主题归属，丢了可由 evidence_ingest 重扫语料重建；
#: 抓取进度仍每页落盘，不会重抓、不会多花钱。
INDEX_SAVE_EVERY = 50

#: 增量索引 journal —— 每页追加 {doc_id: [topics, tier]} 的新增部分，
#: 结束时与全量索引合并。避免每页 O(全库) 重写。
INDEX_JOURNAL_NAME = ".wf_index.journal.jsonl"

#: 每次检索的单价（元/次）—— 与 wfdata_client.PRICE 同源，不另写魔法数。
UNIT_PRICE = wf.PRICE["getQuery"]

#: 每 N 次调用打印一次累计成本（成本护栏要求「可观测」——不能只靠结束时才知道花超了）。
COST_REPORT_EVERY = 25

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
#: 【检索式里的 MachinedClassCode:R* —— 2026-11-16 已全部移除】
#: 原设计：R 类 = 医学，用服务端过滤把农业/化工/经济类期刊筛掉。
#: **废弃原因**：这与「分类号不能当领域边界」是同一个错误（误判档案已记）。
#: 实测反例（2026-11-16，同一检索式）：
#:   · anti_aging  带 R* 15,858  →  去掉 29,398（+85.4%）
#:   · senescence  带 R* 14,320  →  去掉 20,512（+43.2%）
#:   · telomere    带 R* 13,255  →  去掉 17,356（+30.9%）
#:   多出来的不是噪声，是**体育学报上的肌少症研究、食品刊上的多酚抗衰老研究**
#:   —— 长寿医学是多学科集合，这些正是要的语料。
#: 精度改由三层标注（relevance_level / pyramid_layers / hallmarks）承担，
#: 见 longevity_relevance.py。入口只排明确无关领域，不靠分类号拦。
#: 实测污染控制：cursor_mark 深翻 400 条，标题衰老语境命中率 24-35%
#: （深翻相关性下降是平台行为，必须靠入库后标注过滤，不是靠检索式）。
#:
#: 【全量抓取的成本量级】
#: 8 主题 numFound 合计 913,128 条 —— 全量抓完需约 9,131 次调用 = ¥91.3，
#: 超过账户余额（¥68）。故实际按批次抓（--limit 控制），不追全量。
CONFIG: dict[str, Topic] = {
    "anti_aging": Topic("anti_aging", "抗衰老",
                         "衰老 AND (抗衰 OR 增龄 OR 老化)",
                         15_858),
    "epigenetics": Topic("epigenetics", "表观遗传",
                         "(表观遗传 OR 甲基化 OR 生物年龄)",
                         50_815),
    "nad_mito": Topic("nad_mito", "NAD线粒体",
                      "(NAD OR 烟酰胺 OR 线粒体功能)",
                      20_913),
    "sarcopenia": Topic("sarcopenia", "肌少症衰弱",
                        "(肌少症 OR 肌肉衰减 OR 衰弱 OR 骨质疏松)",
                        147_406),
    "metabolic": Topic("metabolic", "糖尿病代谢",
                      "(糖尿病 OR 胰岛素抵抗 OR 代谢综合征)",
                      496_004),
    "microbiome": Topic("microbiome", "肠道菌群",
                        "(肠道菌群 OR 微生物组 OR 益生菌)",
                        33_914),
    "nutrition": Topic("nutrition", "营养补充",
                       "(营养干预 OR 膳食补充 OR 蛋白质摄入)",
                       39_725),
    "cognition": Topic("cognition", "睡眠认知",
                              "(睡眠障碍 OR 认知功能 OR 阿尔茨海默)",
                              98_485),

    # ==================================================================
    # 【2026-11-16 补齐 12 项衰老标志的两个空档】
    # 库内实测（84,857 行标注后，high 层）：
    #   H01_genomic   253 条  ← 最少
    #   H02_telomere  587 条  ← 第二少
    # 根因：HALLMARK_TOPIC_MAP 把 H01 和 H02 都映射到 telomere 一个主题，
    # 而 telomere 的检索式是「端粒 OR 端粒酶 OR 基因组不稳定 OR DNA损伤修复」，
    # 端粒词频远高，基因组不稳定的文献被淹没，实际只抓到 506 条。
    # 现在给 H01 独立主题。numFound 实测：
    #   'DNA损伤 AND 衰老'                                   919
    #   '(DNA损伤 OR DNA修复 OR 基因组不稳定) AND (衰老 OR 老化 OR 增龄)'  1,263
    # 中文该方向产出确实很少（这是中文语料的真实短板，不是检索问题），
    # 缺的那部分交给 PMC 英文全文补（英文该方向是热点）。
    # ==================================================================
    "genomic_instability": Topic(
        "genomic_instability", "基因组不稳定",
        "(DNA损伤 OR DNA修复 OR 基因组不稳定) AND (衰老 OR 老化 OR 增龄)",
        1_263),

    # H09_stem_cell 原先也寄生在 senescence 主题下（仅 835 条 high）。
    # 独立后 numFound 实测：
    #   '干细胞 AND 衰老'                                          1,817
    #   '(干细胞 OR 造血干细胞 OR 干细胞耗竭) AND (衰老 OR 老化 OR 增龄)'  2,144
    "stem_cell": Topic(
        "stem_cell", "干细胞耗竭",
        "(干细胞 OR 造血干细胞 OR 干细胞耗竭) AND (衰老 OR 老化 OR 增龄)",
        2_144),

    # ==================================================================
    # 以下 10 个主题为 2026-11-16 按 Longevity Pyramid 五层补齐
    #
    # 【为什么补】用户裁定「长寿医学是多学科集合，运动学、生活方式、成分学、
    #   心理学，等等都是考量的维度」。原 8 主题偏分子机制，两个明显缺口：
    #     · 心理学 / 睡眠 / 社会连接 —— 金字塔 L2「生活方式」的心理维度完全空白
    #     · 端粒 / 蛋白稳态 / 细胞衰老 —— 12 项衰老标志里中文产出最少的三项
    #   数据库实测证据（84,857 行标注后）：
    #     线粒体 14,136 条 vs 端粒 742 条 vs 基因组不稳定 506 条 —— 偏科严重
    #
    # 【检索式设计原则（三轮探测得出，记入误判档案）】
    #   学科名单独做检索词 = 把整个学科拉进来，不是长寿医学语料：
    #     · 「心理」单独 → 844,846 条（全学科噪声）
    #     · 「护理」「养老」单独 → 1,438,650 条
    #     · 「补益」「针灸」单独 → 162,896 条
    #   → 凡「学科名」类主题词，必须显式绑定衰老语境 (AGE)，
    #     否则主题词本身不能界定领域边界。
    #
    #   numFound 全部为 2026-11-16 实测值（探测成本 ¥0.34，三轮共 20 个候选）。
    # ==================================================================
    "psychology": Topic("psychology", "心理情绪",
                        "(心理 OR 抑郁 OR 焦虑 OR 压力 OR 孤独感)"
                        " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                        67_437),
    "sleep": Topic("sleep", "睡眠节律",
                   "(睡眠质量 OR 失眠 OR 睡眠障碍 OR 昼夜节律)"
                   " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                   12_118),
    "exercise": Topic("exercise", "运动干预",
                      "(运动干预 OR 有氧运动 OR 抗阻训练 OR 体力活动 OR 最大摄氧量)"
                      "",
                      80_547),
    "hormone": Topic("hormone", "激素内分泌",
                     "(更年期 OR 绝经 OR 睾酮 OR 性激素 OR 生长激素)"
                     " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                     8_607),
    "tcm": Topic("tcm", "中医养生",
                 "(中医养生 OR 治未病 OR 补益 OR 针灸)"
                 " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                 8_328),
    "skin_aging": Topic("skin_aging", "皮肤老化",
                        "(皮肤老化 OR 光老化 OR 皮肤衰老 OR 抗皱)",
                        4_573),
    "social": Topic("social", "社会连接",
                    "(社会支持 OR 社交 OR 社会孤立 OR 独居)"
                    " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                    6_996),
    "sensory": Topic("sensory", "感官功能",
                     "(听力下降 OR 视力下降 OR 嗅觉减退)"
                     " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                     1_577),
    "exposome": Topic("exposome", "环境暴露",
                      "(环境暴露 OR 内分泌干扰物 OR PM2.5 OR 持久性有机污染物)"
                      "",
                      7_307),
    "telomere": Topic("telomere", "端粒基因组",
                      "(端粒 OR 端粒酶 OR 基因组不稳定 OR DNA损伤修复)"
                      "",
                      13_255),
    "senescence": Topic("senescence", "细胞衰老",
                        "(细胞衰老 OR 衰老细胞 OR SASP)",
                        14_320),
    "proteostasis": Topic("proteostasis", "蛋白稳态",
                          "(自噬 OR 蛋白质稳态 OR 热休克蛋白 OR 蛋白酶体)"
                          " AND (衰老 OR 老年 OR 增龄 OR 高龄)",
                          3_730),
    "nutrient_sensing": Topic("nutrient_sensing", "营养感知",
                              "(mTOR OR AMPK OR 热量限制 OR 间歇性禁食)"
                              "",
                              14_376),
}

#: 金字塔五层 → 主题映射（用于覆盖率审计：哪一层还没有专属主题）
PYRAMID_TOPIC_MAP: dict[str, tuple[str, ...]] = {
    "L1_diagnostics": ("epigenetics", "telomere", "sensory", "exposome"),
    "L2_lifestyle": ("exercise", "sleep", "psychology", "social",
                     "nutrition", "tcm", "skin_aging"),
    "L3_supplements": ("nutrition", "microbiome", "nutrient_sensing"),
    "L4_pharmacological": ("metabolic", "nad_mito", "hormone",
                           "anti_aging", "sarcopenia"),
    # L5 实验性（机制层）：2026-11-16 补 genomic_instability / stem_cell
    # —— 这两项是 12 衰老标志里中文产出最少的，属机制研究，归 L5
    "L5_experimental": ("senescence", "proteostasis", "telomere", "cognition",
                        "genomic_instability", "stem_cell"),
}

#: 12 项衰老标志 → 主题映射（用于缺口审计）
HALLMARK_TOPIC_MAP: dict[str, tuple[str, ...]] = {
    # H01 原先与 H02 共用 telomere 主题 → 端粒词频淹没基因组不稳定，
    # 库内 high 仅 253 条。2026-11-16 拆出独立主题。
    "H01_genomic": ("genomic_instability",),
    "H02_telomere": ("telomere",),
    "H03_epigenetic": ("epigenetics",),
    "H04_proteostasis": ("proteostasis",),
    "H05_autophagy": ("proteostasis",),
    "H06_nutrient": ("nutrient_sensing",),
    "H07_mitochondria": ("nad_mito",),
    "H08_senescence": ("senescence",),
    # H09 原先寄生在 senescence 下（high 仅 835 条）→ 2026-11-16 独立
    "H09_stem_cell": ("stem_cell",),
    "H10_communication": ("psychology",),
    "H11_inflammation": ("anti_aging",),
    "H12_dysbiosis": ("microbiome",),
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
        """预扣一次调用的预算。返回 False = 预算耗尽，调用方应立即停止。

        ⚠️ 护栏口径是**本次运行**的花费（self.attempts），不是累计
        （self.cumulative_attempts）。2026-11-16 实测踩到：
        进度文件里累计 ¥36.31，`--max-cost 0.5` 一启动就 budget_stopped，
        因为 (36.31 + 1×0.01) > 0.5 立即成立，一次都没跑。
        语义应该是「这次最多花多少钱」，而不是「总共最多花多少钱」——
        共累计账由 cumulative_attempts / cumulative_spent 单独报告。
        """
        with self._lock:
            if self.max_cost > 0 and (self.attempts + 1) * UNIT_PRICE > self.max_cost + 1e-9:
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
        #: 被拒/主题归属集合的单调版本号。每次登记表变动 +1，
        #: 供 save_progress 判断 rejected_topics 是否需要重建（避免每页 O(N)）。
        self._rejected_epoch: int = 0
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
            self._rejected_epoch += 1
            self.rejected_by_reason[reason] = self.rejected_by_reason.get(reason, 0) + 1
            bucket = (self.rejected_by_reason_a if tier == "A"
                      else self.rejected_by_reason_b)
            bucket[reason] = bucket.get(reason, 0) + 1

    def restore(self, doc_id: str, topic_key: str) -> None:
        """从已落盘文件重建登记表（断点续传用）。"""
        with self._lock:
            self._rejected_epoch += 1
            if doc_id not in self.seen:
                self.seen[doc_id] = topic_key
                self.topics_of[doc_id] = {topic_key}
                self.written += 1

    def topic_lists(self) -> dict[str, list[str]]:
        with self._lock:
            return {doc_id: sorted(tops) for doc_id, tops in self.topics_of.items()}

    def rejected_version(self) -> int:
        """被拒集合的版本号 —— 供 save_progress 判断是否需要重建来龙去脉。

        ⚠️ 不能用 len(topics_of) 之类当判据：同一 doc_id 可能被多个主题命中，
        只新增主题不新增 doc_id 时集合仍会变。用单调自增计数最稳。
        """
        return self._rejected_epoch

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


def _offset_of(cursor: dict[str, Any]) -> int:
    """读游标的翻页偏移。

    两种游标两种字段名：
      · 主题级（老结构，向后兼容）-> ``next_start``
      · 年份切片（slices 子结构）  -> ``start``
    """
    value = cursor.get("next_start", cursor.get("start"))
    return int(value or 0)


def _advance_offset(cursor: dict[str, Any], delta: int) -> None:
    """推进游标的翻页偏移（字段名同 _offset_of）。"""
    if "next_start" in cursor:
        cursor["next_start"] = int(cursor.get("next_start") or 0) + delta
    else:
        cursor["start"] = int(cursor.get("start") or 0) + delta


def _store_page(topic: Topic, cursor: dict[str, Any], state: dict[str, Any],
                items: list[dict], args: argparse.Namespace, registry: Registry,
                a_fh: Any, b_fh: Any, out_dir: Path) -> tuple[int, int]:
    """调用方持有共享落盘锁；配额、文件和游标按实际消费记录同步推进。

    cursor 与 state 分开：
      · cursor —— **该检索式**的游标（next_start）。年份切片模式下每个切片
        有自己的游标，主题级 next_start 不再混用；
      · state  —— **主题级**计数器（written / raw / rejected …），跨切片共享。
    主题级模式下 cursor 就是 state（同一个 dict），行为与原来完全一致。
    """
    allowed = registry.reserve_raw(len(items))
    wrote_a = wrote_b = processed = 0
    rejected = []
    #: 本页新增落盘的 (doc_id, tier)，供增量索引 journal 追加（避免全量重写）
    added: list[tuple[str, str]] = []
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
        added.append((doc_id, tier))
        registry.mark_exhausted_if_full()
    a_fh.flush()
    b_fh.flush()
    if added:
        # 增量索引 journal —— O(本页新增) 而非 O(全库)，这是吞吐的关键
        with (out_dir / INDEX_JOURNAL_NAME).open("a", encoding="utf-8") as jf:
            jf.write(json.dumps(added, ensure_ascii=False,
                                separators=(",", ":")) + "\n")
    if rejected:
        with (out_dir / REJECTED_NAME).open("a", encoding="utf-8") as rfh:
            rfh.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rejected)
    state["written"] += wrote_a
    state["written_core"] += wrote_b
    state["raw"] += allowed
    state["rejected"] += len(rejected)
    _advance_offset(cursor, processed)
    return wrote_a, wrote_b


@dataclass
class HarvestContext:
    """一次抓取运行的共享上下文（游标之外的公共件）。

    save / index 由调用方在**持有 ctx.lock** 时调用 —— 它们自己不再加锁
    （threading.Lock 不可重入）。
    """

    args: argparse.Namespace
    meter: CostMeter
    registry: Registry
    out_dir: Path
    lock: threading.Lock
    rows: int
    #: 是否在 numFound 超平台上限时提前收手（年份切片模式为 True，主题级为 False）
    detect_oversize: bool
    #: 落盘进度（**不加锁** —— 由调用方在持有 ctx.lock 时调用）
    save: Callable[[], None]
    #: 写索引（**不加锁** —— 同上）
    index: Callable[[], None]
    #: 完整检查点（索引 + 进度，**自己加锁**）—— 发起请求前调用
    checkpoint: Callable[[], None]
    failed_attempt: Callable[[dict[str, Any], str, int], None]
    started: float


def _pump_pages(topic: Topic, query_topic: Topic, cursor: dict[str, Any],
                state: dict[str, Any], ctx: HarvestContext,
                a_fh: Any, b_fh: Any) -> str:
    """翻页抓**一个检索式**（主题级或某个年份切片），返回结束状态。

    【状态判定 —— 本次修的核心缺陷】
    平台在 start + rows > 6100 时返回 numFound=0 + 空数组，与「真的没数据」无法从
    返回值上区分。判据只能是**有没有翻过页**（ws.classify_page_end）：
        start == 0 且 0 条 -> done（检索式本身没命中）
        start >  0 且 0 条 -> platform_capped（平台掐断，**不是抓完**）
    原实现两种都置 done，于是 8 个主题各停在 ~6100 条却报「完成」。

    cursor 是该检索式的游标；state 是主题级计数器（见 _store_page 的说明）。
    """
    args = ctx.args
    meter = ctx.meter
    registry = ctx.registry
    while True:
        if registry.exhausted:
            cursor["status"] = "limit_reached"
            return cursor["status"]
        if args.topic_limit and state["written"] >= args.topic_limit:
            cursor["status"] = "topic_limit_reached"
            return cursor["status"]
        if registry.raw_remaining() <= 0:
            cursor["status"] = "raw_limit_reached"
            return cursor["status"]
        start = _offset_of(cursor)
        if cursor["found"] and start >= cursor["found"]:
            cursor["status"] = ws.STATUS_DONE
            return cursor["status"]
        if start >= ws.PLATFORM_START_CAP:
            cursor["status"] = ws.STATUS_PLATFORM_CAPPED
            return cursor["status"]
        try:
            items, num_found = _fetch_page(query_topic,
                min(ctx.rows, registry.raw_remaining(), ws.PLATFORM_START_CAP - start),
                start, args.collection,
                meter, args.retries, args.backoff, ctx.checkpoint,
                lambda error, attempt: ctx.failed_attempt(cursor, error, attempt))
        except BudgetExhausted:
            cursor["status"] = "budget_stopped"
            return cursor["status"]
        except FetchFailed as exc:
            cursor["status"] = "failed"
            print(f"  [失败] {exc}", file=sys.stderr, flush=True)
            return cursor["status"]
        with ctx.lock:
            cursor["calls"] += 1
            if num_found == 0:
                cursor["pages"] += 1
                # 平台深分页上限：numFound 归零但我们已经翻过页 —— 不是「抓完了」
                cursor["status"] = ws.classify_page_end(num_found, start)
                if start == 0:
                    cursor["found"] = 0
                ctx.save()
                return cursor["status"]
            if num_found > cursor["found"]:
                # 只增不减：平台被掐断时会把 numFound 归零报回来，不能让它
                # 覆盖掉真实的总命中数（否则报告里「还剩多少没抓到」就成了 0）。
                cursor["found"] = num_found
            if ctx.detect_oversize and start == 0 and cursor["found"] > ws.PLATFORM_START_CAP:
                # 这一片翻到 6100 就会被平台掐断 —— 交给上层改用 CitedCount 细分。
                #
                # 探查计 calls/成本，不计数据页，不落盘或推进游标。
                cursor["status"] = ws.STATUS_NEEDS_SPLIT
                ctx.save()
                return ws.STATUS_NEEDS_SPLIT
            cursor["pages"] += 1
            for failure in state["failed_pages"]:
                if (failure["start"] == start and
                        failure.get("slice") == cursor.get("slice_id")):
                    failure["recovered"] = True
            wrote_a, wrote_b = _store_page(topic, cursor, state, items, args,
                registry, a_fh, b_fh, ctx.out_dir)
            # ⚠️ 索引不再每页全量重写 —— 那会让 26 万条索引的序列化吃掉全部 CPU
            # （实测每页 +2~3s，吞吐被压到 0.2 次/秒）。_store_page 已经把本页
            # 新增条目追加到 .wf_index.journal.jsonl（O(新增条数)）。
            # 只在每 INDEX_SAVE_EVERY 页做一次全量合并，结束时再做最后一次。
            if cursor["pages"] % INDEX_SAVE_EVERY == 0:
                ctx.index()
            ctx.save()
            if meter.attempts % COST_REPORT_EVERY == 0:
                print(f"[成本] 累计 {meter.cumulative_attempts} 次 ≈ "
                      f"¥{meter.cumulative_spent:.2f}（本次 {meter.attempts} 次 "
                      f"¥{meter.spent:.2f}）", flush=True)
            print(f"[{query_topic.label}] 第 {cursor['pages']} 页 | start={start} "
                f"| 本页 {len(items)} | A层 {wrote_a} B层 {wrote_b} "
                f"| 累计 A {state['written']} B {state['written_core']} "
                f"| 耗时 {time.monotonic() - ctx.started:.0f}s "
                f"| 命中 {cursor['found']} | 成本 ¥{meter.cumulative_spent:.2f}",
                flush=True)
            if not items:
                # 还有命中数却拿不到数据 —— 平台没给全，不是抓完
                cursor["status"] = (ws.STATUS_PLATFORM_CAPPED if cursor["found"] > 0
                                    else ws.STATUS_DONE)
                ctx.save()
                return cursor["status"]


def harvest_topic(topic: Topic, state: dict[str, Any], states: dict[str, dict[str, Any]],
                  args: argparse.Namespace, meter: CostMeter, registry: Registry,
                  out_dir: Path, lock: threading.Lock) -> None:
    """主题内串行请求；跨主题并发请求，页落盘串行，B 同时属于 A。"""
    a_path = out_dir / TIER_A_DIR / f"{topic.key}.jsonl"
    b_path = out_dir / TIER_B_DIR / f"{topic.key}.jsonl"
    started = time.monotonic()

    def save() -> None:
        save_progress(out_dir, args, states, meter, registry)

    def index() -> None:
        write_index(out_dir, registry, list(CONFIG.values()))

    def checkpoint() -> None:
        """每页调一次。

        ⚠️ index() 绝不能每页做 —— write_index 要重建 26 万条 topic_lists
        （全量 dictcomp + sorted）再序列化 17.8MB，实测每次 2-3 秒；6 线程
        抢 GIL 直接压到 99% CPU、吞吐 0.2 次/秒（py-spy 实证）。
        节流到每 INDEX_SAVE_EVERY 页；save 保留每页（进度文件已降到约 120KB）。
        """
        with lock:
            # 首页必写 + 每 INDEX_SAVE_EVERY 页写一次。
            # 「首页必写」是为了让**只跑一两页**的场景（小主题、测试、
            # 配额快用尽时提前收手）也不会丢索引 —— 只靠取模的话
            # pages=1 时 1 % 50 != 0，索引永远不落盘。
            if (state.get("pages") or 0) == 1 or \
                    (state.get("pages") or 0) % INDEX_SAVE_EVERY == 0:
                index()
            save()

    def failed_attempt(cursor: dict[str, Any], error: str, attempt: int) -> None:
        with lock:
            state["failed_pages"].append({"start": cursor["next_start"],
                "attempt": attempt, "error": error, "recovered": False})
            save_progress(out_dir, args, states, meter, registry)

    ctx = HarvestContext(args=args, meter=meter, registry=registry, out_dir=out_dir,
                         lock=lock, rows=args.rows, detect_oversize=False,
                         save=save, index=index, checkpoint=checkpoint,
                         failed_attempt=failed_attempt, started=started)
    try:
        a_path.parent.mkdir(parents=True, exist_ok=True)
        b_path.parent.mkdir(parents=True, exist_ok=True)
        with a_path.open("a", encoding="utf-8") as a_fh, b_path.open("a", encoding="utf-8") as b_fh:
            # 主题级模式下 cursor 就是 state —— next_start/found 等字段原地推进，
            # 与改造前行为一致。
            _pump_pages(topic, topic, state, state, ctx, a_fh, b_fh)
    except Exception as exc:
        state["status"] = "error"
        error = _safe_error(exc)
        state["failed_pages"].append({"start": state["next_start"], "error": error})
        print(f"  [异常] {topic.label}: {error}", file=sys.stderr, flush=True)
    finally:
        checkpoint()



# --------------------------------------------------------------------------
# 年份切片模式（2026-11-15 新增）
#
# 【要解决的问题】
# 万方对**同一检索式**的深分页有硬上限：start + rows > 6100 时返回 numFound=0 + 空数组。
# 主题级抓取因此停在 ~6100 条（8 主题共 4.9 万 / 真实 91.3 万），却被记成「done」。
# 这是假性抓尽 —— 平台限制被误读成「没有更多数据」。
#
# 【做法】
# 逐年切片：(原式) AND PublishYear:{年}；单年命中大多 < 6100，可完整抓完。
# 仍超限的年份按 CitedCount 细分，**必须带「引用数缺失」支**（NOT CitedCount:[* TO *]）
# —— 没有 CitedCount 的记录（约占 20%）不参与区间匹配，不单独抓就会静默丢弃。
# --------------------------------------------------------------------------

#: 切片游标的初始状态。
def _slice_cursor(year: int, bands: tuple[ws.CitedBand, ...]) -> dict[str, Any]:
    return {"start": 0, "found": 0, "pages": 0, "calls": 0,
            "status": ws.STATUS_PENDING, "depth": len(bands), "year": year,
            "query": "", "slice_id": ""}


def _slice_label(topic: Topic, year: int, bands: tuple[ws.CitedBand, ...]) -> str:
    if not bands:
        return f"{topic.label}·{year}"
    return f"{topic.label}·{year}#{bands[-1].label()}"


def _record_oversized(slice_progress: dict[str, Any], topic: Topic, year: int,
                      slice_id: str, bands: tuple[ws.CitedBand, ...],
                      found: int, query: str) -> None:
    """记一条「切不动」的切片 —— 交给运维，**不静默丢**（重复记录只留一条）。"""
    entries = slice_progress["oversized_slices"]
    if any(e.get("slice_id") == slice_id and e.get("topic") == topic.key
           for e in entries):
        return
    entries.append({"topic": topic.key, "label": topic.label, "year": year,
                    "slice_id": slice_id, "query": query, "num_found": found,
                    "depth": len(bands),
                    "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def _record_coverage_gap(slice_progress: dict[str, Any], topic: Topic, year: int,
                         slice_id: str, parent_found: int, covered: int) -> None:
    """记「分段没盖住全部命中」的缺口。

    正常情况下子片命中数之和 == 父片命中数（分段是**划分**，不是抽样）。
    对不上就说明有记录落在所有分段之外（典型：区间语义没覆盖到的字段值）——
    这属于「静默丢失」，必须显式记下来。
    """
    entries = slice_progress["coverage_gaps"]
    entries[:] = [e for e in entries
                  if not (e.get("slice_id") == slice_id and e.get("topic") == topic.key)]
    if covered == parent_found:
        return
    entries.append({"topic": topic.key, "label": topic.label, "year": year,
                    "slice_id": slice_id, "parent_found": parent_found,
                    "covered": covered, "missing": parent_found - covered,
                    "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S")})


def _split_slice(topic: Topic, year: int, bands: tuple[ws.CitedBand, ...],
                 cursor: dict[str, Any], ctx: HarvestContext,
                 state: dict[str, Any], slice_progress: dict[str, Any],
                 a_fh: Any, b_fh: Any) -> str:
    """本片超限（或属于固定细分的支）-> 切成子片并递归。

    细分规则（2026-11-15 实测修订，见 wfdata_slicing 模块头注释）：
      · 年切片 -> 按固定边界切成被引分段（[5,20] / [21,50] / [51,*]）；
        min_cited=0 时**额外**加一支 ``NOT CitedCount:[* TO *]``
        （带被引数下限时「字段缺失」那批已被区间条件排除，不需要这一支）
      · 段仍超限 -> 对半切（有限区间）/ 几何切（开放上界）
      · 缺失支   -> 切不动（没有 CitedCount 可切）；仍超限则记 oversized_slices
      · 深度超过 3 -> 记 oversized_slices（**不静默丢**）
    """
    parent_found = cursor["found"]
    if len(bands) >= ws.MAX_SLICE_DEPTH:
        with ctx.lock:
            _record_oversized(slice_progress, topic, year, cursor["slice_id"],
                              bands, parent_found, cursor.get("query", ""))
            cursor["status"] = ws.STATUS_OVERSIZED
            ctx.save()
        return ws.STATUS_OVERSIZED
    children = ws.split_slice_bands(bands, ctx.args.min_cited)
    if not children:
        with ctx.lock:
            _record_oversized(slice_progress, topic, year, cursor["slice_id"],
                              bands, parent_found, cursor.get("query", ""))
            cursor["status"] = ws.STATUS_OVERSIZED
            ctx.save()
        return ws.STATUS_OVERSIZED
    statuses = []
    covered = 0
    for child in children:
        child_status = _harvest_slice_tree(topic, year, child, ctx, state,
                                           slice_progress, a_fh, b_fh)
        statuses.append(child_status)
        child_cursor = slice_progress["slices"][topic.key][ws.slice_id_for(year, child)]
        covered += child_cursor["found"]
    with ctx.lock:
        cursor["status"] = (ws.STATUS_SUBDIVIDED
                             if all(s in (ws.STATUS_DONE, ws.STATUS_OVERSIZED, ws.STATUS_SUBDIVIDED)
                                    for s in statuses)
                             else ws.STATUS_NEEDS_SPLIT)
        child_cursors = [slice_progress["slices"][topic.key][ws.slice_id_for(year, c)]
                         for c in children]
        if all(c.get("calls", 0) > 0 or c.get("found", 0) > 0 for c in child_cursors):
            _record_coverage_gap(slice_progress, topic, year, cursor["slice_id"],
                                 parent_found, covered)
        ctx.save()
    return cursor["status"]


def _harvest_slice_tree(topic: Topic, year: int, bands: tuple[ws.CitedBand, ...],
                         ctx: HarvestContext, state: dict[str, Any],
                         slice_progress: dict[str, Any],
                         a_fh: Any, b_fh: Any) -> str:
    """处理一个切片（年切片 / CitedCount 子段）；超限就细分后递归。

    返回该切片的状态字符串。
    """
    slice_id = ws.slice_id_for(year, bands)
    topic_slices = slice_progress["slices"].setdefault(topic.key, {})
    cursor = topic_slices.get(slice_id)
    if cursor is None:
        cursor = _slice_cursor(year, bands)
        topic_slices[slice_id] = cursor
    cursor["slice_id"] = slice_id
    if cursor["status"] in (ws.STATUS_DONE, ws.STATUS_OVERSIZED):
        return cursor["status"]

    query = ws.build_slice_query(topic.query, year, bands, ctx.args.min_cited)
    cursor["query"] = query
    slice_topic = Topic(topic.key, _slice_label(topic, year, bands), query, 0)

    if cursor["status"] in (ws.STATUS_NEEDS_SPLIT, ws.STATUS_SUBDIVIDED):
        return _split_slice(topic, year, bands, cursor, ctx, state,
                            slice_progress, a_fh, b_fh)
    status = _pump_pages(topic, slice_topic, cursor, state, ctx, a_fh, b_fh)
    if status != ws.STATUS_NEEDS_SPLIT:
        return status
    return _split_slice(topic, year, bands, cursor, ctx, state,
                        slice_progress, a_fh, b_fh)


def _sync_topic_counters(state: dict[str, Any],
                         topic_slices: dict[str, dict[str, Any]]) -> None:
    """把切片级计数汇总到主题级状态（topics 结构保持向后兼容）。

    · found 只统计**年切片**（depth 0）—— 子片的命中数是年切片的子集，累加会重复计。
    · pages 统计数据页；calls 包含父片探查调用。
    """
    year_slices = [c for c in topic_slices.values() if c.get("depth") == 0]
    state["found"] = sum(int(c.get("found") or 0) for c in year_slices)
    state["pages"] = sum(int(c.get("pages") or 0) for c in topic_slices.values())
    state["calls"] = sum(int(c.get("calls") or 0) for c in topic_slices.values())


def _topic_status(topic_slices: dict[str, dict[str, Any]]) -> str:
    """由各切片状态汇总出主题级状态。"""
    statuses = [c.get("status") for c in topic_slices.values()]
    if not statuses:
        return "pending"
    if any(s in ("failed", "error") for s in statuses):
        return "failed"
    if "budget_stopped" in statuses:
        return "budget_stopped"
    if any(s in ("limit_reached", "raw_limit_reached", "topic_limit_reached")
           for s in statuses):
        return "limit_reached"
    if all(s in (ws.STATUS_DONE, ws.STATUS_SUBDIVIDED)
           for s in statuses):
        return "done"
    return "partial"


def harvest_year_slices(topic: Topic, state: dict[str, Any],
                        states: dict[str, dict[str, Any]], args: argparse.Namespace,
                        meter: CostMeter, registry: Registry, out_dir: Path,
                        lock: threading.Lock,
                        slice_progress: dict[str, Any]) -> None:
    """年份切片模式：逐年切片、逐片独立游标，跨主题并发。"""
    a_path = out_dir / TIER_A_DIR / f"{topic.key}.jsonl"
    b_path = out_dir / TIER_B_DIR / f"{topic.key}.jsonl"
    started = time.monotonic()
    topic_slices = slice_progress["slices"].setdefault(topic.key, {})

    def save() -> None:
        save_progress(out_dir, args, states, meter, registry,
                      slices=slice_progress["slices"],
                      oversized=slice_progress["oversized_slices"],
                      gaps=slice_progress["coverage_gaps"])

    def index() -> None:
        write_index(out_dir, registry, list(CONFIG.values()))

    def checkpoint() -> None:
        """每页调一次（年份切片模式）。

        ⚠️ 同普通模式：index() 每页做会重建 26 万条索引并序列化 17.8MB，
        实测 2-3 秒/次，是 99% CPU 的真根因（py-spy 实证）。节流到
        每 INDEX_SAVE_EVERY 页；save 每页保留。
        """
        with lock:
            _pages = sum(int(c.get("pages") or 0) for c in topic_slices.values())
            # 首页必写 + 每 INDEX_SAVE_EVERY 页一次（理由同普通模式）
            if _pages == 1 or (_pages % INDEX_SAVE_EVERY == 0 and _pages > 0):
                index()
            save()

    def failed_attempt(cursor: dict[str, Any], error: str, attempt: int) -> None:
        with lock:
            state["failed_pages"].append({"start": _offset_of(cursor),
                "attempt": attempt, "error": error, "recovered": False,
                "slice": cursor.get("slice_id", "")})
            save_progress(out_dir, args, states, meter, registry,
                          slices=slice_progress["slices"],
                          oversized=slice_progress["oversized_slices"],
                          gaps=slice_progress["coverage_gaps"])

    ctx = HarvestContext(args=args, meter=meter, registry=registry, out_dir=out_dir,
                         lock=lock, rows=args.year_rows, detect_oversize=True,
                         save=save, index=index, checkpoint=checkpoint,
                         failed_attempt=failed_attempt, started=started)
    try:
        a_path.parent.mkdir(parents=True, exist_ok=True)
        b_path.parent.mkdir(parents=True, exist_ok=True)
        with a_path.open("a", encoding="utf-8") as a_fh, b_path.open("a", encoding="utf-8") as b_fh:
            for year in range(args.year_from, args.year_to + 1):
                if registry.exhausted:
                    state["status"] = "limit_reached"
                    break
                status = _harvest_slice_tree(topic, year, (), ctx, state,
                                             slice_progress, a_fh, b_fh)
                if status in ("budget_stopped", "failed"):
                    break
            _sync_topic_counters(state, topic_slices)
            state["status"] = _topic_status(topic_slices)
            if (state["status"] == "done" and
                    any(g.get("topic") == topic.key for g in slice_progress["coverage_gaps"])):
                state["status"] = "partial"
    except Exception as exc:
        state["status"] = "error"
        error = _safe_error(exc)
        state["failed_pages"].append({"start": state["next_start"], "error": error})
        print(f"  [异常] {topic.label}: {error}", file=sys.stderr, flush=True)
    finally:
        checkpoint()


def print_slice_report(slice_progress: dict[str, Any], meter: CostMeter,
                       states: dict[str, dict[str, Any]], elapsed: float) -> None:
    """结束打印：切了多少片、抓完多少、超限跳过多少、累计成本、超限清单。

    还必须回答运维最关心的问题：**还差多少没抓到**（要不要再充钱）。
    故按主题给出「实测总量 / 已抓 / 完成率 / 剩余」。

    超限清单**必须打印** —— 运维要知道哪里还没榨干，否则「抓完了」又是假话。
    """
    slices = slice_progress.get("slices") or {}
    oversized = slice_progress.get("oversized_slices") or []
    gaps = slice_progress.get("coverage_gaps") or []
    all_cursors = [c for topic_slices in slices.values() for c in topic_slices.values()]
    leaves = [c for c in all_cursors if c.get("status") == ws.STATUS_DONE]
    capped = [c for c in all_cursors if c.get("status") == ws.STATUS_PLATFORM_CAPPED]

    print("\n" + "=" * 70)
    print("=== 万方年份切片报告 ===")
    print("=" * 70)
    print(f"切片记录总数    : {len(all_cursors)}")
    print(f"实际抓完的切片  : {len(leaves)}")
    print(f"平台截断的切片  : {len(capped)}")
    print(f"超限跳过        : {len(oversized)}")
    print(f"覆盖缺口        : {len(gaps)}")
    print(f"本次调用次数    : {meter.attempts}（成功 {meter.successes}）")
    print(f"本次实际花费    : ¥{meter.spent:.2f}（¥{UNIT_PRICE}/次）")
    total_a = sum(int(s.get("written") or 0) for s in states.values())
    total_b = sum(int(s.get("written_core") or 0) for s in states.values())
    print(f"语料累计 A 层   : {total_a} 条")
    print(f"语料累计 B 层   : {total_b} 条")
    if meter.base_attempts:
        print(f"累计调用次数    : {meter.cumulative_attempts} 次"
              f"（含此前各次运行 {meter.base_attempts} 次）")
        print(f"累计成本        : ¥{meter.cumulative_spent:.2f}")
    if meter.stopped_by_guard:
        print(f"⚠ 成本护栏触发：已达上限 ¥{meter.max_cost}")

    # 各主题完成率：分母 = 该主题的实测总命中，分子 = 实际抓回的原始条数（跨运行累计）。
    #
    # ⚠️ 口径陷阱（2026-11-16 实测踩到）：分母原先固定用 CONFIG 里的
    # expected_found —— 那是**设计主题表时测的静态值**。检索式一旦改动
    # （比如移除 MachinedClassCode:R* 后命中涨 85%），分母就过期了，
    # 于是出现「完成率 191.4%」这种看起来像重复抓取的假象。
    # 实测：genomic_instability 抓 2,417 > expected_found 1,263，但文件里
    # 654 行 / 654 个唯一 doc_id / 0 重复 —— 抓取完全干净，纯粹是分母过期。
    #
    # 修法：优先用**活体测量值**（切片里的 num_found 之和，即本次真跑出来的命中数），
    # 取不到才退回 expected_found，并在超过 105% 时明确标注「分母过期」，
    # 不要让人误读成数据重复。
    def _live_total(topic_key: str) -> int:
        """本次运行实测到的该主题命中总数（各顶层年切片 num_found 之和）。"""
        rows = slices.get(topic_key) or {}
        return sum(int(c.get("found") or 0) for c in rows.values()
                   if c.get("depth") == 0)

    print("-" * 70)
    print(f"{'主题':<13}{'总命中':>11}{'实际抓取':>10}{'完成率':>8}{'剩余':>10}  A层/B层")
    grand_total = grand_fetched = 0
    stale_denom: list[str] = []
    for key, state in states.items():
        topic = CONFIG.get(key)
        static_total = int(topic.expected_found) if topic else 0
        live = _live_total(key)
        total = live or static_total
        fetched = int(state.get("raw") or 0)
        rate = (fetched / total * 100) if total else 0.0
        if rate > 105.0:
            # 抓取数超过命中数 —— 几乎一定是分母过期（检索式已改），不是重复
            stale_denom.append(f"{state.get('label', key)}({rate:.1f}%)")
        remain = max(0, total - fetched)
        grand_total += total
        grand_fetched += fetched
        print(f"{state.get('label', key):<13}{total:>11,}{fetched:>10,}"
              f"{rate:>7.1f}%{remain:>10,}  "
              f"{state.get('written', 0)}/{state.get('written_core', 0)}")
    if stale_denom:
        print()
        print("⚠ 完成率 >105% 的主题：" + "、".join(stale_denom))
        print("  这是**分母过期**（主题表的 expected_found 是改检索式前测的），")
        print("  不是重复抓取。核对方式：文件行数 == 唯一 doc_id 数即说明无重复。")
    grand_rate = (grand_fetched / grand_total * 100) if grand_total else 0.0
    print("-" * 70)
    print(f"{'全库合计':<13}{grand_total:>11,}{grand_fetched:>10,}{grand_rate:>7.1f}%"
          f"{max(0, grand_total - grand_fetched):>10,}")
    # 切片口径（本次计划覆盖的年切片命中数之和）—— 与主题口径可能有细微差异
    # （按年切片的检索式与原式不完全等价），故单列一行供对照
    slice_total = sum(int(c.get("found") or 0) for topic_slices in slices.values()
                      for c in topic_slices.values() if c.get("depth") == 0)
    slice_fetched = sum(_offset_of(c) for topic_slices in slices.values()
                        for c in topic_slices.values()
                        if c.get("status") == ws.STATUS_DONE)
    if slice_total:
        print(f"（切片口径：计划内命中 {slice_total:,}，"
              f"已抓 {slice_fetched:,}，完成率 "
              f"{slice_fetched / slice_total * 100:.1f}%）")
    print(f"总耗时          : {elapsed:.0f}s")

    # 覆盖核对：被细分的年切片，逐个核对「父片 found vs 子片 found 之和」。
    # 差值非 0 = 有记录既没被父片抓到、也没被子片覆盖 —— 必须报警。
    subdivided = [(key, c) for key, topic_slices in slices.items()
                  for c in topic_slices.values()
                  if c.get("depth") == 0 and c.get("status") == ws.STATUS_SUBDIVIDED]
    if subdivided:
        print("\n覆盖核对（父片 found vs 子片 found 之和）：")
        print(f"{'主题':<12}{'年份':>6}{'父片':>9}{'子片合计':>10}{'差值':>8}  子片数")
        for topic_key, parent in sorted(subdivided, key=lambda pair: (pair[0],
                                                         pair[1].get("year", 0))):
            topic_slices = slices[topic_key]
            children = [c for c in topic_slices.values()
                        if c.get("depth") == 1 and c.get("year") == parent.get("year")]
            covered = sum(int(c.get("found") or 0) for c in children)
            diff = int(parent.get("found") or 0) - covered
            flag = "" if diff == 0 else "  ⚠ 有记录没被抓到"
            label = states.get(topic_key, {}).get("label", topic_key)
            print(f"{label:<12}{parent.get('year'):>6}"
                  f"{parent.get('found', 0):>9,}{covered:>10,}{diff:>8,}"
                  f"  {len(children)}{flag}")
    if oversized:
        print(f"\n⚠ 超限未榨干的切片 {len(oversized)} 个（主题 / 年份 / 命中数）：")
        for entry in oversized:
            print(f"   {entry.get('label', ''):<12} {entry.get('year')}  "
                  f"numFound={entry.get('num_found')}  深度={entry.get('depth')}  "
                  f"切片={entry.get('slice_id')}")
    if gaps:
        print(f"\n⚠ 覆盖缺口 {len(gaps)} 处（分段之和与父片命中数不一致）：")
        for entry in gaps:
            print(f"   {entry.get('label', ''):<12} {entry.get('year')}  "
                  f"父片={entry.get('parent_found')} 已覆盖={entry.get('covered')} "
                  f"缺={entry.get('missing')}  切片={entry.get('slice_id')}")
    print("=" * 70)


#: rejected_topics 落盘缓存 —— 避免每页重建 26 万条。
#: ⚠️ 必须**按输出目录分桶**：模块级单例会被多个 out_dir 共享，第一个目录写完后
#: 其余目录全被短路（命中 `version` 相同就 return），导致它们的
#: `.rejected_topics.json` 永远不生成。实测：单跑通过、整套 pytest 失败，
#: 因为同一进程里多个 tmp_path 共用了一份缓存。
_REJECTED_CACHE: dict[str, dict[str, Any]] = {}


def _maybe_dump_rejected(registry: "Registry", out_dir: Path) -> None:
    """把 rejected_topics 单独落盘 —— 只在登记表版本变化且内容确有变化时写。

    ⚠️ 为什么单独拆文件（2026-11-16 py-spy 定位）：它是 26 万条的 dict
    （3.61MB，占原进度文件 88%），每次 save_progress 重建 + 序列化要 2-3 秒，
    而 save_progress **每抓一页**都调 → 进程 99% CPU、吞吐 0.2 次/秒。
    拆出去后进度文件只剩切片游标（约 80KB），每页写代价可忽略。
    """
    key = str(out_dir)
    cache = _REJECTED_CACHE.setdefault(key, {"version": -1, "count": -1, "d": {}})
    version = registry.rejected_version()
    if version == cache["version"] and cache.get("d"):
        return
    rejected = {
        doc_id: {"primary_topic": registry.seen[doc_id], "topics": topics}
        for doc_id, topics in registry.topic_lists().items()
        if doc_id not in registry.tier_of_doc}
    cache["d"] = rejected
    if len(rejected) == cache["count"]:
        # 版本变了但被拒集合规模没变 —— 变的是「归属」不是「被拒」，
        # 不必重写盘（版本仍记下，下次据此判断）
        cache["version"] = version
        return
    target = out_dir / ".rejected_topics.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rejected, ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    tmp.replace(target)
    cache["version"] = version
    cache["count"] = len(rejected)


def save_progress(out_dir: Path, args: argparse.Namespace,
                  states: dict[str, dict[str, Any]] | None = None,
                  meter: CostMeter | None = None,
                  registry: Registry | None = None,
                  slices: dict[str, dict[str, dict[str, Any]]] | None = None,
                  oversized: list[dict[str, Any]] | None = None,
                  gaps: list[dict[str, Any]] | None = None) -> None:
    """进度落盘（每页一次）。states/meter/registry 为 None 时只更新 totals。

    【向后兼容】新增的 slices / oversized_slices / coverage_gaps 是**可选**参数：
      · 不传 -> 老结构（topics / totals）原样读写，老进度文件照样能读能续；
      · 传了 -> 追加这三个子结构，不动 topics/totals 的既有字段。
    """
    path = out_dir / PROGRESS_NAME
    data: dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    # ⚠️ 旧进度文件里内嵌着 rejected_topics（3.6MB，占 88%）。它现在由
    # _maybe_dump_rejected() 单独写 .rejected_topics.json；这里必须丢弃内嵌副本，
    # 否则每页都会把这一大坨原样读进内存再写回磁盘（5.5MB × 每页一次）。
    data.pop("rejected_topics", None)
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
        # ⚠️ 性能红线（2026-11-16 py-spy 实测坐实）：
        # 这里原来**每次** save_progress 都调 registry.topic_lists()（26 万条
        # 全量 dictcomp + sorted）+ 过滤构建 rejected_topics（3.61MB，占进度
        # 文件 88%），而 save_progress 每抓一页调一次 →
        # 进程 99% CPU、吞吐 0.2 次/秒（网络早已返回，全卡在 GIL）。
        #
        # 两层修法：
        # ① rejected_topics 拆到独立文件 .rejected_topics.json，只在
        #    registry.rejected_version() 变化时写（不再混进每页的进度文件）
        # ② 进度文件本体不再含这一大坨，5.4MB → 约 90KB，每页写代价可忽略
        _maybe_dump_rejected(registry, path.parent)
    if slices is not None:
        # 切片游标：{topic_key: {slice_id: {start, found, status, ...}}}
        data["slices"] = slices
    if oversized is not None:
        # 切不动的切片 —— 记下来交给运维，不静默丢
        data["oversized_slices"] = oversized
    if gaps is not None:
        # CitedCount 分段没覆盖到的命中数（无 CitedCount 的记录不参与区间匹配）
        data["coverage_gaps"] = gaps
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_slice_progress(out_dir: Path) -> dict[str, Any]:
    """读进度文件里的 slices / oversized_slices / coverage_gaps 子结构。

    【向后兼容】老进度文件**没有**这些键 —— 返回空结构（不是报错）：
    老文件照样能读、能续抓，切片从零开始建游标。
    """
    path = out_dir / PROGRESS_NAME
    data: dict[str, Any] = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    slices = data.get("slices")
    if not isinstance(slices, dict):
        slices = {}
    oversized = data.get("oversized_slices")
    if not isinstance(oversized, list):
        oversized = []
    gaps = data.get("coverage_gaps")
    if not isinstance(gaps, list):
        gaps = []
    return {"slices": slices, "oversized_slices": oversized, "coverage_gaps": gaps}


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
    # 被拒集合：新版独立在 .rejected_topics.json；旧版内嵌在进度文件里（向后兼容）
    rejected_topics = progress.get("rejected_topics", {})
    _rj_path = out_dir / ".rejected_topics.json"
    if _rj_path.exists():
        rejected_topics = json.loads(_rj_path.read_text(encoding="utf-8"))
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
    # ⚠️ 不要 indent —— 索引 267,063 条 / 17.81MB，
    # 带 indent 序列化 1.78s vs 紧凑 0.68s（2.6 倍差距）。
    # 机器可读的缓存文件不需要人类友好缩进。
    tmp.write_text(json.dumps(payload, ensure_ascii=False,
                              separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)

    # journal 已经全部并入 payload，截断它（保留空文件供后续追加）
    journal = out_dir / INDEX_JOURNAL_NAME
    if journal.exists():
        journal.write_text("", encoding="utf-8")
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
    failures = [(s['label'], f) for s in states.values() for f in s['failed_pages']
                if not f.get("recovered")]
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
    parser.add_argument("--year-slice", action="store_true",
                        help="年份切片模式：按 PublishYear 切片抓取，突破平台 6100 深分页上限")
    parser.add_argument("--year-from", type=int, default=1995,
                        help="年份切片起始年（含，默认 1995 —— 全量榨干）")
    parser.add_argument("--year-to", type=int, default=2025,
                        help="年份切片结束年（含，默认 2025）")
    parser.add_argument("--min-cited", type=int, default=0,
                        help="被引数下限：每个切片查询式带 AND CitedCount:[N TO *]。"
                             "默认 0 = 不限（全量口径）。"
                             "注意：>0 时切片里不会有「CitedCount 字段缺失」的记录，"
                             "故不再需要 NOT 缺失支；=0 时必须抓该支，否则静默丢 ~20%")
    parser.add_argument("--year-rows", type=_clamp_rows, default=MAX_ROWS,
                        help=f"年切片内每页条数（上限 {MAX_ROWS}；年份切片模式用这个，"
                             f"不用 --rows）")
    parser.add_argument("--dry-run-probe", action="store_true",
                        help="计划探查：对每个年切片发 1 次 rows=1 的探查，拿到真实 "
                             "numFound 后给出实测切片计划（**会花钱**，按 --max-cost 护栏；"
                             "需配合 --year-slice 使用）")
    parser.add_argument("--max-cost", type=float, default=0.0,
                        help="成本护栏：本次运行最多花多少钱（元，0 = 不限）。"
                             "默认 0（不限）—— **实跑请显式传值**，"
                             "别一个手滑把余额烧光")
    parser.add_argument("--concurrency", type=int, default=3,
                        help="并发主题数（同一主题内部始终串行翻页）")
    parser.add_argument("--retries", type=int, default=5,
                        help="单页失败重试次数")
    parser.add_argument("--backoff", type=float, default=1.0,
                        help="重试退避基数秒（指数退避）")
    parser.add_argument("--collection", default=DEFAULT_COLLECTION,
                        help=f"文献库（默认 {DEFAULT_COLLECTION}）")
    # 支持环境变量注入 —— 2026-11-16 踩到：脚本只认 --out-dir 参数，
    # 环境变量 WFDATA_OUT_DIR 完全无效，第二账号的进度/索引写进了第一账号目录
    # （追加了 5 次 429 失败计数，需手工回滚）。多账号并行时务必用 --out-dir
    # 或本环境变量显式分目录，否则两个账号的账会混在一起。
    parser.add_argument("--out-dir",
                        default=os.environ.get("WFDATA_OUT_DIR")
                        or str(DEFAULT_OUT_DIR),
                        help=f"输出目录（默认 {DEFAULT_OUT_DIR}，"
                             f"可由 WFDATA_OUT_DIR 环境变量覆盖）")
    parser.add_argument("--samples", type=int, default=0,
                        help="结束后打印多少条样例记录")
    parser.add_argument("--titles", type=int, default=0,
                        help="结束后打印多少条通过过滤的标题（人工核对相关性）")
    parser.add_argument("--reset", action="store_true",
                        help="清空进度与已抓文件，从零开始")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印计划，不发任何请求")
    return parser


def print_slice_plan_static(topics: list[Topic], args: argparse.Namespace,
                            out_dir: Path) -> None:
    """年份切片计划（**不发任何请求**的静态估算）。

    真实的「每片多少条」要问平台才知道 —— 这里给的是**上界**：
      · 年切片总数 = 主题数 × 年份数
      · 每个超限年份会再细分成被引分段（min_cited=0 时额外加「缺失支」）
      · 每个切片最多翻 61 页（6100 条上限 ÷ 每页 100 条）
    """
    years = list(range(args.year_from, args.year_to + 1))
    year_slices = len(topics) * len(years)
    max_pages = ws.estimate_pages(ws.PLATFORM_START_CAP, args.year_rows)
    band_count = len(ws.cited_bands(args.min_cited)) + (1 if args.min_cited <= 0 else 0)
    print("=" * 70)
    print("=== 万方年份切片计划（静态估算，未发任何请求）===")
    print("=" * 70)
    print(f"主题数        : {len(topics)}")
    for topic in topics:
        print(f"  {topic.label:<12} {topic.query}")
    print(f"年份范围      : {args.year_from} - {args.year_to}（{len(years)} 年）")
    print(f"被引数下限    : CitedCount:[{args.min_cited} TO *]"
          f"{'（不限）' if args.min_cited <= 0 else ''}")
    print(f"每页条数      : {args.year_rows}")
    print(f"年切片总数    : {year_slices}")
    print(f"单片页数上界  : {max_pages} 页（平台深分页上限 {ws.PLATFORM_START_CAP} 条）")
    print(f"切片记录上界  : {year_slices * band_count} 条"
          f"（超限年份会细分成 {band_count} 段）")
    print(f"预计调用次数  : ≥ {year_slices} 次（每片至少 1 次）")
    print(f"最坏上界      : ≈ {year_slices * (band_count + max_pages)} 次 "
          f"≈ ¥{year_slices * (band_count + max_pages) * UNIT_PRICE:.2f}")
    print(f"成本护栏      : ¥{args.max_cost}"
          f"（最多 {int(args.max_cost / UNIT_PRICE) if args.max_cost > 0 else '∞'} 次调用）")
    print(f"输出目录      : {out_dir}")
    print("提示          : 加 --dry-run-probe 可拿到**实测**片数与调用数"
          "（每片 1 次探查，会花钱）")
    print("=" * 70)


def _plan_slice(topic: Topic, year: int, bands: tuple[ws.CitedBand, ...],
                args: argparse.Namespace, meter: CostMeter, depth: int
                ) -> dict[str, int]:
    """递归探查一个切片，返回该切片子树的实测计划。

    返回：{"leaves": 抓数据的片数, "calls": 预计调用次数, "found": 命中数,
           "records": 切片记录数（含父片）, "oversized": 切不动的片数}
    """
    query = ws.build_slice_query(topic.query, year, bands, args.min_cited)
    found = _probe_plan_count(topic, query, args, meter)
    plan = {"leaves": 1, "calls": ws.estimate_pages(found, args.year_rows),
            "found": found, "records": 1, "oversized": 0}
    if found <= ws.PLATFORM_START_CAP:
        return plan
    if depth >= ws.MAX_SLICE_DEPTH:
        plan["oversized"] = 1
        return plan
    children = ws.split_slice_bands(bands, args.min_cited)
    if not children:
        plan["oversized"] = 1
        return plan
    total = {"leaves": 0, "calls": 0, "found": 0, "records": 1, "oversized": 0}
    for child in children:
        sub = _plan_slice(topic, year, child, args, meter, depth + 1)
        for key in total:
            total[key] += sub[key]
    total["calls"] += 1          # 父片自己那一次探查页（丢弃）
    return total


def print_slice_plan_probed(topics: list[Topic], args: argparse.Namespace,
                             out_dir: Path, meter: CostMeter) -> None:
    """年份切片计划（**实测**：探查拿真实 numFound，算出实测总成本）。

    探查只买「命中数」这个数，不买数据 —— 但**是要花钱的**（¥0.01/次），
    走同一个 CostMeter 护栏。超限年份会**继续探查它的细分片**，
    因此能给出「二次细分后到底要几片、总共多少次调用」的实测数字，
    而不是最坏上界。
    """
    years = list(range(args.year_from, args.year_to + 1))
    print("=" * 78)
    print("=== 万方年份切片计划（实测探查）===")
    print("=" * 78)
    print(f"主题数        : {len(topics)}")
    print(f"年份范围      : {args.year_from} - {args.year_to}（{len(years)} 年）")
    print(f"被引数下限    : CitedCount:[{args.min_cited} TO *]"
          f"{'（不限）' if args.min_cited <= 0 else ''}")
    print(f"每页条数      : {args.year_rows}")
    print()
    print(f"{'主题':<12}{'年份':>6}{'numFound':>10}{'片数':>6}{'调用':>7}"
          f"{'成本':>9}  备注")
    per_topic: dict[str, dict[str, int]] = {}
    grand = {"leaves": 0, "calls": 0, "found": 0, "records": 0, "oversized": 0}
    try:
        for topic in topics:
            agg = {"leaves": 0, "calls": 0, "found": 0, "records": 0, "oversized": 0}
            for year in years:
                plan = _plan_slice(topic, year, (), args, meter, 0)
                if plan["found"] <= 0:
                    continue
                for key in agg:
                    agg[key] += plan[key]
                note = ""
                if plan["found"] > ws.PLATFORM_START_CAP:
                    note = "超限，已细分"
                if plan["oversized"]:
                    note = "⚠ 有切不动的片"
                print(f"{topic.label:<12}{year:>6}{plan['found']:>10,}"
                      f"{plan['leaves']:>6}{plan['calls']:>7}"
                      f"{plan['calls'] * UNIT_PRICE:>9.2f}  {note}")
            per_topic[topic.label] = agg
            for key in grand:
                grand[key] += agg[key]
    except BudgetExhausted as exc:
        print(f"  [成本护栏] {exc} —— 计划探查提前结束（下面的数字只覆盖已探查部分）")

    print("-" * 78)
    print("按主题汇总：")
    for label, agg in per_topic.items():
        print(f"  {label:<12} 命中 {agg['found']:>9,}  片数 {agg['leaves']:>5}"
              f"  调用 {agg['calls']:>7}  ≈ ¥{agg['calls'] * UNIT_PRICE:>7.2f}"
              f"{'  ⚠ 超限片 ' + str(agg['oversized']) if agg['oversized'] else ''}")
    print("-" * 78)
    print("全量榨干（实测口径，不是上界）：")
    print(f"  预计抓取条数  : {grand['found']:,}")
    print(f"  预计抓取片数  : {grand['leaves']:,}")
    print(f"  切片记录数    : {grand['records']:,}")
    print(f"  预计调用次数  : {grand['calls']:,} 次")
    print(f"  预计总成本    : ¥{grand['calls'] * UNIT_PRICE:.2f}")
    if grand["oversized"]:
        print(f"  ⚠ 切不动的片  : {grand['oversized']}（平台上限，再深也抓不动）")
    print(f"探查已花        : {meter.attempts} 次 ≈ ¥{meter.spent:.2f}"
          f"（护栏上限 ¥{args.max_cost}）")
    print(f"成本护栏        : ¥{args.max_cost}"
          f"（最多 {int(args.max_cost / UNIT_PRICE) if args.max_cost > 0 else '∞'} 次调用）")
    print(f"输出目录        : {out_dir}")
    print("=" * 78)


def _probe_plan_count(topic: Topic, query: str, args: argparse.Namespace,
                      meter: CostMeter) -> int:
    """计划探查：拿一个检索式的 numFound（rows=1，不落盘）。"""
    probe_topic = Topic(topic.key, f"{topic.label}·探查", query, 0)
    _items, num_found = _fetch_page(probe_topic, 1, 0, args.collection, meter,
                                    args.retries, args.backoff)
    return num_found


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.concurrency < 1:
        args.concurrency = 1
    if min(args.limit, args.topic_limit, args.max_raw, args.backoff) < 0 or args.retries < 1:
        raise ValueError("配额/退避不得为负，retries 必须至少为 1")
    if not math.isfinite(args.max_cost) or args.max_cost < 0:
        raise ValueError("max-cost 必须为有限非负数")
    if args.year_from > args.year_to or args.year_from < 1000:
        raise ValueError("year-from 必须 <= year-to 且 >= 1000")
    if args.min_cited < 0:
        raise ValueError("min-cited 不得为负（0 = 不限被引数）")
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

    if args.dry_run_probe:
        if not args.year_slice:
            raise ValueError("--dry-run-probe 需配合 --year-slice 使用")
        if not wf.APP_KEY:
            print("✗ 未配置 WFDATA_APP_KEY", file=sys.stderr)
            print("  export WFDATA_APP_KEY=\"...\"  # 格式：应用ID_随机串_校验码",
                  file=sys.stderr)
            return 1
        print_slice_plan_probed(topics, args, out_dir,
                                CostMeter(max_cost=args.max_cost))
        return 0

    if args.dry_run:
        if args.year_slice:
            print_slice_plan_static(topics, args, out_dir)
            return 0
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
    # 切片进度（老进度文件没有这个键 -> 空结构，可直接续）
    slice_progress = load_slice_progress(out_dir)

    if args.year_slice:
        print(f"主题 {len(topics)} 个 | 年份切片 {args.year_from}-{args.year_to} "
              f"| 每页 {args.year_rows} | 记录上限 {args.limit or '不限'} "
              f"| 成本上限 ¥{args.max_cost}")
    else:
        print(f"主题 {len(topics)} 个 | 并发 {args.concurrency} | 每页 {args.rows} "
              f"| 记录上限 {args.limit or '不限'} | 成本上限 ¥{args.max_cost}")
    print("-" * 66)

    if args.year_slice:
        save_progress(out_dir, args, states, meter, registry,
                      slices=slice_progress["slices"],
                      oversized=slice_progress["oversized_slices"],
                      gaps=slice_progress["coverage_gaps"])
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futures = {
                pool.submit(harvest_year_slices, topic, states[topic.key], states, args,
                            meter, registry, out_dir, lock, slice_progress): topic
                for topic in topics
            }
            for future in futures:
                future.result()
        elapsed = time.monotonic() - started
        save_progress(out_dir, args, states, meter, registry,
                      slices=slice_progress["slices"],
                      oversized=slice_progress["oversized_slices"],
                      gaps=slice_progress["coverage_gaps"])
        index_size = write_index(out_dir, registry, topics)
        print_summary(states, meter, registry, out_dir, elapsed)
        print_slice_report(slice_progress, meter, states, elapsed)
        print(f"索引: {out_dir / INDEX_NAME}（{index_size} 篇文献的主题归属）")
        print(f"进度: {out_dir / PROGRESS_NAME}")
        failed = any(s["status"] in ("failed", "error") for s in states.values())
        return 1 if failed else 0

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
