#!/usr/bin/env python3
"""中文文献语料摘要补全器（Europe PMC REST）。

背景
----
corpus/literature-cn/literature-sample5000.jsonl 有 5,000 条中文文献
（language=chi），但 abstract 字段 5,000 条全为空。
根因不是「抓漏了」而是「没要」：原始抓取用的是 resultType=lite
（lite 不返回 abstractText）。本脚本按标识符回 Europe PMC 取
resultType=core 的 abstractText 补回。

标识符与查询键（2026-11-13 实测）
--------------------------------
5,000 条按 _raw.source 分三类，各类的可查键不同：

| _raw.source | 条数 | 可查键       | 查询式                        |
|-------------|------|--------------|-------------------------------|
| MED         | 4,259| pmid         | EXT_ID:{pmid} AND SRC:MED     |
| CBA         |   728| _raw.id      | EXT_ID:{id} AND SRC:CBA       |
| PMC         |    13| pmcid        | EXT_ID:{pmcid} AND SRC:PMC    |

【为什么必须校验回包 id】
741 条记录 pmid 为空（CBA/PMC 源）。若照抄接口样例直接拼
`EXT_ID:{pmid} AND SRC:MED`，pmid 为空时查询退化成宽泛检索，
Europe PMC 会返回**完全无关**的记录（实测返回
"Enhancing Manufacturing Precision: Leveraging Motor Currents ..."）。
故每次回包强制校验 id 与 source，id 不符即判 not_found —— 这是本脚本
最关键的正确性护栏，不是可选优化。

【CBA 为什么按 _raw.id 查】
CBA（China Biological Abstracts）记录在 Europe PMC 里**有**摘要，
只是原始抓取用 lite 丢了。实测 EXT_ID:{cba_id} AND SRC:CBA 命中且
abstractText 长度 642 > 0。CBA 记录无 pmid/pmcid/doi，按标题查虽也
能命中但易误配，故用稳定 id。

【输出契约（关键）】
输出文件的记录字段与源文件**逐字段一致**，只填下列字段：

  abstract        —— 摘要正文（英文翻译版或真中文，取决于来源通道）
  abstract_lang   —— 'chi' / 'eng' / 'unknown'（摘要实际语种，非文章语种）
  abstract_source —— 'epmc_fulltext_xml'（PMC 全文，中文）/ 'epmc_search_core'（search，英文）
  keywords        —— 中文关键词（仅 OA 全文层有）
  fulltext_zh     —— 正文中文段落（仅 OA 全文层有，截断到 15,000 字符）

这些字段**全部是源数据与文本的确定性函数**，不含时间戳/批次号 ——
入库侧 checksum = sha256(payload)，若记录里混入随时间变化的字段，
重跑一次 checksum 就变了，冻结契约会把重导判成「内容已变」而拒绝覆盖
（skipped_conflict）。

【三层语种（实测 2026-11-13，全量 5,000 条）】
Europe PMC 的 search 接口对 language=chi 的中国医学期刊返回的是
**英文翻译版**（期刊向 MED 提交英文题录）—— 全量补全后，含中文字符的
摘要只有 12 条（平均只有 3 个汉字，是残留字符不是正文）。
但语料里 183 条 isOpenAccess=Y 且带 PMCID 的记录，其 PMC 全文 XML 里有
**真中文摘要**（抽样 20 条实测 20/20 命中，均长 580 字符）。
故本脚本走两条路径：OA 记录优先 fullTextXML 取中文，其余走 search 取英文。

用法
----
    python3 ark-api/enrich_abstracts.py                    # 全量补全
    python3 ark-api/enrich_abstracts.py --limit 100        # 只补前 100 条
    python3 ark-api/enrich_abstracts.py --workers 8        # 并发路数（默认 8）
    python3 ark-api/enrich_abstracts.py --reset            # 忽略断点重跑

断点续传：已处理记录写入 corpus/literature-cn/.enriched_progress.json，
中断后重跑自动跳过已成功的条目（失败的条目会重试）。
"""
from __future__ import annotations

import argparse
import html
import json
import random
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import httpx

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent

#: 语料根目录（默认 <repo>/corpus）。可用 --corpus-dir 覆盖。
DEFAULT_CORPUS_DIR = REPO_ROOT / "corpus"

#: 语料相对路径（源文件 / 输出文件 / 断点文件同目录）。
CN_SUBDIR = "literature-cn"
SOURCE_FILENAME = "literature-sample5000.jsonl"
OUTPUT_FILENAME = "literature-enriched.jsonl"
PROGRESS_FILENAME = ".enriched_progress.json"

