"""用新版引用检测重算 v4 的一致性（离线纠偏，不调百川）

为什么只能离线重算：
  两个账号当前都不可用（新账号限流、旧账号欠费），无法重跑审核。
  但污染检测是**纯本地的正则判断** —— 用新正则扫描已存的理由文本，
  就能纠正「旧正则漏检」这一层错误，不需要重新调用 API。
  这修正的是 v4 数据里的**判定归票**，不是重新判定方向（后者需要重跑）。

口径：citations>0 的判定不计入方向计票（与引擎 _judge_consistency 一致）。
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _count_citations

SRC = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4.json')
OUT = SRC.with_name('verify_tengyan_v4_recounted.json')

NEG = ("而非", "相反", "不支持", "与方案相反", "优于单纯", "并非", "不宜延后")


def judge(ranked, claim_type="medical"):
    tally = Counter()
    contaminated_ids = []
    for it in ranked:
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        # 两个来源取并集：引擎当时数出的 audit_citations（基于完整回复）
        # 与现在用新正则扫理由文本（理由可能被截断，所以要取 max 而不是替换）。
        cites = max(int(it.get('audit_citations') or 0), _count_citations(blob))
        if cites > 0:
            contaminated_ids.append(it.get('doc_id') or (it.get('title') or '')[:20])
            continue
        if it.get('audit_verdict') == 'error':
            tally['error'] += 1
            continue
        tally[it.get('audit_verdict') or 'unsure'] += 1

    s, r, i, u = tally['support'], tally['refute'], tally['irrelevant'], tally['unsure']
    if r > s:
        v = 'diverge'
    elif s > 0 and r == 0:
        v = 'converge'
    elif s > 0 and r > 0:
        v = 'mixed'
    else:
        v = 'insufficient'
    return {'verdict': v, 'support': s, 'refute': r, 'irrelevant': i,
            'unsure': u, 'contaminated': len(contaminated_ids),
            'contaminated_ids': contaminated_ids}


def main():
    d = json.loads(SRC.read_text(encoding='utf-8'))
    changes = []
    for c in d['claims']:
        ctype = c.get('claim_type', 'medical')
        if ctype != 'medical':
            continue
        old = c['consistency']
        new = judge(c['ranked'], ctype)
        if (old.get('verdict'), old.get('support'), old.get('refute')) != \
           (new['verdict'], new['support'], new['refute']):
            changes.append({
                'id': c['id'], 'old': old.get('verdict'), 'new': new['verdict'],
                'old_tally': f"s{old.get('support')}/r{old.get('refute')}",
                'new_tally': f"s{new['support']}/r{new['refute']}",
                'newly_contaminated': new['contaminated'] - (old.get('contaminated') or 0),
            })
        c['consistency'] = {**old, **new}

    print(f"重算完成，{len(changes)} 条结论变化：")
    for ch in changes:
        print(f"  {ch['id'][:26]:28} {ch['old']:14} → {ch['new']:14} "
              f"({ch['old_tally']} → {ch['new_tally']}, 新增污染 {ch['newly_contaminated']})")

    total_contam = sum(c['consistency']['contaminated'] for c in d['claims'])
    print(f"\n污染判定合计：旧 {d['summary'].get('contaminated_judgments')} → 新 {total_contam}")

    d['summary']['contaminated_judgments_recounted'] = total_contam
    d['summary']['recount_note'] = (
        "本文件与 verify_tengyan_v4.json 的差异仅在于：用新版引用检测"
        "（支持 ^[③标签]^ 圈码形态）重新统计污染判定并重算方向计票。"
        "未重新调用审核模型，方向标签本身沿用 v4。"
    )
    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"\n已写: {OUT}")


if __name__ == '__main__':
    main()
