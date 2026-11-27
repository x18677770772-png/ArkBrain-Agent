"""真污染复核：直接读 audit_baichuan/ 归档的原始回复，找外部来源列表"""
import json
import re
from pathlib import Path

ARCHIVE = Path('/root/work2/ArkBrain-Agent/ark-api/audit_baichuan')
V6 = Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6.json')

CITE = re.compile(r'\^\[([^\]]{1,24})\]\^')

#: 外部来源列表特征（分开写，避免正则过复杂）
REF_WORDS = ['参考资料', '参考来源', '参考文献', 'References', '参考文件',
             '来源：', '出处：', 'http://', 'https://', 'www.']


def has_ref_list(raw: str) -> tuple[bool, str]:
    for w in REF_WORDS:
        i = raw.find(w)
        if i >= 0:
            return True, raw[max(0, i - 40):i + 140]
    return False, ''


d = json.loads(V6.read_text(encoding='utf-8'))
print('=' * 78)
print('真污染复核（依据归档原始回复里的外部来源列表）')
print('=' * 78)
print()

# 找归档文件：按 doc_id 前缀匹配
arch_files = list(ARCHIVE.glob('relevance_direction_*.json'))
print(f'归档文件 {len(arch_files)} 个')

flagged = real = 0
seen = set()
for c in d['claims'] + d['contraindications']:
    cid = c['id']
    for it in (c.get('ranked') or []):
        blob = " ".join(str(r) for r in (it.get('audit_reasons') or []))
        if not CITE.search(blob) and not it.get('audit_citations'):
            continue
        flagged += 1
        # 通过缓存文件反查原始回复：文件名含 doc_id 与 question 前24字
        q = (c.get('question') or c.get('claim') or '')[:24]
        doc = str(it.get('doc_id') or '')
        cands = [p for p in arch_files if doc and doc[:20] in p.name]
        raw = ''
        for p in cands[:2]:
            try:
                dd = json.loads(p.read_text(encoding='utf-8'))
                if q[:10] and q[:10] not in p.name:
                    continue
                raw = dd.get('raw') or ''
                if raw:
                    break
            except Exception:
                pass
        ok, ev = has_ref_list(raw)
        marks = CITE.findall(blob)
        key = (cid, (it.get('title') or '')[:20])
        if key in seen:
            continue
        seen.add(key)
        if ok:
            real += 1
            print(f'🛑 真污染 {cid} 《{(it.get("title") or "")[:42]}》')
            print(f'   证据: ...{ev.strip()[:130]}...')
        else:
            print(f'✅ 复述   {cid} 《{(it.get("title") or "")[:42]}》 标记={marks}')

print()
print(f'检出标记 {flagged} 条 | 归档中确认含外部来源列表（真污染）{real} 条')
