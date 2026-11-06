# evidence_documents R-fix 独立复验

**结论：【继续返工（附必改清单）】。**

F1、F2、F3、F5 已通过；F4 的主要修订已落地，但旧错误论证与错误实测声明仍留在正文，不能判定 F1–F5 全部修复。剩余返工限于文档，不要求重写业务代码或扩建评测系统。

- 复验日期：2026-11-07（Asia/Beijing）。目标提交：`b47326cfe87e7d335ce8a9be4a9d2fcdc0c08610`。
- 实际基线：worktree HEAD 与 main 均为 `4224cc528300d44b4be540c598c7181da6934b94`，包含目标提交。
- `git diff b47326c HEAD -- ark-api migrations .ai/DESIGN-evidence-documents.md` 无输出，本轮验证的相关实现即 R-fix 实现。
- 已读上轮 REVIEW、ARCHITECTURE、DECISIONS 和本轮五份必读文件。主复核执行 DB/入口/测试，两个独立 reviewer 分别复核 F3/F4 与 F5/入口静态接线，已收齐意见。
- 不修改业务代码、不部署、不导入语料。全部新造测试行是假数据；独立复现及 evidence 测试使用独占 schema 并清理。指定 test_slice 会重置切片开发数据，运行前已将开发库备份至 `/tmp/evidence-fix-verify/pre-verify.dump`（受限权限，不含于交付文件）。

## 1. 逐项裁决

| 项目 | 结果 | 本轮证据 |
|---|---|---|
| F1 文献版本唯一性 | **PASS** | v1 superseded 与 v2 active 同 PMID 成功并存；带 `pmid:` 前缀的第三条 active 被 `UniqueViolationError` / `evidence_documents_doi_pmid_active_uidx` 拒绝；v1 按 UUID 定位仍为 superseded。public 实库部分唯一索引也确含 literature / 非空 / active 谓词。 |
| F2 撤稿传播及统一入口 | **PASS** | 实际 import 并 await `eligible_evidence` / `retract_literature`；`doi_pmid='10.9999/x'`、`cited_by=['doi:10.9999/x']` 撤稿前 1、后 0；PMID 同样 1→0；DOI/PMID 别名也排除；未受影响对照仍 1。UPDATE 每次只返回 1 条 literature，派生行 active 且 retracted_at=NULL。另实际调用无 conn 默认 pool 分支，假 key 返回 []。 |
| F3 收敛及回放契约 | **PASS** | DESIGN:191–249 明确 answer_citations 预留、evidence_id 不可变绑定、逐字片段、快照、解析状态；撤回 active/latest 单行承诺；分级使用规则名@版本＋payload/checksum 快照。格式 CHECK 和冻结触发器已落地，测试验证拒绝无版本规则及修改 payload。规则实现/导入器/完整历史评测并非本轮已实现能力。 |
| F4 设计表述更正 | **FAIL（未完全修复）** | 可证伪条件、分区迁移代价、12 索引、15 项 evidence 测试与“其余有效 SQL 逻辑一致”均已修订；但正文仍保留本轮应撤回的错误论证，结构实测表也漏掉 checksum CHECK。详见 §4。 |
| F5 测试隔离与回归 | **PASS** | schema 为 `pytest_ev_<uuid4.hex[:12]>`；连接 search_path 仅该 schema；bootstrap/teardown 同域。Unique/Check 负向用例断言具体类型及约束名，F1/F2 回归实际调用门面。两进程并行跑该文件分别 15 passed，无相互删除或唯一性冲突。冻结触发器额外测试断言 RaiseError＋消息；该触发器无命名约束字段，不能宣称它也断言约束名。 |

## 2. 命令与关键输出

### 2.1 main 指定集成测试

在 `/root/work2/ArkBrain-Agent` 的 main 工作目录运行，非仅在隔离 worktree 上引用旧测试结果：

```bash
cd /root/work2/ArkBrain-Agent/ark-api
env -i HOME=/root PATH=/usr/bin:/bin /usr/bin/python3 -m pytest test_slice.py test_evidence.py -q
```

```text
................                                                         [100%]
16 passed in 10.05s
```

16 为 1 个 slice suite ＋ 15 个 evidence tests，不能把它写成 16 个 evidence tests。

```bash
cd /root/work2/ArkBrain-Agent/ark-gateway
env -i HOME=/root PATH=/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q
```

```text
..................................                                       [100%]
34 passed in 10.16s
```

