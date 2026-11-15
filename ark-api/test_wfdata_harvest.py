#!/usr/bin/env python3
"""万方中文语料（抓取 + 入库）测试（ark-api/wfdata_harvest.py / evidence_ingest.py）。

覆盖：
  A. 客户端字段归一化（2026-11-13 修正的 4 处实现缺陷）
     · doc["fields"] 与 doc["Periodical"] 合并 —— Abstract 不再被丢掉
     · DOI 字段名是大写 DOI（不是 Doi）
  B. 抓取器纯逻辑（无网络）
     · 跨主题去重（同一 doc_id 只落盘一次，但主题归属全记）
     · 全局记录配额（--limit）与护栏触发
     · 成本护栏（--max-cost）到顶即拒发调用
     · build_record 的 has_abstract 标记
  C. 入库映射
     · source_system='wanfang_zh'、source_id 前缀、doi_pmid 留空 / DOI 进 alt_ids
     · 中文分级规则 wanfang.zh_design@v1
  D. 库内行为（独占 schema）
     · 中文检索命中（中文标题 + 中文摘要 -> evidence_search_query）
     · 幂等：同一批行连导两次 -> 第二次新增 0
     · 与既有 europe_pmc 行**同 DOI** 时不撞唯一索引（本次设计的核心约束）
     · 无摘要的行仍入库且可被中文检索命中（标题/期刊名）
     · 既有行零变动

【测试隔离】每次 run 独占一个 schema（pytest_ev_<uuid4>），迁移与全部查询都在该 schema 内进行，
  结束即整体 DROP —— 与 public 及其它 run 完全隔离。

【语料来源】本文件**不依赖**本机 corpus/ 目录（该目录不入库，别机没有）。
  语料样本在内存里现造，字段名与真实语料一致（见 .ai/FIX-wfdata-harvest.md）。

Run:
    /usr/bin/python3 ark-api/test_wfdata_harvest.py
    cd ark-api && /usr/bin/python3 -m pytest test_wfdata_harvest.py -q
"""
import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# 与 ark-api/test_ingest.py 同惯例：os.environ 优先，缺失时给开发库默认值。
os.environ.setdefault("DATABASE_URL", "postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain")

from db import create_pool  # noqa: E402
from migrate import run_migrations  # noqa: E402
import evidence_ingest as ing  # noqa: E402
import wfdata_client as wf  # noqa: E402
import wfdata_tiering as wt  # noqa: E402  —— 分层判据的唯一真源
import wfdata_harvest as harv  # noqa: E402

#: 独占 schema 名：只允许安全字符，防 SQL 注入面
_SCHEMA_RE = re.compile(r"^pytest_ev_[0-9a-f]{12}$")

#: 本文件专用的 source_version 段，避免与真实语料 v1 撞唯一键
SV = "pytest-wf-v1"


# ---------------------------------------------------------------- 语料样本

def wf_record(
    doc_id: str = "yxyjtx201305011",
    title: str = "MTH2和MTH3蛋白在快速老化模型鼠SAMP8胸腺中增龄性表达的比较研究",
    abstract: str = "目的 检测抗核酸氧化酶蛋白MTH2和MTH3在快速老化小鼠SAMP8胸腺中的表达。",
    journal: str = "医学研究杂志",
    year: int = 2013,
    doi: str = "10.3969/j.issn.1673-548X.2013.05.011",
    topics: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """一条万方语料记录（结构与 corpus/literature-wf 真实语料一致）。"""
    record: dict[str, Any] = {
        "doc_id": doc_id,
        "title": title,
        "title_en": "Change of MTH2 and MTH3 Expression with Aging in Thymus",
        "abstract": abstract,
        "has_abstract": bool(abstract),
        "journal": journal,
        "journal_en": "Journal of Medical Research",
        "year": year,
        "doi": doi,
        "authors": ["蒙茗", "黑爱莲"],
        "keywords": ["MTH2蛋白", "增龄性变化"],
        "language": "chi",
        "cited_count": 2,
        "has_fulltext": True,
        "collection": "OpenPeriodicalChi",
        "source": "wanfang",
    }
    if topics is not None:
        record["_topics"] = topics
    record.update(extra)
    return record


# ---------------------------------------------------------------- 独占 schema 环境

class IngestEnv:
    """独占 schema 的测试环境：schema 名 + 建在该 schema 上的连接池。

    连接池必须与查询在**同一个事件循环**内使用（asyncpg 绑定 loop），
    故每次操作都自建自销一个池，而不是跨用例复用长驻池。
    """

    def __init__(self, schema: str):
        self.schema = schema
        self._settings = {"search_path": schema}

    async def _with_conn(self, fn):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await fn(conn)
        finally:
            await pool.close()

    def fetch(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetch(sql, *args)))

    def fetchrow(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchrow(sql, *args)))

    def fetchval(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.fetchval(sql, *args)))

    def execute(self, sql: str, *args):
        return asyncio.run(self._with_conn(lambda c: c.execute(sql, *args)))

    async def _upsert(self, rows):
        pool = await create_pool(server_settings=self._settings)
        try:
            async with pool.acquire() as conn:
                return await ing.upsert_rows(conn, rows)
        finally:
            await pool.close()

    def upsert(self, rows) -> dict:
        return asyncio.run(self._upsert(rows))


