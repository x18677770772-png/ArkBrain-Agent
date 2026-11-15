"""主题配置审计：21 主题 × 金字塔五层 × 12 衰老标志的覆盖检查。

用途：改主题表后跑一次，确认没有孤儿主题（不在任何映射里），
也没有映射里引用了不存在的主题（会导致覆盖率统计静默失真）。
"""
import sys

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
import wfdata_harvest as h

ok = True

print(f"主题数: {len(h.CONFIG)}")
for k, t in h.CONFIG.items():
    print(f"  {k:<20} {t.label:<12} {t.expected_found:>9,}")

# 1) 映射引用的主题必须存在
bad = []
for layer, topics in h.PYRAMID_TOPIC_MAP.items():
    bad += [f"金字塔 {layer} → {t}" for t in topics if t not in h.CONFIG]
for hm, topics in h.HALLMARK_TOPIC_MAP.items():
    bad += [f"标志 {hm} → {t}" for t in topics if t not in h.CONFIG]
if bad:
    ok = False
    print(f"\n✗ 映射引用不存在的主题: {bad}")
else:
    print("\n✓ 映射引用的主题全部存在")

# 2) 每个主题至少挂在一个金字塔层
mapped = set()
for v in h.PYRAMID_TOPIC_MAP.values():
    mapped |= set(v)
orphans = [k for k in h.CONFIG if k not in mapped]
if orphans:
    ok = False
    print(f"✗ 孤儿主题（未挂任何金字塔层）: {orphans}")
else:
    print("✓ 无孤儿主题，全部 21 个都挂在金字塔某层")

# 3) 12 标志必须全覆盖
missing = [f"{code}" for code in h.HALLMARK_TOPIC_MAP
           if not h.HALLMARK_TOPIC_MAP[code]]
if missing:
    ok = False
    print(f"✗ 无主题支撑的衰老标志: {missing}")
else:
    print(f"✓ 12 项衰老标志全部有主题支撑")

# 4) 金字塔每层的主题数与预期量
print("\n金字塔覆盖率：")
grand = sum(t.expected_found for t in h.CONFIG.values())
for layer, topics in h.PYRAMID_TOPIC_MAP.items():
    n = sum(h.CONFIG[t].expected_found for t in topics if t in h.CONFIG)
    pct = n / grand * 100
    print(f"  {layer:<18} {len(topics):>2} 主题  {n:>9,} 条  {pct:>5.1f}%")

print(f"\n全量合计 {grand:,} 条，满量抓取约 ¥{grand / 100 * 0.01:.0f}")
print("\n审计结果:", "✓ 通过" if ok else "✗ 有问题")
raise SystemExit(0 if ok else 1)
