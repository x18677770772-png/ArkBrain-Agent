"""扫 v4 结果：旧正则漏检了多少条污染判定（只读分析，不改数据）"""
import json
import re
import sys

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _count_citations

d = json.load(open('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4.json',
                  encoding='utf-8'))
old_re = re.compile(r"^\`\[\d+\]^\`")

missed = []
for c in d['claims']:
    for it in c['ranked']:
        reasons = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        old = len(old_re.findall(reasons))
        new = _count_citations(reasons)
        if new > old:
            missed.append({
                'claim': c['id'][:20],
                'title': (it.get('title') or '')[:44],
                'verdict': it.get('audit_verdict'),
                'old': old, 'new': new,
            })

print(f"旧正则漏检：{len(missed)} 条")
for m in missed:
    print(f"  [{m['verdict']}] {m['claim']} {m['title']}  旧={m['old']} 新={m['new']}")

print("\n=== 汇总影响 ===")
from collections import Counter
c = Counter(m['claim'] for m in missed)
for k, v in c.items():
    print(f"  {k}: {v} 条（这些判定本应标污染并排除出方向计票）")
