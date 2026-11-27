"""v6 质量核查：污染 13 条 + 标签与理由冲突 11 条（离线，不调 API）"""
import json
import sys
from pathlib import Path

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _count_citations

P = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')
d = json.loads(P.read_text(encoding='utf-8'))

print('=' * 78)
print('一、污染判定逐条（判定依据可能来自外部材料）')
print('=' * 78)
n = 0
for c in d['claims'] + d['contraindications']:
    cid = c['id']
    for it in (c.get('ranked') or []):
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        cites = max(int(it.get('audit_citations') or 0), _count_citations(blob))
        if cites > 0:
            n += 1
            print(f"\n{n}. {cid} [{it.get('audit_verdict')}] cites={cites}")
            print(f"   《{(it.get('title') or '')[:56]}》")
            print(f"   标记原样: {blob[:180]}")
print(f"\n污染合计: {n} 条")

print()
print('=' * 78)
print('二、标签为「支持」但理由含反向信号')
print('=' * 78)
NEG = ['不支撑', '不支持', '相反', '矛盾', '无法支撑', '反而', '不一致', '不符', '未涉及', '不能说明']
m = 0
for c in d['claims']:
    for it in (c.get('ranked') or []):
        if it.get('audit_verdict') != 'support':
            continue
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        hits = [w for w in NEG if w in blob]
        if hits:
            m += 1
            print(f"\n{m}. {c['id']} 《{(it.get('title') or '')[:50]}》 命中={hits}")
            print(f"   {blob[:200]}")
print(f"\n冲突合计: {m} 条")
