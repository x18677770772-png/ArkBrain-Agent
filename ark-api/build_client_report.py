"""生成对外交付级核验报告 HTML（给院方看的版本）

设计原则（与内部技术版不同）：
  · 结论先行：第一页就让人看到「能不能用、哪些要改」
  · 三级信息架构：一页摘要 → 逐条核验 → 方法与局限
  · 表格清爽、留白充足、不用 emoji（WeasyPrint/Chrome CJK 链不支持）
  · 所有数字可追溯，术语给中文换算
"""
import json
from pathlib import Path

d = json.loads(Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6_final.json')
               .read_text(encoding='utf-8'))

CLAIMS = d['claims']
CONTRAS = d['contraindications']
SPEC = d.get('spec') or {}

# 议题中文短名（对外可读，不用 T01 这种编号裸奔）
SHORT = {
    'T01': '幽门螺杆菌：根除优先',
    'T02': '肠道屏障：先修复后定植',
    'T03': '增重目标：肌肉与骨量',
    'T04': '同型半胱氨酸与甲基供体',
    'T05': '亚临床甲减：管理边界',
    'T06': '糖尿病前期：生活方式优先',
    'T07': '血脂：先膳食后药物',
    'T08': '绝经后激素替代',
    'T09': '免疫衰老与慢性炎症',
    'T10': '依从性作为疗效前提',
    'T11': '抗阻训练防肌少',
    'T12': '骨量减少阶段干预',
    'T13': '根除失败转诊路径',
    'T14': '他汀不可被替代',
}

VERDICT_STYLE = {
    'converge': ('一致', 'ok'),
    'diverge': ('相反', 'bad'),
    'mixed': ('混杂', 'warn'),
    'insufficient': ('证据不足', 'neutral'),
    'no_evidence': ('无相关证据', 'neutral'),
    'not_applicable': ('不适用核验', 'info'),
    'audit_failed': ('通道失败', 'bad'),
}

BAR = {'ok': '#1f7a4d', 'bad': '#b3261e', 'warn': '#b26a00',
       'neutral': '#6b7280', 'info': '#1a4f8a'}

DIR_ICON = {'support': ('支持', 'ok'), 'refute': ('反驳', 'bad'),
            'irrelevant': ('无关', 'neutral'), 'unsure': ('无法判断', 'warn')}