async def _create_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        await pool.close()


async def _drop_schema(schema: str) -> None:
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        await pool.close()


async def _bootstrap(env: IngestEnv) -> None:
    """在独占 schema 内跑全部迁移（0001..0006）。"""
    pool = await create_pool(server_settings=env._settings)
    try:
        await run_migrations(pool)
    finally:
        await pool.close()


def _setup_env() -> IngestEnv:
    schema = _schema_name()
    assert _SCHEMA_RE.match(schema), f"schema 名不安全：{schema}"
    asyncio.run(_create_schema(schema))
    env = IngestEnv(schema)
    asyncio.run(_bootstrap(env))
    return env


def _teardown_env(env: IngestEnv) -> None:
    asyncio.run(_drop_schema(env.schema))


def _schema_name() -> str:
    return f"pytest_ev_{uuid.uuid4().hex[:12]}"


try:
    import pytest

    @pytest.fixture(scope="module")
    def env():
        e = _setup_env()
        try:
            yield e
        finally:
            _teardown_env(e)

except ImportError:  # pragma: no cover — 无 pytest 时仅脚本模式可用
    pytest = None


# ================================================================ A. 客户端字段归一化

def test_doc_fields_merges_periodical_subobject() -> None:
    """doc["fields"] 是资源子对象的**真子集** —— 只读 fields 会丢掉摘要与作者。

    这正是 2026-11-13 批量抓取前修掉的实现缺陷：旧实现「fields 非空就用 fields」，
    于是 Abstract / Creator / CitedCount / Column 等整段丢失。
    """
    doc = {
        "resourceType": "periodical",
        "fields": {"Id": "abc", "DOI": "10.1/x", "PublishYear": 2020},
        "Periodical": {
            "Id": "abc", "DOI": "10.1/x", "PublishYear": 2020,
            "Title": ["中文标题", "English Title"],
            "Abstract": ["中文摘要正文"],
            "Creator": ["张三", "李四"],
            "CitedCount": 7,
        },
    }
    f = wf._doc_fields(doc)
    assert f.get("Abstract") == ["中文摘要正文"], "Abstract 必须来自 Periodical 子对象"
    assert f.get("Creator") == ["张三", "李四"], "Creator 必须来自 Periodical 子对象"
    assert f.get("CitedCount") == 7
    assert f.get("DOI") == "10.1/x"
    assert f.get("Id") == "abc"


def test_doc_fields_falls_back_to_periodical_only() -> None:
    """没有 fields 的响应（只有资源子对象）也要能取到字段。"""
    doc = {"Periodical": {"Id": "only", "Abstract": ["摘要"]}}
    f = wf._doc_fields(doc)
    assert f.get("Abstract") == ["摘要"]
    assert f.get("Id") == "only"


def test_search_reads_uppercase_doi_field() -> None:
    """DOI 字段名是全大写 —— 旧实现读 Doi 导致 DOI 全为 None。"""
    items = wf._normalize_documents([{
        "resourceType": "periodical",
        "fields": {"Id": "x"},
        "Periodical": {"Id": "x", "Title": ["中文题"], "DOI": "10.3969/j.issn.1",
                       "Abstract": ["中文摘要"], "Keywords": ["衰老"],
                       "PublishYear": 2021, "Language": "chi"},
    }])
    assert items[0]["doi"] == "10.3969/j.issn.1"
    assert items[0]["keywords"] == ["衰老"]
    assert items[0]["abstract"] == "中文摘要"
    assert items[0]["year"] == 2021


# ================================================================ B. 抓取器纯逻辑

