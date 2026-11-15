"""抓取落盘回归：A 层非核刊不是剔除，B 层同时属于 A 层（无网络/数据库）。"""
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wfdata_harvest as harv


def _item(doc_id, core_tags, journal="医学研究杂志"):
    """使用虚构文献，保留客户端归一化条目的 raw 字段形状。

    注：2026-11-16 起 class_code 不再是剔除判据（长寿医学多学科），
    剔除样本改用**领域错位刊名**构造，见 test_harvest_rejects_only_records_outside_tier_a。
    """
    return {
        "id": doc_id,
        "title": "衰老机制研究",
        "abstract": "研究衰老相关机制。",
        "journal": journal,
        "raw": {
            "Id": doc_id,
            "Title": ["衰老机制研究"],
            "Abstract": ["研究衰老相关机制。"],
            "PeriodicalTitle": [journal],
            "PeriodicalClassCode": ["R"],
            "CorePeriodical": core_tags,
        },
    }


def _records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_harvest_rejects_only_records_outside_tier_a(tmp_path, monkeypatch, capsys):
    """A-only、A+B、真剔除各一条；捕获曾把 A-only 重复写入 rejected 的缺陷。"""
    items = [_item("a-only", ["ISTIC"]), _item("core", ["PKU"]),
             _item("excluded", ["PKU"], "中国林业")]
    monkeypatch.setattr(harv.wf, "search_page",
                        lambda *a, **kw: {"items": items, "num_found": len(items)})
    topic = harv.CONFIG["anti_aging"]
    args = harv.build_parser().parse_args(["--max-raw", "3"])
    states = harv.load_states(tmp_path, [topic])
    meter = harv.CostMeter(max_cost=0.01)
    registry = harv.Registry(limit=None, raw_limit=3)

    harv.harvest_topic(topic, states[topic.key], states, args, meter,
                       registry, tmp_path, threading.Lock())

    a_ids = {r["doc_id"] for r in _records(tmp_path / "a_tier" / "anti_aging.jsonl")}
    b_ids = {r["doc_id"] for r in _records(tmp_path / "b_tier" / "anti_aging.jsonl")}
    rejected = _records(tmp_path / harv.REJECTED_NAME)
    assert a_ids == {"a-only", "core"}
    assert b_ids == {"core"}
    assert b_ids <= a_ids
    assert [r["doc_id"] for r in rejected] == ["excluded"]
    assert a_ids.isdisjoint(r["doc_id"] for r in rejected)
    assert all(r["reject_reason"] != "非核心期刊" for r in rejected)
    assert registry.rejected_by_reason == {"领域错位:林业": 1}
    assert registry.rejected_by_reason_b == {}
    assert states[topic.key]["rejected"] == 1
    assert states[topic.key]["written"] == 2
    assert states[topic.key]["written_core"] == 1
    progress = json.loads((tmp_path / harv.PROGRESS_NAME).read_text())
    assert progress["topics"][topic.key]["rejected"] == 1

    harv.print_summary(states, meter, registry, tmp_path, elapsed=0)
    summary = capsys.readouterr().out
    assert "A+B 合计" not in summary
    assert "B 层剔除原因分布" not in summary


def test_limit_stops_inside_page_and_resume_preserves_remaining_items(tmp_path, monkeypatch):
    items = [_item(f"d{i}", ["PKU"]) for i in range(5)]
    starts = []

    def search(*a, start, rows, **kw):
        starts.append(start)
        return {"items": items[start:start + rows], "num_found": len(items)}

    monkeypatch.setattr(harv.wf, "search_page", search)
    topic = harv.CONFIG["anti_aging"]
    args = harv.build_parser().parse_args(["--limit", "2"])
    states = harv.load_states(tmp_path, [topic])
    registry = harv.Registry(limit=2)
    harv.harvest_topic(topic, states[topic.key], states, args,
                       harv.CostMeter(1), registry, tmp_path, threading.Lock())
    assert registry.written == 2
    assert states[topic.key]["next_start"] == 2
    assert len(_records(tmp_path / "a_tier" / "anti_aging.jsonl")) == 2
    assert (tmp_path / harv.INDEX_NAME).exists(), "每页须持久化索引"
    registry2 = harv.Registry(limit=5)
    assert harv.restore_registry(tmp_path, [topic], registry2) == 2
    states2 = harv.load_states(tmp_path, [topic])
    harv.harvest_topic(topic, states2[topic.key], states2, args,
                       harv.CostMeter(1), registry2, tmp_path, threading.Lock())
    assert starts == [0, 2]
    assert registry2.written == 5
    assert len(_records(tmp_path / "a_tier" / "anti_aging.jsonl")) == 5


