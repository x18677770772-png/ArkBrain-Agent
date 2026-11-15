"""PMC OA + Europe PMC 抓取器 —— 英文全文，免费、无密钥、可商用。

【为什么先做这个而不是万方全文】
  1. PMC OA（NIH/NLM）全文免费、无密钥、license 明示允许文本挖掘与二次分析
  2. 实测可拿到完整正文：一篇 242,999 字符（不是摘要）
  3. 文件形态好：XML（JATS 结构化，带 sections/refs/figures）+ TXT + PDF + JSON
  4. 中文语料在端粒/基因组不稳定方向严重偏科（742 / 506 条 vs 线粒体 14,136），
     英文源能立刻补上这个缺口

【两个通道】
  A. Europe PMC REST API —— 按检索式搜，返回 PMID/PMCID，再取 fullTextXML
     · 无需密钥，礼貌使用即可（建议加 email 参数）
     · 10.2M 全文 / 6.5M 开放获取
  B. PMC OA S3 桶 —— 按 PMCID 直接取文件（更快，适合批量）
     · https://pmc-oa-opendata.s3.amazonaws.com/<PMCID>.1/<PMCID>.1.xml

【本脚本做 A：可控、可增量、有检索语义】
用法：
  python3 pmc_harvest.py --query "telomere AND aging" --max 200 --out-dir <dir>
  python3 pmc_harvest.py --topic telomere --max 500
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PMC_S3 = "https://pmc-oa-opendata.s3.amazonaws.com"
EMAIL = "research@lifecloud.local"      # 礼貌标识（Europe PMC 建议提供）

# 与 longevity_taxonomy 对齐的英文检索式（12 项衰老标志 + 金字塔五层）
TOPICS: dict[str, str] = {
    "telomere": '(telomere OR telomerase OR "telomere length") AND (aging OR ageing OR senescence)',
    "genomic_instability": '("genomic instability" OR "DNA damage response" OR "DNA repair") AND (aging OR ageing)',
    "epigenetic": '("epigenetic clock" OR "DNA methylation age" OR "biological age")',
    "proteostasis": '(proteostasis OR autophagy OR proteasome OR "heat shock protein") AND (aging OR ageing)',
    "senescence": '("cellular senescence" OR SASP OR "senescent cell") AND (aging OR ageing)',
    "mitochondria": '("mitochondrial dysfunction" OR NAD OR "mitochondrial biogenesis") AND (aging OR ageing)',
    "stem_cell": '("stem cell exhaustion" OR "stem cell" ) AND (aging OR ageing OR rejuvenation)',
    "inflammation": '(inflammaging OR "chronic inflammation") AND (aging OR ageing)',
    "dysbiosis": '(dysbiosis OR "gut microbiota" OR microbiome) AND (aging OR ageing)',
    "nutrient_sensing": '(mTOR OR AMPK OR sirtuin OR "caloric restriction") AND (aging OR ageing)',
    "psychology": '("psychological" OR depression OR loneliness) AND (aging OR "older adult")',
    "exercise": '("exercise" OR "resistance training" OR "physical activity") AND (aging OR "older adult")',
    "sleep": '(sleep OR "sleep quality" OR circadian) AND (aging OR "older adult")',
    "sarcopenia": '(sarcopenia OR "muscle mass" OR frailty) AND (aging OR "older adult")',
    "skin_aging": '("skin aging" OR "photoaging" OR "skin ageing")',
    "tcm": '("traditional chinese medicine" OR acupuncture OR "herbal medicine") AND (aging OR longevity)',
}


def _get(url: str, timeout: float = 60.0, retries: int = 3) -> bytes:
    """带重试的 GET。"""
    last: Exception | None = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent":
                                                       f"ArkBrain-Harvest (mailto:{EMAIL})"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET 失败 {url[:80]}: {last}")


def search(query: str, page_size: int = 100, cursor: str = "*",
           result_type: str = "core") -> dict[str, Any]:
    """Europe PMC 检索。返回 JSON。"""
    params = {
        "query": query,
        "format": "json",
        "pageSize": str(min(page_size, 1000)),
        "resultType": result_type,
        "cursorMark": cursor,
    }
    url = f"{EUROPEPMC}/search?{urllib.parse.urlencode(params)}"
    raw = _get(url)
    return json.loads(raw.decode("utf-8", "replace"))


def fulltext_xml(pmcid: str) -> str | None:
    """取全文 XML（JATS）。无 OA 全文时返回 None。"""
    if not pmcid:
        return None
    url = f"{EUROPEPMC}/{pmcid}/fullTextXML"
    try:
        raw = _get(url, timeout=45)
        txt = raw.decode("utf-8", "replace")
        if txt.lstrip().startswith("<?xml") or "<article" in txt[:2000]:
            return txt
        return None
    except Exception:
        return None


TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def xml_to_text(xml: str) -> dict[str, Any]:
    """从 JATS XML 提取结构化字段：标题/摘要/正文各节/参考文献数。"""
    def clean(s: str) -> str:
        return WS_RE.sub(" ", TAG_RE.sub(" ", s)).strip()

    out: dict[str, Any] = {"raw_chars": len(xml)}

    m = re.search(r"<article-title>(.*?)</article-title>", xml, re.S)
    out["title"] = clean(m.group(1)) if m else ""

    abs_parts = re.findall(r"<abstract[^>]*>(.*?)</abstract>", xml, re.S)
    out["abstract"] = clean(" ".join(abs_parts))

    body = re.search(r"<body[^>]*>(.*?)</body>", xml, re.S)
    body_xml = body.group(1) if body else ""
    out["body_text"] = clean(body_xml)
    out["body_chars"] = len(out["body_text"])

    # 按节切分（JATS section）
    sections = []
    for sec in re.finditer(r"<sec[^>]*>(.*?)</sec>", body_xml, re.S):
        chunk = sec.group(1)
        t = re.search(r"<title>(.*?)</title>", chunk, re.S)
        sections.append({
            "title": clean(t.group(1)) if t else "",
            "text": clean(chunk)[:8000],
        })
    out["sections"] = sections[:40]
    out["n_sections"] = len(sections)

    out["n_refs"] = len(re.findall(r"<ref\b", xml))
    out["n_figs"] = len(re.findall(r"<fig\b", xml))
    out["n_tables"] = len(re.findall(r"<table-wrap\b", xml))
    return out


def harvest(topic_key: str | None, query: str | None, max_records: int,
            out_dir: Path) -> int:
    q = query or TOPICS.get(topic_key or "", "")
    if not q:
        print(f"✗ 未知主题 {topic_key}", file=sys.stderr)
        return 1

    label = topic_key or "custom"
    print(f"检索式: {q}")
    print(f"上限  : {max_records} 篇")
    print(f"输出  : {out_dir}")
    print("=" * 74)

    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl = out_dir / f"pmc-{label}.jsonl"
    done_ids: set[str] = set()
    if jsonl.exists():
        for line in jsonl.open(encoding="utf-8"):
            try:
                done_ids.add(json.loads(line).get("pmcid", ""))
            except json.JSONDecodeError:
                pass
        print(f"断点续传: 已有 {len(done_ids)} 篇")

    cursor = "*"
    written = 0
    no_ft = 0
    fh = jsonl.open("a", encoding="utf-8")

    while written < max_records:
        try:
            res = search(q, page_size=100, cursor=cursor)
        except Exception as e:
            print(f"✗ 检索失败: {e}")
            break

        items = (res.get("resultList") or {}).get("result") or []
        if not items:
            print("已无更多结果")
            break

        for it in items:
            if written >= max_records:
                break
            pmcid = it.get("pmcid") or ""
            if not pmcid or pmcid in done_ids:
                continue
            xml = fulltext_xml(pmcid)
            if not xml:
                no_ft += 1
                continue
            parsed = xml_to_text(xml)
            rec = {
                "pmcid": pmcid,
                "pmid": it.get("pmid", ""),
                "doi": it.get("doi", ""),
                "title": parsed["title"] or it.get("title", ""),
                "journal": it.get("journalTitle", ""),
                "year": (it.get("pubYear") or ""),
                "authors": it.get("authorString", ""),
                "abstract": parsed["abstract"],
                "body_text": parsed["body_text"],
                "body_chars": parsed["body_chars"],
                "n_sections": parsed["n_sections"],
                "n_refs": parsed["n_refs"],
                "n_figs": parsed["n_figs"],
                "n_tables": parsed["n_tables"],
                "sections": parsed["sections"],
                "cited_count": it.get("citedByCount", 0),
                "is_oa": it.get("isOpenAccess", ""),
                "license": it.get("license", ""),
                "topic": label,
                "source": "europepmc",
                "raw_xml_chars": parsed["raw_chars"],
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            done_ids.add(pmcid)
            written += 1
            if written % 10 == 0:
                print(f"  已写入 {written} 篇（无全文跳过 {no_ft}）"
                      f"  最近: {pmcid} {parsed['body_chars']} 正文字")

        cursor = res.get("nextCursorMark") or ""
        if not cursor:
            break
        time.sleep(0.4)      # 礼貌限速

    fh.close()
    print("=" * 74)
    print(f"完成: {written} 篇落盘，{no_ft} 篇无 OA 全文跳过")
    print(f"文件: {jsonl}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="PMC/Europe PMC 英文全文抓取")
    ap.add_argument("--topic", choices=sorted(TOPICS), help="内置主题")
    ap.add_argument("--query", help="自定义 Europe PMC 检索式")
    ap.add_argument("--max", type=int, default=100, help="最多抓多少篇")
    ap.add_argument("--out-dir", default="/root/work2/ArkBrain-Agent/corpus/literature-pmc")
    args = ap.parse_args()
    if not args.topic and not args.query:
        print("内置主题:", ", ".join(sorted(TOPICS)))
        return 0
    return harvest(args.topic, args.query, args.max, Path(args.out_dir))


if __name__ == "__main__":
    raise SystemExit(main())