def test_registry_dedups_across_topics() -> None:
    """同一 doc_id 跨主题重复：只落盘一次，但主题归属全部记下。"""
    reg = harv.Registry(limit=None)
    assert reg.admit("doc1", "anti_aging") is True
    assert reg.admit("doc1", "epigenetics") is False, "重复文献不得二次落盘"
    assert reg.admit("doc1", "microbiome") is False
    assert reg.written == 1
    assert reg.duplicates == 2
    assert reg.topic_lists()["doc1"] == ["anti_aging", "epigenetics", "microbiome"]


def test_registry_quota_is_global_and_stops_topics() -> None:
    """--limit 是全局配额（跨主题共享），用尽后置 exhausted，各主题停止翻页。"""
    reg = harv.Registry(limit=2)
    assert reg.admit("a", "t1") is True
    assert reg.admit("b", "t2") is True
    assert reg.exhausted is False
    assert reg.admit("c", "t3") is False
    assert reg.exhausted is True, "配额用尽必须置 exhausted"
    assert reg.written == 2, "超配额的新文献不得落盘"
    assert "c" not in reg.seen, "未落盘的文献不得占用去重登记"


def test_registry_restore_rebuilds_from_disk() -> None:
    """断点续传：从已落盘文件重建登记（文件即事实）。"""
    reg = harv.Registry(limit=None)
    reg.restore("doc1", "anti_aging")
    reg.restore("doc2", "epigenetics")
    assert reg.written == 2
    assert reg.admit("doc1", "microbiome") is False, "已落盘的文献不得重复落盘"
    assert reg.duplicates == 1


def test_cost_meter_guardrail_blocks_calls() -> None:
    """成本护栏：max_cost=0.05 -> 只放行 5 次调用，第 6 次被拒。"""
    meter = harv.CostMeter(max_cost=0.05)
    for _ in range(5):
        assert meter.reserve() is True
    assert meter.reserve() is False, "超出预算必须拒绝调用"
    assert meter.stopped_by_guard is True
    assert meter.attempts == 5
    assert meter.spent == 0.05


def test_cost_meter_cumulative_across_runs() -> None:
    """跨多次运行的成本口径必须是累计值（分次报告会让总账对不上）。"""
    meter = harv.CostMeter(max_cost=1.0, base_attempts=40)
    meter.reserve()
    assert meter.cumulative_attempts == 41
    assert meter.cumulative_spent == 0.41


def test_build_record_marks_has_abstract() -> None:
    """摘要为空的行**仍然保留**（元数据有价值），但标记 has_abstract=false。"""
    with_abs = harv.build_record(
        {"id": "d1", "title": "题", "abstract": "中文摘要", "authors": [],
         "keywords": [], "year": 2020}, "OpenPeriodicalChi")
    without = harv.build_record(
        {"id": "d2", "title": "题2", "abstract": "", "authors": [],
         "keywords": [], "year": 2020}, "OpenPeriodicalChi")
    assert with_abs["has_abstract"] is True
    assert without["has_abstract"] is False
    assert without["doc_id"] == "d2", "无摘要的行不得被丢弃"


def test_build_record_has_no_timestamp_or_topic() -> None:
    """记录里不得有时间戳/主题归属 —— 否则每次抓取 checksum 不同，入库幂等会被打破。"""
    record = harv.build_record(
        {"id": "d1", "title": "题", "abstract": "摘要", "authors": [],
         "keywords": [], "year": 2020}, "OpenPeriodicalChi")
    blob = json.dumps(record, ensure_ascii=False)
    for forbidden in ("harvested_at", "timestamp", "topic", "fetched"):
        assert forbidden not in blob, f"记录里不该出现 {forbidden}"


def test_rows_argument_capped_at_100() -> None:
    """rows>100 会被平台静默返回空数组 —— 必须在 CLI 层就钳住。"""
    args = harv.build_parser().parse_args(["--rows", "200"])
    assert args.rows == 100


# ================================================================ B2. 精度过滤
#
# 【判据真源】ark-api/wfdata_tiering.py（commit 6bc0114，真机实测）。
# 本文件只测**接线**（harvest 是否正确调用 wt、层归属是否正确），
# 判据本身由 wt 负责，不在这里重复实现 —— 避免两处漂移。

