"""用 Crossref 补齐 OpenAlex 缺失的摘要 —— 免费、无需 key。

背景：OpenAlex 补摘要后仍有 6,057 条（32.9%）拿不到摘要，
根因是**出版商未向 OpenAlex 开放**，不是我们的语法问题：
实测《The Hallmarks of Aging》《mTOR Signaling in Growth,
Metabolism, and Disease》这类 Cell/Nature 经典论文，单条查询
`abstract_inverted_index` 直接为 null。

实测证明摘要决定判据质量（同一套判据）：
  · 有摘要 12,343 条 → high 97.8% / low 0.4%
  · 无摘要  6,057 条 → high 46.4% / low 43.6%
所以这 6,057 条必须补，否则三分之一的语料判级不可信。

Crossref 覆盖 Elsevier / Springer / Wiley / Taylor & Francis 的
摘要字段（`abstract`，是 JATS XML 片段，需剥标签）。
免费，礼貌池要求 User-Agent 带 mailto。

用法：
  python3 backfill_crossref_abstracts.py --dry-run
  python3 backfill_crossref_abstracts.py
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

BASE = "https://api.crossref.org/works"
UA = "ArkBrain/1.0 (mailto:arkbrain@lifewisdomcloud.com)"
SLEEP = 0.12
MAX_RETRY = 4

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_jats(raw: str) -> str:
    """Crossref 的 abstract 是 JATS XML 片段，剥成纯文本。

    例：'<jats:abstract><jats:p>Telomere length ...</jats:p></jats:abstract>'
    → 'Telomere length ...'
    """
    if not raw:
        return ""
    txt = _TAG_RE.sub(" ", raw)
    txt = html.unescape(txt)
    # JATS 剥完后常留 "Abstract" 前缀，去掉（它是结构标签不是内容）
    txt = re.sub(r"^\s*(Abstract|ABSTRACT|Summary)\s*", "", txt)
    return _WS_RE.sub(" ", txt).strip()


def fetch_one(doi: str, retries: int = MAX_RETRY) -> str:
    url = f"{BASE}/{urllib.parse.quote(doi, safe='/:')}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read())
            msg = data.get("message") or {}
            return strip_jats(msg.get("abstract") or "")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return ""          # DOI 不存在，不重试
            wait = 2 ** attempt
            time.sleep(wait)
        except Exception:          # noqa: BLE001
            time.sleep(2 ** attempt)
    return ""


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
    args = ap.parse_args()

    root = Path(args.dir)
    files = sorted(p for p in root.glob("*.jsonl") if p.is_file())
    if not files:
        print(f"没有 jsonl: {root}", file=sys.stderr)
        return 1

    prog = root / ".crossref_backfill_progress.json"
    done: set[str] = set()
    if prog.exists():
        try:
            done = set(json.loads(prog.read_text()).get("done_dois") or [])
        except Exception:
            done = set()

    if not args.dry_run:
        bdir = root / ".backup" / ("cr_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
        bdir.mkdir(parents=True, exist_ok=True)
        for f in files:
            (bdir / f.name).write_bytes(f.read_bytes())
        print(f"备份 → {bdir}\n")

    tot_need = tot_filled = 0
    for path in files:
        rows = load_jsonl(path)
        need = [r for r in rows
                if not (r.get("abstract") or "").strip()
                and (r.get("doi") or "").strip()
                and r["doi"] not in done]
        print(f"[{path.name}] 共 {len(rows)}，待补（有 DOI）{len(need)}")
        if not need:
            continue
        if args.dry_run:
            probe = 0
            for r in need[:25]:
                if fetch_one(r["doi"]):
                    probe += 1
                time.sleep(SLEEP)
            print(f"    探测 25 条 → Crossref 命中 {probe}（{probe/25*100:.0f}%）\n")
            tot_need += len(need)
            tot_filled += int(probe / 25 * len(need))
            continue

        filled = 0
        for idx, r in enumerate(need, 1):
            txt = fetch_one(r["doi"])
            if txt:
                r["abstract"] = txt
                r["has_abstract"] = True
                r["abstract_source"] = "crossref"
                filled += 1
            done.add(r["doi"])
            if idx % 100 == 0:
                print(f"    {idx}/{len(need)} 命中 {filled} "
                      f"({filled/max(1,idx)*100:.0f}%)")
            time.sleep(SLEEP)
        save_jsonl(path, rows)
        prog.write_text(json.dumps({"done_dois": sorted(done)}, ensure_ascii=False))
        print(f"  本文件补上 {filled}/{len(need)}\n")
        tot_need += len(need)
        tot_filled += filled

    print(f"[{'干跑' if args.dry_run else '完成'}] 待补 {tot_need}，补上 {tot_filled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