两个命令 exit 0。登录 shell 启动时有缺失旧 OpenClaw completion 文件的提示，pytest 本体均成功，不影响上述断言。

### 2.2 独立 F1/F2 SQL 与 Python 门面复现、0003 单独连跑

在本 worktree 根目录：

```bash
/usr/bin/python3 /tmp/evidence-fix-verify/probe.py
```

完整脚本附于 §5（可按原文重建该临时文件）。复用现有 schema bootstrap 工具，但关键 INSERT、断言、入口调用独立编写；不是重复引用既有测试断言。grade_basis 使用合法 `europe_pmc.pub_type@v1`，checksum 使用合法 64 位小写 hex 假数据。

```text
isolated_schema: pytest_ev_b4599fba920f
F1 versions: [('v1', 'superseded'), ('v2', 'active')]
F1 duplicate: UniqueViolationError evidence_documents_doi_pmid_active_uidx
F1 history_by_id: superseded
F2 doi : candidates 1 -> 0 ; updated literature= 1 ; derived=active,retracted_at=NULL
F2 pmid : candidates 1 -> 0 ; updated literature= 1 ; derived=active,retracted_at=NULL
F2 PMID/DOI alias: excluded
F2 unaffected control: 1 eligible
0003 consecutive execution 1 : OK (populated isolated schema)
0003 consecutive execution 2 : OK (populated isolated schema)
catalog indexes= 12
catalog constraints= 8
catalog checks= 6
F2 default pool branch: [] (real public DB, absent synthetic key)
isolated schema dropped
```

exit 0。迁移幂等单独执行的是 **0003 本身**，且此时 schema 已有 v1/v2、多种状态及派生行；不是只验证 runner 跳过记账迁移。带数据的 F2 传播走传入真实连接的门面分支；默认 pool 分支的空 key 测试仅证明连接与函数接线，不冒称该分支验证了带数据传播。

### 2.3 实库索引与约束

```bash
docker exec -i arkbrain-pg sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -v ON_ERROR_STOP=1' <<'SQL'
SELECT count(*) FROM pg_indexes
 WHERE schemaname='public' AND tablename='evidence_documents';
SELECT indexname,indexdef FROM pg_indexes
 WHERE schemaname='public' AND tablename='evidence_documents' ORDER BY indexname;
SELECT conname,contype FROM pg_constraint
 WHERE conrelid='public.evidence_documents'::regclass ORDER BY conname;
SQL
```

实际索引数 **12**，名称如下：

```text
evidence_documents_cited_by_gin
evidence_documents_cited_by_norm_gin
evidence_documents_content_tsv_idx
evidence_documents_doc_key_idx
evidence_documents_doi_pmid_active_uidx
evidence_documents_doi_pmid_norm_idx
evidence_documents_identifiers_norm_gin
evidence_documents_pkey
evidence_documents_source_uniq
evidence_documents_status_idx
evidence_documents_type_grade_idx
evidence_documents_version_group_idx
```

关键实库定义：

```sql
CREATE UNIQUE INDEX evidence_documents_doi_pmid_active_uidx
ON public.evidence_documents USING btree (doi_pmid_norm)
WHERE ((doc_type = 'literature'::text) AND (doi_pmid_norm IS NOT NULL)
       AND (status = 'active'::text));
```

实库约束输出（**8 个：6 CHECK＋PK＋FK**）：

```text
evidence_documents_checksum_check       | c
evidence_documents_doc_type_check       | c
evidence_documents_evidence_grade_check | c
evidence_documents_grade_basis_check    | c
evidence_documents_pkey                 | p
evidence_documents_source_system_check  | c
evidence_documents_status_check         | c
evidence_documents_tenant_id_fkey       | f
(8 rows)
```

旧 `evidence_documents_doi_pmid_uidx` 不在 catalog 中；新索引不仅存在，§2.2 已用正反 INSERT 验证其作用域。

### 2.4 F5 并发隔离与收集

本 worktree 根目录执行：

```bash
/usr/bin/python3 - <<'PY'
import subprocess
cmd=['/usr/bin/python3','-m','pytest','test_evidence.py','-q']
env={'HOME':'/root','PATH':'/usr/bin:/bin'}
ps=[subprocess.Popen(cmd,cwd='ark-api',env=env,stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT,text=True) for _ in range(2)]
for label,p in zip(['A','B'],ps):
    out=p.communicate()[0]
    print('parallel run',label,'exit',p.returncode)
    print(out.strip())
    assert p.returncode==0
PY
```

