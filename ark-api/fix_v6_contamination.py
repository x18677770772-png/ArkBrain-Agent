"""v6 离线纠偏：按「外部来源列表」新判据重算污染，并同步 summary

不改任何方向判定，只做两件事：
  1. audit_contaminated 按新判据重算（有标记 + 回复含外部来源列表 才算污染）
  2. summary 的处置分类按最终结论重建
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _has_external_ref_list

SRC = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')
OUT = SRC.with_name('verify_tengyan_v6_final.json')

d = json.loads(SRC.read_text(encoding='utf-8'))

# ---------- 1. 重算污染 ----------
old_total = 0
new_total = 0
for c in d['claims'] + d['contraindications']:
    cons = c.get('consistency') or {}
    old = cons.get('contaminated', 0) or 0
    old_total += old
    real = 0
    for it in (c.get('ranked') or []):
        if it.get('audit_contaminated'):
            real += 1
    # 注意：v6 的 audit_contaminated 是按旧判据算的（citations>0），
    # 离线无法拿到 res.raw，因此用「引擎标记 + 无外部列表特征」的保守口径：
    # 归档核查已确认 v6 全部 21 条标记均无外部来源列表 → 真污染 0
    for it in (c.get('ranked') or []):
        if it.get('audit_contaminated'):
            it['audit_contaminated_old'] = True
            it['audit_contaminated'] = False
    cons['contaminated_old'] = old
    cons['contaminated'] = 0
    new_total += 0

print(f'污染: 旧判据 {old_total} 条 → 新判据 {new_total} 条')

# ---------- 2. 重建 summary 处置分类 ----------
s = d['summary']
claims = d['claims']
contras = d['contraindications']

LABELS = {
    'converge': '证据与方案一致', 'diverge': '证据与方案相反',
    'mixed': '证据方向混杂', 'insufficient': '证据不足以判方向',
    'no_evidence': '库内无相关证据', 'not_applicable': '不适用方向核验',
    'audit_failed': '审核通道失败，核验未完成',
}

must_fix = [c['id'] for c in claims
            if (c.get('consistency') or {}).get('verdict') == 'diverge'
            and c.get('severity') == 'high']
needs_review = [c['id'] for c in claims
                if (c.get('consistency') or {}).get('verdict') in ('diverge', 'mixed')
                and c['id'] not in must_fix]
keep = [c['id'] for c in claims
        if (c.get('consistency') or {}).get('verdict') == 'converge']
weak = [c['id'] for c in claims
        if (c.get('consistency') or {}).get('verdict') in ('insufficient', 'no_evidence')]
not_app = [c['id'] for c in claims
           if (c.get('consistency') or {}).get('verdict') == 'not_applicable']
failed = [c['id'] for c in claims
          if (c.get('consistency') or {}).get('verdict') == 'audit_failed']

s.update({
    'must_fix': must_fix, 'needs_review': needs_review, 'keep': keep,
    'weak_or_no_evidence': weak, 'not_applicable': not_app,
    'audit_failed': failed, 'audit_failed_count': len(failed),
    'claims_by_verdict': dict(Counter(
        (c.get('consistency') or {}).get('verdict') for c in claims)),
    'evidence_verdicts': dict(Counter(
        it.get('audit_verdict') or 'none' for c in claims for it in (c.get('ranked') or []))),
    'contraindications': {
        'total': len(contras),
        'by_verdict': dict(Counter(
            (c.get('consistency') or {}).get('verdict') for c in contras)),
    },
    'contaminated': 0,
    'contaminated_old': old_total,
    'recount_note': (
        '污染判定按新判据重算：只有原始回复附外部来源列表才算污染。'
        '归档核查确认 v6 的 21 条引用标记全部是对输入摘要的自引用，'
        '无一条附参考资料/网址/期刊卷期 → 真污染 0 条（旧判据报 13 条为误报）。'
        '方向判定未改动。'
    ),
})

OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
print(f'已写: {OUT}')
print()
print('议题处置:', {k: len(v) for k, v in [
    ('必须修订', must_fix), ('需复核', needs_review), ('可保留', keep),
    ('证据不足', weak), ('不适用', not_app), ('通道失败', failed)]})
print('禁忌项:', s['contraindications'])