def _wf_item(**overrides: Any) -> dict[str, Any]:
    """构造一条带原始字段的万方条目（raw 形状 = Periodical 子对象）。"""
    item = {
        "id": "x1",
        "title": "线粒体功能衰退与衰老进程的关系",
        "abstract": "本文综述线粒体功能衰退在衰老进程中的作用机制。",
        "journal": "中华老年医学杂志",
        "raw": {
            "Id": "x1",
            "Title": ["线粒体功能衰退与衰老进程的关系"],
            "Abstract": ["本文综述线粒体功能衰退在衰老进程中的作用机制。"],
            "PeriodicalTitle": ["中华老年医学杂志"],
            "PeriodicalClassCode": ["R"],
            "MachinedClassCode": ["R339", "R592"],
            "CorePeriodical": ["ISTIC"],
            "DOI": "10.3969/j.issn.1673-548X.2013.05.011",
            "CitedCount": 2,
        },
    }
    item.update(overrides)
    return item


def test_filter_uses_tiering_module_as_source_of_truth() -> None:
    """harvest 必须用 wt 的判据，不得自造一套。"""
    assert harv.MEDICAL_CLASS_PREFIX == wt.MEDICAL_PREFIX
    assert harv.JUNK_TITLE_WORDS == wt.JUNK_TITLE_WORDS
    assert harv.JUNK_JOURNAL_WORDS == wt.JUNK_JOURNAL_WORDS
    assert harv.CORE_TAGS_STRICT == wt.CORE_STRICT
    assert "ISTIC" not in wt.CORE_STRICT, "B 层不得认 ISTIC"


def test_filter_passes_medical_record() -> None:
    """医学期刊 + 有摘要 + 中文标题 -> 通过 A 层。"""
    assert harv.filter_tier_a(_wf_item()) == ""
    tier, reason = harv.tier_of(_wf_item())
    assert tier == wt.TIER_A and reason is None


MEDICAL_MULTIDISCIPLINARY_TITLE = "Sarcopenia小鼠骨骼肌氧化应激及运动干预研究"


def test_filter_accepts_multidisciplinary_journals() -> None:
    """【2026-11-16 规则反转】非 R 类期刊上的长寿医学文献必须收录。

    旧规则「期刊首选分类号非 R 即剔除」被实测证伪：NQ(生物化学)、TS(食品工业)、
    G8(体育)、S8(动物医学) 上有大量长寿医学核心文献，包括
    「爬梯运动对 Sarcopenia 小鼠骨骼肌氧化应激」（pcc=GA，被旧规则全数丢弃）。
    长寿医学是多学科集合，入口不得按学科分类号设门槛。
    """
    for pcc in (["NQ"], ["TS"], ["G8"], ["S8"], ["GA"], ["SA"]):
        raw = {**_wf_item()["raw"], "PeriodicalClassCode": pcc,
               "Title": [MEDICAL_MULTIDISCIPLINARY_TITLE],
               "Abstract": ["探讨运动干预对衰老小鼠骨骼肌的影响。"]}
        item = _wf_item(raw=raw, title=MEDICAL_MULTIDISCIPLINARY_TITLE,
                        abstract="探讨运动干预对衰老小鼠骨骼肌的影响。")
        assert not harv.filter_tier_a(item), \
            f"{pcc} 类期刊上的长寿医学文献被误剔，实得 {harv.filter_tier_a(item)}"
        tier, _ = harv.tier_of(item)
        assert tier is not None


def test_entry_filter_ignores_classcode_entirely() -> None:
    """【2026-11-16 规则反转】入口不再看期刊分类号，判据交给内容相关性打标。

    旧测试断言「期刊首选非 R 即须剔除，即使文章分类号含 R」。
    实测该判据零区分度：抓取查询式本已带 `AND MachinedClassCode:R*`，
    A 层 600 条样本含 R=100%、rejected 600 条样本含 R=100%，区分不出任何东西。
    期刊分类号更糟——它把整个体育/食品/动物医学学科的长寿医学文献一起排掉。
    """
    item = _wf_item(raw={
        **_wf_item()["raw"],
        "PeriodicalClassCode": ["NQ"],
        "MachinedClassCode": ["D919.2", "R285.5", "R339.38"],
        "Title": [MEDICAL_MULTIDISCIPLINARY_TITLE],
        "Abstract": ["探讨运动干预对衰老小鼠骨骼肌的影响。"],
    })
    assert not harv.filter_tier_a(item), "分类号不得作为入口门槛"
    assert wt.relevance_of(item) == "high", "内容相关性应正确打 high"


