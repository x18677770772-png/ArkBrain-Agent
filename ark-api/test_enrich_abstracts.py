#!/usr/bin/env python3
"""enrich_abstracts 测试（ark-api/enrich_abstracts.py）。

覆盖的关键路径（任务书要求 ≥8 项）：
  1. HTML 清洗：标签去除但保留标签内文字（<b>Objective:</b> -> Objective:）
  2. HTML 清洗：实体解码（含二次转义 &lt;b&gt;）
  3. HTML 清洗：空白折叠 + None/空串
  4. 查询键解析：MED 走 pmid
  5. 查询键解析：空 pmid 落到 CBA/PMC（**不得**退化成空查询）
  6. 查询键解析：三源皆无标识符 -> None
  7. 抓取成功：摘要被清洗后返回
  8. **回包 id 不符 -> not_found**（最关键的正确性护栏）
  9. 记录存在但 abstractText 为空 -> no_abstract
 10. 5xx 重试后成功
 11. 重试耗尽 -> error
 12. 429 被重试
 13. 404 不重试（确定性失败）
 14. 退避时长指数增长
 15. 断点文件存取往返
 16. 断点续跑：已成功的条目不再打网络
 17. 并发批处理：结果顺序与输入一致
 18. 输出记录只改 abstract 一个字段（checksum 稳定性前提）
 19. 统计汇总口径
 20. 语料读写往返

HTTP 层用 httpx.MockTransport 拦截（与 ark-api/test_eval_e2e.py 同惯例），
不发真实网络请求 —— 测试必须可离线复现。

Run:
    /usr/bin/python3 ark-api/test_enrich_abstracts.py
    cd ark-api && /usr/bin/python3 -m pytest test_enrich_abstracts.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import enrich_abstracts as ea  # noqa: E402


# ---------------------------------------------------------------- 造样本

def med_record(pmid: str = "42927958", abstract: str = "") -> dict[str, Any]:
    """一条 MED 源中文文献记录（结构与 corpus/literature-cn 真实语料一致）。"""
    return {
        "title": "[Association between intrinsic capacity and falls among older adults].",
        "abstract": abstract,
        "journal": "Zhonghua Liu Xing Bing Xue Za Zhi",
        "year": "2026",
        "pmid": pmid,
        "pmcid": "",
        "isOpenAccess": "N",
        "doi": "10.3760/cma.j.cn112338-20260205-00102",
        "authorString": "Zhang QJ, Yan L, Xiong SJ.",
        "issn": "0254-6450",
        "pubTypes": [],
        "language": "chi",
        "_raw": {"id": pmid, "source": "MED", "pmid": pmid,
                 "title": "[Association between intrinsic capacity and falls among older adults]."},
    }


def cba_record(cba_id: str = "640314") -> dict[str, Any]:
    """一条 CBA 源记录（无 pmid / 无 pmcid / 无 doi，只能按 _raw.id 查）。"""
    return {
        "title": "Establishment and measurement of D-galactose induced aging model",
        "abstract": "",
        "journal": "",
        "year": "",
        "pmid": "",
        "pmcid": "",
        "isOpenAccess": "N",
        "doi": "",
        "authorString": "Zhu Yazhen.",
        "issn": "",
        "pubTypes": [],
        "language": "chi",
        "_raw": {"id": cba_id, "source": "CBA",
                 "title": "Establishment and measurement of D-galactose induced aging model"},
    }


def pmc_record(pmcid: str = "PMC13268819") -> dict[str, Any]:
    """一条 PMC 源记录（有 pmcid，无 pmid）。"""
    return {
        "title": "B/C基因型的乙型肝炎病毒在不同丙氨酸氨基转移酶状态下对Th17、Treg细胞及其比率的影响",
        "abstract": "",
        "journal": "Beijing Da Xue Xue Bao Yi Xue Ban",
        "year": "2026",
        "pmid": "",
        "pmcid": pmcid,
        "isOpenAccess": "N",
        "doi": "",
        "authorString": ", , , .",
        "issn": "1671-167x",
        "pubTypes": [],
        "language": "chi",
        "_raw": {"id": pmcid, "source": "PMC", "pmcid": pmcid},
    }


def epmc_response(
    ident: str,
    source: str,
    abstract: str | None = "Some abstract body.",
) -> dict[str, Any]:
    """构造一条 Europe PMC search 回包。"""
    item: dict[str, Any] = {"id": ident, "source": source, "title": "T"}
    if abstract is not None:
        item["abstractText"] = abstract
    return {"hitCount": 1, "resultList": {"result": [item]}}


def mock_client(
    handler: Callable[[httpx.Request], httpx.Response],
    calls: list[str] | None = None,
) -> httpx.Client:
    """带调用记录的 MockTransport 客户端。"""
    def wrapped(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        return handler(request)
    return httpx.Client(transport=httpx.MockTransport(wrapped))


# ---------------------------------------------------------------- HTML 清洗

def test_strip_html_removes_tags_but_keeps_inner_text() -> None:
    """标签去掉，标签里的文字保留（'Objective:' 是语义标签，丢了就没法读结构化摘要）。"""
    raw = "<b>Objective:</b> To explore the association. <i>Methods:</i> This study."
    out = ea.strip_html(raw)
    assert "<b>" not in out and "</b>" not in out
    assert "Objective:" in out, f"标签内文字丢了：{out!r}"
    assert "Methods:" in out
    assert out == "Objective: To explore the association. Methods: This study."


def test_strip_html_decodes_entities_including_double_escaped() -> None:
    """实体解码；二次转义（&lt;b&gt;）也要还原成文字而不是漏成字面标签。"""
    assert ea.strip_html("A &amp; B") == "A & B"
    assert ea.strip_html("&lt;b&gt;bold&lt;/b&gt;") == "bold"
    assert ea.strip_html("it&#x27;s") == "it's"


def test_strip_html_collapses_whitespace_and_handles_empty() -> None:
    """空白折叠（含 NBSP / 全角空格）；None / 空串 -> 空串。"""
    assert ea.strip_html("a\n\n  b\tc") == "a b c"
    assert ea.strip_html("a 　b") == "a b"
    assert ea.strip_html(None) == ""
    assert ea.strip_html("") == ""
    assert ea.strip_html("   ") == ""


# ---------------------------------------------------------------- 查询键解析

def test_resolve_lookup_med_uses_pmid() -> None:
    """MED 源：pmid -> EXT_ID:{pmid} AND SRC:MED。"""
    key = ea.resolve_lookup(med_record())
    assert key is not None
    assert key.source == "MED"
    assert key.ident == "42927958"
    assert key.query == "EXT_ID:42927958 AND SRC:MED"


def test_resolve_lookup_falls_through_to_cba_when_pmid_empty() -> None:
    """**关键**：pmid 为空时必须落到 CBA 的 _raw.id，不能拼出空查询。

    空查询会让 Europe PMC 返回完全无关的记录（实测返回制造业论文），
    是本任务最容易造成静默数据污染的坑。
    """
    key = ea.resolve_lookup(cba_record())
    assert key is not None
    assert key.source == "CBA"
    assert key.ident == "640314"
    assert key.query == "EXT_ID:640314 AND SRC:CBA"
    assert "EXT_ID: " not in key.query, "不得生成空 EXT_ID 查询"


def test_resolve_lookup_pmc_uses_pmcid() -> None:
    """PMC 源：pmcid -> EXT_ID:{pmcid} AND SRC:PMC。"""
    key = ea.resolve_lookup(pmc_record())
    assert key is not None
    assert key.source == "PMC"
    assert key.ident == "PMC13268819"


def test_resolve_lookup_returns_none_without_any_identifier() -> None:
    """三个来源的标识符都没有 -> None（不猜、不退化成宽泛检索）。"""
    record = med_record()
    record["pmid"] = ""
    record["pmcid"] = ""
    record["_raw"] = {"id": "", "source": ""}
    assert ea.resolve_lookup(record) is None


def test_lookup_cache_key_is_namespaced_by_source() -> None:
    """缓存键带 source 前缀：MED 的 640314 与 CBA 的 640314 不能撞。"""
    med = ea.LookupKey("MED", "640314")
    cba = ea.LookupKey("CBA", "640314")
    assert med.cache_key != cba.cache_key


# ---------------------------------------------------------------- 抓取

def test_fetch_abstract_success_strips_html() -> None:
    """成功路径：摘要被清洗后返回。"""
    key = ea.LookupKey("MED", "42927958")
    client = mock_client(lambda r: httpx.Response(
        200, json=epmc_response("42927958", "MED", "<b>Objective:</b> Hello world.")))
    status, abstract = ea.fetch_abstract(key, client=client)
    assert status == ea.STATUS_OK
    assert abstract == "Objective: Hello world."


def test_fetch_abstract_rejects_id_mismatch() -> None:
    """**关键护栏**：回包 id 与请求不符 -> not_found（不把别的论文的摘要写进来）。"""
    key = ea.LookupKey("MED", "42927958")
    client = mock_client(lambda r: httpx.Response(
        200, json=epmc_response("99999999", "MED", "Unrelated abstract.")))
    status, abstract = ea.fetch_abstract(key, client=client)
    assert status == ea.STATUS_NOT_FOUND
    assert abstract == ""


def test_fetch_abstract_rejects_source_mismatch() -> None:
    """回包 source 与请求不符 -> not_found（CBA 号不能被 MED 号冒充）。"""
    key = ea.LookupKey("CBA", "640314")
    client = mock_client(lambda r: httpx.Response(
        200, json=epmc_response("640314", "MED", "Wrong source.")))
    status, abstract = ea.fetch_abstract(key, client=client)
    assert status == ea.STATUS_NOT_FOUND
    assert abstract == ""


def test_fetch_abstract_no_abstract_when_field_empty() -> None:
    """记录命中但 abstractText 为空 -> no_abstract（区别于未命中）。"""
    key = ea.LookupKey("MED", "42927958")
    client = mock_client(lambda r: httpx.Response(
        200, json=epmc_response("42927958", "MED", None)))
    status, abstract = ea.fetch_abstract(key, client=client)
    assert status == ea.STATUS_NO_ABSTRACT
    assert abstract == ""


def test_fetch_abstract_retries_on_5xx_then_succeeds() -> None:
    """5xx 重试后成功。"""
    key = ea.LookupKey("MED", "42927958")
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(
            200, json=epmc_response("42927958", "MED", "Recovered abstract."))

    client = mock_client(handler)
    status, abstract = ea.fetch_abstract(
        key, client=client, retries=2, sleep=lambda _: None)
    assert status == ea.STATUS_OK
    assert abstract == "Recovered abstract."
    assert state["n"] == 2, "第一次 5xx 后应重试一次"


def test_fetch_abstract_error_after_retries_exhausted() -> None:
    """重试耗尽 -> error（且确实按 retries+1 次尝试过）。"""
    key = ea.LookupKey("MED", "42927958")
    calls: list[str] = []
    client = mock_client(
        lambda r: httpx.Response(500, text="boom"), calls=calls)
    status, abstract = ea.fetch_abstract(
        key, client=client, retries=2, sleep=lambda _: None)
    assert status == ea.STATUS_ERROR
    assert abstract == ""
    assert len(calls) == 3, f"应尝试 1+2=3 次，实际 {len(calls)}"


def test_fetch_abstract_429_is_retried() -> None:
    """429（限流）被重试。"""
    key = ea.LookupKey("MED", "42927958")
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(
            200, json=epmc_response("42927958", "MED", "After 429."))

    client = mock_client(handler)
    status, abstract = ea.fetch_abstract(
        key, client=client, retries=2, sleep=lambda _: None)
    assert status == ea.STATUS_OK
    assert abstract == "After 429."
    assert state["n"] == 2


def test_fetch_abstract_404_is_not_retried() -> None:
    """404 是确定性失败，不重试（重试没有意义，只是浪费配额）。"""
    key = ea.LookupKey("MED", "42927958")
    calls: list[str] = []
    client = mock_client(lambda r: httpx.Response(404, text="nope"), calls=calls)
    status, _ = ea.fetch_abstract(
        key, client=client, retries=2, sleep=lambda _: None)
    assert status == ea.STATUS_NOT_FOUND
    assert len(calls) == 1, f"404 不应重试，实际请求 {len(calls)} 次"


def test_fetch_abstract_network_error_is_retried() -> None:
    """网络异常被重试（httpx.TransportError 属 httpx.HTTPError 子类）。"""
    key = ea.LookupKey("MED", "42927958")
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] < 3:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(
            200, json=epmc_response("42927958", "MED", "Third try wins."))

    client = mock_client(handler)
    status, abstract = ea.fetch_abstract(
        key, client=client, retries=2, sleep=lambda _: None)
    assert status == ea.STATUS_OK
    assert abstract == "Third try wins."


def test_backoff_delay_grows_exponentially() -> None:
    """退避时长随尝试次数指数增长（否则重试会打爆上游）。"""
    d0 = ea.backoff_delay(0)
    d1 = ea.backoff_delay(1)
    d2 = ea.backoff_delay(2)
    assert ea.BACKOFF_BASE <= d0 < ea.BACKOFF_BASE + ea.BACKOFF_JITTER
    assert d1 > d0
    assert d2 > d1
    assert d2 >= ea.BACKOFF_BASE * 2


# ---------------------------------------------------------------- 断点续传

def test_progress_store_roundtrip(tmp_path: Path) -> None:
    """断点文件存取往返（且是合法 JSON）。"""
    path = tmp_path / ".enriched_progress.json"
    store = ea.ProgressStore(path)
    store.put("MED:42927958", ea.STATUS_OK, "Abstract text.")
    store.put("CBA:640314", ea.STATUS_NO_ABSTRACT, "")
    store.save()

    assert path.exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["results"]["MED:42927958"]["abstract"] == "Abstract text."

    reloaded = ea.ProgressStore(path)
    assert reloaded.get("MED:42927958")["status"] == ea.STATUS_OK
    assert reloaded.get("CBA:640314")["status"] == ea.STATUS_NO_ABSTRACT
    assert reloaded.get("NOPE") is None


def test_progress_store_survives_corrupt_file(tmp_path: Path) -> None:
    """断点文件损坏时按空处理（不能因一个坏文件整批跑不起来）。"""
    path = tmp_path / ".enriched_progress.json"
    path.write_text("{not json", encoding="utf-8")
    store = ea.ProgressStore(path)
    assert store.load() == {}
    assert store.get("MED:1") is None


def test_enrich_one_uses_cache_without_touching_network(tmp_path: Path) -> None:
    """断点续跑：已成功的条目**不再打网络**。"""
    path = tmp_path / ".enriched_progress.json"
    store = ea.ProgressStore(path)
    store.put("MED:42927958", ea.STATUS_OK, "Cached abstract.")

    def explode(request: httpx.Request) -> httpx.Response:
        raise AssertionError("命中断点缓存时不得发起网络请求")

    record = med_record()
    enriched, status = ea.enrich_one(record, store, client=mock_client(explode))
    assert status == ea.STATUS_OK
    assert enriched["abstract"] == "Cached abstract."


def test_enrich_one_without_identifier_is_not_found(tmp_path: Path) -> None:
    """无标识符的行 -> not_found，且原样返回（abstract 仍为空）。"""
    store = ea.ProgressStore(tmp_path / ".p.json")
    record = med_record()
    record["pmid"] = ""
    record["pmcid"] = ""
    record["_raw"] = {"id": "", "source": ""}
    enriched, status = ea.enrich_one(record, store)
    assert status == ea.STATUS_NOT_FOUND
    assert enriched["abstract"] == ""


# ---------------------------------------------------------------- 批处理

def test_enrich_all_preserves_input_order_and_count(tmp_path: Path) -> None:
    """并发批处理：输出顺序与输入一致（不能被完成顺序打乱）。"""
    records = [med_record(str(1000 + i)) for i in range(20)]
    records[5] = cba_record("640314")
    records[9] = pmc_record("PMC13268819")

    def handler(request: httpx.Request) -> httpx.Response:
        query = str(request.url)
        if "640314" in query:
            return httpx.Response(
                200, json=epmc_response("640314", "CBA", "CBA abstract."))
        if "PMC13268819" in query:
            return httpx.Response(
                200, json=epmc_response("PMC13268819", "PMC", "PMC abstract."))
        for i in range(20):
            if str(1000 + i) in query:
                return httpx.Response(
                    200, json=epmc_response(str(1000 + i), "MED", f"Abstract {i}."))
        return httpx.Response(200, json=epmc_response("0", "MED", "x"))

    store = ea.ProgressStore(tmp_path / ".p.json")
    enriched, stats = ea.enrich_all(
        records, store, workers=4, progress_every=0,
        client_factory=lambda: mock_client(handler),
    )
    assert len(enriched) == len(records)
    for original, result in zip(records, enriched):
        assert result["title"] == original["title"], "顺序被打乱了"
    assert stats[ea.STATUS_OK] == 20
    assert enriched[5]["abstract"] == "CBA abstract."
    assert enriched[9]["abstract"] == "PMC abstract."


def test_enrich_output_only_changes_deterministic_fields() -> None:
    """**输出契约**：只允许增补「确定性」字段，不得混入随时间变化的字段。

    入库侧 checksum = sha256(payload)。若记录里混入时间戳/批次号，
    重跑一次 checksum 就变了，冻结契约会把重导判成「内容已变」而拒绝覆盖。
    故断言：
      · 源字段一个都不许被改（除 abstract 与 title 的清洗）；
      · 新增字段只能是白名单里的确定性别名；
      · 同一输入跑两次 -> 逐字节一致。
    """
    allowed_new = {
        "abstract", "abstract_lang", "abstract_source",
        "keywords", "fulltext_zh", "has_zh_body",
    }
    original = med_record()
    offline = mock_client(lambda r: httpx.Response(
        200, json=epmc_response("42927958", "MED", "Offline abstract.")))
    enriched, status = ea.enrich_one(
        original, ea.ProgressStore(Path("/tmp/.enrich-test-progress.json")),
        client=offline)
    assert status in (ea.STATUS_OK, ea.STATUS_NO_ABSTRACT, ea.STATUS_NOT_FOUND)

    new_keys = set(enriched.keys()) - set(original.keys())
    assert new_keys <= allowed_new, f"出现未授权的新增字段：{new_keys - allowed_new}"
    for key in original:
        if key in ("abstract", "title"):
            continue
        assert original[key] == enriched[key], f"字段 {key} 被改动了"

    # 确定性：同输入两次 -> 逐字节一致
    again, _ = ea.enrich_one(
        original, ea.ProgressStore(Path("/tmp/.enrich-test-progress2.json")),
        client=offline)
    assert json.dumps(enriched, sort_keys=True, ensure_ascii=False) == \
        json.dumps(again, sort_keys=True, ensure_ascii=False), "输出不确定"


def test_clean_title_removes_markup_residue() -> None:
    """标题清洗：语料里确有标记残留（46 条字面标签 / 57 条实体）。

    标题会进 content_text 与 tsvector，残留的 "&lt;" 会变成无意义检索词。
    """
    assert ea.clean_title("[The &lt;i&gt;SIRT6&lt;/i&gt; gene promotes aging].") == \
        "[The SIRT6 gene promotes aging]."
    assert ea.clean_title("Metabolic engineering of Modificationlt;i&gt;E. coli") == \
        "Metabolic engineering of ModificationE. coli"
    assert ea.clean_title("Progress in R&amp;D and key issues") == \
        "Progress in R&D and key issues"
    assert ea.clean_title(None) == ""
    # 不得误伤真实单词（裸 lt;/gt; 清理会吃掉 "Salt;" / "belt;"）
    assert ea.clean_title("Salt; NaCl and belt; wear") == "Salt; NaCl and belt; wear"


def test_corpus_read_write_roundtrip(tmp_path: Path) -> None:
    """语料读写往返（JSONL，UTF-8，不转义非 ASCII）。"""
    path = tmp_path / "c.jsonl"
    records = [med_record(), cba_record(), pmc_record()]
    written = ea.write_corpus(path, records)
    assert written == 3
    read_back = ea.read_corpus(path)
    assert read_back == records
    # 非 ASCII 不得被转义（否则中文标题变 \uXXXX，检索侧行为会漂）
    assert "基因型" in path.read_text(encoding="utf-8")


def test_summarize_counts_and_average_length() -> None:
    """统计口径：总数 / 成功 / 无摘要 / 平均长度。"""
    records = [
        {"abstract": "a" * 100},
        {"abstract": "b" * 200},
        {"abstract": ""},
    ]
    stats = {ea.STATUS_OK: 2, ea.STATUS_NO_ABSTRACT: 1,
             ea.STATUS_NOT_FOUND: 0, ea.STATUS_ERROR: 0}
    summary = ea.summarize(records, stats)
    assert summary["total"] == 3
    assert summary["ok"] == 2
    assert summary["no_abstract"] == 1
    assert summary["avg_abstract_len"] == 150.0
    assert summary["min_abstract_len"] == 100
    assert summary["max_abstract_len"] == 200


# ---------------------------------------------------------------- OA 全文层

#: 一段最小 JATS 全文 XML（形状取自 PMC13534516 实测回包）。
OA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<article>
  <front>
    <abstract id="abstract1">
      <title>Abstract</title>
      <p>衰老并非由单一事件驱动，而是遗传稳定性下降、表观遗传调控异常等多种机制共同作用的结果。</p>
      <sec id="kwd-group1" sec-type="kwd-group" disp-level="2">
        <p><bold>Keywords:</bold> 衰老, 口腔疾病, 细胞衰老</p>
      </sec>
    </abstract>
  </front>
  <body>
    <p>衰老是生物体随时间推移，生理功能逐渐下降的多维度生物学过程。</p>
    <sec id="s01"><title>1. 基础</title><p>口腔衰老是全身衰老在口腔的体现。</p></sec>
  </body>
</article>
"""


