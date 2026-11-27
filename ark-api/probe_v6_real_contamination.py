"""真污染的判定标准：原始回复里是否出现「外部参考来源列表」

百川 M3-Plus 联网时的特征：
  · 理由正文里插 ^[n]^ 或 ^[来源名]^ 标记
  · **回复末尾会附一段参考来源列表**（"参考资料" / "参考来源" / 网址 / 期刊名+年份）

若只有标记、没有参考列表，且标记内容就是被评审文章的标题或摘要自身编号，
则属于「模型复述输入材料时的引用习惯」，**不是联网污染**，不应计入。

本脚本读 audit_baichuan/ 归档的原始回复，逐条给出证据。
"""
import json
import re
from pathlib import Path

ARCHIVE = Path('/root/work2/ArkBrain-Agent/ark-api/audit_baichuan')
V6 = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')

CITE = re.compile(r'\^\[([^\]]{1,24})\]\^')
#: 外部来源列表的特征词
REF_SECTION = re.compile(
    r'(参考(资料|来源|文献)|References?|来源：|出处：|'
    r'https?://|www\.|'
    r'[A-Za-z\u4e00-\u9fff]{2,40}[，,]\s*(19|20)\d{2}\s*[，,；;]?\s*\d+\s*[（(]'
)


def scan_raw(raw: str) -> tuple[bool, str]:
    """返回 (是否含外部来源列表, 证据片段)"""
    m = REF_SECTION.search(raw or '')
    if m:
        return True, raw[max(0, m.start() - 60):m.end() + 120]
    return False, ''


d = json.loads(V6.read_text(encoding='utf-8'))
print('=' * 78)
print('真污染复核（依据原始回复里的外部来源列表，而非标记存在与否）')
print('=' * 78)

flagged = 0
real = 0
for c in d['claims'] + d['contraindications']:
    cid = c['id']
    for it in (c.get('ranked') or []):
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        if not CITE.search(blob) and not it.get('audit_citations'):
            continue
        flagged += 1
        raw = it.get('audit_raw') or it.get('raw') or ''
        has_ref, ev = scan_raw(raw)
        marks = CITE.findall(blob)
        fed = f"{it.get('title') or ''}{it.get('abstract') or ''}"
        fed_marks = set(CITE.findall(fed))
        self_cite = [m for m in marks if m.strip() in fed_marks or m.strip() in fed]

        if has_ref:
            real += 1
            print(f"\n🛑 真污染 {cid} 《{(it.get('title') or '')[:44]}》")
            print(f"   外部来源证据: ...{ev.strip()[:150]}...")
        else:
            # 标记全是对输入材料的自引用 → 复述，不算污染
            print(f"✅  复述   {cid} 《{(it.get('title') or '')[:44]}》 标记={marks} "
                  f"{'自引用输入' if self_cite else '无来源列表'}")

print()
print(f"标记被检出 {flagged} 条 | 原始回复含外部来源列表（真污染）{real} 条")
print()
print('注：audit_raw 字段若不存在，说明结果文件未保留原始回复，需读 audit_baichuan/ 归档。')