def test_filter_rejects_junk_titles() -> None:
    """规则2：标题里的通知类词 -> 剔除。"""
    for word in wt.JUNK_TITLE_WORDS:
        raw = {**_wf_item()["raw"], "Title": [f"关于{word}的说明"]}
        item = _wf_item(raw=raw, title=f"关于{word}的说明")
        assert harv.filter_tier_a(item).startswith("标题通知类"), \
            f"{word} 应被剔除"


def test_filter_rejects_only_misdomained_journals() -> None:
    """【2026-11-16 规则反转】只删「领域错位」刊物，不删宽泛词刊物。

    旧规则按 JUNK_JOURNAL_WORDS（含"教育/管理/生活/农业/茶叶/兽医"等宽泛词）剔除，
    误伤了《体育研究与教育》的 Sarcopenia 小鼠研究（"教育"）、
    《畜牧兽医学报》的衰老动物模型（"畜牧/兽医"）、
    《食品工业科技》的白藜芦醇抗衰老研究（"茶叶/农业"）。
    新规则只认无交集的领域（农林牧渔生产/化工方法学/纯科普刊）。
    """
    from longevity_relevance import JOURNAL_MISDOMAIN
    for word in JOURNAL_MISDOMAIN[:40]:  # 抽样，全表在 test_longevity_relevance
        raw = {**_wf_item()["raw"], "PeriodicalTitle": [f"{word}杂志"]}
        item = _wf_item(raw=raw, journal=f"{word}杂志")
        assert harv.filter_tier_a(item).startswith("领域错位"), \
            f"{word} 应被判领域错位，实得 {harv.filter_tier_a(item)}"


def test_filter_rejects_missing_abstract() -> None:
    """规则4：必须有摘要。"""
    raw = {**_wf_item()["raw"], "Abstract": []}
    item = _wf_item(raw=raw, abstract="")
    assert harv.filter_tier_a(item) == "无摘要"


def test_tier_b_requires_core_journal() -> None:
    """B 层 = A 层 + 核心期刊；ISTIC 不算核心（门槛太低）。"""
    istic_only = _wf_item(raw={**_wf_item()["raw"], "CorePeriodical": ["ISTIC"]})
    tier, _ = harv.tier_of(istic_only)
    assert tier == wt.TIER_A, "只有 ISTIC 不得进 B 层"

    for tag in wt.CORE_STRICT:
        item = _wf_item(raw={**_wf_item()["raw"], "CorePeriodical": [tag]})
        tier, _ = harv.tier_of(item)
        assert tier == wt.TIER_B, f"{tag} 应进 B 层"


def test_tier_b_is_subset_of_tier_a() -> None:
    """B ⊂ A：B 层文献必须也通过 A 层判据（tier_of 一次调用给出同一结论）。"""
    item = _wf_item(raw={**_wf_item()["raw"], "CorePeriodical": ["PKU"]})
    tier, reason = harv.tier_of(item)
    assert tier == wt.TIER_B
    assert harv.filter_tier_a(item) == "", "B 层文献必须同时通过 A 层"


def test_record_keeps_core_and_class_codes() -> None:
    """核心期刊标记与分类号必须留在输出 JSON 里（供后续按核刊筛）。"""
    record = harv.build_record(_wf_item(), "OpenPeriodicalChi")
    assert record["core_tags"] == ["ISTIC"]
    assert record["class_codes"] == ["R339", "R592"]
    assert record["periodical_class_code"] == "R"
    assert isinstance(record["quality_score"], int), "质量分必须写进记录"


def test_registry_raw_limit_caps_fetched_records() -> None:
    """--max-raw 限定抓回来的原始条数（精度验收用）。"""
    reg = harv.Registry(limit=None, raw_limit=100)
    assert reg.reserve_raw(100) == 100
    assert reg.reserve_raw(100) == 0, "原始配额用尽后不再放行"
    assert reg.exhausted is True


def test_registry_reject_reason_counters() -> None:
    """剔除原因要按原因 + 层计数（验收要看原因分布）。"""
    reg = harv.Registry(limit=None)
    reg.note_reject("pcc非R类:NQ", "A")
    reg.note_reject("pcc非R类:NQ", "A")
    reg.note_reject("非核心期刊", "B")
    assert reg.rejected_by_reason == {"pcc非R类:NQ": 2, "非核心期刊": 1}
    assert reg.rejected_by_reason_a == {"pcc非R类:NQ": 2}
    assert reg.rejected_by_reason_b == {"非核心期刊": 1}


