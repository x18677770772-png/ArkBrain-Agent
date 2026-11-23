"""用新解析逻辑重判已有的百川审核缓存 —— 不重新花钱。

## 为什么

第一轮审核 6 条锚点，百川回复是 Markdown 格式（`判断：**不同概念**`），
旧正则 `判断[:：]\\s*(...)` 匹配不到 → **全部记成 unsure**。

但原始回复完整存在 `audit_baichuan/concept_*.json` 的 `raw` 字段里，
钱已经花了。按新解析逻辑重判，零成本拿回真实结论。

## 这个模式的价值

「花过钱的原始数据必须存原文」的第二个用处：**解析器可以随时升级，
不必重跑调用**。若只存解析结果，解析器一改就得重新付钱。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from baichuan_audit import ARCHIVE_DIR, _strip_md

VERDICT_MAP = {
    "同一概念": "ok", "不同概念": "wrong", "不确定": "unsure",
    "能支撑": "ok", "不能支撑": "wrong", "部分相关": "partial",
    "是核心内容": "ok", "仅提及": "partial", "完全无关": "wrong",
}
VERDICT_RE = re.compile(
    r"判断[:：]\s*(同一概念|不同概念|不确定|能支撑|不能支撑|部分相关|"
    r"是核心内容|仅提及|完全无关)")


def reparse(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    raw = d.get("raw") or ""
    if not raw:
        return None
    clean = _strip_md(raw)
    m = VERDICT_RE.search(clean)
    old = d.get("verdict") or ""
    new = VERDICT_MAP.get(m.group(1), "unsure") if m else "unsure"
    sug = ""
    if new == "wrong":
        m2 = re.search(r"正确英文术语[:：]\s*(.+)", clean)
        if m2:
            sug = m2.group(1).strip()[:120]
    return {"old": old, "new": new, "suggestion": sug,
            "matched": m.group(1) if m else "",
            "file": path.name}


def main() -> int:
    if not ARCHIVE_DIR.exists():
        print(f"缓存目录不存在: {ARCHIVE_DIR}")
        return 2
    files = sorted(ARCHIVE_DIR.glob("concept_*.json"))
    print(f"重判 {len(files)} 条概念审核缓存\n")
    print(f"{'文件':<28}{'原判定':<10}{'新判定':<10}{'百川原话':<16}{'建议'}")
    print("-" * 88)

    changed = 0
    results = []
    for f in files:
        r = reparse(f)
        if not r:
            continue
        results.append(r)
        if r["old"] != r["new"]:
            changed += 1
        flag = "❌" if r["new"] == "wrong" else ("✅" if r["new"] == "ok" else "🔶")
        print(f"{r['file'][:27]:<28}{r['old'] or '-':<10}"
              f"{flag}{r['new']:<9}{r['matched'] or '-':<16}"
              f"{r['suggestion'][:30]}")

    print("-" * 88)
    print(f"\n判定改变 {changed} / {len(results)} 条")

    wrong = [r for r in results if r["new"] == "wrong"]
    if wrong:
        print("\n=== ❌ 百川认为锚错的概念 ===")
        for r in wrong:
            name = r["file"].replace("concept_", "").replace(".json", "")
            print(f"  {name:<12} → {r['suggestion'] or '（见理由）'}")

    # 回写新判定（保留 raw 不动）
    for r in results:
        f = ARCHIVE_DIR / r["file"]
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        d["verdict"] = r["new"]
        if r["suggestion"]:
            d["suggestion"] = r["suggestion"]
        d["reparsed"] = True
        f.write_text(json.dumps(d, ensure_ascii=False, indent=2),
                     encoding="utf-8")
    print(f"\n✅ 已回写 {len(results)} 条缓存的新判定（raw 原文保留）")

    out = Path("audit_anchors_reparsed.json")
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"📄 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
