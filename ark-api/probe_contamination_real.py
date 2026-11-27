"""精确统计「真漏检」：引擎当时判为无污染，但新正则能扫出引用标记的条目。

关键区分（上一版 probe_contamination_miss.py 搞错了）：
  · 引擎的 audit_citations 是基于**完整回复**用旧正则数的
  · audit_reasons 是**理由文本**（可能截断）
  所以「理由文本旧正则=0、新正则>0」不等于「引擎漏检」——
  完整回复里可能是数字型 `^[1]^`，引擎已经数到了。

真漏检的定义：audit_contaminated=False（引擎认为没污染）
              但 max(audit_citations, 新正则扫理由) > 0
"""
import json
import sys

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _count_citations

d = json.load(open('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4.json',
                  encoding='utf-8'))

real_miss = []
for c in d['claims']:
    for it in c['ranked']:
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        old_cites = int(it.get('audit_citations') or 0)
        new_cites = _count_citations(blob)
        if not it.get('audit_contaminated') and max(old_cites, new_cites) > 0:
            real_miss.append({
                'claim': c['id'][:24],
                'title': (it.get('title') or '')[:46],
                'verdict': it.get('audit_verdict'),
                'old_cites': old_cites,
                'new_cites': new_cites,
            })

print(f"真漏检（引擎判无污染但实际有引用）：{len(real_miss)} 条")
for m in real_miss:
    print(f"  [{m['verdict']}] {m['claim']}")
    print(f"      《{m['title']}》  旧={m['old_cites']} 新={m['new_cites']}")

n_flagged = sum(1 for c in d['claims'] for it in c['ranked'] if it.get('audit_contaminated'))
print(f"\n引擎已正确标污染的：{n_flagged} 条")