def test_config_covers_longevity_pyramid() -> None:
    """主题表必须按 Longevity Pyramid 五层覆盖，且无孤儿主题。

    2026-11-16 从 8 个主题扩到 21 个 —— 用户裁定「长寿医学是多学科集合，
    运动学、生活方式、成分学、心理学，等等都是考量的维度」。
    原 8 主题偏分子机制，心理学/睡眠/社会连接维度完全空白。

    这里断言的是**结构完整性**而不是固定数量：主题会继续增加，
    写死 len()==8 会让每次扩表都要改测试，那是噪声不是保护。
    """
    assert len(harv.CONFIG) >= 8
    for key, topic in harv.CONFIG.items():
        assert topic.key == key
        assert topic.query.strip()
        assert topic.expected_found > 0


def test_every_topic_belongs_to_a_pyramid_layer() -> None:
    """无孤儿主题：每个主题至少挂在金字塔一层。"""
    mapped = set()
    for topics in harv.PYRAMID_TOPIC_MAP.values():
        mapped |= set(topics)
    orphans = [k for k in harv.CONFIG if k not in mapped]
    assert orphans == [], f"孤儿主题（未挂金字塔任何层）: {orphans}"


def test_pyramid_map_references_existing_topics() -> None:
    """映射不得引用不存在的主题 —— 否则覆盖率统计会静默失真。"""
    for layer, topics in harv.PYRAMID_TOPIC_MAP.items():
        for t in topics:
            assert t in harv.CONFIG, f"{layer} 引用了不存在的主题 {t}"
    for hallmark, topics in harv.HALLMARK_TOPIC_MAP.items():
        for t in topics:
            assert t in harv.CONFIG, f"{hallmark} 引用了不存在的主题 {t}"


def test_all_twelve_hallmarks_have_topic_support() -> None:
    """12 项衰老标志每项都要有主题支撑（否则数据集在机制维度不完整）。"""
    assert len(harv.HALLMARK_TOPIC_MAP) == 12
    for hallmark, topics in harv.HALLMARK_TOPIC_MAP.items():
        assert topics, f"{hallmark} 无主题支撑"


def test_psychology_dimension_exists() -> None:
    """用户裁定明确点名「心理学」—— 必须有专属主题，不能靠 cognition 兜底。

    且检索式必须绑定衰老语境：第一轮探测「心理」单独做词 → 844,846 条
    全学科噪声，不是长寿医学语料。
    """
    assert "psychology" in harv.CONFIG
    q = harv.CONFIG["psychology"].query
    assert "衰老" in q or "老年" in q, "心理学检索式必须绑定衰老语境"


def test_sleep_is_independent_topic_from_cognition() -> None:
    """睡眠独立成题：cognition 把睡眠与认知混在一起，粒度太粗。"""
    assert "sleep" in harv.CONFIG
    assert harv.CONFIG["sleep"].key != harv.CONFIG["cognition"].key


# ================================================================ C. 入库映射

def test_wanfang_row_mapping() -> None:
    """wanfang_zh 层：source_id 带前缀、doi_pmid 留空、DOI 进 alt_ids。"""
    row = ing.build_wanfang_zh_row(wf_record(), SV)
    assert row["source_system"] == "wanfang_zh"
    assert row["doc_type"] == "literature"
    assert row["source_id"] == "wf:yxyjtx201305011"
    assert row["doc_key"] == "wf:yxyjtx201305011"
    assert row["doi_pmid"] is None, "DOI 不得进 doi_pmid（会撞唯一索引）"
    assert row["alt_ids"] == ["10.3969/j.issn.1673-548X.2013.05.011"]
    assert row["grade_basis"] == "wanfang.zh_design@v1"
    assert row["payload"]["_derived"]["has_abstract"] is True
    assert row["payload"]["_derived"]["abstract_language"] == "chi"
    assert row["payload"]["_derived"]["source_channel"] == "WANFANG"


def test_wanfang_row_carries_topics() -> None:
    """跨主题命中的文献，其主题归属进 payload._derived.topics。"""
    row = ing.build_wanfang_zh_row(
        wf_record(topics=["anti_aging", "nad_mito"]), SV)
    assert row["payload"]["_derived"]["topics"] == ["anti_aging", "nad_mito"]
    assert "_topics" not in row["payload"], "_topics 是 loader 内部字段，不该留在 payload"