def test_extract_chinese_abstract_from_jats_xml() -> None:
    """从 JATS XML 抽中文摘要与关键词：结构标签（Abstract / Keywords:）不进正文。"""
    abstract, keywords = ea.extract_chinese_abstract(OA_XML)
    assert "衰老并非由单一事件驱动" in abstract
    assert "Abstract" not in abstract, "结构标签不该进摘要正文"
    assert keywords == "衰老, 口腔疾病, 细胞衰老", f"关键词抽取不对：{keywords!r}"
    assert "Keywords" not in keywords


def test_extract_chinese_abstract_returns_empty_on_garbage() -> None:
    """XML 解析失败 / 无 abstract 节点 -> 空串（不抛异常）。"""
    assert ea.extract_chinese_abstract("not xml at all") == ("", "")
    assert ea.extract_chinese_abstract("<article><body><p>x</p></body></article>") == ("", "")


def test_extract_chinese_body_filters_non_chinese_paragraphs() -> None:
    """正文抽取：只保留中文占比达标的段落。"""
    body = ea.extract_chinese_body(OA_XML)
    assert "衰老是生物体随时间推移" in body
    assert "口腔衰老是全身衰老在口腔的体现" in body
    assert ea.extract_chinese_body("<article></article>") == ""


def test_fetch_fulltext_chinese_returns_zh_abstract() -> None:
    """OA 全文通道：拿到中文摘要 + 关键词 + 正文。"""
    client = mock_client(lambda r: httpx.Response(200, text=OA_XML))
    status, abstract, keywords, body = ea.fetch_fulltext_chinese(
        "PMC13534516", client=client)
    assert status == ea.STATUS_OK
    assert "衰老并非由单一事件驱动" in abstract
    assert keywords
    assert body