def test_cumulative_budget_includes_previous_calls():
    """`--max-cost` 是「**本次运行**最多花多少」，不是「累计总量上限」。

    【规则反转记录】
    原断言（已废弃）：`CostMeter(0.05, base_attempts=4)` 第 2 次 reserve 就该
    被拦 —— 因为它把历史 4 次也算进预算。这个语义会让运维没法用小预算续跑：
    账号累计已花 ¥36.31 时，`--max-cost 0.5` 一启动就 `budget_stopped`，
    一次都跑不了（2026-11-16 实测踩到，是当日两次空跑的原因）。

    现行断言：预算只看本次运行（`self.attempts`）；历史累计次数仍可从
    `cumulative_attempts` 读出，用于报表口径，但**不参与预算判定**。
    """
    meter = harv.CostMeter(0.05, base_attempts=4)
    # 预算 ¥0.05 = 本次最多 5 次；历史 4 次不计入
    for _ in range(5):
        assert meter.reserve()
    assert not meter.reserve()          # 第 6 次超本次预算
    assert meter.attempts == 5          # 本次已跑 5 次
    assert meter.cumulative_attempts == 9   # 报表口径仍含历史 4 次


@pytest.mark.parametrize("failure", [TimeoutError("timeout"),
    json.JSONDecodeError("bad response", "broken", 0)])