def test_wanfang_row_without_abstract_kept_and_searchable() -> None:
    """无摘要的行仍入库，且 content_text 含中文标题/期刊名 -> 中文检索可命中。"""
    row = ing.build_wanfang_zh_row(
        wf_record(doc_id="noabs", title="衰老与线粒体功能", abstract="",
                  doi=""), SV)
    assert row["payload"]["_derived"]["has_abstract"] is False
    assert "衰老与线粒体功能" in row["content_text"]
    assert row["alt_ids"] == []


def test_wanfang_chinese_design_grading() -> None:
    """中文研究设计判定：中文词表命中 -> 对应等级；未命中 -> low。"""
    cases = [
        ("系统综述与荟萃分析", "high"),
        ("随机对照试验结果分析", "high"),
        ("某队列研究队列分析", "moderate"),
        ("病例对照研究", "moderate"),
        ("一则病例报告", "weakest"),
        ("专家共识述评", "weakest"),
        ("某某研究", "low"),
    ]
    for title, expected in cases:
        record = wf_record(title=title, abstract="")
        _, grade = ing.classify_literature_zh_design(record)
        assert grade == expected, f"{title} 应判为 {expected}，实得 {grade}"


def test_wanfang_grade_never_auto_strongest() -> None:
    """自动分级封顶 high —— strongest 只留给人工复核（DESIGN §4.1）。"""
    record = wf_record(title="系统综述", abstract="")
    grade, basis = ing.grade_literature_zh(record)
    assert grade == "high"
    assert basis == "wanfang.zh_design@v1"


def test_wanfang_source_system_is_single_layer() -> None:
    """wanfang_zh 是**单独一层**，不参与 cn_journal_* 的跨层退役。"""
    assert "wanfang_zh" in ing.SOURCE_SYSTEMS
    assert "wanfang_zh" not in ing.CN_SOURCE_SYSTEMS


# ================================================================ D. 库内行为

def test_wanfang_ingest_and_chinese_search(env: IngestEnv) -> None:
    """中文标题 + 中文摘要入库后能被 evidence_search_query 命中。

    用「衰老」这个真实的中文长寿检索词（用户验收口径）来断言。
    """
    record = wf_record(
        doc_id="zh1",
        title="线粒体功能衰退与衰老进程的关系",
        abstract="本文综述线粒体功能衰退在衰老进程中的作用机制。",
        doi="")
    rows = [ing.build_wanfang_zh_row(record, SV)]
    stats = env.upsert(rows)
    assert stats["inserted"] == 1
    hit = env.fetchrow(
        "SELECT title FROM evidence_documents "
        "WHERE source_system = 'wanfang_zh' "
        "AND content_tsv @@ evidence_search_query($1)", "衰老")
    assert hit is not None, "中文检索必须命中万方语料"
    assert "衰老" in hit["title"]
    # 摘要正文也要可检索（不只是标题命中）
    body_hit = env.fetchrow(
        "SELECT title FROM evidence_documents "
        "WHERE source_system = 'wanfang_zh' "
        "AND content_tsv @@ evidence_search_query($1)", "作用机制")
    assert body_hit is not None, "中文摘要正文必须可被中文检索命中"


def test_wanfang_ingest_is_idempotent(env: IngestEnv) -> None:
    """同一批行连导两次 -> 第二次新增 0 行（幂等）。"""
    rows = [ing.build_wanfang_zh_row(wf_record(doc_id="idem1"), SV)]
    first = env.upsert(rows)
    assert first["inserted"] == 1
    count_sql = ("SELECT count(*) FROM evidence_documents "
                 "WHERE source_version = $1 AND source_id = 'wf:idem1'")
    before = env.fetchval(count_sql, SV)
    second = env.upsert(rows)
    after = env.fetchval(count_sql, SV)
    assert second["inserted"] == 0, "重复导入新增必须为 0"
    assert after == before == 1


