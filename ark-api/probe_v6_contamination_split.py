"""区分「引用外部材料」与「引用输入摘要里的编号」——污染误报核查

判据：
  · 标记内容出现在送入模型的 title/abstract 里 → 是引用输入材料，**不算污染**
  · 标记内容不在输入里、且是实质性外部指称（如「③雌激素」「指南」「ref-1」）→ 真污染
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')

P = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')
d = json.loads(P.read_text(encoding='utf-8'))

CITE = re.compile(r'\^\[([^\]]{1,20})\]\^')


def classify(item):
    """返回 (真污染?, 说明)"""
    blob = " ".join(str(r) for r in (item.get('audit_reasons') or []))
    marks = CITE.findall(blob)
    if not marks:
        marks_in = int(item.get('audit_citations') or 0)
        if marks_in == 0:
            return False, '无标记'
        return True, f'引擎报 {marks_in} 次但理由文本无标记（回复体里有，判定依据不明）'

    fed = f"{item.get('title') or ''}\n{item.get('abstract') or ''}"
    fed_marks = set(CITE.findall(fed))
    external = []
    internal = []
    for m in marks:
        m = m.strip()
        if m in fed_marks or m in ('摘要', '文献摘要', '材料', '输入材料'):
            internal.append(m)
        elif re.fullmatch(r'\d+', m):
            # 纯数字：若输入摘要里也有数字型标记，视为引用输入编号
            if any(re.fullmatch(r'\d+', x.strip()) for x in fed_marks):
                internal.append(m)
            else:
                external.append(m)
        else:
            external.append(m)
    if external:
        return True, f'外部指称 {external}（输入摘要里没有）'
    return False, f'引用输入材料自身编号 {internal}'


print('=' * 78)
print('污染复核：真污染 vs 误报')
print('=' * 78)
real = 0
false_pos = 0
for c in d['claims'] + d['contraindications']:
    for it in (c.get('ranked') or []):
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        cites = max(int(it.get('audit_citations') or 0), len(CITE.findall(blob)))
        if cites == 0:
            continue
        is_real, why = classify(it)
        tag = '🛑 真污染' if is_real else '✅ 误报'
        if is_real:
            real += 1
        else:
            false_pos += 1
        print(f"\n{tag} | {c['id']} [{it.get('audit_verdict')}]")
        print(f"   《{(it.get('title') or '')[:50]}》")
        print(f"   {why}")
        if is_real:
            print(f"   理由: {blob[:150]}")

print()
print(f"真污染 {real} 条 | 误报 {false_pos} 条（原报 13 条）")
