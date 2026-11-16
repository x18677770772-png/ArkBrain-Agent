"""OpenAlex 抓取器 —— 补万方结构上完全没有的「引用网络 + 基金 + 机构 + OA链接」层。

实测（2026-11-16）：
  · https://api.openalex.org/works?search=...&per-page=25&mailto=...
  · HTTP 200，免费无密钥，速率 1,000 次/天（响应头 X-RateLimit-Limit）
  · 返回字段远超万方：cited_by_count / referenced_works / open_access /
    grants / authorships / concepts / institutions
  · 实测 sarcopenia+exercise+elderly 命中 56,224 篇

设计要点：
  · 按 12 项衰老标志 × 主题检索，与 longevity_taxonomy 对齐
  · per-page 上限 200（OpenAlex 硬上限，超过返回 400）
  · 深分页上限 page*per_page ≤ 10,000（超出报错），要按年切片规避
  · 断点续传：按 openalex id 去重
  · 礼貌：带 mailto，随机间隔

输出：corpus/literature-oa/openalex-<topic>.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

BASE_URL = "https://api.openalex.org/works"
MAILTO = os.getenv("OPENALEX_MAILTO", "research@example.com")
OUT_DIR = Path(os.getenv("OA_OUT_DIR",
                         "/root/work2/ArkBrain-Agent/corpus/literature-oa"))
PER_PAGE = 200          # OpenAlex 硬上限
MAX_PAGE = 50           # page*200 = 10,000，再高会报错
POLITE_DELAY = (0.35, 0.9)

# 按 Longevity Pyramid + 12 项衰老标志设计的检索式
# 每条都显式绑定衰老语境（教训：学科名不能当领域边界）
TOPICS: dict[str, dict[str, str]] = {
    "telomere": {
        "query": '"telomere length" AND (aging OR senescence OR longevity)',
        "hallmark": "telomere_attrition",
    },
    "genomic_instability": {
        "query": '(genomic instability OR DNA damage) AND (aging OR senescence)',
        "hallmark": "genomic_instability",
    },
    "epigenetic": {
        "query": '(epigenetic clock OR DNA methylation age) AND (aging OR longevity)',
        "hallmark": "epigenetic_alterations",
    },
    "proteostasis": {
        "query": '(proteostasis OR autophagy OR proteasome) AND (aging OR senescence)',
        "hallmark": "loss_of_proteostasis",
    },
    "mitochondrial": {
        "query": '(mitochondrial dysfunction OR mitophagy OR NAD+) AND (aging OR senescence)',
        "hallmark": "mitochondrial_dysfunction",
    },
    "senescence": {
        "query": '(cellular senescence OR senolytic OR senescent cells) AND (aging OR longevity)',
        "hallmark": "cellular_senescence",
    },
    "nutrient_sensing": {
        "query": '(mTOR OR AMPK OR sirtuin OR caloric restriction) AND (aging OR longevity)',
        "hallmark": "deregulated_nutrient_sensing",
    },
    "dysbiosis": {
        "query": '(gut microbiota OR microbiome) AND (aging OR elderly OR longevity)',
        "hallmark": "microbiome_dysbiosis",
    },
    "inflammation": {
        "query": '(inflammaging OR chronic inflammation OR IL-6 CRP) AND (aging OR elderly)',
        "hallmark": "chronic_inflammation",
    },
    "stem_cell": {
        "query": '(stem cell exhaustion OR hematopoietic stem cell) AND (aging)',
        "hallmark": "stem_cell_exhaustion",
    },
    "communication": {
        "query": '(intercellular communication OR SASP OR exosome) AND (aging OR senescence)',
        "hallmark": "altered_intercellular_communication",
    },
    "psychology": {
        "query": '(psychosocial OR depression OR loneliness) AND (older adults OR aging)',
        "hallmark": "psychology",
    },
    "exercise": {
        "query": '(exercise training OR physical activity) AND (older adults OR sarcopenia OR aging)',
        "hallmark": "exercise",
    },
    "nutrition": {
        "query": '(dietary pattern OR mediterranean diet OR protein intake) AND (older adults OR sarcopenia)',
        "hallmark": "nutrition",
    },
    "sleep": {
        "query": '(sleep quality OR sleep duration) AND (aging OR older adults)',
        "hallmark": "sleep",
    },
    "sarcopenia": {
        "query": '(sarcopenia OR muscle mass OR grip strength) AND (older adults OR aging)',
        "hallmark": "sarcopenia",
    },
    "cognition": {
        "query": '(cognitive decline OR dementia OR MCI) AND (aging OR older adults)',
        "hallmark": "cognition",
    },
    "longevity_drug": {
        "query": '(rapamycin OR metformin OR NAD+ precursor) AND (longevity OR aging intervention)',
        "hallmark": "pharmacology",
    },
}

# 不用 select —— 实测 "host_venue" 已从合法字段列表移除，传了就 HTTP 400。
# 代价是响应体积大（约 65KB/3条），但字段最全、不会漏掉新字段。
SELECT = None


def _s(v: Any) -> str:
    return (v or "").strip() if isinstance(v, str) else ""


def rebuild_abstract(inv: dict | None) -> str:
    """OpenAlex 的 `abstract_inverted_index` -> 正常摘要文本。

    OpenAlex **不直接给摘要正文**，只给倒排索引：``{词: [出现位置, ...]}``。
    原始实现第 176 行写着「此处不展开」，把摘要整段丢掉了 —— 这是
    语料库最严重的一处字段缺陷：判据（判定相关性/打标志）主要吃摘要，
    没有摘要等于所有英文记录只能靠标题判级。

    实测代价：18,400 条 OpenAlex **0 条有摘要**，全局 high 只有 42.6%、
    low 高达 45.4%；同为英文语料的 PMC 补摘要判据后 high 96.5%。
    差别不在数据源，在**摘要有没有留下来**。

    还原算法：按下标排序后逐位置填词。注意同一位置可能有多个词
    （罕见但存在），用 join 拼接，不做覆盖。
    """
    if not inv or not isinstance(inv, dict):
        return ""
    slots: dict[int, list[str]] = {}
    for word, positions in inv.items():
        if not isinstance(positions, list):
            continue
        for p in positions:
            if isinstance(p, int) and p >= 0:
                slots.setdefault(p, []).append(word)
    if not slots:
        return ""
    last = max(slots)
    # 上限保护：个别脏数据下标能到几十万，会造成巨量空格
    if last > 500_000:
        return ""
    out = []
    for i in range(last + 1):
        out.append(" ".join(slots.get(i, [])))
    return " ".join(x for x in out if x).strip()


def normalize(w: dict, topic: str) -> dict:
    """OpenAlex work -> 方舟大脑统一 schema（与万方落盘结构对齐）。"""
    oa = w.get("open_access") or {}
    auths = w.get("authorships") or []
    authors = [((a.get("author") or {}).get("display_name") or "") for a in auths]
    insts = []
    for a in auths:
        for i in (a.get("institutions") or []):
            n = i.get("display_name")
            if n and n not in insts:
                insts.append(n)
    pl = w.get("primary_location") or {}
    src = pl.get("source") or {}
    concepts = [(c.get("display_name"), c.get("score"))
                for c in (w.get("concepts") or [])[:8]]
    abstract = rebuild_abstract(w.get("abstract_inverted_index"))
    grants = []
    for g in (w.get("grants") or []):
        grants.append({
            "funder": g.get("funder_display_name") or "",
            "id": g.get("funder") or "",
            "award": g.get("award_id") or "",
        })
    return {
        "source": "openalex",
        "source_id": _s(w.get("id")).replace("https://openalex.org/", ""),
        "doc_id": _s(w.get("id")).replace("https://openalex.org/", ""),
        "doi": _s(w.get("doi")).replace("https://doi.org/", ""),
        "title": _s(w.get("title")),
        "year": w.get("publication_year"),
        "pub_date": _s(w.get("publication_date")),
        "type": _s(w.get("type")),
        "language": _s(w.get("language")),
        "journal": _s(src.get("display_name")),
        "publisher": _s(src.get("host_organization_name")),
        "authors": authors[:30],
        "institutions": insts[:20],
        "cited_by_count": w.get("cited_by_count") or 0,
        "referenced_works_count": w.get("referenced_works_count") or 0,
        "referenced_works": (w.get("referenced_works") or [])[:200],
        "related_works": (w.get("related_works") or [])[:200],
        "is_oa": bool(oa.get("is_oa")),
        "oa_status": _s(oa.get("oa_status")),
        "oa_url": _s(oa.get("oa_url")),
        "is_retracted": bool(w.get("is_retracted")),
        "grants": grants[:20],
        "concepts": [{"name": n, "score": s} for n, s in concepts],
        "topic": topic,
        "hallmark": TOPICS[topic]["hallmark"],
        # ⚠️ 必须留摘要（2026-11-16 修复）：原为 False + 丢弃正文，
        # 导致 18,400 条 0 摘要、判据只能靠标题、low 高达 45.4%。
        "abstract": abstract,
        "has_abstract": bool(abstract),
        "collected_at": datetime.now().isoformat(timespec="seconds"),
    }


def fetch_page(topic: str, page: int, year_lo: int, year_hi: int,
               per_page: int = PER_PAGE) -> tuple[list[dict], int]:
    """取一页，返回 (works, total_count)。"""
    q = TOPICS[topic]["query"]
    # 必须用 title_and_abstract.search 而不是 search —— 实测精度差 5 倍：
    #   search=                      命中 130,499  衰老语境命中率 16%（掺满泛癌症论文）
    #   title_and_abstract.search:   命中  19,581  衰老语境命中率 88%
    #   title.search:                命中   2,427  衰老语境命中率 100%
    # 用 search 会把「Hepatocellular carcinoma」这类高被引泛癌症论文排到最前，
    # 只因为它们全文里提过 telomere。这是「学科名当领域边界」陷阱的第三次重现。
    params = {
        "per-page": per_page,
        "page": page,
        "sort": "cited_by_count:desc",
        "mailto": MAILTO,
        "filter": f"title_and_abstract.search:{q},"
                  f"from_publication_date:{year_lo}-01-01,"
                  f"to_publication_date:{year_hi}-12-31",
    }
    if SELECT:
        params["select"] = SELECT
    for attempt in range(6):
        try:
            r = requests.get(BASE_URL, params=params, timeout=60,
                             headers={"User-Agent": f"ArkBrain/1.0 ({MAILTO})"})
            if r.status_code == 200:
                j = r.json()
                return j.get("results") or [], int(j["meta"]["count"])
            if r.status_code == 429:
                wait = 20 * (attempt + 1)
                print(f"  [限流] 429，等 {wait}s", flush=True)
                time.sleep(wait)
                continue
            print(f"  [HTTP {r.status_code}] {r.text[:160]}", flush=True)
            if r.status_code in (400, 403, 404):
                return [], 0
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            print(f"  [重试 {attempt+1}] {type(e).__name__}: {str(e)[:80]}",
                  flush=True)
            time.sleep(5 * (attempt + 1))
    return [], 0


def harvest(topic: str, max_items: int, year_lo: int, year_hi: int,
            seen: set[str], out_path: Path) -> dict:
    written = 0
    dup = 0
    total = 0
    page = 1
    t0 = time.time()
    while page <= MAX_PAGE and written < max_items:
        works, total = fetch_page(topic, page, year_lo, year_hi)
        if not works:
            break
        for w in works:
            if written >= max_items:
                break
            rec = normalize(w, topic)
            sid = rec["source_id"]
            if not sid or sid in seen:
                dup += 1
                continue
            seen.add(sid)
            with out_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            written += 1
        print(f"  [{topic}] 第 {page} 页 | 本页 {len(works)} | "
              f"写入 {written} | 唯一命中 {total:,} | "
              f"耗时 {time.time()-t0:.0f}s", flush=True)
        page += 1
        time.sleep(random.uniform(*POLITE_DELAY))
    return {"topic": topic, "written": written, "dup": dup, "total_found": total}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topics", nargs="*", default=list(TOPICS))
    ap.add_argument("--max", type=int, default=2000, help="每主题上限")
    ap.add_argument("--year-lo", type=int, default=2000)
    ap.add_argument("--year-hi", type=int, default=2026)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        for t in args.topics:
            print(f"{t:<22} | {TOPICS[t]['query'][:70]:<72} "
                  f"| hallmark={TOPICS[t]['hallmark']}")
        return 0

    bad = [t for t in args.topics if t not in TOPICS]
    if bad:
        print(f"未知主题 {bad}，可用：{sorted(TOPICS)}")
        return 1

    summary = []
    for t in args.topics:
        out_path = out_dir / f"openalex-{t}.jsonl"
        seen: set[str] = set()
        if out_path.exists():
            for line in out_path.open(encoding="utf-8"):
                try:
                    r = json.loads(line)
                    if r.get("source_id"):
                        seen.add(r["source_id"])
                except Exception:
                    pass
        print(f"\n{'='*70}\n主题 {t}  (已有 {len(seen)} 条)\n{'='*70}",
              flush=True)
        res = harvest(t, args.max, args.year_lo, args.year_hi, seen, out_path)
        summary.append(res)
        print(f"  → {t}: 写入 {res['written']}", flush=True)

    print(f"\n{'='*70}\n汇总\n{'='*70}")
    tw = sum(s["written"] for s in summary)
    for s in summary:
        print(f"  {s['topic']:<22} {s['written']:>6} 条  "
              f"(该主题 OpenAlex 命中 {s['total_found']:,})")
    print(f"  {'合计':<22} {tw:>6} 条")
    (out_dir / "oa_summary.json").write_text(
        json.dumps({"topics": summary, "written": tw}, ensure_ascii=False,
                   indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
