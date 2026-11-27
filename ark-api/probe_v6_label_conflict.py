"""核对「标签 support 但理由含反向信号」—— 是真冲突还是词表误伤

旧 _NEG 词表里的「未涉及」「不能说明」这类词，出现在 support 理由里其实很常见：
  「文献虽未直接研究X，但其结论支持Y」—— 这里的「未涉及 X」是限定说明，不是推翻结论。
真正的冲突是：判了 support，理由却在说这篇文献**不能支撑**这条判断。
"""
import json
import re
from pathlib import Path

V6 = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')
d = json.loads(V6.read_text(encoding='utf-8'))

#: 真正的「推翻性」措辞（比「未涉及」重得多）
STRONG_NEG = [
    '不支撑', '不支持该', '无法支撑', '不能支撑', '恰恰相反', '结论相反',
    '与方案相反', '方向相反', '反而证明', '否定了', '与该判断矛盾',
]
#: 「限定说明」措辞 —— 出现在 support 里是正常的
LIMITER = ['虽未', '未直接', '未涉及', '不能说明', '仅说明', '不足以', '并未涉及', '不涉及']

print('=' * 78)
print('逐条核对：support 标签 vs 理由语气')
print('=' * 78)

n_strong = n_limiter = 0
for c in d['claims']:
    for it in (c.get('ranked') or []):
        if it.get('audit_verdict') != 'support':
            continue
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        strong = [w for w in STRONG_NEG if w in blob]
        lim = [w for w in LIMITER if w in blob]
        if strong:
            n_strong += 1
            print(f"\n❌ 真冲突 {c['id']} 《{(it.get('title') or '')[:48]}》")
            print(f"   推翻性措辞: {strong}")
            print(f"   理由: {blob[:240]}")
        elif lim:
            n_limiter += 1

print()
print(f'真冲突 {n_strong} 条 | 仅限定说明（判 support 合理）{n_limiter} 条')
print()
print('说明：原报「11 条冲突」用的是宽松词表，把「虽未直接研究…但结论支持」也算成反向信号。')