#: Europe PMC REST 端点。
EPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

#: PMC 全文 XML 端点（模板）。OA 记录的真中文摘要/正文走这里。
EPMC_FULLTEXT_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"

#: 单次请求超时（秒）。实测单条 0.7~2.5s，30s 足够覆盖慢响应。
DEFAULT_TIMEOUT = 30.0

#: 失败重试次数（不含首次尝试）。任务书要求重试 2 次。
DEFAULT_RETRIES = 2

#: 指数退避基数（秒）：第 n 次重试等 BASE * 2**(n-1) + 抖动。
BACKOFF_BASE = 1.0
BACKOFF_JITTER = 0.5

#: 命中状态。
STATUS_OK = "ok"                 # 拿到摘要
STATUS_NO_ABSTRACT = "no_abstract"  # 记录存在但 Europe PMC 无摘要
STATUS_NOT_FOUND = "not_found"   # 无匹配记录（含 id 校验不通过）
STATUS_ERROR = "error"           # 网络/HTTP 错误，重试后仍失败

#: HTML 标签。**只认「标签样」的尖括号**：< 后必须紧跟字母（标签名），
#: 才当标记剥掉。
#:
#: 【为什么不能用 <[^>]+>】
#: 医学摘要有大量统计写法「P<0.05」「P>0.05」「RSD<5%」。宽松的 <[^>]+>
#: 会从「P<」一路吃到下一个「>」，把两者之间的**正文整段吞掉** ——
#: 实测抽样 60 条里 13 条（21.7%）被吃字（丢掉的正是 "P<0.001). Normal
#: locomotion (" 这种片段）。收紧到标签名开头后，这 13 条全部还原。
_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?/?>")

#: 残缺实体：原为 &lt;TAG&gt; 但其中 & 被上游吞掉，形态是 "lt;i&gt;"
#: （"lt;" 的 & 没了，"gt;" 的 & 还在）。
#: **只认这个复合形态**，且要求 "lt;" 前面不是 "&"（否则会把完整的
#: "&lt;i&gt;" 也吃掉，留下一个孤零零的 "&"）——
#: 绝不按裸 "lt;"/"gt;" 清理，那会误伤真实单词（"Salt;" / "belt;" / "default;"）。
#: 实测本语料：56 条标题含完整实体（&lt;/&gt;），解码后 0 条残留裸 lt;/gt;，
#: 复合形态 0 条 —— 故这条规则是防御性的，不改动任何现有标题。
_BROKEN_ENTITY_RE = re.compile(r"(?<!&)lt;[a-zA-Z][a-zA-Z0-9]*&?gt;")

#: 空白折叠（含 NBSP / 全角空格）。
_WS_RE = re.compile(r"[\s 　]+")


# --------------------------------------------------------------------------
# 纯函数：HTML 清洗
# --------------------------------------------------------------------------

def strip_html(raw: str | None) -> str:
    """清掉摘要里的 HTML 标签并规范化空白。

    Europe PMC 的 abstractText 混着结构标签（<b>Objective:</b>、
    <i>Methods:</i>、<h4>Results</h4>）与实体（&amp; &lt; &#x27;）。
    标签去掉但**保留标签内的文字**（"Objective:" 是语义标签，不能丢）。
    实体先解码再剥标签，否则 "&lt;b&gt;" 这类二次转义会漏成字面标签。

    标签正则只认「< 后紧跟字母」的标签名 —— 否则会把「P<0.05」「P>0.05」
    这类统计写法之间的正文吞掉（实测 60 条里 13 条被吃字）。
    """
    if not raw:
        return ""
    text = html.unescape(raw)
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


def clean_title(raw: str | None) -> str:
    """清洗标题：解码实体 -> 剥标签 -> 清残缺复合实体 -> 折叠空白。

    语料标题里确有标记残留（实测 56 条含实体，如 "&lt;i&gt;SIRT6&lt;/i&gt;"，
    另有 46 条含字面标签）。标题会进 content_text 与 tsvector，
    残留的 "&lt;" 之类会变成无意义检索词，故必须清。

    实体解码最多跑两轮（防御二次转义；实测本语料 0 条二次转义）。
    """
    if not raw:
        return ""
    text = raw
    # 先清残缺复合实体（要在解码前做，否则形态已变）
    text = _BROKEN_ENTITY_RE.sub("", text)
    for _ in range(2):
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