def test_fetch_retries_timeout_and_json_errors(monkeypatch, failure):
    calls = []

    def search(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise failure
        return {"items": [], "num_found": 0}

    monkeypatch.setattr(harv.wf, "search_page", search)
    meter = harv.CostMeter(1)
    assert harv._fetch_page(harv.CONFIG["anti_aging"], 100, 0,
                           harv.DEFAULT_COLLECTION, meter, 2, 0) == ([], 0)
    assert meter.attempts == 2


def test_restore_recovers_tiers_rejections_and_all_topic_memberships(tmp_path):
    a = tmp_path / "a_tier"
    b = tmp_path / "b_tier"
    a.mkdir()
    b.mkdir()
    (a / "anti_aging.jsonl").write_text(json.dumps({"doc_id": "core", "core_tags": ["PKU"]}) + "\n")
    (b / "anti_aging.jsonl").write_text(json.dumps({"doc_id": "core"}) + "\n")
    (tmp_path / harv.REJECTED_NAME).write_text(json.dumps({"doc_id": "bad", "reject_reason": "无摘要"}) + "\n")
    (tmp_path / harv.INDEX_NAME).write_text(json.dumps({"doc_topics": {
        "core": {"topics": ["anti_aging", "epigenetics"], "tier": "B"},
        "bad": {"topics": ["anti_aging"], "tier": "A"}}}))
    registry = harv.Registry(limit=10)
    harv.restore_registry(tmp_path, [harv.CONFIG["anti_aging"]], registry)
    assert registry.written == 1
    assert registry.written_core == 1
    assert registry.tier_of_doc["core"] == harv.wt.TIER_B
    assert registry.rejected_by_reason == {"无摘要": 1}
    assert not registry.claim("bad", "nutrition"), "剔除项跨运行不得重复记数"
    harv.write_index(tmp_path, registry, [harv.CONFIG["anti_aging"]])
    index = json.loads((tmp_path / harv.INDEX_NAME).read_text())
    assert index["doc_topics"] == {
        "core": {"topics": ["anti_aging", "epigenetics"], "tier": harv.wt.TIER_B}}


def test_concurrent_topic_limits_are_exact_and_topics_get_coverage(tmp_path, monkeypatch):
    topics = list(harv.CONFIG.values())[:3]
    args = harv.build_parser().parse_args(["--topic-limit", "2", "--limit", "6"])
    states = harv.load_states(tmp_path, topics)
    registry = harv.Registry(limit=6)

    def search(query, **kw):
        return {"items": [_item(query + str(i), ["PKU"]) for i in range(10)], "num_found": 10}

    monkeypatch.setattr(harv.wf, "search_page", search)
    lock = threading.Lock()
    meter = harv.CostMeter(1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(harv.harvest_topic, t, states[t.key], states,
                    args, meter, registry, tmp_path, lock) for t in topics]
        for future in futures:
            future.result()
    assert registry.written == 6
    assert [s["written"] for s in states.values()] == [2, 2, 2]
    assert [s["next_start"] for s in states.values()] == [2, 2, 2]


def test_topic_names_are_canonical_and_old_progress_is_readable(tmp_path):
    assert "metabolic" in harv.CONFIG and "cognition" in harv.CONFIG
    (tmp_path / harv.PROGRESS_NAME).write_text(json.dumps({"topics": {
        "diabetes": {"next_start": 100, "written": 76}}}))
    (tmp_path / "a_tier").mkdir()
    (tmp_path / "a_tier" / "diabetes.jsonl").write_text('{"doc_id":"old"}\n')
    states = harv.load_states(tmp_path, [harv.CONFIG["metabolic"]])
    assert states["metabolic"]["next_start"] == 100
    registry = harv.Registry(limit=100)
    assert harv.restore_registry(tmp_path, [harv.CONFIG["metabolic"]], registry) == 1
    assert registry.topic_lists()["old"] == ["metabolic"]


def test_failed_page_is_persisted_and_does_not_expose_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(harv.wf, "APP_KEY", "synthetic-test-key")

    def search(*a, **kw):
        raise TimeoutError("failed synthetic-test-key")

    monkeypatch.setattr(harv.wf, "search_page", search)
    args = harv.build_parser().parse_args(["--retries", "2", "--backoff", "0"])
    topic = harv.CONFIG["anti_aging"]
    states = harv.load_states(tmp_path, [topic])
    harv.harvest_topic(topic, states[topic.key], states, args, harv.CostMeter(1),
                       harv.Registry(limit=10), tmp_path, threading.Lock())
    progress_text = (tmp_path / harv.PROGRESS_NAME).read_text()
    progress = json.loads(progress_text)
    assert states[topic.key]["status"] == "failed"
    assert progress["topics"][topic.key]["next_start"] == 0
    assert progress["totals"]["cumulative_attempts"] == 2
    assert progress["topics"][topic.key]["failed_pages"]
    assert "synthetic-test-key" not in progress_text + capsys.readouterr().err


def test_main_resume_at_limit_makes_no_request(tmp_path, monkeypatch):
    (tmp_path / "a_tier").mkdir()
    (tmp_path / "a_tier" / "anti_aging.jsonl").write_text('{"doc_id":"already"}\n')
    monkeypatch.setattr(harv.wf, "APP_KEY", "synthetic")

    def forbidden(*a, **kw):
        raise AssertionError("已达累计配额，不得调用外部 API")

    monkeypatch.setattr(harv.wf, "search_page", forbidden)
    assert harv.main(["--topics", "anti_aging", "--limit", "1", "--out-dir", str(tmp_path)]) == 0
    progress = json.loads((tmp_path / harv.PROGRESS_NAME).read_text())
    assert progress["topics"]["anti_aging"]["written"] == 1
    assert progress["totals"]["cumulative_attempts"] == 0


def _read_rejected_membership(tmp_path):
    """读被拒集合的「主题归属」表。

    【位置变更记录】2026-11-16 起它落在独立文件 `.rejected_topics.json`；
    旧版内嵌在 `.harvest_progress.json` 的 `rejected_topics` 键里。
    这个 helper 先读新位置、再退回旧位置，让断言只关心内容不关心落盘形状。
    """
    new_path = tmp_path / ".rejected_topics.json"
    if new_path.exists():
        return json.loads(new_path.read_text())
    progress = json.loads((tmp_path / harv.PROGRESS_NAME).read_text())
    return progress.get("rejected_topics", {})


def test_cross_topic_duplicate_membership_survives_each_page_and_restart(tmp_path, monkeypatch):
    topics = [harv.CONFIG["anti_aging"], harv.CONFIG["epigenetics"]]
    monkeypatch.setattr(harv.wf, "search_page", lambda *a, **kw: {
        "items": [_item("shared", ["PKU"])], "num_found": 1})
    states = harv.load_states(tmp_path, topics)
    args = harv.build_parser().parse_args([])
    registry = harv.Registry(limit=10)
    meter = harv.CostMeter(1)
    lock = threading.Lock()
    for topic in topics:
        harv.harvest_topic(topic, states[topic.key], states, args, meter, registry, tmp_path, lock)
    index = json.loads((tmp_path / harv.INDEX_NAME).read_text())
    assert index["doc_topics"]["shared"]["topics"] == ["anti_aging", "epigenetics"]
    restored = harv.Registry(limit=10)
    harv.restore_registry(tmp_path, [topics[0]], restored)
    assert restored.written == 1
    assert restored.topic_lists()["shared"] == ["anti_aging", "epigenetics"]


def test_restore_fails_explicitly_if_core_record_missing_from_b_file(tmp_path):
    (tmp_path / "a_tier").mkdir()
    (tmp_path / "a_tier" / "anti_aging.jsonl").write_text(
        json.dumps({"doc_id": "incomplete", "core_tags": ["PKU"]}) + "\n")
    with pytest.raises(ValueError, match="B 层缺少"):
        harv.restore_registry(tmp_path, [harv.CONFIG["anti_aging"]], harv.Registry(limit=10))


def test_sync_counts_rebuilds_rejected_when_progress_lags(tmp_path):
    topic = harv.CONFIG["anti_aging"]
    states = harv.load_states(tmp_path, [topic])
    (tmp_path / harv.REJECTED_NAME).write_text(json.dumps({
        "doc_id": "excluded", "topic": "anti_aging", "reject_reason": "无摘要"}) + "\n")
    registry = harv.Registry(limit=10)
    harv.restore_registry(tmp_path, [topic], registry)
    harv._sync_state_counts(tmp_path, states, registry)
    assert states[topic.key]["rejected"] == 1


def test_legacy_rejected_membership_survives_two_restarts_without_indexing_rejected(tmp_path):
    topic = harv.CONFIG["anti_aging"]
    args = harv.build_parser().parse_args([])
    (tmp_path / harv.REJECTED_NAME).write_text('{"doc_id":"old-reject","reject_reason":"无摘要"}\n')
    (tmp_path / harv.INDEX_NAME).write_text(json.dumps({"doc_topics": {
        "old-reject": {"topics": ["anti_aging", "epigenetics"], "tier": "A"}}}))
    registry = harv.Registry(limit=10)
    harv.restore_registry(tmp_path, [topic], registry)
    harv.write_index(tmp_path, registry, [topic])
    harv.save_progress(tmp_path, args, harv.load_states(tmp_path, [topic]),
                       harv.CostMeter(1), registry)
    for _ in range(2):
        registry = harv.Registry(limit=10)
        harv.restore_registry(tmp_path, [topic], registry)
        assert registry.seen["old-reject"] == "anti_aging"
        assert registry.topic_lists()["old-reject"] == ["anti_aging", "epigenetics"]
        harv.save_progress(tmp_path, args, harv.load_states(tmp_path, [topic]),
                           harv.CostMeter(1), registry)
    assert json.loads((tmp_path / harv.INDEX_NAME).read_text())["doc_topics"] == {}


def test_main_persists_legacy_rejected_membership_before_starting_threads(tmp_path, monkeypatch):
    (tmp_path / harv.REJECTED_NAME).write_text('{"doc_id":"old-reject","reject_reason":"无摘要"}\n')
    (tmp_path / harv.INDEX_NAME).write_text(json.dumps({"doc_topics": {
        "old-reject": {"topics": ["anti_aging"], "tier": "A"}}}))
    monkeypatch.setattr(harv.wf, "APP_KEY", "synthetic")

    class StopBeforeStartingThreads:
        def __init__(self, *a, **kw):
            """验证：启动线程前，legacy 被拒记录的「主题归属」已持久化。

            【位置变更记录】原断言读 `progress["rejected_topics"]` —— 即内嵌在
            `.harvest_progress.json` 里。2026-11-16 性能修复后，被拒集合拆到
            独立文件 `.rejected_topics.json`（原位置 26 万条 / 3.61MB，占进度
            文件 88%，且每抓一页都要重建一次，把进程压到 99% CPU）。
            断言**意图不变**（legacy 归属必须在起线程前落盘），只是换了读处。
            """
            rejected = json.loads((tmp_path / ".rejected_topics.json").read_text())
            assert rejected["old-reject"]["primary_topic"] == "anti_aging"
            raise RuntimeError("验证已到达线程池启动边界")

    monkeypatch.setattr(harv, "ThreadPoolExecutor", StopBeforeStartingThreads)
    with pytest.raises(RuntimeError, match="线程池启动边界"):
        harv.main(["--topics", "anti_aging", "--out-dir", str(tmp_path)])
