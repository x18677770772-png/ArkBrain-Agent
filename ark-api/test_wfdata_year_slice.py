#!/usr/bin/env python3
"""万方语料「年份切片」抓取测试（ark-api/wfdata_slicing.py / wfdata_harvest.py）。

覆盖（每条都是可判定的断言，不接受空测试）：
  A. 切片查询构造
     · 年切片检索式含 PublishYear:{年}
     · **--min-cited 5 时同时含 PublishYear:2024 与 CitedCount:[5 TO *]**
     · CitedCount 分段检索式含区间子句
     · 「引用数缺失」支生成 NOT CitedCount:[* TO *]（min-cited=0 时才需要）
     · min-cited > 0 时不再生成缺失支（区间条件已排除字段缺失的记录）
  B. numFound=0 判定 —— 本次修的核心缺陷
     · 上游返回 numFound=0 时状态必须是 platform_capped，**不能**是 done
     · 纯函数 classify_page_end 的三种判定
  C. 超限二次细分
     · 某年返回 8,000 条 -> 必须生成 CitedCount 分段子查询（min-cited=5 -> 三段）
  D. 递归上限
     · 持续超限时，3 层后记入 oversized_slices 且不崩
  E. 进度向后兼容
     · 没有 slices 键的旧进度文件必须能读，且 topics 不丢
  F. 成本护栏
     · --max-cost 0.05 时第 6 次调用前必须停（BudgetExhausted）
     · 默认 --max-cost 为 0（不限），显式预算仍必须严格执行
  G. 幂等
     · 同一 doc_id 重复出现不得重复写入（沿用 Registry）
  H. 不丢数据（2026-11-15 实测打脸后新增的回归防线）
     · 某年 7,097 条、其中 1,459 条 CitedCount 缺失（--min-cited 0）
       -> 必须生成 5 个切片（4 个有引用 + 1 个 NOT 缺失支），各切片命中数之和 == 7,097

【为什么 H 是硬断言】
仅用区间分段、不补 NOT 支时，会丢掉 CitedCount 字段
缺失的记录 —— 实测 7,097 条里丢掉 1,459 条（20%）。「字段缺失的数据被过滤
条件静默丢弃」正是「榨干」变成假话的典型，故钉死成回归断言。

Run:
    cd ark-api && /usr/bin/python3 -m pytest -q test_wfdata_year_slice.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wfdata_client as wf  # noqa: E402
import wfdata_slicing as ws  # noqa: E402
import wfdata_harvest as harv  # noqa: E402


# ---------------------------------------------------------------- 假平台

def _doc_item(doc_id: str) -> dict:
    """一条能通过 A 层判据的万方条目（raw 形状 = Periodical 子对象）。"""
    return {
        "id": doc_id,
        "title": "衰老机制研究",
        "abstract": "研究衰老相关机制。",
        "journal": "医学研究杂志",
        "year": 2024,
        "raw": {
            "Id": doc_id,
            "Title": ["衰老机制研究"],
            "Abstract": ["研究衰老相关机制。"],
            "PeriodicalTitle": ["医学研究杂志"],
            "PeriodicalClassCode": ["R"],
            "CorePeriodical": ["ISTIC"],
            "CitedCount": 7,
        },
    }


class FakePlatform:
    """假平台：按检索式返回 numFound 与记录，并记录全部请求。

    found_for(query) -> int          命中总数
    cap_at            模拟平台深分页上限：start >= cap_at 时返回 numFound=0 + 空数组
    """

    def __init__(self, found_for, item_maker=None, cap_at=None):
        self.found_for = found_for
        self.item_maker = item_maker or _doc_item
        self.cap_at = cap_at
        self.requests: list[tuple[str, int, int]] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    @property
    def queries(self) -> list[str]:
        return [q for q, _s, _r in self.requests]

    def __call__(self, query, collection=None, rows=100, start=0):
        self.requests.append((query, start, rows))
        if self.cap_at is not None and start >= self.cap_at:
            # 平台深分页上限：返回空数组 + numFound=0（与「真的没数据」无法从返回值区分）
            return {"items": [], "num_found": 0}
        found = self.found_for(query)
        items: list[dict] = []
        if found > 0 and start < found:
            count = min(rows, found - start)
            items = [self.item_maker(f"d{start + i}") for i in range(count)]
        return {"items": items, "num_found": found}


def _finder(pairs: list[tuple[str, int]]):
    """按子串（**按给定顺序**匹配，先命中先返回）解析 numFound。"""
    def find(query: str) -> int:
        for needle, value in pairs:
            if needle in query:
                return value
        return 0
    return find


def _install(monkeypatch, platform: FakePlatform) -> None:
    monkeypatch.setattr(harv.wf, "APP_KEY", "synthetic-test-key")
    monkeypatch.setattr(harv.wf, "search_page", platform)


def _progress(tmp_path: Path) -> dict:
    return json.loads((tmp_path / harv.PROGRESS_NAME).read_text(encoding="utf-8"))


def _a_records(tmp_path: Path, topic_key: str = "anti_aging") -> list[dict]:
    path = tmp_path / harv.TIER_A_DIR / f"{topic_key}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _slice_args(tmp_path: Path, *extra: str) -> list[str]:
    return ["--year-slice", "--topics", "anti_aging", "--out-dir", str(tmp_path),
            "--year-from", "2024", "--year-to", "2024", "--year-rows", "100",
            "--max-cost", "5", *extra]


# ================================================================ A. 切片查询构造

def test_year_slice_query_contains_publish_year():
    """给定主题式 + 年份，生成的查询必须含 PublishYear:{年}。"""
    topic = harv.CONFIG["anti_aging"]
    query = ws.year_slice_query(topic.query, 2024)
    assert "PublishYear:2024" in query, f"缺 PublishYear:2024：{query}"
    assert topic.query in query, "原检索式必须原样保留（不能改 query 字面串）"
    assert query.startswith("("), "原式要加括号再接 AND，否则优先级会串"


def test_min_cited_query_contains_publish_year_and_cited_range():
    """【预算约束】--min-cited 5 时，生成的查询必须**同时**含
    PublishYear:2024 与 CitedCount:[5 TO *]。

    被引数下限是「预算内榨干」的关键：全量 31 年要 ¥113.9，
    近 10 年 + CC>=5 只要 ¥22.6（实测 160,995 条）。
    """
    topic = harv.CONFIG["anti_aging"]
    query = ws.build_slice_query(topic.query, 2024, (), min_cited=5)
    assert "PublishYear:2024" in query, f"缺 PublishYear:2024：{query}"
    assert "CitedCount:[5 TO *]" in query, f"缺 CitedCount:[5 TO *]：{query}"
    assert topic.query in query
    # min_cited=0 -> 不加下限条件（加了会把「字段缺失」的记录排掉）
    plain = ws.build_slice_query(topic.query, 2024, (), min_cited=0)
    assert "CitedCount:" not in plain, "min-cited=0 时不得加下限条件"


def test_cited_band_query_contains_range_clause():
    """CitedCount 分段检索式必须含区间子句。"""
    query = ws.cited_band_query("(A OR B) AND PublishYear:2024", 0, 5)
    assert "CitedCount:[0 TO 5]" in query
    open_query = ws.cited_band_query("(A OR B)", 21, None)
    assert "CitedCount:[21 TO *]" in open_query


def test_missing_cited_branch_uses_not_clause():
    """「引用数缺失」支必须生成 NOT CitedCount:[* TO *]。

    少了这一支（min-cited=0 时），CitedCount 字段缺失的记录会被区间条件
    全部排除 —— 实测丢 20%（7,097 条里丢 1,459 条）。这是静默丢数据。
    """
    clause = ws.CITED_MISSING.clause()
    assert clause == "NOT CitedCount:[* TO *]"
    query = ws.build_slice_query("(A OR B)", 2024, (ws.CITED_MISSING,), min_cited=0)
    assert "NOT CitedCount:[* TO *]" in query


def test_min_cited_positive_needs_no_missing_branch():
    """min-cited > 0 时不需要缺失支 —— 区间条件已把字段缺失的记录排除。

    这两条路径互斥，**不能**同时用：带下限还加 NOT 支会引入空查询。
    """
    children = ws.split_slice_bands((), min_cited=5)
    assert all(not chain[0].is_missing for chain in children), \
        "带被引数下限时不得再生成 NOT 缺失支"
    assert len(children) == 3, "min-cited=5 -> 三段：[5,20] / [21,50] / [51,*]"
    children0 = ws.split_slice_bands((), min_cited=0)
    assert len(children0) == 5, \
        "min-cited=0 -> 四段被引分段 + 一个 NOT 缺失支（合计 5）"
    assert children0[-1][0].is_missing, "min-cited=0 时必须带缺失支"


def test_cited_bands_boundaries():
    """分段边界锚在 5 / 20 / 50，首段从 min_cited 起算。"""
    bands = ws.cited_bands(5)
    assert [(b.lo, b.hi) for b in bands] == [(5, 20), (21, 50), (51, None)]
    bands0 = ws.cited_bands(0)
    assert [(b.lo, b.hi) for b in bands0] == [(0, 5), (6, 20), (21, 50), (51, None)]
    # 分段必须互不重叠且覆盖 >= min_cited 的全部整数
    for start_min, expect in ((5, 3), (0, 4)):
        seq = ws.cited_bands(start_min)
        assert seq[0].lo == start_min
        for left, right in zip(seq, seq[1:]):
            assert right.lo == left.hi + 1, "分段之间不能有空隙（否则漏记录）"


def test_slice_ids_are_reproducible():
    """切片 ID 必须可复现 —— 否则断点续抓无从谈起。"""
    assert ws.slice_id_for(2024, ()) == "2024"
    assert ws.slice_id_for(2024, (ws.CitedBand(5, 20),)) == "2024#cited[5 TO 20]"
    assert ws.slice_id_for(2024, (ws.CITED_MISSING,)) == "2024#NOTcited[* TO *]"
    band = ws.CitedBand(0, 5)
    assert ws.slice_id_for(2024, (band, ws.CitedBand(0, 2))) == \
        "2024#cited[0 TO 5]/cited[0 TO 2]"


# ================================================================ B. numFound=0 判定

def test_classify_page_end_distinguishes_done_from_platform_capped():
    """纯函数判定：翻过页后 numFound 归零 = 平台掐断，不是抓完。"""
    assert ws.classify_page_end(0, 0) == ws.STATUS_DONE, \
        "第一页就 0 条 -> 检索式本身没命中 -> done"
    assert ws.classify_page_end(0, 6100) == ws.STATUS_PLATFORM_CAPPED, \
        "翻过页后归零 -> 平台深分页上限 -> platform_capped"
    assert ws.classify_page_end(100, 0) == "continue"


def test_numfound_zero_marks_platform_capped_not_done(tmp_path, monkeypatch):
    """【本次修的核心缺陷】上游返回 numFound=0 时状态必须是 platform_capped。

    原实现把它记成 done —— 于是 8 个主题各停在 ~6100 条，却报「完成」。
    这里用 cap_at=6100 模拟平台掐断：抓到 start=6100 时平台返回 numFound=0。
    """
    platform = FakePlatform(found_for=lambda q: 6101, cap_at=6100)
    _install(monkeypatch, platform)
    args = ["--topics", "anti_aging", "--out-dir", str(tmp_path),
            "--rows", "100", "--max-cost", "5"]
    assert harv.main(args) == 0
    progress = _progress(tmp_path)
    state = progress["topics"]["anti_aging"]
    assert state["status"] == ws.STATUS_PLATFORM_CAPPED, \
        f"状态必须是 platform_capped（实得 {state['status']}）"
    assert state["status"] != "done", "绝不能是 done —— 那是假性抓尽"
    assert state["found"] == 6101, \
        "总命中数不能被平台归零覆盖（否则算不出还剩多少没抓到）"
    assert state["next_start"] == 6100, "游标应停在平台上限处"
    assert all(start + rows <= 6100 for _q, start, rows in platform.requests)


# ================================================================ C. 超限二次细分

def test_oversized_year_generates_citedcount_subqueries(tmp_path, monkeypatch):
    """某年返回 8,000 条（> 6100）-> 必须生成 CitedCount 分段子查询。

    默认 min-cited=0（不限被引数）-> 四个被引分段 + 一个 NOT 缺失支，
    两支都要抓：只抓「有引用数」那支会静默丢 ~20%。
    """
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 2000),
        ("CitedCount:[0 TO 5]", 2000),
        ("CitedCount:[6 TO 20]", 2200),
        ("CitedCount:[21 TO 50]", 1200),
        ("CitedCount:[51 TO *]", 600),
        ("PublishYear:2024", 8000),
    ]))
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path)) == 0

    queries = platform.queries
    assert any("CitedCount:[" in q for q in queries), "必须生成 CitedCount 分段查询"
    assert any("NOT CitedCount:[* TO *]" in q for q in queries), \
        "必须生成「引用数缺失」支（否则静默丢 ~20%）"
    assert any("PublishYear:2024" in q for q in queries), "年切片检索式必须出现"

    progress = _progress(tmp_path)
    slices = progress["slices"]["anti_aging"]
    leaves = [c for c in slices.values() if c["status"] == ws.STATUS_DONE]
    assert len(leaves) == 5, f"应有 5 个抓完的分段（实得 {len(leaves)}）"
    assert sum(c["found"] for c in leaves) == 8000, \
        "分段命中数之和必须等于基准 8000（一个都不能少）"


def test_min_cited_positive_drops_missing_branch(tmp_path, monkeypatch):
    """--min-cited 5 -> 三段被引分段，且**不再**生成 NOT 缺失支。

    带被引数下限时「CitedCount 字段缺失」的记录已被区间条件排除，
    再加 NOT 支只会引入空查询。
    """
    platform = FakePlatform(found_for=_finder([
        # 年切片查询式是「年份条件 + 被引数下限」，用完整子串定位（唯一）
        ("PublishYear:2024 AND CitedCount:[5 TO *]", 8000),
        ("CitedCount:[5 TO 20]", 4000),
        ("CitedCount:[21 TO 50]", 2500),
        ("CitedCount:[51 TO *]", 1500),
        ("PublishYear:2024", 8000),
    ]))
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--min-cited", "5")) == 0
    queries = platform.queries
    assert any("CitedCount:[5 TO *]" in q for q in queries), \
        "年切片查询式必须带被引数下限"
    assert not any("NOT CitedCount" in q for q in queries), \
        "带被引数下限时不得再生成 NOT 缺失支"
    progress = _progress(tmp_path)
    leaves = [c for c in progress["slices"]["anti_aging"].values()
              if c["status"] == ws.STATUS_DONE]
    assert len(leaves) == 3, f"应有 3 个抓完的分段（实得 {len(leaves)}）"
    assert sum(c["found"] for c in leaves) == 8000


# ================================================================ D. 递归上限

def test_recursion_depth_limit_records_oversized_slices(tmp_path, monkeypatch):
    """持续超限时，3 层后必须记入 oversized_slices 且不崩。"""
    platform = FakePlatform(found_for=lambda q: 99999)
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path)) == 0, "超限不得让抓取崩溃"

    progress = _progress(tmp_path)
    oversized = progress.get("oversized_slices") or []
    assert oversized, "超限切片必须记入 oversized_slices（不得静默丢弃）"
    for entry in oversized:
        assert entry["num_found"] > 0, "超限记录必须带命中数（运维要知道漏了多少）"
        assert entry["topic"] == "anti_aging"
    assert any(e["depth"] >= ws.MAX_SLICE_DEPTH for e in oversized), \
        "被引分段那一侧必须切到递归深度上限才记超限"
    assert any(e["slice_id"].startswith("2024#") for e in oversized)


def test_missing_branch_is_terminal_and_recorded(tmp_path, monkeypatch):
    """「引用数缺失」支切不动（没有 CitedCount 可切）-> 记超限，不静默丢。"""
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 99999),          # 缺失支也超限
        ("CitedCount:[0 TO 5]", 100),
        ("CitedCount:[6 TO 20]", 100),
        ("CitedCount:[21 TO 50]", 100),
        ("CitedCount:[51 TO *]", 100),
        ("PublishYear:2024", 10100),
    ]))
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--min-cited", "0")) == 0
    progress = _progress(tmp_path)
    oversized = progress.get("oversized_slices") or []
    assert any("NOTcited" in e["slice_id"] for e in oversized), \
        "切不动的缺失支必须记入 oversized_slices"


# ================================================================ E. 进度向后兼容

def test_old_progress_file_without_slices_is_readable(tmp_path, monkeypatch):
    """老进度文件（没有 slices 键）必须能读，且 topics 不丢。"""
    old_progress = {
        "version": 1,
        "topics": {"anti_aging": {"key": "anti_aging", "label": "抗衰老",
                                  "query": "衰老", "next_start": 6100, "pages": 64,
                                  "found": 15858, "written": 3894,
                                  "written_core": 1593, "calls": 64, "raw": 6100,
                                  "rejected": 2130, "skipped_no_id": 0,
                                  "status": "done", "failed_pages": []}},
        "totals": {"api_attempts": 64, "cumulative_attempts": 64,
                   "cumulative_cost_cny": 0.64},
    }
    (tmp_path / harv.PROGRESS_NAME).write_text(
        json.dumps(old_progress, ensure_ascii=False), encoding="utf-8")

    loaded = harv.load_slice_progress(tmp_path)
    assert loaded["slices"] == {}, "老文件没有 slices 键 -> 空结构（不是报错）"
    assert loaded["oversized_slices"] == []
    assert loaded["coverage_gaps"] == []

    states = harv.load_states(tmp_path, [harv.CONFIG["anti_aging"]])
    assert states["anti_aging"]["next_start"] == 6100, "老游标必须读出来"
    assert states["anti_aging"]["written"] == 3894, "老计数不能丢"

    # 老文件接着跑切片模式：topics 结构保留，slices 新建
    platform = FakePlatform(found_for=lambda q: 10)
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--max-cost", "1")) == 0
    progress = _progress(tmp_path)
    assert progress["topics"]["anti_aging"]["next_start"] == 6100, \
        "切片模式不得篡改老的主题级游标"
    assert "slices" in progress, "新结构要补上"
    assert progress["slices"]["anti_aging"], "新切片游标要落盘"
    assert progress["totals"]["cumulative_attempts"] >= 64, "累计成本口径不能倒退"


def test_legacy_progress_keys_untouched_by_slice_run(tmp_path, monkeypatch):
    """切片模式不得破坏既有 topics / totals 字段。"""
    platform = FakePlatform(found_for=lambda q: 5)
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--max-cost", "1")) == 0
    progress = _progress(tmp_path)
    for key in ("version", "topics", "totals", "updated_at"):
        assert key in progress, f"既有字段 {key} 不能丢"
    for key in ("api_attempts", "cumulative_attempts", "cumulative_cost_cny"):
        assert key in progress["totals"], f"totals.{key} 不能丢"


# ================================================================ F. 成本护栏

def test_cost_guardrail_stops_before_sixth_call(tmp_path, monkeypatch):
    """--max-cost 0.05 -> 只放行 5 次调用，第 6 次必须被拒（BudgetExhausted）。"""
    platform = FakePlatform(found_for=lambda q: 100000)
    _install(monkeypatch, platform)
    harv.main(_slice_args(tmp_path, "--max-cost", "0.05"))
    assert platform.calls <= 5, \
        f"预算 ¥0.05 只够 5 次调用（实发 {platform.calls} 次）"
    assert platform.calls == 5
    progress = _progress(tmp_path)
    assert progress["totals"]["cumulative_attempts"] == 5
    slices = progress["slices"]["anti_aging"]
    assert any(c["status"] == "budget_stopped" for c in slices.values()), \
        "预算耗尽的切片必须标 budget_stopped（且已落盘，可续）"


def test_budget_exhausted_raised_before_sixth_reserve():
    """护栏本身：第 6 次 reserve 必须返回 False。"""
    meter = harv.CostMeter(max_cost=0.05)
    for _ in range(5):
        assert meter.reserve() is True
    assert meter.reserve() is False, "超出预算必须拒绝调用"
    assert meter.stopped_by_guard is True
    assert meter.attempts == 5
    assert meter.spent == 0.05


def test_default_max_cost_is_unlimited_but_guard_still_works():
    """默认 --max-cost = 0（不限）—— 用户最终口径：**全量榨干**，不为省钱放弃数据量。

    但护栏本身必须照常生效：显式传 --max-cost 就得在预算用尽前停下。
    """
    args = harv.build_parser().parse_args([])
    assert args.max_cost == 0.0, "默认不限预算（全量榨干口径）"
    assert harv.build_parser().parse_args(["--max-cost", "0.05"]).max_cost == 0.05
    meter = harv.CostMeter(max_cost=0.05)
    for _ in range(5):
        assert meter.reserve() is True
    assert meter.reserve() is False, "显式设了预算就必须拦得住"


# ================================================================ G. 幂等

def test_duplicate_doc_ids_are_not_written_twice(tmp_path, monkeypatch):
    """同一 doc_id 重复出现不得重复写入（沿用 Registry 去重）。"""
    def same_item(doc_id: str) -> dict:
        return _doc_item("same-doc")           # 每次都返回同一个 doc_id
    platform = FakePlatform(found_for=lambda q: 300, item_maker=same_item)
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--max-cost", "1")) == 0
    records = _a_records(tmp_path)
    assert len(records) == 1, f"同一 doc_id 只能落盘一次（实得 {len(records)} 条）"
    progress = _progress(tmp_path)
    assert progress["totals"]["duplicates_skipped"] > 0, "重复必须被计入去重统计"


# ================================================================ H. 不丢数据

def test_citedcount_missing_records_are_not_silently_dropped(tmp_path, monkeypatch):
    """【回归防线】某年 7,097 条、其中 1,459 条 CitedCount 缺失。

    --min-cited 0（不限被引数）时必须生成 5 个切片
    （4 个按被引数分的 + 1 个 NOT 缺失支），且各切片命中数之和 == 7,097。
    """
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 1459),            # 引用数缺失
        ("CitedCount:[0 TO 5]", 2000),
        ("CitedCount:[6 TO 20]", 2500),
        ("CitedCount:[21 TO 50]", 800),
        ("CitedCount:[51 TO *]", 338),
        ("PublishYear:2024", 7097),           # 基准
    ]))
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--min-cited", "0")) == 0

    progress = _progress(tmp_path)
    slices = progress["slices"]["anti_aging"]
    leaves = [c for c in slices.values() if c["status"] == ws.STATUS_DONE]
    assert len(leaves) == 5, \
        f"应有 5 个抓完的切片（4 个有引用 + 1 个 NOT 缺失支），实得 {len(leaves)}"
    missing_leaf = [c for c in leaves if "NOT CitedCount" in c["query"]]
    assert len(missing_leaf) == 1, "必须有且只有一个「引用数缺失」切片"
    cited_leaves = [c for c in leaves if c not in missing_leaf]
    assert len(cited_leaves) == 4, "必须有 4 个按被引数分的切片"
    assert sum(c["found"] for c in leaves) == 7097, \
        "各切片命中数之和必须等于基准 7,097（少一条就是静默丢数据）"
    assert not progress.get("coverage_gaps"), \
        "分段完整时不应有覆盖缺口"


def test_coverage_gap_is_reported_not_hidden(tmp_path, monkeypatch):
    """分段没盖住基准时必须显式记 coverage_gaps（不能装作抓完了）。

    基准 7,000（> 6100 故会细分），但分段合计只有 5,100 —— 缺 1,900 条，
    必须显式报出来，而不是静默当成「抓完了」。
    """
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 100),
        ("CitedCount:[0 TO 5]", 2000),
        ("CitedCount:[6 TO 20]", 1500),
        ("CitedCount:[21 TO 50]", 800),
        ("CitedCount:[51 TO *]", 700),
        ("PublishYear:2024", 7000),           # 基准 7000 > 分段合计 5100
    ]))
    _install(monkeypatch, platform)
    assert harv.main(_slice_args(tmp_path, "--min-cited", "0")) == 0
    progress = _progress(tmp_path)
    gaps = progress.get("coverage_gaps") or []
    assert gaps, "分段没盖住基准时必须记 coverage_gaps"
    assert gaps[0]["missing"] == 1900, f"缺口数量必须准确（实得 {gaps[0]}）"
    assert gaps[0]["parent_found"] == 7000


# ================================================================ I. CLI 参数

def test_year_slice_cli_arguments():
    """新增 CLI 参数的默认值与钳制（全量榨干口径）。"""
    args = harv.build_parser().parse_args([])
    assert args.year_slice is False
    assert args.year_from == 1995, "默认年份范围 1995-2025（全量 31 年）"
    assert args.year_to == 2025
    assert args.min_cited == 0, "默认不设被引数门槛（全量口径）"
    assert args.max_cost == 0.0, "默认预算不限（由调用时显式传值控制）"
    assert args.year_rows == harv.MAX_ROWS
    assert harv.build_parser().parse_args(["--year-slice"]).year_slice is True
    assert harv.build_parser().parse_args(["--year-rows", "500"]).year_rows == 100, \
        "--year-rows 也要钳到 MAX_ROWS（超过会被平台静默返回空数组）"


def test_year_range_validation():
    """year-from > year-to 必须报错（而不是静默抓 0 条）。"""
    with pytest.raises(ValueError):
        harv.main(["--year-slice", "--year-from", "2024", "--year-to", "2020",
                   "--out-dir", "/tmp/arkbrain-year-slice-invalid"])


def test_dry_run_slice_plan_makes_no_request(tmp_path, monkeypatch):
    """--dry-run 只打印计划，不发任何请求。"""
    platform = FakePlatform(found_for=lambda q: 100)
    _install(monkeypatch, platform)
    assert harv.main(["--year-slice", "--dry-run", "--out-dir", str(tmp_path)]) == 0
    assert platform.calls == 0, "--dry-run 不得发请求"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))


def test_parent_probe_is_not_a_data_page(tmp_path, monkeypatch):
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 1459), ("CitedCount:[0 TO 5]", 3979),
        ("CitedCount:[6 TO 20]", 1300), ("CitedCount:[21 TO 50]", 200),
        ("CitedCount:[51 TO *]", 159), ("PublishYear:2024", 7097)]))
    _install(monkeypatch, platform)
    harv.main(_slice_args(tmp_path))
    slices = _progress(tmp_path)["slices"]["anti_aging"]
    assert slices["2024"]["pages"] == 0
    assert slices["2024"]["calls"] == 1
    assert slices["2024"]["start"] == 0
    assert len([s for s in slices.values() if s["status"] == "done"]) == 5


def test_non_divisor_rows_respect_platform_boundary(tmp_path, monkeypatch):
    platform = FakePlatform(found_for=lambda q: 6101)
    _install(monkeypatch, platform)
    harv.main(["--topics", "anti_aging", "--rows", "80", "--max-cost", "2",
               "--out-dir", str(tmp_path)])
    assert all(start + rows <= 6100 for _, start, rows in platform.requests)
    state = _progress(tmp_path)["topics"]["anti_aging"]
    assert state["next_start"] == 6100
    assert state["status"] == "platform_capped"


def test_coverage_overcount_is_reported():
    progress = {"coverage_gaps": []}
    harv._record_coverage_gap(progress, harv.CONFIG["anti_aging"], 2024, "2024", 7000, 7100)
    assert progress["coverage_gaps"][0]["missing"] == -100


def test_budget_resume_expands_all_children_without_parent_reprobe(tmp_path, monkeypatch):
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 1459), ("CitedCount:[0 TO 5]", 3979),
        ("CitedCount:[6 TO 20]", 1300), ("CitedCount:[21 TO 50]", 200),
        ("CitedCount:[51 TO *]", 159), ("PublishYear:2024", 7097)]))
    _install(monkeypatch, platform)
    harv.main(_slice_args(tmp_path, "--max-cost", "0.05"))
    assert not _progress(tmp_path)["coverage_gaps"]
    harv.main(_slice_args(tmp_path))
    slices = _progress(tmp_path)["slices"]["anti_aging"]
    assert slices["2024"]["calls"] == 1
    assert slices["2024"]["status"] == "subdivided"
    assert sum(c["found"] for c in slices.values() if c["status"] == "done") == 7097


def test_default_output_is_main_repository():
    assert str(harv.DEFAULT_OUT_DIR) == "/root/work2/ArkBrain-Agent/corpus/literature-wf"


def test_coverage_warning_does_not_hide_fetch_failure(tmp_path, monkeypatch):
    platform = FakePlatform(found_for=_finder([
        ("NOT CitedCount", 100), ("CitedCount:[0 TO 5]", 2000),
        ("CitedCount:[6 TO 20]", 1500), ("CitedCount:[21 TO 50]", 800),
        ("CitedCount:[51 TO *]", 700), ("PublishYear:2024", 7000)]))
    _install(monkeypatch, platform)
    def search(query, **kwargs):
        if "CitedCount:[0 TO 5]" in query and kwargs.get("start") == 100:
            raise OSError("synthetic page failure")
        return platform(query, **kwargs)
    monkeypatch.setattr(harv.wf, "search_page", search)
    assert harv.main(_slice_args(tmp_path, "--retries", "1")) != 0
    assert _progress(tmp_path)["topics"]["anti_aging"]["status"] == "failed"
    failures = _progress(tmp_path)["topics"]["anti_aging"]["failed_pages"]
    assert any(not f.get("recovered") for f in failures), "其他子片的同游标成功不能恢复本片失败"


def test_parallel_slice_saves_are_serialized(tmp_path, monkeypatch):
    import threading
    import time
    platform = FakePlatform(found_for=lambda q: 7000 if "CitedCount" not in q else 1)
    _install(monkeypatch, platform)
    original = harv.save_progress
    guard = threading.Lock()
    active = 0
    overlaps = []
    def save(*args, **kwargs):
        nonlocal active
        with guard:
            active += 1
            if active > 1:
                overlaps.append(True)
        try:
            time.sleep(0.003)
            return original(*args, **kwargs)
        finally:
            with guard:
                active -= 1
    monkeypatch.setattr(harv, "save_progress", save)
    rc = harv.main(["--year-slice", "--topics", "anti_aging", "sarcopenia",
                   "--year-from", "2024", "--year-to", "2024",
                   "--concurrency", "2", "--out-dir", str(tmp_path)])
    assert rc == 0
    assert not overlaps, "并发主题必须串行写同一个进度检查点"


def test_slice_report_uses_topic_mapping_for_coverage(capsys):
    cursors = {"2024": {"year": 2024, "depth": 0, "found": 7000,
                        "status": "subdivided", "start": 0}}
    for i in range(5):
        cursors[f"child-{i}"] = {"year": 2024, "depth": 1, "found": 1400,
                                 "status": "done", "start": 1400}
    harv.print_slice_report({"slices": {"anti_aging": cursors}},
                            harv.CostMeter(0), {"anti_aging": {"label": "抗衰老"}}, 0)
    section = capsys.readouterr().out.split("覆盖核对（父片 found vs 子片 found 之和）：")[1]
    row = next(line for line in section.splitlines() if "2024" in line)
    assert row.split() == ["抗衰老", "2024", "7,000", "7,000", "0", "5"]


def test_recovered_retry_is_not_reported_as_pending_failure(tmp_path, monkeypatch, capsys):
    platform = FakePlatform(found_for=lambda q: 1)
    _install(monkeypatch, platform)
    attempts = 0
    def search(query, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("synthetic transient failure")
        return platform(query, **kwargs)
    monkeypatch.setattr(harv.wf, "search_page", search)
    assert harv.main(_slice_args(tmp_path, "--retries", "2", "--backoff", "0")) == 0
    assert "重跑会从此重试" not in capsys.readouterr().out
    assert _progress(tmp_path)["topics"]["anti_aging"]["failed_pages"][0]["recovered"]
