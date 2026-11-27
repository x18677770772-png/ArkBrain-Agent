#!/usr/bin/env python3
"""从日志解析已完成的议题进度（长任务中途可看，不必等 JSON 落盘）。"""
import re
import sys
from pathlib import Path

log = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/verify_full.log")
txt = log.read_text(encoding="utf-8", errors="ignore")

# [n/N] 议题名
starts = [(m.start(), m.group(1), m.group(2), m.group(3))
          for m in re.finditer(r"\[(\d+)/(\d+)\] ([\w\u4e00-\u9fff\-]+)", txt)]
# 一致性结论
cons = [(m.start(), m.group(1), m.group(2), m.group(3))
        for m in re.finditer(r"一致性=(\w+)\((.+?)\) → (.+)", txt)]

print(f"日志: {log}")
print(f"已开始议题: {len(starts)}")
done = []
for i, (pos, idx, total, name) in enumerate(starts):
    nxt = starts[i + 1][0] if i + 1 < len(starts) else len(txt)
    seg = txt[pos:nxt]
    m = re.search(r"一致性=(\w+)\((.+?)\) → (.+)", seg)
    if m:
        done.append((name, m.group(1), m.group(2), m.group(3).strip()))
    else:
        print(f"  [{idx}/{total}] {name} — 进行中")

print(f"\n已完成 {len(done)} 条：")
for name, v, label, act in done:
    icon = {"converge": "✅", "diverge": "❌", "mixed": "🔶",
            "insufficient": "⚠️", "no_evidence": "⬜"}.get(v, "?")
    print(f"  {icon} {name:32} {label:12} → {act}")

from collections import Counter
print("\n处置分布:", dict(Counter(a.split("：")[0] for _, _, _, a in done)))
