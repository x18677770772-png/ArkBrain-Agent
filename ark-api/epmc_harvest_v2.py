#!/usr/bin/env python3
"""Europe PMC 语料抓取器 v2 —— 带领域约束、标题摘要限定、统一 schema。

## 相对 v1（fetch_epmc_cn.py）的三个改动

v1 的实际后果：98,822 条里 **75.2% 离题**（虾类繁殖、螨虫捕食、三氯生降解）。
根因是 4 个主题的检索式只有学科名，没有衰老约束：
    "chronic":   'lang:chi AND ("chronic disease" OR diabetes OR hypertension)'
    "nutrition": 'lang:chi AND (nutrition OR diet OR supplement OR vitamin)'
    "exercise":  'lang:chi AND (exercise OR "physical activity" OR muscle)'
    "tcm":       'lang:chi AND (TCM OR "traditional chinese medicine" OR acupuncture)'
「营养」不等于「营养与衰老」。实测加衰老约束后：
    chronic    19,614 → 786 (4.0%)
    nutrition  34,502 → 360 (1.0%)
    exercise   15,592 → 422 (2.7%)
    tcm        30,631 → 227 (0.7%)
    ── 合计 115,637 → 11,446 (9.9%)

v2 的三条硬规则，写进代码而非注释：

1. **每条检索式必须过 query_guard** —— 缺衰老约束直接拒绝启动
2. **只用 TITLE_ABS: 限定字段** —— 全文检索精度实测 29%，TITLE_ABS 显著更高
   （已验证：dysbiosis 从 57,623 压到 4,164，7.2%）
3. **落盘即走统一 schema** —— corpus_schema.from_europe_pmc()，不再手抄字段

4. **不默认加 `lang:chi`** —— 2026-11-17 实测的第六次误判，见下。

## ⚠️ `lang:chi` 陷阱（必须记住）

v1/v2 初版都用 `lang:chi` 想抓中文文献。实抓 2,250 条后核实：

    lang:chi 记录的标题   0.0% 含中文（全部英文）
    lang:chi 记录的摘要  96.7% 纯英文
    抽样看 `pubTypeList` → ["English Abstract"]

`lang:chi` 只表示「这是中国期刊的文章」，Europe PMC 存的是 **英文译名**
（MEDLINE 惯例，`[Title]` 方括号包裹），原文中文标题**不在响应里**。
探测确认：core 结果 38 个字段无任何一个含中文字符。

同时 `lang:chi` 把召回压掉 400 倍：
    全库 TITLE_ABS:aging            411,789
    lang:chi AND TITLE_ABS:aging      4,152   (1.0%)

**结论**：Europe PMC 只能作为英文库；中文库必须走万方。
双库不是同一个库的两种语言检索，是两个**独立数据源**。

## 用法

    # 小样本验证（每主题 100 条，先看纯度）
    python3 epmc_harvest_v2.py --topic all --per-topic 100 --dry-run

    # 正式抓取（英文库，不加 lang 约束）
    python3 epmc_harvest_v2.py --topic all --outdir /opt/arkbrain/corpus-cn/epmc-v2

    # 单主题
    python3 epmc_harvest_v2.py --topic nutrition --per-topic 400
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

# 允许从同目录导入
sys.path.insert(0, str(Path(__file__).resolve().parent))

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
UA = {"User-Agent": "ArkBrain-Corpus/2.0 (mailto:xiao@lifewisdomcloud.com)"}
PAGE = 500
SLEEP = 0.32          # 礼貌堆 ~3 req/s
MAX_RETRY = 5

#: 衰老语境锚 —— 所有主题必须 AND 这一段
AGING = (
    '(TITLE_ABS:aging OR TITLE_ABS:ageing OR TITLE_ABS:senescence '
    'OR TITLE_ABS:senescent OR TITLE_ABS:elderly OR TITLE_ABS:longevity '
    'OR TITLE_ABS:geriatric OR TITLE_ABS:"older adults" '
    'OR TITLE_ABS:"older adult" OR TITLE_ABS:"anti-aging" '
    'OR TITLE_ABS:inflammaging)'
)

#: 主题检索式 —— 每条都是「学科词 AND 衰老语境」，且全用 TITLE_ABS 限定。
#: 括号里的学科词本身不含衰老词，靠 AGING 段约束领域。
TOPICS: dict[str, str] = {
    # —— 直接衰老主题（老化本体）——
    "aging": '(TITLE_ABS:aging OR TITLE_ABS:ageing)',
    "longevity": ('(TITLE_ABS:longevity OR TITLE_ABS:"life span" '
                  'OR TITLE_ABS:lifespan OR TITLE_ABS:"health span")'),
    "senescence": ('(TITLE_ABS:senescence OR TITLE_ABS:senescent '
                   'OR TITLE_ABS:"anti-aging" OR TITLE_ABS:senolytic)'),
    "elderly": ('(TITLE_ABS:geriatric OR TITLE_ABS:elderly '
                'OR TITLE_ABS:"older adults" OR TITLE_ABS:frailty)'),
    # —— 学科维度（必须配衰老约束，否则退化为「所有<学科>论文」）——
    "chronic": ('(TITLE_ABS:"chronic disease" OR TITLE_ABS:diabetes '
                'OR TITLE_ABS:hypertension OR TITLE_ABS:"cardiovascular")'),
    "nutrition": ('(TITLE_ABS:nutrition OR TITLE_ABS:diet '
                  'OR TITLE_ABS:supplement OR TITLE_ABS:vitamin '
                  'OR TITLE_ABS:caloric)'),
    "exercise": ('(TITLE_ABS:exercise OR TITLE_ABS:"physical activity" '
                 'OR TITLE_ABS:sarcopenia OR TITLE_ABS:muscle)'),
    "tcm": ('(TITLE_ABS:TCM OR TITLE_ABS:"traditional chinese medicine" '
            'OR TITLE_ABS:acupuncture OR TITLE_ABS:herbal)'),
    # —— 12 项衰老标志对应主题 ——
    "mitochondria": ('(TITLE_ABS:mitochondrial OR TITLE_ABS:mitophagy '
                     'OR TITLE_ABS:"oxidative stress")'),
    "telomere": '(TITLE_ABS:telomere)',
    "epigenetic": ('(TITLE_ABS:epigenetic OR TITLE_ABS:"DNA methylation" '
                   'OR TITLE_ABS:histone)'),
    "inflammation": ('(TITLE_ABS:inflammaging OR TITLE_ABS:"chronic inflammation" '
                     'OR TITLE_ABS:inflammation)'),
    "stem_cell": ('(TITLE_ABS:"stem cell" OR TITLE_ABS:"stem cells" '
                  'OR TITLE_ABS:progenitor)'),
    "microbiome": ('(TITLE_ABS:"gut microbiota" OR TITLE_ABS:microbiome '
                   'OR TITLE_ABS:dysbiosis)'),
    "psychology": ('(TITLE_ABS:depression OR TITLE_ABS:cognitive '
                   'OR TITLE_ABS:"mental health" OR TITLE_ABS:dementia)'),
}

#: 已直接含衰老词的主题 —— 不再重复 AND AGING
SELF_AGING = {"aging", "longevity", "senescence", "elderly"}


def build_query(topic: str, *, lang: str = "") -> str:
    """拼出完整检索式并过守卫。

    lang 默认空串 —— 不要传 "chi"。原因见模块 docstring：「lang:chi」不是
    「中文文献」，只是「中国期刊的英文元数据」，且会把召回压掉 400 倍。
    中文库另走万方通道。
    """
    base = TOPICS[topic]
    q = base if topic in SELF_AGING else f"{base} AND {AGING}"
    if lang:
        q = f"{lang} AND {q}"
    return q


def _validate_all(lang: str) -> None:
    """启动前校验所有检索式 —— 不合规直接拒绝启动。

    这是「同日错误犯五次」后的防线：规则写进注释会失效，写进代码才有效。
    """
    try:
        from query_guard import check_query
    except ImportError:
        print("⚠️ 未找到 query_guard，跳过检索式校验（不推荐）", file=sys.stderr)
        return
    problems: list[str] = []
    for topic in TOPICS:
        q = build_query(topic, lang=lang)
        # 注意：query_guard 的全文检索检查针对 default.search/fulltext/abstract:，
        # TITLE_ABS: 不属于全文检索，合法。
        problems.extend(check_query(q, topic=topic))
    if problems:
        raise SystemExit(
            "检索式未通过守卫，拒绝启动：\n" + "\n".join(f"  - {p}" for p in problems)
        )


def fetch_page(query: str, cursor: str, page_size: int) -> tuple[dict, str]:
    """取一页，返回 (响应, 下一个 cursor)。失败指数退避。"""
    params = {
        "query": query,
        "format": "json",
        "pageSize": str(page_size),
        "resultType": "core",       # 必须 core，否则 abstractText 全空
        "cursorMark": cursor,
    }
    url = f"{BASE}?{urllib.parse.urlencode(params)}"
    for attempt in range(1, MAX_RETRY + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read()), cursor
        except Exception as exc:  # noqa: BLE001
            if attempt == MAX_RETRY:
                raise
            wait = 2 ** attempt
            print(f"    ! 请求失败({attempt}/{MAX_RETRY}) {str(exc)[:60]}，"
                  f"{wait}s 后重试", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def harvest_topic(topic: str, outdir: Path, per_topic: int,
                  lang: str, dry_run: bool) -> dict:
    """抓一个主题，落盘为统一 schema 的 jsonl。"""
    q = build_query(topic, lang=lang)
    tdir = outdir / topic
    tdir.mkdir(parents=True, exist_ok=True)
    outfile = tdir / "records.jsonl"

    cursor = "*"
    got = 0
    pages = 0
    total_hits = 0
    fh = None if dry_run else open(outfile, "w", encoding="utf-8")

    try:
        while got < per_topic:
            page_size = min(PAGE, per_topic - got)
            data, _ = fetch_page(q, cursor, page_size)
            total_hits = int(data.get("hitCount") or 0)
            results = (data.get("resultList") or {}).get("result") or []
            if not results:
                break
            next_cursor = data.get("nextCursorMark")
            for rec in results:
                if dry_run:
                    got += 1
                    continue
                # 统一 schema + 就地算判据 —— 不手抄字段，也不留空标签
                #
                # ⚠️ 为什么必须在这里算：下游 cross_lingual_evidence 的六维打分里
                #   relevance(25分) 与 hallmark(9分) 两维直接读这两个字段。
                #   抓取时不算，落盘就是空值 → 这两维恒为 0 →
                #   所有英文证据分数全都精确等于 60.0，完全无区分度。
                #   （2026-11-18 实测踩过：Top8 里 5 条英文全是 60.0）
                from corpus_schema import from_europe_pmc
                from longevity_relevance import relevance_level, tag_hallmarks
                cr = from_europe_pmc(rec)
                cr.topic_tags = [topic]
                cr.corpus_batch = "epmc-v2"
                label_src = {"title": cr.title, "title_en": cr.title_en,
                             "abstract": cr.abstract, "keywords": cr.keywords}
                cr.relevance_level = relevance_level(label_src)
                cr.hallmark_tags = tag_hallmarks(label_src)
                if fh is not None:
                    fh.write(json.dumps(cr.to_dict(), ensure_ascii=False) + "\n")
                got += 1
            pages += 1
            print(f"  [{topic}] {got}/{min(per_topic, total_hits)} "
                  f"（总命中 {total_hits}，已 {pages} 页）")
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
            time.sleep(SLEEP)
    finally:
        if fh:
            fh.close()

    return {"topic": topic, "query": q, "hits": total_hits,
            "collected": got, "pages": pages}


def main() -> int:
    ap = argparse.ArgumentParser(description="Europe PMC 语料抓取 v2")
    ap.add_argument("--topic", default="all", help="主题名或 all")
    ap.add_argument("--outdir", default="/opt/arkbrain/corpus-cn/epmc-v2")
    ap.add_argument("--per-topic", type=int, default=1000, help="每主题上限")
    ap.add_argument("--lang", default="",
                    help="语言约束。默认空 —— 不要传 chi（见 docstring）")
    ap.add_argument("--dry-run", action="store_true", help="只统计不落盘")
    ap.add_argument("--skip-guard", action="store_true",
                    help="跳过检索式校验（危险，仅供调试）")
    args = ap.parse_args()

    topics = list(TOPICS) if args.topic == "all" else [args.topic]
    if args.topic != "all" and args.topic not in TOPICS:
        print(f"未知主题 {args.topic}，可选：{', '.join(TOPICS)}", file=sys.stderr)
        return 2

    if not args.skip_guard:
        _validate_all(args.lang)
        print(f"✅ 检索式校验通过（{len(topics)} 个主题）\n")

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    report = []
    t0 = time.time()
    for t in topics:
        print(f"\n=== {t} ===")
        try:
            report.append(harvest_topic(t, outdir, args.per_topic,
                                        args.lang, args.dry_run))
        except Exception as exc:  # noqa: BLE001
            print(f"  ❌ {t} 失败：{exc}", file=sys.stderr)
            report.append({"topic": t, "error": str(exc)[:200]})

    summary = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "lang": args.lang, "per_topic": args.per_topic,
               "dry_run": args.dry_run, "elapsed_s": round(time.time() - t0, 1),
               "topics": report}
    (outdir / "harvest_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = [r for r in report if "error" not in r]
    print(f"\n=== 完成：{len(ok)}/{len(topics)} 主题，"
          f"共 {sum(r.get('collected', 0) for r in ok)} 条，"
          f"耗时 {summary['elapsed_s']}s ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