```text
parallel run A exit 0
...............                                                          [100%]
15 passed in 8.34s
parallel run B exit 0
...............                                                          [100%]
15 passed in 8.67s
```

独立 reviewer 另执行：

```bash
/usr/bin/python3 -m pytest ark-api/test_evidence.py --collect-only -q
/usr/bin/python3 -m compileall -q ark-api/evidence_query.py ark-api/test_evidence.py ark-api/db.py
```

输出为 `15 tests collected`；compileall exit 0。具体负向断言位置：test_evidence.py:375–377（来源唯一）、448–450（status CHECK）、504–506（active 文献唯一）、697–699（规则版本 CHECK）；717–718 为冻结触发器类型＋消息断言。F1 回归位于 456–530，F2 回归位于 550–680，均在独占 schema 中执行。

### 2.5 无新增第三方依赖

```bash
git show --name-only --format='' b47326c
git diff b47326c^ b47326c -- '*requirements*' '*pyproject*' '*Pipfile*' '*lock*' '*package.json'
```

第一条仅列 DECISIONS、DESIGN、TODO、db.py、evidence_query.py、test_evidence.py、0003 SQL 七个文件；第二条无输出，exit 0。新增模块 import 为 Python 标准库或既有 asyncpg；未安装依赖。

## 3. F3/F4 文档核验命令

```bash
nl -ba .ai/DESIGN-evidence-documents.md | sed -n '20,110p'
nl -ba .ai/DESIGN-evidence-documents.md | sed -n '191,249p'
rg -n '少召回|CHECK.*写不出来|7 约束|12 个索引|15 项|逐字一致|0003 改' .ai/DESIGN-evidence-documents.md
```

关键输出摘录：

```text
31–32: 一旦某类型漏建索引，评测结果就静默失真（少召回而非报错...）。
37: ...让 CHECK 约束写不出来。
103–104: 漏索引首先影响的是性能，不是召回正确性。
215: 已撤回...按 (status='active', source_version 最新) 收敛到一行...
235: 分级可回放 = 规则名+规则版本 + 输入快照。
390: ...迁移 0003 改 vector(N) + hnsw
484: 其余有效 SQL 逻辑一致
487: 迁移 0003 之后本表共 12 个索引
502: 12 索引、33 列、7 约束（4 CHECK + PK + FK + grade_basis CHECK）
525: 15 项测试全绿
```

F3 对原错误承诺的引用已明确标为“撤回”，不是继续承诺。F4:31–37 则仍是正文中的肯定论证，与后面的更正冲突。

## 4. 必改清单及复验边界

1. **F4 残留，P3：清除错误共表论证。** 修改 DESIGN:28–38 中“漏索引导致静默少召回”“稀疏宽表让 CHECK 写不出来”的肯定表述。前者与 :103–104 直接冲突；后者与 :48–49、:96–99 的类型条件 CHECK 说明冲突。保留共表裁决即可，无需改表。上轮 F4 已明确要求修正这些论证，追加反驳段落不能替代撤回正文的错误结论。
2. **F4 事实更正，P3：结构验证表改为真实输出。** DESIGN:502 的 7 约束改成 **8 约束（6 CHECK＋PK＋FK）**，补上 checksum CHECK；本轮 public 与独占 schema 均实测确认。
3. **建议同步更正（不新增放行阻断），P3：统一迁移编号与断言口径。** DESIGN:390 仍说 0003 用于 pgvector，而真实 0003 是本次版本修复，应改为后续迁移待定或统一已规划编号；DECISIONS D-015⑤:188–189 仍称 RaiseError 也断言“约束名”，应以追加勘误明确 Unique/Check 断言约束名、冻结触发器断言类型＋消息（遵循该文件 append-only 约定）。无需为满足错误文字给 trigger 硬加约束名。

当前数据功能与指定回归均通过。结论暂不放行仅因 F4 文档必改尚未收口；这是对原 F4 文档必改的严格验收门槛，未发现本次 F1/F2 数据功能仍有阻断。Claude 完成第 1、2 项文档修订后可做定向文档复验，第 3 项为同步更正建议。仍未证明的能力：代表性规模下传播查询性能、真实导入幂等、规则实现存档与完整分级回放、answer_citations 评测链路。本轮未要求实现这些已声明后置项，亦不据此扩张返工范围。

## 5. 独立复现脚本原文

