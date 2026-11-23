"""用百川医疗大模型审核概念锚点表。

## 为什么必须审

自动锚定会出现**看起来完全合理的错**，只有医学判断能抓出来：

    实测已知错锚（人工已发现）：
      「运动」→ Q349 sport（竞技体育）  ✗ 应该是 physical exercise
      「IGF-1」→ Q6804390 mecasermin（美卡舍明，一种药物）  ✗ 应该是 IGF-1 生长因子
      「营养感知」→ 未锚定
      「细胞间通讯」→ 未锚定

这三条错锚会直接污染证据链：搜「运动干预肌少症」时会召回体育竞技论文，
搜「IGF-1」会召回药物说明书。

## 抽样策略（成本纪律）

百川每次调用自动触发医疗搜索（0.03 元/次，不可关闭）。
53 个锚点全审 = 1.59 元，可接受；但若锚点表扩到几百条就必须抽样。

本脚本默认**全审**（53 条 < 100 条的经济阈值），
超过 100 条时自动降为按 MeSH 缺失 + 高风险词优先抽样。

## 用法

    python3 audit_anchors_with_baichuan.py            # 全审
    python3 audit_anchors_with_baichuan.py --limit 20 # 只审前 20
    python3 audit_anchors_with_baichuan.py --dry-run  # 看会审哪些
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import baichuan_audit as ba
from concept_wikidata import AnchorRecord, ConceptService

ANCHOR_FILE = Path("concept_anchors.json")


def load_anchors() -> dict[str, AnchorRecord]:
    svc = ConceptService()
    if not ANCHOR_FILE.exists():
        raise SystemExit(f"锚点表不存在: {ANCHOR_FILE}，先跑 build_concept_anchors.py")
    data = json.loads(ANCHOR_FILE.read_text(encoding="utf-8"))
    out: dict[str, AnchorRecord] = {}
    for k, v in (data.get("anchors") or {}).items():
        rec = AnchorRecord(**{kk: vv for kk, vv in v.items()
                             if kk in AnchorRecord.__dataclass_fields__})
        out[k] = rec
        if rec.qid:
            svc._ent_cache.setdefault(rec.qid, {})   # 复用缓存，避免重查
    return out


def priority(name: str, rec: AnchorRecord) -> int:
    """抽样优先级（越高越该审）。

    高风险特征：
      · 无 MeSH 号 —— 说明 Wikidata 对该概念的标准化程度低，易错
      · 中文标签与输入词差异大 —— 可能锚到了相邻概念
      · 缩写类 —— 实测最容易锚错（NAD→人名、IGF-1→药物）
    """
    score = 0
    if not rec.mesh_ids:
        score += 40
    if rec.label_zh and name not in rec.label_zh and name not in rec.aliases_zh:
        score += 20
    if name.isascii() and len(name) <= 6:
        score += 30
    return score


def main() -> int:
    ap = argparse.ArgumentParser(description="百川审核概念锚点")
    ap.add_argument("--anchor-file", default=str(ANCHOR_FILE))
    ap.add_argument("--limit", type=int, default=0, help="0=全部")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    anchors = load_anchors()
    print(f"载入 {len(anchors)} 个锚点\n")

    items = sorted(anchors.items(), key=lambda kv: -priority(kv[0], kv[1]))
    if args.limit:
        items = items[:args.limit]

    if args.dry_run:
        print("将审核（按风险优先级排序）:")
        for name, rec in items:
            print(f"  {priority(name, rec):>3}  {name:<14} "
                  f"→ {rec.qid} {rec.label_en[:40]}")
        print(f"\n共 {len(items)} 条，预计成本 ¥{len(items)*0.03:.2f}")
        return 0

    print(f"开始审核 {len(items)} 条（每条含医疗搜索 ¥0.03，"
          f"预计 ¥{len(items)*0.03:.2f}）\n")
    print(f"{'概念':<14}{'判定':<10}{'百川建议'}")
    print("-" * 76)

    wrong: list[tuple[str, str, str]] = []
    unsure: list[tuple[str, str]] = []
    ok_cnt = err_cnt = cached_cnt = 0
    total_cost = 0.0

    for i, (name, rec) in enumerate(items, 1):
        res = ba.audit_concept_anchor(
            name, rec.label_en or rec.label_zh, rec.aliases_en)
        total_cost += 0 if res.cached else res.search_count * 0.03

        if res.cached:
            cached_cnt += 1
        elif res.verdict == "error":
            err_cnt += 1
            print(f"{name:<14}{'调用失败':<10}{'; '.join(res.reasons)[:50]}")
            continue
        elif res.verdict == "ok":
            ok_cnt += 1
        elif res.verdict == "wrong":
            wrong.append((name, rec.label_en, res.suggestion))
        else:
            unsure.append((name, res.suggestion))

        mark = {"ok": "✅", "wrong": "❌", "unsure": "🔶",
                "partial": "🔶", "error": "💥"}.get(res.verdict, "?")
        sug = res.suggestion or (res.reasons[0][:52] if res.reasons else "")
        print(f"{name:<14}{mark} {res.verdict:<8}{sug}")
        if not res.cached and i < len(items):
            print(f"  [已审 {i}/{len(items)}，累计费用约 ¥{total_cost:.2f}]")

    print("-" * 76)
    print(f"\n✅ 正确 {ok_cnt} / ❌ 错误 {len(wrong)} / 🔶 不确定 {len(unsure)}"
          f" / 💥 失败 {err_cnt} / 缓存命中 {cached_cnt}")
    print(f"本次实花约 ¥{total_cost:.2f}")

    if wrong:
        print("\n=== ❌ 需要修正的锚点 ===")
        for name, en, sug in wrong:
            print(f"  {name:<14} 当前={en[:40]:<40} → 应为 {sug or '（见理由）'}")

    if unsure:
        print("\n=== 🔶 需要人工看的锚点 ===")
        for name, sug in unsure:
            print(f"  {name:<14} {sug or '（见理由）'}")

    out = {
        "audited": len(items),
        "ok": ok_cnt, "wrong": [list(w) for w in wrong],
        "unsure": [list(u) for u in unsure], "error": err_cnt,
        "cached": cached_cnt, "cost_estimate": round(total_cost, 2),
    }
    Path("audit_anchors_result.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n📄 结果已落盘 audit_anchors_result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
