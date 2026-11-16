"""用 Europe PMC 补齐 OpenAlex 缺失的摘要 —— 免费、批量、命中率最高。

为什么不用 Crossref：实测逐条探测 6050 条，命中率仅 0–32%
（营养感应 8%、蛋白稳态 16%、端粒 32%、表观遗传 0%）。
根因是《Hallmarks of Aging》《mTOR Signaling》这类 Cell/Nature
经典论文的出版商（Elsevier/Cell Press/Springer）**不向 Crossref
开放 abstract 字段**。Crossref 只覆盖部分出版社。

为什么 Europe PMC 行：PubMed/MEDLINE **收录非 OA 论文的摘要**，
覆盖 3,500 万+ 条。OpenAlex 拿不到的 Publisher 摘要，
Europe PMC 往往有 —— 这正是交叉引用不同元数据源的价值。

调用方式：`query=DOI:"..." OR DOI:"..." ...` 批量（每批 25 个），
`resultType=core` 返回 `abstractText`。

用法：
  python3 backfill_epmc_abstracts.py --dry-run
  python3 backfill_epmc_abstracts.py
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
UA = "ArkBrain/1.0 (mailto:arkbrain@lifewisdomcloud.com)"
BATCH = 25
SLEEP = 0.2
MAX_RETRY = 4

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_abs(raw: str) -> str:
    """Europe PMC 的 abstractText 含少量标签（<h4>Background</h4> 等），剥掉。"""
    if not raw:
        return ""
    txt = _TAG_RE.sub(" ", raw)
    txt = txt.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return _WS_RE.sub(" ", txt).strip()


def norm_doi(d: str) -> str:
    d = (d or "").strip().lower()
    for pre in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(pre):
            d = d[len(pre):]
    return d.strip()


def fetch_batch(dois: list[str], retries: int = MAX_RETRY) -> dict[str, str]:
    """按 DOI 批量取摘要，返回 {规范化doi: abstract}。"""
    q = " OR ".join(f'DOI:"{d}"' for d in dois)
    params = {
        "query": q,
        "format": "json",
        "pageSize": str(max(25, len(dois))),
        "resultType": "core",
    }
    url = f"{BASE}?{urllib.parse.urlencode(params)}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            out: dict[str, str] = {}
            for rec in (data.get("resultList") or {}).get("result") or []:
                doi = norm_doi(rec.get("doi") or "")
                txt = clean_abs(rec.get("abstractText") or "")
                if doi and txt:
                    # 同一 DOI 可能多条（预印本+正刊），取最长的那条
                    if doi not in out or len(txt) > len(out[doi]):
                        out[doi] = txt
            return out
        except Exception:  # noqa: BLE001
            time.sleep(2 ** attempt)
    return {}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def save_jsonl(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="corpus/literature-oa")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=BATCH)
    args = ap.parse_args()

    root = Path(args.dir)
    files = sorted(p for p in root.glob("*.jsonl") if p.is_file())
    if not files:
        print(f"没有 jsonl: {root}", file=sys.stderr)
        return 1

    prog = root / ".epmc_backfill_progress.json"
    done: set[str] = set()
    if prog.exists():
        try:
            done = set(json.loads(prog.read_text()).get("done_dois") or [])
        except Exception:
            done = set()

    if not args.dry_run:
        bdir = root / ".backup" / ("epmc_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        bdir.mkdir(parents=True, exist_ok=True)
        for f in files:
            (bdir / f.name).write_bytes(f.read_bytes())
        print(f"备份 → {bdir}\n")

    tot_need = tot_filled = 0
    for path in files:
        rows = load_jsonl(path)
        need = [r for r in rows
                if not (r.get("abstract") or "").strip()
                and norm_doi(r.get("doi") or "") not in done
                and norm_doi(r.get("doi") or "")]
        print(f"[{path.name}] 共 {len(rows)}，待补（有 DOI）{len(need)}")
        if not need:
            continue

        filled = 0
        for i in range(0, len(need), args.batch):
            chunk = need[i:i + args.batch]
            got = fetch_batch([norm_doi(r["doi"]) for r in chunk])
            for r in chunk:
                txt = got.get(norm_doi(r["doi"]))
                if txt:
                    r["abstract"] = txt
                    r["has_abstract"] = True
                    r["abstract_source"] = "epmc"
                    filled += 1
                done.add(norm_doi(r["doi"]))
            pct = (i + len(chunk)) / len(need) * 100
            print(f"    {i+len(chunk)}/{len(need)} ({pct:.0f}%) 命中 {filled}")
            if args.dry_run:
                break
            time.sleep(SLEEP)

        if not args.dry_run:
            save_jsonl(path, rows)
            prog.write_text(json.dumps({"done_dois": sorted(done)}, ensure_ascii=False))
        print(f"  本文件补上 {filled}\n")
        tot_need += len(need)
        if args.dry_run:
            tot_filled += int(len(need) * filled / max(1, min(args.batch, len(need))))
        else:
            tot_filled += filled

    print(f"[{'干跑' if args.dry_run else '完成'}] 待补 {tot_need}，补上 {tot_filled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
