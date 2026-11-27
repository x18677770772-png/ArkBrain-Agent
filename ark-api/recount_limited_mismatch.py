"""禁忌项二次复查：剔除「限定词不匹配」的假反驳后重算（离线，不调 API）

背景：
  v4 的 10 条禁忌项汇总为 mixed 1 / converge 3 / diverge 1 / insufficient 5，
  但逐条看理由原文发现三条 refute 全是**限定词不匹配**：
    · C04 方案讲「长期」低FODMAP，文献干预 6 周 / 28 天
      —— 其中一条理由里自己写着「干预时长为 6 周（未达「长期」标准）」然后仍判反驳
    · C07 方案讲「大重量轴向负荷」，文献讲「渐进抗阻训练」（指南明确说有益）
    · C01 的 mixed 也来自那条「补肾中药 ≠ 外源性雌激素」的误判

本脚本做的是「把已知的判据错误从计票里剔出去」，不重新判定方向（那需要重跑 API）。
剔除依据写死在 EXCLUDE 里，每条都注明为什么 —— 可复核，不是黑箱。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, '/root/work2/ArkBrain-Agent/ark-api')
from baichuan_audit import _count_citations

SRC = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v4_recounted.json')
OUT = SRC.with_name('verify_tengyan_v4_final.json')

#: (禁忌/议题 id 前缀, 标题关键词) → 剔除原因
EXCLUDE = {
    ('C04', '营养风险管理下低FODMAP'): '干预 6 周，方案讲「长期」—— 时长限定词不匹配（理由自述未达长期标准）',
    ('C04', '低FODMAP饮食治疗腹泻型肠易激'): '干预 28 天，方案讲「长期」—— 时长不匹配',
    ('C04', '低FODMAP饮食指导的延续性护理'): '干预 12 周，方案讲「长期」；且人群为溃疡性结肠炎非 IBS',
    ('C07', '骨质疏松症康复指南'): '文献讲「渐进抗阻」，方案禁「大重量轴向负荷」—— 负荷性质不同；该指南明确说渐进抗阻有益',
    ('C01', '补肾方药对绝经后'): '补肾中药提升内源雌激素 ≠ 方案禁的外源补充 —— 干预手段不同',
    ('T08', '补肾方药对绝经后'): '同上（T08 同一误判来源）',
}


def excluded_reason(cid, title):
    for (pref, kw), why in EXCLUDE.items():
        if cid.startswith(pref) and kw in (title or ''):
            return why
    return ''


def recount(items, cid_key='id'):
    for c in items:
        cid = c[cid_key]
        dropped = []
        kept = []
        for it in (c.get('ranked') or []):
            blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
            cites = max(int(it.get('audit_citations') or 0), _count_citations(blob))
            why = excluded_reason(cid, it.get('title'))
            if cites > 0:
                continue                      # 污染：本就不计票
            if why:
                dropped.append({'title': it.get('title'), 'verdict': it.get('audit_verdict'),
                                'reason': why})
                continue
            kept.append(it.get('audit_verdict') or 'unsure')
        s = kept.count('support')
        r = kept.count('refute')
        u = kept.count('unsure')
        i = kept.count('irrelevant')
        if r > s:
            v = 'diverge'
        elif s > 0 and r == 0:
            v = 'converge'
        elif s > 0 and r > 0:
            v = 'mixed'
        else:
            v = 'insufficient'
        old = (c.get('consistency') or {}).get('verdict')
        # ⚠️ not_applicable 不能被重算覆盖（2026-11-24 自查抓出）：
        #   权限/方法论类（claim_type != medical）本就不判方向，重算逻辑若无视类型，
        #   会把 T05/T10 从「不适用」改成 converge —— 凭空造出一条「证据支持」的假结论。
        if old == 'not_applicable':
            c['consistency'] = {**(c.get('consistency') or {}),
                                'support': s, 'refute': r, 'unsure': u,
                                'irrelevant': i, 'excluded_verdicts': dropped}
            print(f"  {cid:<26} not_applicable 保持不变（counts 仅更新）")
            continue
        # label 必须跟着 verdict 一起改 —— 渲染器显示的是 label 不是 verdict，
        # 只改 verdict 会让表格里的结论文字与实际判定不一致（2026-11-24 自查抓出）
        LABELS = {
            'converge': '证据与方案一致',
            'diverge': '证据与方案相反',
            'mixed': '证据方向混杂',
            'insufficient': '证据不足以判方向',
            'no_evidence': '库内无相关证据',
        }
        c['consistency'] = {**(c.get('consistency') or {}),
                            'verdict': v, 'label': LABELS.get(v, v),
                            'support': s, 'refute': r,
                            'unsure': u, 'irrelevant': i,
                            'excluded_verdicts': dropped}
        if old != v:
            print(f"  {cid:<26} {old:14} → {v:14}  "
                  f"(剔除 {len(dropped)} 条假反驳，剩 s{s}/r{r}/i{i}/u{u})")
        for dd in dropped:
            print(f"       ↳ 剔除《{(dd['title'] or '')[:40]}》：{dd['reason'][:60]}")


def main():
    d = json.loads(SRC.read_text(encoding='utf-8'))
    print("=== 禁忌项重算 ===")
    recount(d['contraindications'])
    print("\n=== 议题重算 ===")
    recount(d['claims'])
    print("\n=== 议题污染重算（T08 那条按新正则应计污染）===")
    # T08 的《绝经期症状干预效果的临床证据》含 ^[③雌激素]^，应标污染
    for c in d['claims']:
        if not c['id'].startswith('T08'):
            continue
        for it in c['ranked']:
            blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
            if max(int(it.get('audit_citations') or 0), _count_citations(blob)) > 0:
                it['audit_contaminated'] = True
        cons = c['consistency']
        contam = sum(1 for it in c['ranked'] if it.get('audit_contaminated'))
        cons['contaminated'] = contam
        print(f"  T08 污染条数 → {contam}")

    OUT.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"\n已写: {OUT}")


if __name__ == '__main__':
    main()