def test_fetch_fulltext_chinese_reports_non_zh_abstract_honestly() -> None:
    """**不硬塞**：全文里的摘要是英文时，报 no_abstract 而不是标成中文。"""
    english_xml = """<article><front><abstract><title>Abstract</title>
      <p>This is an English abstract about aging and oral health.</p></abstract>
      </front><body><p>English body text here.</p></body></article>"""
    client = mock_client(lambda r: httpx.Response(200, text=english_xml))
    status, abstract, _, _ = ea.fetch_fulltext_chinese(
        "PMC99999999", client=client)
    assert status == ea.STATUS_NO_ABSTRACT
    assert abstract == ""


def test_record_pmcid_falls_back_to_raw() -> None:
    """PMCID 回落 _raw —— 真实语料 183 条 OA 记录的 PMCID 只写在 _raw 里。"""
    record = pmc_record("PMC13268819")
    assert record["pmcid"] == "PMC13268819"
    assert ea.record_pmcid(record) == "PMC13268819"

    raw_only = med_record()
    raw_only["pmcid"] = ""
    raw_only["_raw"]["pmcid"] = "PMC13534516"
    assert ea.record_pmcid(raw_only) == "PMC13534516"


def test_detect_text_language_distinguishes_zh_en() -> None:
    """语种判定：中文 / 英文 / 空。"""
    assert ea.detect_text_language("衰老并非由单一事件驱动的结果") == "chi"
    assert ea.detect_text_language("Aging is a multi-factorial process") == "eng"
    assert ea.detect_text_language("") == "unknown"
    assert ea.detect_text_language("P<0.05 与 P>0.05") == "eng"


def test_cjk_ratio_counts_only_han_characters() -> None:
    """CJK 占比只数汉字，不把拉丁字母/数字算进去。"""
    assert ea.cjk_ratio("衰老口腔") == 1.0
    assert ea.cjk_ratio("abc 123") == 0.0
    assert ea.cjk_ratio("") == 0.0


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
