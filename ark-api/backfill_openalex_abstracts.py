"""回填 OpenAlex 摘要 —— 零成本（OpenAlex 免费 API，无配额费）。

问题：`openalex_harvest.py` 旧版第 176 行写着「OpenAlex 有
abstract_inverted_index，此处不展开」，把摘要整段丢掉。
结果 18,400 条 OpenAlex **0 条有摘要**，判据只能靠标题 →
全局 high 仅 42.6%、low 高达 45.4%。

修复路径不是重抓全部（浪费时间和请求），而是按 work_id 批量
回填 `abstract_inverted_index`。OpenAlex 免费，无费用风险。

用法：
  python3 backfill_openalex_abstracts.py --dry-run     # 只看能补多少
  python3 backfill_openalex_abstracts.py               # 真正写入

设计要点：
  · 原地改写 jsonl（先备份到 .backup/，带时间戳）
  · 每批 50 个 id（OpenAlex filter 支持 `id:W1|W2|...`，上限 ~50）
  · 断点续跑：已处理的 doc_id 记在 .abstract_backfill_progress.json
  · 幂等：已有非空 abstract 的记录跳过，不重复请求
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

sys.path.insert(0, str(Path(__file__).resolve().parent))

BASE = "https://api.openalex.org/works"
UA = "ArkBrain/1.0 (mailto:arkbrain@lifewisdomcloud.com)"
BATCH = 50
#: OpenAlex 官方要求礼貌间隔；免费额度下 0.15s 足够快且不触发 429
SLEEP = 0.15
MAX_RETRY = 4


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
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


def fetch_abstracts(ids: list[str], retries: int = MAX_RETRY) -> dict[str, str]:
    """批量取摘要，返回 {work_id: abstract_text}。"""
    from openalex_harvest import rebuild_abstract  # 复用同一还原算法

    filt = "|".join(ids)
    params = {
        "filter": f"ids.openalex:{filt}" if False else f"openalex:{filt}",
        "per-page": str(len(ids)),
        "select": "id,abstract_inverted_index",
    }
    url = f"{BASE}?{urllib.parse.urlencode(params)}"
    out: dict[str, str] = {}
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            for w in data.get("results") or []:
                wid = (w.get("id") or "").replace("https://openalex.org/", "")
                txt = rebuild_abstract(w.get("abstract_inverted_index"))
                if wid and txt:
                    out[wid] = txt
            return out
        except Exception as exc:  # noqa: BLE001
            wait = 2 ** attempt
            print(f"    ! 批请求失败（{attempt+1}/{retries}）: {exc}，{wait}s 后重试",
                  file=sys.stderr)
            time.sleep(wait)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="corpus/literature-oa")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--batch", type=int, default=BATCH)
    args = ap.parse_args()

    root = Path(args.dir)
    if not root.exists():
        print(f"目录不存在: {root}", file=sys.stderr)
        return 1

    files = sorted(p for p in root.glob("*.jsonl") if p.is_file())
    if not files:
        print("没有 jsonl 文件", file=sys.stderr)
        return 1

    prog_path = root / ".abstract_backfill_progress.json"
    done: set[str] = set()
    if prog_path.exists():
        try:
            done = set(json.loads(prog_path.read_text()).get("done_ids") or [])
        except Exception:
            done = set()

    # 备份
    if not args.dry_run:
        bdir = root / ".backup" / datetime.now().strftime("%Y%m%d_%H%M%S")
        bdir.mkdir(parents=True, exist_ok=True)
        for f in files:
            (bdir / f.name).write_bytes(f.read_bytes())
        print(f"备份 → {bdir}\n")

    total_all = 0
    filled_all = 0
    for path in files:
        rows = load_jsonl(path)
        if not rows:
            continue
        need = [r for r in rows
                if not (r.get("abstract") or "").strip()
                and r.get("doc_id") and r["doc_id"] not in done]
        print(f"[{path.name}] 共 {len(rows)} 条，待补摘要 {len(need)} 条")
        if not need:
            continue

        filled = 0
        for i in range(0, len(need), args.batch):
            chunk = need[i:i + args.batch]
            ids = [r["doc_id"] for r in chunk]
            got = fetch_abstracts(ids) if not args.dry_run else {}
            if args.dry_run:
                # 干跑只探第一批，估算命中率
                if i == 0:
                    probe = fetch_abstracts(ids[:20])
                    print(f"    探测 {len(ids[:20])} 个 id → 命中 {len(probe)}")
                    filled += len(probe)
                break
            for r in chunk:
                txt = got.get(r["doc_id"])
                if txt:
                    r["abstract"] = txt
                    r["has_abstract"] = True
                    filled += 1
                done.add(r["doc_id"])
            pct = (i + len(chunk)) / len(need) * 100
            print(f"    {i+len(chunk)}/{len(need)} ({pct:.0f}%) 本文件已补 {filled}")
            time.sleep(SLEEP)

        if not args.dry_run:
            save_jsonl(path, rows)
            prog_path.write_text(json.dumps({"done_ids": sorted(done)},
                                            ensure_ascii=False))
        total_all += len(rows)
        filled_all += filled
        print()

    if args.dry_run:
        print(f"[干跑] 探测命中 {filled_all} 条（真实值以正式跑为准）")
    else:
        print(f"完成：处理 {total_all} 条，补上摘要 {filled_all} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