# --------------------------------------------------------------------------
# 纯函数：查询键解析
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class LookupKey:
    """一条记录在 Europe PMC 的定位键。

    source: MED / CBA / PMC —— 同时用于拼查询式和校验回包。
    ident:  该源内的原生 ID（PMID / CBA id / PMCID）。
    """
    source: str
    ident: str

    @property
    def query(self) -> str:
        return f"EXT_ID:{self.ident} AND SRC:{self.source}"

    @property
    def cache_key(self) -> str:
        """断点文件里的键。带 source 前缀，避免 MED id 与 CBA id 撞号。"""
        return f"{self.source}:{self.ident}"


def resolve_lookup(record: dict[str, Any]) -> LookupKey | None:
    """由记录推出 Europe PMC 定位键；推不出返回 None。

    优先级：pmid > pmcid > _raw.id（仅当 _raw.source 与该 id 对应）。
    """
    pmid = str(record.get("pmid") or "").strip()
    if pmid:
        return LookupKey("MED", pmid)

    pmcid = str(record.get("pmcid") or "").strip()
    if pmcid:
        return LookupKey("PMC", pmcid)

    raw = record.get("_raw") or {}
    raw_source = str(raw.get("source") or "").strip().upper()
    raw_id = str(raw.get("id") or "").strip()
    if raw_source in ("MED", "CBA", "PMC") and raw_id:
        return LookupKey(raw_source, raw_id)

    return None


# --------------------------------------------------------------------------
# HTTP 层
# --------------------------------------------------------------------------

#: 线程局部 httpx.Client —— httpx.Client 线程安全吗？不保证每线程一个更稳。
_local = threading.local()


def _client(timeout: float) -> httpx.Client:
    """取当前线程的 httpx.Client（惰性创建）。"""
    client = getattr(_local, "client", None)
    if client is None:
        client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "ArkBrain-Agent/corpus-enricher/1.0"},
            follow_redirects=True,
        )
        _local.client = client
    return client


def close_clients() -> None:
    """关掉本线程的 httpx.Client（主流程收尾用）。"""
    client = getattr(_local, "client", None)
    if client is not None:
        client.close()
        _local.client = None


def backoff_delay(attempt: int) -> float:
    """第 attempt 次失败后的退避秒数（attempt 从 0 起，指数增长 + 抖动）。"""
    return BACKOFF_BASE * (2 ** attempt) + random.uniform(0, BACKOFF_JITTER)


def _sleep_backoff(attempt: int, sleep: Callable[[float], None]) -> None:
    sleep(backoff_delay(attempt))


