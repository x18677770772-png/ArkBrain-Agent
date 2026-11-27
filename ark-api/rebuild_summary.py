"""按最终结论重建 summary 的处置分类（只重排既有结论，不改判定）"""
import json
from collections import Counter
from pathlib import Path

P = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4_final.json')
d = json.loads(P.read_text(encoding='utf-8'))
s = d['summary']

claims = d['claims']
contras = d['contraindications']

must_fix = [c['id'] for c in claims
            if ((c.get('consistency') or {}).get('verdict') == 'diverge'
                and c.get('severity') == 'high')]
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
    'must_fix': must_fix,
    'needs_review': needs_review,
    'keep': keep,
    'weak_or_no_evidence': weak,
    'not_applicable': not_app,
    'audit_failed': failed,
    'audit_failed_count': len(failed),
    'claims_by_verdict': dict(Counter((c.get('consistency') or {}).get('verdict') for c in claims)),
    'evidence_verdicts': dict(Counter(
        it.get('audit_verdict') or 'none' for c in claims for it in (c.get('ranked') or []))),
    'contraindications': {
        'total': len(contras),
        'by_verdict': dict(Counter((c.get('consistency') or {}).get('verdict') for c in contras)),
    },
})
s['recount_note'] = (
    "本文件在 verify_tengyan_v4.json 基础上做了两处纯离线纠偏，未重新调用审核模型："
    "①用新版引用检测（支持 ^[③标签]^ 圈码形态）重算污染判定并排除出计票；"
    "②剔除已认定为判据错误的假反驳（限定词不匹配/干预手段不同），"
    "每条剔除都记录在 consistency.excluded_verdicts 里可复核。"
)
P.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')

print("议题处置:", {k: len(v) for k, v in [
    ('必须修订', must_fix), ('需复核', needs_review), ('可保留', keep),
    ('证据不足', weak), ('不适用', not_app), ('通道失败', failed)]})
print("禁忌项:", s['contraindications'])