在本 worktree 根目录，将下文保存为 `/tmp/evidence-fix-verify/probe.py` 后运行。仅默认 pool 的空查询读取 public；新造数据、迁移重跑全部位于独占 schema。

```python
import asyncio, os, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'ark-api'))
import asyncpg
from test_evidence import _setup_env, _teardown_env
from evidence_query import eligible_evidence, retract_literature
from db import load_dsn

env = _setup_env()
print('isolated_schema:', env.schema)
async def probe():
    c = await asyncpg.connect(load_dsn(), server_settings=env._settings)
    async def ins(sid, typ='literature', ref=None, status='active', ver='v1', cites=None, aliases=None, key=None):
        return await c.fetchval('''INSERT INTO evidence_documents
        (doc_type,source_system,source_id,source_version,doc_key,doi_pmid,status,evidence_grade,grade_basis,checksum,cited_by,alt_ids)
        VALUES($1,'europe_pmc',$2,$3,$4,$5,$6,'high','europe_pmc.pub_type@v1',repeat('a',64),$7,$8) RETURNING id''',
        typ,sid,ver,key or sid,ref,status,cites or [],aliases or [])
    try:
        v1=await ins('review-version',ref='999999991',status='superseded')
        await ins('review-version',ref='999999991',ver='v2')
        print('F1 versions:', [tuple(r) for r in await c.fetch("SELECT source_version,status FROM evidence_documents WHERE source_id='review-version' ORDER BY source_version")])
        try:
            await ins('review-version',ref='pmid:999999991',ver='v3')
            raise AssertionError('duplicate active accepted')
        except asyncpg.UniqueViolationError as e:
            assert e.constraint_name=='evidence_documents_doi_pmid_active_uidx'
            print('F1 duplicate:',type(e).__name__,e.constraint_name)
        assert await c.fetchval('SELECT status FROM evidence_documents WHERE id=$1',v1)=='superseded'
        print('F1 history_by_id: superseded')
        for label, ref, cite in [('doi','10.9999/x','doi:10.9999/x'),('pmid','999999992','pmid:999999992')]:
            await ins('review-'+label,ref=ref)
            await ins('derived-'+label,typ='drug_evidence',cites=[cite])
            before=await eligible_evidence('derived-'+label,conn=c)
            changed=await retract_literature(cite,notice_id='fake-notice',conn=c)
            after=await eligible_evidence('derived-'+label,conn=c)
            assert len(before)==1 and len(changed)==1 and after==[]
            state=await c.fetchrow('SELECT status,retracted_at FROM evidence_documents WHERE source_id=$1','derived-'+label)
            assert state['status']=='active' and state['retracted_at'] is None
            print('F2',label,': candidates',len(before),'->',len(after),'; updated literature=',len(changed),'; derived=active,retracted_at=NULL')
        await ins('alias-lit',ref='10.9999/alias',aliases=['pmid:999999993'])
        await ins('derived-alias',typ='gene',cites=['pubmed:999999993'])
        await retract_literature('doi:10.9999/alias',conn=c)
        assert not await eligible_evidence('derived-alias',conn=c)
        print('F2 PMID/DOI alias: excluded')
        await ins('control',typ='gene',cites=['doi:10.9999/unaffected'])
        assert len(await eligible_evidence('control',conn=c))==1
        print('F2 unaffected control: 1 eligible')
        for n in (1,2):
            await c.execute(Path('migrations/0003_evidence_version_fix.sql').read_text())
            print('0003 consecutive execution',n,': OK (populated isolated schema)')
        print('catalog indexes=',await c.fetchval('SELECT count(*) FROM pg_indexes WHERE schemaname=$1 AND tablename=$2',env.schema,'evidence_documents'))
        print('catalog constraints=',await c.fetchval("SELECT count(*) FROM pg_constraint WHERE conrelid='evidence_documents'::regclass"))
        print('catalog checks=',await c.fetchval("SELECT count(*) FROM pg_constraint WHERE conrelid='evidence_documents'::regclass AND contype='c'"))
    finally:
        await c.close()
    # 无 conn 分支，真实 public 连接与函数解析；用不存在的假 key，不写 public。
    assert await eligible_evidence('verify-no-such-key-e52e79ac3')==[]
    print('F2 default pool branch: [] (real public DB, absent synthetic key)')
try:
    asyncio.run(probe())
finally:
    _teardown_env(env)
    print('isolated schema dropped')
```
