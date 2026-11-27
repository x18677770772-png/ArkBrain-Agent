"""把 spec 的 pending_rulings 注入已生成的 v4 结果 JSON（只补字段，不动结论）"""
import json
import re
from pathlib import Path

SRC = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4_recounted.json')
SPEC = Path('/root/work2/ArkBrain-Agent/ark-api/specs/tengyan-v2.yaml')

d = json.loads(SRC.read_text(encoding='utf-8'))

# 从 YAML 直接抽 pending_rulings 段（避免引入 yaml 依赖，纯文本解析够用）
txt = SPEC.read_text(encoding='utf-8')
m = re.search(r'(?ms)^  pending_rulings:\n(.*?)(?=^\s{0,2}\w[\w_]*:|^\w|\Z)', txt)
block = m.group(1) if m else ''
items = {}
for mm in re.finditer(r'(?m)^    (T\d+): >-\s*\n((?:      .*\n)+)', block):
    key = mm.group(1)
    body = " ".join(ln.strip() for ln in mm.group(2).splitlines())
    items[key] = body

assert items, "没解析出 pending_rulings，检查 YAML 缩进"
d['spec']['meta']['pending_rulings'] = items
SRC.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
print(f"已注入 {len(items)} 条待裁定项: {list(items)}")
for k, v in items.items():
    print(f"  {k}: {v[:90]}…")