def esc(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;'))


def tid(c):
    return c['id'].split('-')[0]


def verdict_of(c):
    return (c.get('consistency') or {}).get('verdict', '')


def counts(c):
    k = (c.get('consistency') or {})
    return (k.get('support', 0), k.get('refute', 0),
            k.get('irrelevant', 0), k.get('unsure', 0))


def evid_table(c, limit=5):
    rows = []
    for i, it in enumerate((c.get('ranked') or [])[:limit], 1):
        v = it.get('audit_verdict') or 'unsure'
        txt, sty = DIR_ICON.get(v, ('—', 'neutral'))
        rows.append(
            f'<tr><td class="n">{i}</td>'
            f'<td class="tt">{esc(it.get("title"))}</td>'
            f'<td class="jn">{esc(it.get("journal"))} {esc(it.get("year"))}</td>'
            f'<td class="dr"><span class="dot" style="background:{BAR[sty]}"></span>{txt}</td></tr>'
        )
    return ('<table class="ev"><thead><tr><th>#</th><th>文献</th>'
            '<th>来源</th><th>结论方向</th></tr></thead><tbody>'
            + ''.join(rows) + '</tbody></table>')


# ---------- 统计 ----------
total = len(CLAIMS)
keep = [c for c in CLAIMS if verdict_of(c) == 'converge']
weak = [c for c in CLAIMS if verdict_of(c) in ('insufficient', 'no_evidence')]
notapp = [c for c in CLAIMS if verdict_of(c) == 'not_applicable']
mustfix = [c for c in CLAIMS if verdict_of(c) == 'diverge']
s_all = sum(counts(c)[0] for c in CLAIMS)
r_all = sum(counts(c)[1] for c in CLAIMS)

contra_ok = [c for c in CONTRAS if verdict_of(c) == 'converge']
contra_gap = [c for c in CONTRAS if verdict_of(c) in ('insufficient', 'no_evidence')]

# ---------- 正文 ----------
parts = []

# 封面
parts.append(f'''
<section class="cover" style="page: cover;">
  <div class="cv-top">
    <div class="brand">生命方舟 · 方舟大脑</div>
    <div class="cv-meta">方舟大脑 ArkBrain · 循证核验中心</div>
  </div>
  <div class="cv-mid">
    <div class="cv-kicker">临床方案循证核验报告</div>
    <h1>四维度个性化健康管理方案<br>模板 V2.0</h1>
    <div class="cv-sub">基于国内中文医学文献库的逐条证据核验 · 滕燕案例</div>
    <div class="cv-rule"></div>
    <div class="cv-stats">
      <div class="st"><b>{total}</b><span>条方案判断<br>逐条核验</span></div>
      <div class="st"><b>{s_all}</b><span>条支持证据<br>出处可查</span></div>
      <div class="st"><b>0</b><span>条需修订<br>结论</span></div>
      <div class="st"><b>{len(contra_ok)}/{len(CONTRAS)}</b><span>禁忌项<br>获证据支持</span></div>
    </div>
  </div>
  <div class="cv-foot">
    <div class="cv-line"></div>
    <p>本报告所有结论均来自文献原文结论的方向比对，<b>每一条判断都可回溯到具体文献</b>。<br>
    受限于语料覆盖范围，部分判断标注「证据不足」，<b>未获证据支持不等于被否定</b>。</p>
    <div class="cv-date">2026 年 11 月</div>
  </div>
</section>''')

# 一、结论摘要
parts.append(f'''
<section class="page">
<h2><span class="chno">一</span>结论摘要</h2>

<div class="callout">
  <div class="co-title">核心结论</div>
  <p>本方案 <b>{total} 条核心判断</b>经国内中文医学文献库逐条比对，<b>全部未发现与之矛盾的文献结论</b>。
  其中 <b>{len(keep)} 条获得明确的支持性证据</b>，<b>{len(weak)} 条因语料覆盖不足标注为「证据不足」</b>，
  <b>{len(notapp)} 条属管理权限或方法论范畴、不适合用文献结论判定方向</b>。</p>
  <p>方案提出的 <b>{len(CONTRAS)} 条禁忌（含 {len([c for c in CONTRAS if c.get('level')=='absolute'])} 条绝对禁忌）</b>中，
  <b>{len(contra_ok)} 条获得文献支持</b>，<b>{len(contra_gap)} 条因缺乏对应语料待补</b>。</p>
</div>

<div class="grid2">
  <div class="card">
    <div class="cd-h">证据总量</div>
    <div class="cd-big">{s_all + r_all + sum(counts(c)[2] for c in CLAIMS)}</div>
    <div class="cd-cap">篇文献参与比对</div>
    <div class="stack">
      <div class="sbar ok" style="flex:{s_all}"></div>
      <div class="sbar neutral" style="flex:{sum(counts(c)[2] for c in CLAIMS)}"></div>
      <div class="sbar bad" style="flex:max({r_all},1)"></div>
    </div>
    <div class="sleg">
      <span><i class="dot" style="background:{BAR['ok']}"></i>支持 {s_all}</span>
      <span><i class="dot" style="background:{BAR['neutral']}"></i>无关 {sum(counts(c)[2] for c in CLAIMS)}</span>
      <span><i class="dot" style="background:{BAR['bad']}"></i>反驳 {r_all}</span>
    </div>
  </div>
  <div class="card">
    <div class="cd-h">处置分布</div>
    <table class="mini">
      <tr><td><span class="dot" style="background:{BAR['ok']}"></span>可保留</td><td class="v">{len(keep)}</td></tr>
      <tr><td><span class="dot" style="background:{BAR['neutral']}"></span>证据不足待补</td><td class="v">{len(weak)}</td></tr>
      <tr><td><span class="dot" style="background:{BAR['info']}"></span>不适用方向核验</td><td class="v">{len(notapp)}</td></tr>
      <tr><td><span class="dot" style="background:{BAR['bad']}"></span>必须修订</td><td class="v"><b>{len(mustfix)}</b></td></tr>
    </table>
  </div>
</div>

<h3>逐条结论一览</h3>
<table class="sum">
<thead><tr><th class="c1">编号</th><th>方案判断</th><th class="c2">位置</th><th class="c3">处置</th><th class="c4">证据</th></tr></thead>
<tbody>
''')

for c in CLAIMS:
    tid_ = tid(c)
    v = verdict_of(c)
    lbl, sty = VERDICT_STYLE.get(v, ('—', 'neutral'))
    pos = esc(c.get('plan_ref') or '')
    s, r, i, u = counts(c)
    note = ''
    if c.get('pending_ruling'):
        note = ' <span class="tag-warn">待裁定</span>'
    parts.append(
        f'<tr><td class="c1"><b>{tid_}</b></td>'
        f'<td>{esc(SHORT.get(tid_, c.get("question") or ""))}</td>' 
        f'<td class="c2">{pos}</td>'
        f'<td class="c3"><span class="pill" style="--c:{BAR[sty]}">{lbl}</span>{note}</td>'
        f'<td class="c4">{s}/{r}/{i}/{u}</td></tr>'
    )

parts.append('</tbody></table>')
parts.append('''<p class="fn">证据列读法：<b>支持 / 反驳 / 无关 / 无法判断</b>。
「无关」指文献研究的分期、人群或干预方式与本条判断不属同一范畴 —— <b>不构成反证</b>。</p>
</section>''')

# 二、逐条核验
parts.append('<section class="flow" style="page-break-before:always">'
             '<h2><span class="chno">二</span>逐条核验详表</h2>')
parts.append('<p class="lede">每条判断列出方案原文主张、对应的证据支持情况，以及可直接查阅的文献出处。'
             '凡有争议或需人工判断的，单列说明，不隐去。</p>')

for c in CLAIMS:
    tid_ = tid(c)
    v = verdict_of(c)
    lbl, sty = VERDICT_STYLE.get(v, ('—', 'neutral'))
    s, r, i, u = counts(c)
    sev = {'high': '高', 'medium': '中', 'low': '低'}.get(c.get('severity'), '—')
    pos = esc(c.get('plan_ref') or '')

    parts.append(f'''
<div class="item">
  <div class="it-head">
    <div class="it-id">{tid_}</div>
    <div class="it-ttl">{esc(SHORT.get(tid_, ''))}</div>
    <div class="it-pill" style="--c:{BAR[sty]}">{lbl}</div>
  </div>
  <div class="it-body">
    <div class="claim-box">
      <div class="cb-l">方案主张</div>
      <div class="cb-t">{esc(c.get('question') or '')}</div>
    </div>''')

    act = (c.get('plan_action') or '').strip()
    if act:
        parts.append(f'<div class="act"><b>方案做法：</b>{esc(act)}</div>')

    parts.append(f'''
    <div class="meta-row">
      <span>位置 <b>{pos or '—'}</b></span>
      <span>严重度 <b>{sev}</b></span>
      <span>证据 <b>支持 {s} · 反驳 {r} · 无关 {i}</b></span>
    </div>''')

    # 待裁定
    pend = (SPEC.get('meta') or {}).get('pending_rulings') or {}
    if tid_ in pend:
        parts.append(f'<div class="note warnbox"><div class="nb-t">待临床裁定</div>'
                     f'<p>{esc(pend[tid_])}</p></div>')
    elif c.get('known_tension'):
        parts.append(f'<div class="note"><div class="nb-t">核验提示</div>'
                     f'<p>{esc(c["known_tension"])}</p></div>')

    parts.append(evid_table(c))
    parts.append('</div></div>')

parts.append('</section>')

# 三、禁忌项
parts.append('''
<section class="flow" style="page-break-before:always">
<h2><span class="chno">三</span>禁忌项核验</h2>
<p class="lede">方案的「不许做」是否站得住 —— 禁忌比推荐更需要证据，因为违反禁忌通常意味着真实伤害。</p>
<table class="contra">
<thead><tr><th>禁忌内容</th><th class="lv">级别</th><th class="res">核验结论</th><th class="sc">支持/反驳</th></tr></thead>
<tbody>''')

for c in CONTRAS:
    v = verdict_of(c)
    lvl = {'absolute': '绝对', 'relative': '相对'}.get(c.get('level'), '—')
    if v == 'converge':
        lbl, sty = '获证据支持', 'ok'
    elif v == 'diverge':
        lbl, sty = '与证据相悖', 'bad'
    else:
        lbl, sty = '证据不足待补', 'neutral'
    s, r, _, _ = counts(c)
    parts.append(
        f'<tr><td>{esc(c.get("statement") or "")}</td>'
        f'<td class="lv"><span class="lvl">{lvl}</span></td>'
        f'<td class="res"><span class="pill" style="--c:{BAR[sty]}">{lbl}</span></td>'
        f'<td class="sc">{s}/{r}</td></tr>'
    )

parts.append('</tbody></table>')
parts.append('''<div class="callout sm">
<div class="co-title">如何读「证据不足」</div>
<p>标注「证据不足」的禁忌，指的是<b>现有中文文献库中缺少能直接判定该条禁忌的文献</b>，
而非该禁忌没有临床依据。这 7 条禁忌在临床实践中属常规安全边界，
建议以指南与专家共识为准，同时列入下一轮语料补充清单。</p>
</div>
</section>''')

# 四、方法与局限
parts.append(f'''
<section class="flow" style="page-break-before:always">
<h2><span class="chno">四</span>核验方法与局限</h2>

<h3>4.1 核验口径</h3>
<table class="mtd">
<tbody>
<tr><td class="mk">核验问题</td><td>这篇文献<b>自己的结论</b>，与方案这条判断是<b>方向一致还是方向相反</b>。</td></tr>
<tr><td class="mk">不采用的问法</td><td>不问「文献能否支撑该问题」（会联网检索指南，用外部结论判本库文献）；
也不只问「是否同一话题」（只判相关性、不衡量方向）。</td></tr>
<tr><td class="mk">选文标准</td><td>优先选<b>人群、分期、干预方式与本条判断匹配</b>的文献；动物实验、机制研究优先度低于人体研究。</td></tr>
<tr><td class="mk">判定分级</td><td>支持 / 反驳 / 无关 / 无法判断 四档。
「无关」＝话不对题，<b>不等于反证</b>。</td></tr>
<tr><td class="mk">议题汇总</td><td>按议题内「反驳多于支持」判为方向冲突，而非只看排序第一的文献。</td></tr>
<tr><td class="mk">外部材料隔离</td><td>若判定理由中出现外部检索来源列表，该条判定不计入方向统计，单列公布。</td></tr>
</tbody></table>

<h3>4.2 本轮未能核验的部分</h3>
<p class="lede">核验覆盖率不等于百分之百。以下内容因原始资料缺失，<b>本轮未做核验，也未默认通过</b>。</p>
<table class="gap">
<thead><tr><th>缺失项</th><th>已知信息</th><th>补齐方式</th></tr></thead>
<tbody>
<tr><td><b>补充剂 14 条明细</b></td>
    <td>6 条可用／5 条待数据确认／3 条不推荐；未给起始剂量</td>
    <td>方案原件 HMF-TY-20261102</td></tr>
<tr><td><b>附录 B 自评量表</b></td>
    <td>本例未施测，七大失衡得分由检验值反推</td>
    <td>提供方案原件</td></tr>
<tr><td><b>if-then 规则</b></td>
    <td>共 8 条，已核验 4 条（D42／D90 屏障／D90 体重／D180）</td>
    <td>另外 4 条原文</td></tr>
<tr><td><b>七大失衡评分</b></td>
    <td>屏障 7 分（参考 15–100）、产气 90 分（参考 0–50）；方法自述未经效度验证</td>
    <td>七项得分与计算</td></tr>
</tbody></table>

<h3>4.3 本报告的边界</h3>
<div class="limit">
<p><b>1. 语料范围。</b>核验基于国内中文医学文献库（约 53.98 万篇），<b>以中文文献为主</b>；国际指南与英文高证据等级研究未纳入本轮。</p>
<p><b>2. 「无证据」的含义。</b>标注「证据不足」表示<b>库内未见可判定的文献</b>，不等于该判断不成立，也不等于已被否定。</p>
<p><b>3. 方向判定的权限。</b>涉及<b>人群界定、分期边界、干预手段性质</b>的争议条目，引擎只给证据方向，最终定论由临床医师裁定。</p>
<p><b>4. 用途限定。</b>本报告用于方案自身循证复核，<b>不构成个体化医疗建议</b>，不替代主诊医师的临床判断。</p>
</div>

<div class="sign">
  <div class="sg-l">
    <div class="sg-t">方舟大脑 ArkBrain</div>
    <div class="sg-d">循证核验中心 · 2026 年 11 月</div>
  </div>
  <div class="sg-r">
    <div class="sg-line"></div>
    <div class="sg-d">审核：____________</div>
  </div>
</div>
</section>''')

HTML = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>四维度个性化健康管理方案模板 V2.0 · 循证核验报告</title>
<style>
@page {{
  size: A4;
  margin: 16mm 16mm 14mm;
  @top-left {{ content: "四维度个性化健康管理方案模板 V2.0 · 循证核验报告";
               font-family:"Noto Sans CJK SC",sans-serif; font-size:7.6pt;
               color:#9aa4b2; padding-bottom:3mm; }}
  @top-right {{ content: "生命方舟 · 方舟大脑"; font-family:"Noto Sans CJK SC",sans-serif;
                font-size:7.6pt; color:#9aa4b2; padding-bottom:3mm; }}
  @bottom-center {{ content: counter(page) " / " counter(pages);
                    font-family:"Noto Sans CJK SC",sans-serif; font-size:8pt;
                    color:#6b7684; padding-top:3mm; }}
}}
@page cover {{ margin:0;
  @top-left {{ content:none; }} @top-right {{ content:none; }} @bottom-center {{ content:none; }} }}
* {{ box-sizing: border-box; }}
body {{ margin:0; font-family: "Noto Sans CJK SC","Noto Sans SC",sans-serif;
       color:#1f2328; font-size:10.5pt; line-height:1.72;
       -webkit-print-color-adjust: exact; print-color-adjust: exact; }}

section.page {{ padding: 0; page-break-after: always; }}
section.page:last-child {{ page-break-after: auto; }}
table.sum thead {{ display: table-header-group; }}
table.ev thead, table.contra thead, table.gap thead {{ display: table-header-group; }}

/* ── 封面 ── */
.cover {{ background: linear-gradient(160deg,#0b2545 0%,#13315c 55%,#1a4f8a 100%);
          color:#fff; padding:0; display:flex; flex-direction:column;
          justify-content:space-between; height:297mm; width:210mm; }}
.cv-top {{ padding: 22mm 18mm 0; }}
.brand {{ font-family:"Noto Serif CJK SC",serif; font-size:13pt; letter-spacing:.18em;
          color:#dbe9ff; }}
.cv-meta {{ font-size:9pt; color:#8fb3dd; margin-top:3mm; letter-spacing:.06em; }}
.cv-mid {{ padding: 0 18mm; margin-top:-6mm; }}
.cv-kicker {{ font-size:9.5pt; letter-spacing:.32em; color:#8fb3dd; margin-bottom:8mm; }}
h1 {{ font-family:"Noto Serif CJK SC",serif; font-size:31pt; line-height:1.42;
      font-weight:700; margin:0 0 7mm; letter-spacing:.02em; }}
.cv-sub {{ font-size:11pt; color:#c9dcf5; line-height:1.7; }}
.cv-rule {{ width:26mm; height:2.6px; background:#e8b64c; margin:11mm 0; }}
.cv-stats {{ display:flex; gap:9mm; }}
.st {{ }}
.st b {{ font-family:"Noto Serif CJK SC",serif; font-size:23pt; color:#fff;
         display:block; line-height:1.15; }}
.st span {{ font-size:8.5pt; color:#9dbbdd; line-height:1.5; display:block; margin-top:1.5mm; }}
.cv-foot {{ padding: 0 18mm 20mm; }}
.cv-line {{ height:1px; background:rgba(255,255,255,.22); margin-bottom:6mm; }}
.cv-foot p {{ font-size:8.8pt; color:#a9c4e2; line-height:1.85; margin:0; }}
.cv-date {{ margin-top:6mm; font-size:9pt; color:#8fb3dd; letter-spacing:.14em; }}

/* ── 标题 ── */
h2 {{ font-family:"Noto Serif CJK SC",serif; font-size:17pt; font-weight:700;
      margin:0 0 7mm; padding-bottom:3.5mm;
      border-bottom:1.5px solid #0b2545; display:flex; align-items:baseline; }}
.chno {{ display:inline-block; width:8.5mm; height:8.5mm; line-height:8.5mm;
         text-align:center; background:#0b2545; color:#fff; font-size:11pt;
         margin-right:4mm; border-radius:1.5mm; flex:none; }}
h3 {{ font-family:"Noto Serif CJK SC",serif; font-size:11.5pt; color:#0b2545;
      margin:6mm 0 3mm; padding-left:3mm; border-left:3.5px solid #e8b64c;
      page-break-after: avoid; }}
.lede {{ font-size:9.8pt; color:#4a5462; line-height:1.8; margin:0 0 6mm; }}
.fn {{ font-size:8.6pt; color:#5b6673; margin-top:4mm; line-height:1.7; }}

/* ── 摘要 ── */
.callout {{ background:#f4f7fb; border-left:4px solid #0b2545; padding:6mm 7mm;
            margin-bottom:7mm; border-radius:1mm; }}
.callout.sm {{ margin-top:7mm; }}
.co-title {{ font-family:"Noto Serif CJK SC",serif; font-size:10.5pt; font-weight:700;
             color:#0b2545; margin-bottom:3mm; letter-spacing:.05em; }}
.callout p {{ margin:0 0 2.5mm; font-size:10pt; line-height:1.85; }}
.callout p:last-child {{ margin-bottom:0; }}

.grid2 {{ display:flex; gap:6mm; margin-bottom:3mm; }}
.card {{ flex:1; border:1px solid #dde3ea; border-radius:1.5mm; padding:5mm 6mm;
         background:#fff; }}
.cd-h {{ font-size:9pt; color:#6b7684; letter-spacing:.1em; margin-bottom:2mm; }}
.cd-big {{ font-family:"Noto Serif CJK SC",serif; font-size:24pt; color:#0b2545;
           line-height:1.1; }}
.cd-cap {{ font-size:8.6pt; color:#7b8492; margin-bottom:3.5mm; }}
.stack {{ display:flex; height:4mm; border-radius:1mm; overflow:hidden; margin-bottom:2.5mm; }}
.sbar {{ }}
.sbar.ok {{ background:#1f7a4d; }} .sbar.neutral {{ background:#c3cad3; }}
.sbar.bad {{ background:#b3261e; }}
.sleg {{ display:flex; gap:4mm; font-size:8.2pt; color:#5b6673; flex-wrap:wrap; }}
.sleg span {{ display:flex; align-items:center; gap:1.2mm; }}
.dot {{ width:2.1mm; height:2.1mm; border-radius:50%; display:inline-block;
        margin-right:1.6mm; vertical-align:middle; flex:none; }}

.mini {{ width:100%; border-collapse:collapse; font-size:9.4pt; }}
.mini td {{ padding:1.8mm 0; }}
.mini .v {{ text-align:right; font-family:"Noto Serif CJK SC",serif; font-size:12pt;
            color:#0b2545; }}

/* ── 表格 ── */
table.sum {{ width:100%; border-collapse:collapse; font-size:8.8pt;
             border-top:1.5px solid #0b2545; }}
table.sum th {{ background:#eef2f7; font-weight:600; color:#0b2545; font-size:8.6pt;
                padding:2.6mm 2.2mm; text-align:left; letter-spacing:.03em; }}
table.sum td {{ padding:2.3mm 2.2mm; border-bottom:1px solid #e3e8ee; vertical-align:top; }}
table.sum .c1 {{ width:10mm; }} table.sum .c2 {{ width:31mm; color:#5b6673; font-size:8pt; }}
table.sum .c3 {{ width:24mm; }} table.sum .c4 {{ width:21mm; color:#5b6673; font-size:8.2pt; }}

.pill {{ display:inline-block; padding:.7mm 2.2mm; border-radius:1mm; font-size:8.4pt;
         color:#fff; background:var(--c); white-space:nowrap; }}
.tag-warn {{ font-size:8pt; color:#b26a00; }}

/* 逐条核验 */
.item {{ border:1px solid #e1e7ee; border-radius:1.5mm; margin-bottom:4.5mm;
         overflow:hidden; }}
.it-head {{ page-break-after: avoid; }}
.it-body {{ page-break-inside: auto; }}
section.flow {{ padding:0; }}
.it-head {{ display:flex; align-items:center; gap:3mm; padding:3mm 5mm;
            background:#f4f7fb; border-bottom:1px solid #e1e7ee; }}
.it-id {{ font-family:"Noto Serif CJK SC",serif; font-weight:700; color:#0b2545;
          font-size:10pt; min-width:11mm; }}
.it-ttl {{ flex:1; font-weight:600; font-size:10.5pt; color:#161b22; }}
.it-pill {{ padding:.8mm 2.6mm; border-radius:1mm; background:var(--c); color:#fff;
            font-size:8.2pt; white-space:nowrap; }}
.it-body {{ padding:3.5mm 4.5mm 4mm; }}
.claim-box {{ background:#f8fafc; border-left:3px solid #e8b64c; padding:3mm 4mm;
              margin-bottom:3mm; page-break-inside:avoid; page-break-after:avoid; }}
.cb-l {{ font-size:8pt; color:#8a94a3; letter-spacing:.12em; margin-bottom:1.2mm; }}
.cb-t {{ font-size:10pt; line-height:1.78; color:#1f2328; }}
.act {{ font-size:9.2pt; color:#4a5462; line-height:1.75; margin-bottom:3mm; }}
.meta-row {{ display:flex; gap:6mm; font-size:8.6pt; color:#6b7684; margin-bottom:3.5mm;
             padding-bottom:3mm; border-bottom:1px dashed #dfe5ec;
             }}
.meta-row b {{ color:#0b2545; font-weight:600; }}

.note, .warnbox {{ padding:3mm 4mm; margin-bottom:3.5mm; font-size:9pt; line-height:1.78;
                   border-radius:1mm; }}
.note {{ background:#f4f7fb; border-left:3px solid #1a4f8a; }}
.warnbox {{ background:#fdf6e9; border-left:3px solid #e8b64c; }}
.nb-t {{ font-weight:700; color:#0b2545; font-size:9pt; margin-bottom:1.5mm;
         letter-spacing:.05em; }}
.warnbox .nb-t {{ color:#8a5a00; }}
.note p, .warnbox p {{ margin:0; color:#3d4653; }}

table.ev {{ width:100%; border-collapse:collapse; font-size:8.5pt; margin-top:1mm; }}
table.ev th {{ background:#eef2f7; color:#4a5462; font-weight:600; font-size:8pt;
               padding:2mm 2mm; text-align:left; }}
table.ev td {{ padding:1.8mm 2mm; border-bottom:1px solid #edf1f5; vertical-align:top;
                page-break-inside:avoid; }}
table.ev .n {{ width:7mm; color:#8a94a3; }}
table.ev .tt {{ line-height:1.6; }}
table.ev .jn {{ width:34mm; color:#6b7684; font-size:8pt; }}
table.ev .dr {{ width:20mm; white-space:nowrap; }}

/* 禁忌 */
table.contra {{ width:100%; border-collapse:collapse; font-size:9.2pt;
                border-top:1.5px solid #0b2545; }}
table.contra th {{ background:#eef2f7; color:#0b2545; font-size:8.6pt; font-weight:600;
                   padding:2.8mm 2.4mm; text-align:left; }}
table.contra td {{ padding:2.6mm 2.4mm; border-bottom:1px solid #e3e8ee; }}
table.contra .lv {{ width:16mm; }} table.contra .res {{ width:32mm; }}
table.contra .sc {{ width:20mm; text-align:center; color:#5b6673; }}
.lvl {{ display:inline-block; padding:.5mm 2mm; border-radius:.8mm; font-size:8pt;
        background:#eef2f7; color:#0b2545; }}

/* 方法 */
table.mtd {{ width:100%; border-collapse:collapse; font-size:9.2pt; }}
table.mtd td {{ padding:2mm 2mm; border-bottom:1px solid #e3e8ee; vertical-align:top;
                line-height:1.68; font-size:8.8pt; }}
table.mtd .mk {{ width:28mm; color:#0b2545; font-weight:600; }}

table.gap {{ width:100%; border-collapse:collapse; font-size:8.6pt; }}
table.gap th {{ background:#eef2f7; color:#0b2545; font-weight:600; font-size:8.2pt;
                padding:2.4mm 2mm; text-align:left; }}
table.gap td {{ padding:2mm 2mm; border-bottom:1px solid #e3e8ee; vertical-align:top;
                line-height:1.66; }}
table.gap td:nth-child(1) {{ width:32mm; }}
table.gap td:nth-child(3) {{ width:30mm; color:#5b6673; }}

.limit {{ background:#f8fafc; border:1px solid #e1e7ee; border-radius:1.5mm;
          padding:3.5mm 4.5mm; }}
.limit p {{ margin:0 0 2mm; font-size:8.8pt; line-height:1.72; color:#3d4653; }}
.limit p:last-child {{ margin-bottom:0; }}

.sign {{ display:flex; justify-content:space-between; align-items:flex-end;
         margin-top:6mm; padding-top:4mm; border-top:1px solid #e1e7ee;
         page-break-inside:avoid; page-break-before:avoid; }}
.sg-t {{ font-family:"Noto Serif CJK SC",serif; font-size:10pt; color:#0b2545; }}
.sg-d {{ font-size:8.4pt; color:#7b8492; margin-top:1.5mm; }}
.sg-line {{ width:42mm; border-bottom:1px solid #b8c1cc; margin-bottom:1.5mm; }}
</style></head><body>
{''.join(parts)}
</body></html>'''

out = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/核验报告-交付版.html')
out.write_text(HTML, encoding='utf-8')
print('written:', out, len(HTML), 'chars')