def fetch_abstract(
    key: LookupKey,
    *,
    client: httpx.Client | None = None,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, str]:
    """取一条记录的摘要。返回 (status, abstract)。

    status 取值见 STATUS_* 常量。abstract 仅在 status == STATUS_OK 时非空。

    重试策略：网络错误与 5xx / 429 重试（指数退避）；404 不重试（不存在是
    确定性事实，重试没有意义）。失败重试耗尽后返回 STATUS_ERROR。

    **回包 id 校验**：Europe PMC 的 EXT_ID 查询在 id 为空/不唯一时可能
    返回无关记录，故必须校验 result["id"] 与 source 与请求一致。
    """
    owned = client is None
    cli = client if client is not None else _client(timeout)
    params = {
        "query": key.query,
        "resultType": "core",
        "format": "json",
        "pageSize": "5",
    }
    try:
        last_error = ""
        for attempt in range(retries + 1):
            try:
                resp = cli.get(EPMC_SEARCH_URL, params=params)
                if resp.status_code == 404:
                    return STATUS_NOT_FOUND, ""
                if resp.status_code == 429:
                    last_error = f"http 429"
                    if attempt >= retries:
                        break
                    _sleep_backoff(attempt, sleep)
                    continue
                if resp.status_code >= 500:
                    last_error = f"http {resp.status_code}"
                    if attempt >= retries:
                        break
                    _sleep_backoff(attempt, sleep)
                    continue
                resp.raise_for_status()
                payload = resp.json()
                results = (
                    payload.get("resultList", {}).get("result", []) or []
                )
                # 【关键护栏】id + source 必须与请求一致，否则视为未命中。
                for item in results:
                    if str(item.get("id") or "") != key.ident:
                        continue
                    if str(item.get("source") or key.source).upper() != key.source:
                        continue
                    abstract = strip_html(item.get("abstractText"))
                    if abstract:
                        return STATUS_OK, abstract
                    return STATUS_NO_ABSTRACT, ""
                return STATUS_NOT_FOUND, ""
            except (httpx.HTTPError, ValueError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt >= retries:
                    break
                _sleep_backoff(attempt, sleep)
            except KeyError as exc:
                # 回包结构异常：重试也不会变好，但为稳妥仍重试（可能是网关截断）。
                last_error = f"KeyError: {exc}"
                if attempt >= retries:
                    break
                _sleep_backoff(attempt, sleep)
        sys.stderr.write(f"[enrich] {key.cache_key} 失败: {last_error}\n")
        return STATUS_ERROR, ""
    finally:
        if owned:
            close_clients()


# --------------------------------------------------------------------------
# OA 全文层：真中文摘要
# --------------------------------------------------------------------------
#
# 【为什么需要这一层】
# Europe PMC 的 search 接口对 language=chi 的中国医学期刊返回的 abstractText 是
# **英文翻译版**（期刊向 MED 提交的是英文题录）。实测全量 5,000 条：
#   有摘要 4,704 条（94.08%），其中含中文字符的只有 12 条，且平均只有 3 个汉字
#   —— 那是标点/残留字符，不是中文正文。
# 但语料里有 183 条 isOpenAccess=Y 且带 PMCID 的记录，其 PMC 全文 XML 里有
# **真中文摘要**（实测抽样 20 条，20/20 拿到中文摘要，均长 580 字符）。
# 故补一层：OA 记录走 fullTextXML 取 <abstract> 节点的中文正文。

#: 中文判定阈值：CJK 字符占该段文本的比例。
CJK_RATIO_THRESHOLD = 0.10

#: CJK 汉字区段（扩展 A + 统一表意文字 + 兼容汉字），与 DB 侧
#: evidence_cjk_bigrams() 的取字范围一致。
_CJK_CHAR_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

#: 正文中文段落的上限（字符）。fullTextXML 单篇正文可达 15 万字符，
#: 入库 content_text 上限 20,000 —— 留一半给标题+摘要+关键词。
FULLTEXT_ZH_MAX_CHARS = 15000


def cjk_ratio(text: str) -> float:
    """CJK 字符占比。"""
    if not text:
        return 0.0
    return len(_CJK_CHAR_RE.findall(text)) / len(text)


def detect_text_language(text: str) -> str:
    """文本语种 -> 'chi' / 'eng' / 'unknown'。"""
    stripped = (text or "").strip()
    if not stripped:
        return "unknown"
    if cjk_ratio(stripped) >= CJK_RATIO_THRESHOLD:
        return "chi"
    if re.search(r"[A-Za-z]", stripped):
        return "eng"
    return "unknown"


def record_pmcid(record: dict[str, Any]) -> str:
    """记录里的 PMCID。

    顶层 pmcid 优先；**回落 _raw.pmcid** —— 语料里 183 条 OA 记录的 PMCID
    只写在 _raw 里（顶层为空），只认顶层会漏掉整整一层真中文。
    """
    pmcid = str(record.get("pmcid") or "").strip()
    if pmcid:
        return pmcid
    raw = record.get("_raw") or {}
    return str(raw.get("pmcid") or "").strip()


def is_open_access(record: dict[str, Any]) -> bool:
    """记录是否开放获取（isOpenAccess=Y）。"""
    return str(record.get("isOpenAccess") or "").strip().upper() == "Y"


def _localname(tag: str) -> str:
    """去掉 XML 命名空间前缀（{ns}tag -> tag）。"""
    return tag.rsplit("}", 1)[-1]


def _element_text(el: Any) -> str:
    """元素的全部文本（递归），空白折叠。"""
    return _WS_RE.sub(" ", "".join(el.itertext())).strip()


def extract_chinese_abstract(xml_text: str) -> tuple[str, str]:
    """从 PMC 全文 XML 抽 (摘要正文, 关键词)。

    实测 <abstract> 节点结构：
        <abstract id="abstract1">
          <title>Abstract</title>                      <- 结构标签，丢掉
          <p>衰老并非由单一事件驱动……</p>              <- 摘要正文（中文）
          <sec sec-type="kwd-group">
            <p><bold>Keywords:</bold> 衰老, 口腔疾病</p>   <- 关键词
          </sec>
        </abstract>

    返回的摘要**不含** "Abstract" 这类结构标签（只收 <p> 的文本）；
    关键词去掉 "Keywords:" 前缀。
    返回空串表示没抽到（XML 解析失败 / 无 abstract 节点 / abstract 里没有正文段）。
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return "", ""

    abstract_el = None
    for el in root.iter():
        if _localname(el.tag) == "abstract":
            abstract_el = el
            break
    if abstract_el is None:
        return "", ""

    paras: list[str] = []
    keywords_local: list[str] = []

    def collect(container: Any, into: list[str]) -> None:
        for child in container:
            tag = _localname(child.tag)
            if tag == "p":
                text = _element_text(child)
                if text:
                    into.append(text)
            elif tag == "sec":
                sec_type = (child.get("sec-type") or "").strip().lower()
                if sec_type == "kwd-group":
                    kw_parts = [
                        _element_text(p) for p in child.iter()
                        if _localname(p.tag) == "p"
                    ]
                    kw_text = " ".join(p for p in kw_parts if p)
                    keywords_local.append(
                        re.sub(r"^Keywords?\s*[:：]\s*", "", kw_text))
                else:
                    collect(child, into)

    collect(abstract_el, paras)
    keywords = keywords_local[0].strip() if keywords_local else ""
    return " ".join(paras).strip(), keywords


def extract_chinese_body(xml_text: str) -> str:
    """从 PMC 全文 XML 抽 <body> 里的中文段落（截断到上限）。

    正文是中文检索的增量来源（摘要只有 ~580 字，正文可达几万字）。
    只取 <p> 的文本，且只保留 CJK 占比达标的段落（滤掉公式/图表说明等噪声段）。
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""

    body_el = None
    for el in root.iter():
        if _localname(el.tag) == "body":
            body_el = el
            break
    if body_el is None:
        return ""

    chunks: list[str] = []
    total = 0
    for el in body_el.iter():
        if _localname(el.tag) != "p":
            continue
        text = _element_text(el)
        if not text or cjk_ratio(text) < CJK_RATIO_THRESHOLD:
            continue
        chunks.append(text)
        total += len(text) + 1
        if total >= FULLTEXT_ZH_MAX_CHARS:
            break
    return " ".join(chunks)[:FULLTEXT_ZH_MAX_CHARS].strip()


def fetch_fulltext_chinese(
    pmcid: str,
    *,
    client: httpx.Client | None = None,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, str, str, str]:
    """取 OA 记录的中文摘要。返回 (status, abstract, keywords, body_zh)。

    status 用 STATUS_* 约定：STATUS_OK 表示拿到了中文摘要；
    STATUS_NOT_FOUND 表示该记录没有可用的全文 XML（404 / 解析不出 abstract）；
    STATUS_NO_ABSTRACT 表示全文拿到了但摘要是英文（不硬塞中文标签）。
    """
    owned = client is None
    cli = client if client is not None else _client(timeout)
    url = EPMC_FULLTEXT_URL.format(pmcid=pmcid)
    try:
        last_error = ""
        for attempt in range(retries + 1):
            try:
                resp = cli.get(url)
                if resp.status_code == 404:
                    return STATUS_NOT_FOUND, "", "", ""
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_error = f"http {resp.status_code}"
                    if attempt >= retries:
                        break
                    _sleep_backoff(attempt, sleep)
                    continue
                resp.raise_for_status()
                xml_text = resp.text
                abstract, keywords = extract_chinese_abstract(xml_text)
                body = extract_chinese_body(xml_text)
                if not abstract or cjk_ratio(abstract) < CJK_RATIO_THRESHOLD:
                    # 摘要节点缺失或非中文 —— 但正文可能仍是中文（实测 6/183 条
                    # 共识/指南类记录：XML 无 <abstract> 节点，正文中文占比 22~61%）。
                    # 这时**不硬塞**中文摘要，但把中文正文带回去：记录依然有
                    # 真中文内容，中文检索能命中。
                    return STATUS_NO_ABSTRACT, "", keywords, body
                return STATUS_OK, abstract, keywords, body
            except (httpx.HTTPError, ValueError, ET.ParseError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt >= retries:
                    break
                _sleep_backoff(attempt, sleep)
        sys.stderr.write(f"[enrich] fulltext {pmcid} 失败: {last_error}\n")
        return STATUS_ERROR, "", "", ""
    finally:
        if owned:
            close_clients()


# --------------------------------------------------------------------------
# 进度文件（断点续传）
# --------------------------------------------------------------------------

class ProgressStore:
    """断点文件读写。

    结构：{"version": 1, "results": {"MED:12345": {"status": "ok", "abstract": "..."}}}
    存摘要正文（而不只是 status）是为了让续跑**不重复打网络**——
    只存 status 的话，续跑仍需重取，等于断点续传失效。
    """

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._results: dict[str, dict[str, str]] = {}
        self._loaded = False

    def load(self) -> dict[str, dict[str, str]]:
        if self._loaded:
            return self._results
        self._loaded = True
        if not self.path.exists():
            return self._results
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            results = data.get("results")
            if isinstance(results, dict):
                self._results = {
                    str(k): dict(v) for k, v in results.items()
                    if isinstance(v, dict)
                }
        except (json.JSONDecodeError, OSError) as exc:
            sys.stderr.write(f"[enrich] 断点文件读取失败（按空处理）: {exc}\n")
            self._results = {}
        return self._results

    def get(self, cache_key: str) -> dict[str, str] | None:
        with self._lock:
            return self.load().get(cache_key)

    def put(self, cache_key: str, status: str, abstract: str,
            extra: dict[str, str] | None = None) -> None:
        with self._lock:
            entry = {"status": status, "abstract": abstract}
            if extra:
                entry.update({k: str(v) for k, v in extra.items()})
            self.load()[cache_key] = entry

    def save(self) -> None:
        """原子写（先写临时文件再 rename）—— 避免中断时留下半截 JSON。"""
        with self._lock:
            payload = {
                "version": 1,
                "results": {k: dict(v) for k, v in self._results.items()},
            }
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            tmp.replace(self.path)


# --------------------------------------------------------------------------
# 语料 IO
# --------------------------------------------------------------------------

def read_corpus(path: Path) -> list[dict[str, Any]]:
    """读 JSONL 语料。"""
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{lineno} JSON 解析失败: {exc}") from exc
    return records


def write_corpus(path: Path, records: Iterable[dict[str, Any]]) -> int:
    """写 JSONL 语料（逐行 json，不转义非 ASCII）。返回写入条数。"""
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False))
            fh.write("\n")
            count += 1
    return count


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def enrich_one(
    record: dict[str, Any],
    store: ProgressStore,
    *,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> tuple[dict[str, Any], str]:
    """补一条记录的摘要。返回 (补好的记录, status)。

    取摘要的**两条路径**（按优先级）：
      1. OA 记录（isOpenAccess=Y 且有 PMCID）-> fullTextXML，取真中文 <abstract>
      2. 其余 -> Europe PMC search 接口（abstractText，多为英文翻译版）

    路径 1 拿不到中文时**回落**到路径 2（OA 记录也可能只有英文摘要）。

    已经是断点缓存里成功过的记录不再打网络。
    client 只给测试用（注入 MockTransport 走离线回包）；生产走线程局部 client。
    """
    enriched = dict(record)
    enriched.setdefault("abstract", "")
    # 标题清洗（语料标题含标记残留：46 条字面标签 / 57 条实体）
    cleaned_title = clean_title(record.get("title"))
    if cleaned_title != (record.get("title") or ""):
        enriched["title"] = cleaned_title

    # ---- 路径 1：OA 全文（真中文）
    pmcid = record_pmcid(record)
    if is_open_access(record) and pmcid:
        ft_key = f"FT:{pmcid}"
        cached_ft = store.get(ft_key)
        ft_status = (cached_ft or {}).get("status", "")
        ft_abstract = (cached_ft or {}).get("abstract", "")
        keywords = (cached_ft or {}).get("keywords", "")
        body = (cached_ft or {}).get("fulltext_zh", "")
        if not cached_ft:
            ft_status, ft_abstract, keywords, body = fetch_fulltext_chinese(
                pmcid, client=client, retries=retries, timeout=timeout)
            store.put(ft_key, ft_status, ft_abstract,
                      extra={"keywords": keywords, "fulltext_zh": body})
        if body:
            # 正文是中文（可能是唯一的中文来源：共识/指南类记录 XML 无 abstract 节点）
            enriched["fulltext_zh"] = body
            enriched["has_zh_body"] = True
        if ft_status == STATUS_OK:
            enriched["abstract"] = ft_abstract
            enriched["abstract_lang"] = "chi"
            enriched["abstract_source"] = "epmc_fulltext_xml"
            enriched["keywords"] = keywords
            return enriched, STATUS_OK
        # 回落路径 2（英文摘要）

    # ---- 路径 2：Europe PMC search（多为英文翻译版）
    key = resolve_lookup(record)
    if key is None:
        return enriched, STATUS_NOT_FOUND

    cached = store.get(key.cache_key)
    if cached and cached.get("status") == STATUS_OK:
        enriched["abstract"] = cached.get("abstract", "")
        enriched.setdefault("abstract_lang",
                            detect_text_language(enriched["abstract"]))
        enriched.setdefault("abstract_source", "epmc_search_core")
        return enriched, STATUS_OK

    status, abstract = fetch_abstract(
        key, client=client, retries=retries, timeout=timeout)
    store.put(key.cache_key, status, abstract)
    if status != STATUS_OK:
        return enriched, status
    enriched["abstract"] = abstract
    enriched["abstract_lang"] = detect_text_language(abstract)
    enriched["abstract_source"] = "epmc_search_core"
    return enriched, status


def enrich_all(
    records: Sequence[dict[str, Any]],
    store: ProgressStore,
    *,
    workers: int = 8,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT,
    progress_every: int = 100,
    client_factory: Callable[[], httpx.Client] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """并发补全全部记录。返回 (补好的记录列表, 状态计数)。

    顺序保证：返回的记录顺序与输入一致（用索引回填，不靠完成顺序）。
    client_factory 只给测试用（注入 MockTransport）；生产为 None，走线程局部 client。
    """
    results: list[dict[str, Any]] = [dict(r) for r in records]
    stats = {
        STATUS_OK: 0,
        STATUS_NO_ABSTRACT: 0,
        STATUS_NOT_FOUND: 0,
        STATUS_ERROR: 0,
    }
    total = len(records)
    done = 0
    started = time.time()

    def submit_kwargs(index: int) -> dict[str, Any]:
        if client_factory is None:
            return {}
        return {"client": client_factory()}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(
                enrich_one, record, store,
                retries=retries, timeout=timeout, **submit_kwargs(index),
            ): index
            for index, record in enumerate(records)
        }
        for future in as_completed(futures):
            index = futures[future]
            try:
                enriched, status = future.result()
            except Exception as exc:  # 单条失败不拖垮整批
                sys.stderr.write(f"[enrich] 第 {index + 1} 条异常: {exc}\n")
                status = STATUS_ERROR
                enriched = dict(records[index])
            results[index] = enriched
            stats[status] = stats.get(status, 0) + 1
            done += 1
            if progress_every and done % progress_every == 0:
                elapsed = time.time() - started
                rate = done / elapsed if elapsed > 0 else 0.0
                eta = (total - done) / rate if rate > 0 else 0.0
                print(
                    f"[enrich] 进度 {done}/{total} "
                    f"成功 {stats[STATUS_OK]} 无摘要 {stats[STATUS_NO_ABSTRACT]} "
                    f"未命中 {stats[STATUS_NOT_FOUND]} 失败 {stats[STATUS_ERROR]} "
                    f"| {elapsed:.0f}s 已用 | 预计剩余 {eta:.0f}s",
                    flush=True,
                )
                store.save()

    store.save()
    return results, stats


def summarize(records: Sequence[dict[str, Any]], stats: dict[str, int]) -> dict[str, Any]:
    """终局统计：总数 / 成功 / 失败 / 无摘要 / 平均长度 + 三层语种分布。

    三层（与入库层的 source_system 一一对应）：
      zh  —— abstract_lang == 'chi'（真中文摘要，来自 PMC 全文 XML）
      en  —— abstract_lang == 'eng'（英文翻译版，来自 Europe PMC search）
      meta—— 没有摘要（仅标题/期刊/年份/DOI 等元数据）
    """
    lengths = [
        len(r.get("abstract") or "")
        for r in records
        if (r.get("abstract") or "").strip()
    ]
    zh_lengths = [
        len(r.get("abstract") or "")
        for r in records
        if (r.get("abstract_lang") or "") == "chi"
    ]
    tiers = {"zh": 0, "en": 0, "meta": 0}
    for r in records:
        lang = (r.get("abstract_lang") or "").strip()
        if lang == "chi" or bool(r.get("has_zh_body")):
            # 真中文内容：中文摘要，或（共识/指南类记录）只有中文正文
            tiers["zh"] += 1
        elif lang == "eng":
            tiers["en"] += 1
        else:
            tiers["meta"] += 1
    return {
        "total": len(records),
        "ok": stats.get(STATUS_OK, 0),
        "no_abstract": stats.get(STATUS_NO_ABSTRACT, 0),
        "not_found": stats.get(STATUS_NOT_FOUND, 0),
        "error": stats.get(STATUS_ERROR, 0),
        "avg_abstract_len": round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        "min_abstract_len": min(lengths) if lengths else 0,
        "max_abstract_len": max(lengths) if lengths else 0,
        "tiers": tiers,
        "zh_avg_len": round(sum(zh_lengths) / len(zh_lengths), 1) if zh_lengths else 0.0,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Europe PMC 摘要补全器（中文文献语料）")
    parser.add_argument("--corpus-dir", default=str(DEFAULT_CORPUS_DIR),
                        help="语料根目录（默认 <repo>/corpus）")
    parser.add_argument("--source", default=None,
                        help="源 JSONL（默认 <corpus-dir>/literature-cn/"
                             f"{SOURCE_FILENAME}）")
    parser.add_argument("--out", default=None,
                        help=f"输出 JSONL（默认 <corpus-dir>/literature-cn/"
                             f"{OUTPUT_FILENAME}）")
    parser.add_argument("--progress", default=None,
                        help=f"断点文件（默认 <corpus-dir>/literature-cn/"
                             f"{PROGRESS_FILENAME}）")
    parser.add_argument("--limit", type=int, default=0,
                        help="只处理前 N 条（0 = 全量）")
    parser.add_argument("--workers", type=int, default=8,
                        help="并发路数（默认 8）")
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES,
                        help=f"失败重试次数（默认 {DEFAULT_RETRIES}）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"单次请求超时秒数（默认 {DEFAULT_TIMEOUT}）")
    parser.add_argument("--reset", action="store_true",
                        help="忽略已有断点，重新处理全部记录")
    parser.add_argument("--dry-run", action="store_true",
                        help="只统计不写输出文件")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    corpus_dir = Path(args.corpus_dir).expanduser().resolve()
    cn_dir = corpus_dir / CN_SUBDIR

    src_path = Path(args.source) if args.source else cn_dir / SOURCE_FILENAME
    out_path = Path(args.out) if args.out else cn_dir / OUTPUT_FILENAME
    prog_path = Path(args.progress) if args.progress else cn_dir / PROGRESS_FILENAME

    if not src_path.exists():
        print(f"源语料不存在: {src_path}", file=sys.stderr)
        return 2

    records = read_corpus(src_path)
    if args.limit and args.limit > 0:
        records = records[: args.limit]
    print(f"[enrich] 读入 {len(records)} 条 <- {src_path}")

    if args.reset and prog_path.exists():
        prog_path.unlink()
        print("[enrich] --reset：已清空断点文件")

    store = ProgressStore(prog_path)
    cached = store.load()
    already = sum(1 for v in cached.values() if v.get("status") == STATUS_OK)
    if already:
        print(f"[enrich] 断点文件已有 {already} 条成功记录，将跳过重复请求")

    started = time.time()
    enriched, stats = enrich_all(
        records, store,
        workers=args.workers,
        retries=args.retries,
        timeout=args.timeout,
    )
    elapsed = time.time() - started

    if not args.dry_run:
        written = write_corpus(out_path, enriched)
        print(f"[enrich] 输出 {written} 条 -> {out_path}")
    else:
        print("[enrich] --dry-run：未写输出文件。")

    summary = summarize(enriched, stats)
    print("\n=== 补全统计 ===")
    print(f"总数: {summary['total']}")
    print(f"成功（拿到摘要）: {summary['ok']}")
    print(f"无摘要（记录存在但 Europe PMC 无 abstractText）: {summary['no_abstract']}")
    print(f"未命中（无匹配记录）: {summary['not_found']}")
    print(f"失败（网络/HTTP 错误）: {summary['error']}")
    print(f"平均摘要长度: {summary['avg_abstract_len']} 字符")
    print(f"最短/最长: {summary['min_abstract_len']} / {summary['max_abstract_len']}")
    print("\n=== 三层语种分布（对应入库层 source_system）===")
    print(f"  zh  （真中文摘要）: {summary['tiers']['zh']}"
          f"  平均中文摘要长度 {summary['zh_avg_len']} 字符")
    print(f"  en  （英文翻译摘要）: {summary['tiers']['en']}")
    print(f"  meta（仅元数据，无摘要）: {summary['tiers']['meta']}")
    print(f"耗时: {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