def test_wanfang_same_doi_as_europe_pmc_does_not_collide(env: IngestEnv) -> None:
    """核心约束：万方行与既有 europe_pmc 行**同 DOI** 时不撞唯一索引。

    0003 建了 UNIQUE (doi_pmid_norm) WHERE doc_type='literature' AND status='active'。
    万方语料里大量论文同时被 Europe PMC 收录（同一 DOI）—— 若把 DOI 写进
    doi_pmid，导入会撞唯一索引报错；要让路就得改既有行（违反「既有行零变动」）。
    故 doi_pmid 留空、DOI 放 alt_ids。撤稿传播仍靠 identifiers_norm 命中。
    """
    shared_doi = "10.7554/eLife.61073"
    epmc_row = {
        "doc_type": "literature", "source_system": "europe_pmc",
        "source_id": "19587680", "source_version": SV,
        "doc_key": "19587680", "title": "Existing Europe PMC paper",
        "authors": [], "journal": "eLife", "pub_year": 2020,
        "doi_pmid": shared_doi, "alt_ids": [], "url": None,
        "evidence_grade": "moderate", "grade_basis": "europe_pmc.pub_type@v1",
        "payload": {"pmid": "19587680"}, "cited_by": [],
        "content_text": "existing", "checksum": ing.checksum_of({"pmid": "19587680"}),
    }
    env.upsert([epmc_row])

    wf_row = ing.build_wanfang_zh_row(
        wf_record(doc_id="same1", doi=shared_doi), SV)
    stats = env.upsert([wf_row])
    assert stats["inserted"] == 1, "同 DOI 不应导致导入失败"

    # 既有行必须一字未改
    existing = env.fetchrow(
        "SELECT doi_pmid, status FROM evidence_documents "
        "WHERE source_system = 'europe_pmc' AND source_id = '19587680'")
    assert existing["doi_pmid"] == shared_doi
    assert existing["status"] == "active"

    # 万方行的 DOI 仍在标识符集合里 -> 撤稿信号按 DOI 能命中
    # （identifiers_norm 存的是 evidence_cite_norm 归一化形态：小写 + 去前缀）
    norms = env.fetchval(
        "SELECT identifiers_norm FROM evidence_documents "
        "WHERE source_system = 'wanfang_zh' AND source_id = 'wf:same1'")
    assert shared_doi.lower() in norms, "DOI 必须在 identifiers_norm 里（撤稿传播不能丢）"


def test_wanfang_ingest_does_not_touch_existing_rows(env: IngestEnv) -> None:
    """导入万方语料不改动既有行（计数与内容都不变）。"""
    epmc_row = {
        "doc_type": "literature", "source_system": "europe_pmc",
        "source_id": "99999999", "source_version": SV,
        "doc_key": "99999999", "title": "Keep me", "authors": [],
        "journal": "Nature", "pub_year": 2019, "doi_pmid": "10.1038/s41586-019-1",
        "alt_ids": [], "url": None, "evidence_grade": "high",
        "grade_basis": "europe_pmc.pub_type@v1", "payload": {"pmid": "99999999"},
        "cited_by": [], "content_text": "keep",
        "checksum": ing.checksum_of({"pmid": "99999999"}),
    }
    env.upsert([epmc_row])
    before = env.fetchrow(
        "SELECT source_id, title, doi_pmid, status, checksum FROM evidence_documents "
        "WHERE source_system = 'europe_pmc'")

    env.upsert([ing.build_wanfang_zh_row(wf_record(doc_id="touch1"), SV)])

    after = env.fetchrow(
        "SELECT source_id, title, doi_pmid, status, checksum FROM evidence_documents "
        "WHERE source_system = 'europe_pmc'")
    assert dict(after) == dict(before), "既有行必须零变动"


def test_wanfang_no_abstract_row_is_searchable(env: IngestEnv) -> None:
    """无摘要的万方行仍入库，且中文标题可被中文检索命中。"""
    row = ing.build_wanfang_zh_row(
        wf_record(doc_id="noabs1", title="肠道菌群与抗衰老机制", abstract="",
                  doi=""), SV)
    stats = env.upsert([row])
    assert stats["inserted"] == 1
    hit = env.fetchval(
        "SELECT count(*) FROM evidence_documents "
        "WHERE source_system = 'wanfang_zh' "
        "AND content_tsv @@ evidence_search_query($1)", "肠道菌群")
    assert hit == 1, "无摘要的行也要能被中文检索命中"


# ---------------------------------------------------------------- 脚本模式

def _run_script_mode() -> int:
    """无 pytest 时的脚本模式：跑纯函数层断言。"""
    passed = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        if fn.__code__.co_argcount:      # 需要 env fixture 的跳过
            continue
        fn()
        passed += 1
        print(f"  ✓ {name}")
    print(f"\n纯函数层 {passed} 项通过（库内用例需 pytest）")
    return 0


if __name__ == "__main__":
    if pytest is None:
        sys.exit(_run_script_mode())
    sys.exit(pytest.main([__file__, "-v"]))
