import json
from pathlib import Path

d = json.loads(Path('/root/work2/ArkBrain-Agent/ark-api/plan_chain_out/verify_tengyan_v6_final.json')
               .read_text(encoding='utf-8'))
for c in d['claims']:
    if not c['id'].startswith('T08'):
        continue
    for it in (c.get('ranked') or []):
        if it.get('audit_verdict') == 'refute':
            print('标题:', it.get('title'))
            print('判定:', it.get('audit_verdict'), '| 污染:', it.get('audit_contaminated'))
            print('缓存:', it.get('audit_cached'))
            print()
            for r in (it.get('audit_reasons') or []):
                print(f'--- 理由段 ---\n{r}\n')
