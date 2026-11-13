# 0004 answer_citations 交付与独立审核

日期：2026-11-13；工作目录：`/root/work2/ArkBrain-Agent/.agent-worktrees/agent-22a27c3b`。

## 结论和范围

**PASS：0004 在真实 PostgreSQL 隔离 schema 内建表、重复应用与约束验证通过；联合回归 83 项通过。** 本次未将 0004 应用到 public，未实现评测器自动写入或医学红旗拦截，不把 DDL 验证作为完整业务上线验收。

交付：`migrations/0004_answer_citations.sql`、`.ai/METRICS-citations.md`、`ark-api/test_answer_citations_migration.py` 和本报告。另将 `ark-api/test_evaluate_citations.py` 的隔离清理语句改为同时 TRUNCATE 父子表，解决新增 FK 后旧测试失败。0001/0002/0003、证据表结构和 `ark-gateway/` 未修改。

`answer_id` 选 text，兼容当前 ans-* 输入；按要求 UNIQUE(answer_id,cited_pmid)，补充 DOI-only 的部分唯一索引，避免 NULL PMID 绕过去重。原始 PMID/DOI 与绑定 UUID 可不一致，保留幻觉信号；不存在证据可用 NULL 外键记录。4 个查询索引 + PK + PMID 唯一 + DOI 部分唯一，共 7 个索引。confidence 保持用户要求的 numeric(4,3)，未另加概率范围约束。

## 验证方法与真实过程

新增 0004 迁移测试全部通过 `docker exec -i arkbrain-pg psql -X -U arkbrain -d arkbrain -v ON_ERROR_STOP=1 -v VERBOSITY=verbose` 发送 SQL，不启动应用或直接运行主库 migrate.py。每次仅创建随机 `pytest_ac_<uuid>` schema；连接 SET search_path 只含该 schema，无 public fallback。先在其中应用真实 0001/0002/0003，再应用 0004，完成后 finally 清理独占 schema。外键所属 schema 也有实际系统目录查询断言。

TDD 记录：新增测试先运行得到 `1 error in 0.12s`，原因是 0004 文件不存在，尚未创建 schema；补迁移后得到 `1 failed, 13 passed in 3.99s`，失败是测试把索引总数误写成 8，实际为 7。纠正断言后通过。旧 evaluator 的独立复跑先得到 `1 error in 0.71s`：`cannot truncate a table referenced in a foreign key constraint`；把独占 schema 中的清理改为 `TRUNCATE answer_citations, evidence_documents` 后联合回归通过。

独立 Python 审核发现时间戳断言只覆盖返回值前三列，已改成 `psql -qAt` 并精确断言 `t|1|t|t`，覆盖 nullable FK、tenant 默认值、生成 UUID 和创建时间默认值。数据库 reviewer 独立执行新测试，记录 `14 passed in 4.19s`。

### 新测试及 SQL 实际输出

命令：

```bash
/usr/bin/python3 -m pytest ark-api/test_answer_citations_migration.py -q -s
```

下面保存本轮最终执行原始 stdout/stderr，包含首次建表、重复执行 NOTICE、表定义、非法状态 SQLSTATE 23514、NULL 外键返回值及 schema 清理；UUID 与时间戳均来自合成测试记录。

```text

ISOLATED SCHEMA: pytest_ac_18c9a32777594b5ab2a493ddd4415792
FIRST 0004 APPLY:
SET
CREATE TABLE
CREATE INDEX
CREATE INDEX
CREATE INDEX
CREATE INDEX
CREATE INDEX

REPEAT 0004 APPLY:
SET
CREATE TABLE
CREATE INDEX
CREATE INDEX
CREATE INDEX
CREATE INDEX
CREATE INDEX
NOTICE:  42P07: relation "answer_citations" already exists, skipping
LOCATION:  transformCreateStmt, parse_utilcmd.c:207
NOTICE:  42P07: relation "answer_citations_answer_id_idx" already exists, skipping
LOCATION:  index_create, index.c:884
NOTICE:  42P07: relation "answer_citations_evidence_id_idx" already exists, skipping
LOCATION:  index_create, index.c:884
NOTICE:  42P07: relation "answer_citations_match_status_idx" already exists, skipping
LOCATION:  index_create, index.c:884
NOTICE:  42P07: relation "answer_citations_tenant_created_idx" already exists, skipping
LOCATION:  index_create, index.c:884
NOTICE:  42P07: relation "answer_citations_answer_doi_uidx" already exists, skipping
LOCATION:  index_create, index.c:884

.TABLE DEFINITION:
SET
        Table "pytest_ac_18c9a32777594b5ab2a493ddd4415792.answer_citations"
    Column    |           Type           | Collation | Nullable |      Default      
--------------+--------------------------+-----------+----------+-------------------
 id           | uuid                     |           | not null | gen_random_uuid()
 tenant_id    | smallint                 |           | not null | 1
 answer_id    | text                     |           | not null | 
 evidence_id  | uuid                     |           |          | 
 cited_pmid   | text                     |           |          | 
 cited_doi    | text                     |           |          | 
 match_status | text                     |           | not null | 
 confidence   | numeric(4,3)             |           |          | 
 span_text    | text                     |           |          | 
 created_at   | timestamp with time zone |           |          | now()
Indexes:
    "answer_citations_pkey" PRIMARY KEY, btree (id)
    "answer_citations_answer_doi_uidx" UNIQUE, btree (answer_id, cited_doi) WHERE cited_pmid IS NULL AND cited_doi IS NOT NULL
    "answer_citations_answer_id_idx" btree (answer_id)
    "answer_citations_answer_pmid_key" UNIQUE CONSTRAINT, btree (answer_id, cited_pmid)
    "answer_citations_evidence_id_idx" btree (evidence_id)
    "answer_citations_match_status_idx" btree (match_status)
    "answer_citations_tenant_created_idx" btree (tenant_id, created_at)
Check constraints:
    "answer_citations_match_status_check" CHECK (match_status = ANY (ARRAY['matched'::text, 'not_found'::text, 'mismatched'::text, 'retracted'::text]))
Foreign-key constraints:
    "answer_citations_evidence_id_fkey" FOREIGN KEY (evidence_id) REFERENCES evidence_documents(id)


..NULL FK / DEFAULTS (nullable_fk|tenant_id|generated_id|timestamp_set):
t|1|t|t

...ILLEGAL STATUS REJECTED:
ERROR:  23514: new row for relation "answer_citations" violates check constraint "answer_citations_match_status_check"
DETAIL:  Failing row contains (45316245-6b30-44b8-92b8-0b4aa212c5e6, 1, synthetic-invalid, null, null, null, invalid, null, null, 2026-11-13 14:50:18.976063+08).
SCHEMA NAME:  pytest_ac_18c9a32777594b5ab2a493ddd4415792
TABLE NAME:  answer_citations
CONSTRAINT NAME:  answer_citations_match_status_check
LOCATION:  ExecConstraints, execMain.c:2109

........CLEANUP:
DROP SCHEMA


14 passed in 3.86s
```

14 项覆盖：重复应用保留数据/id；字段与查询索引；FK 确实绑定隔离证据表；四种合法状态与 NULL FK；非法状态 CHECK；不存在非空 UUID 的 FK 拒绝；合法证据绑定和原始错配标识保留；重复 PMID 拒绝／不同回答允许；DOI-only 重复拒绝／不同 DOI 允许；三种必填字段 NOT NULL。

### 联合回归

```bash
/usr/bin/python3 -m pytest ark-api/test_answer_citations_migration.py ark-api/test_evaluate_citations.py ark-api/test_evidence.py ark-api/test_ingest.py -q
```

审核修正后真实输出：

```text
........................................................................ [ 86%]
...........                                                              [100%]
83 passed in 19.47s
```

这四个测试模块各自使用独占 schema。未运行会截断切片表的 test_slice.py，未运行应用服务或全库迁移。未测量覆盖率百分比。

## 当前引用样例实测

worktree 不含 ark-api/.env；首次直接执行 CLI 因缺 .env 失败，随后显式使用 test_evidence.py 已有开发库默认 DATABASE_URL 完成只读评测。该开发连接不应复制为生产配置。

```bash
DATABASE_URL=postgresql://arkbrain:arkbrain@127.0.0.1:5433/arkbrain \
/usr/bin/python3 ark-api/evaluate_citations.py \
  --input ark-api/fixtures/citations_sample.jsonl \
  --output /tmp/arkbrain-citations-0004-current.json --format text
```

```text
回答 7 条；引用 7 次；命中 4；有效 4
hit_rate: 57.14%
valid_rate: 100.00%
citation_accuracy: 57.14%
grade_distribution: {"strongest": 0, "high": 2, "moderate": 0, "low": 2, "weakest": 0}
failure_reasons: {"not_found": 3, "retracted": 0, "superseded": 0, "tainted_by_retracted_backing": 0}
ambiguous_count: 0
binding_mismatch_count: 0
口径：当前证据可引用性，不判论断语义支持；需医学顾问审核。
```

引用正确率为 4/7，未达文档建议试运行线 95%；命中后有效率 4/4 不等于总体正确率。已确认撤稿污染 0/7，但未定位 3/7，且单一 reason 存在遮蔽污染的边界，不能认证真实零污染。红旗拦截率和语义证据覆盖率均 N/A：缺独立医学标注、论断支持判定和发出前拦截事件。指标定义、GRADE 分层、分母、拟议数据来源及建议线依据见 METRICS-citations.md。

## 主库保护核验与回退边界

测试前只读基线为 public.evidence_documents=6064、public.answer_citations 不存在。测试后执行：

```sql
SELECT count(*) AS public_evidence_rows FROM public.evidence_documents;
SELECT to_regclass('public.answer_citations') AS public_answer_citations;
SELECT count(*) AS remaining_test_schemas
FROM pg_namespace WHERE nspname LIKE 'pytest_ac_%';
```

真实返回：

```text
 public_evidence_rows
----------------------
                 6064
(1 row)

 public_answer_citations
-------------------------

(1 row)

 remaining_test_schemas
------------------------
                      0
(1 row)
```

`to_regclass` 空值表示 NULL／不存在。本次只删除测试自身创建的 schema。0004 没有破坏性自动 DOWN；未来上线后若已有归档，须先备份并走新的 forward migration；不能直接删真实归档表。新建空表索引采用普通 CREATE INDEX，与现有 runner 单事务执行方式一致。

## 审核意见与剩余风险

独立数据库审核与独立 Python 审核分开执行；本次用户要求的 DDL 范围无 P1/P2 阻断项。以下 P2 是接入真实回答／上线前的条件，不能把本轮 PASS 扩大解释为已满足这些条件。

- **P2，租户边界**：FK 仅验证 evidence UUID 存在，不保证父子 tenant_id 一致，也未提供 RLS。写入方必须按可信 tenant 解析、验证绑定及访问权限；不接受模型声称的 tenant。按用户唯一键要求，answer_id 必须全局唯一，跨租户复用相同 answer_id/PMID 会冲突。
- **P2，归档链路尚未接线**：现有 evaluate_citations.py 仍只读输出 JSON；建表没有添加 writer。去重行不保存引用出现次数、评测 run 或零引用回答，不能从 COUNT(*) 复原当前 V/C；本次 G2 的建表子项解决，真实回答自动归档仍需后续实现。
- **P2，审计回放不完整**：任务指定的最小字段少于 DESIGN §2.4；无 seq、citation_snapshot、resolved_at、resolve_status、完整 doc_key 输入或不可变绑定机制。四态也不能无损表达 ambiguous/superseded/tainted。接线前须保存完整版本化评测 JSON 并设计精确映射；禁止任挑候选或把 matched 当作语义支持。
- **P2，医学安全能力未实现**：红旗 gold labels、API 返回前权威拦截与语义支持判断是指标契约，未随此迁移实现；带“需医学顾问审核”字样不等于成功拦截。诊断／处方仍须执业医师签发。
- **P3，去重边界**：唯一键按原始字符串比较，不能合并大小写／前缀／DOI URL 等别名。两标识均 NULL 的 doc_key-only 记录未受实体去重保护；同一原始 PMID 多次出现也只能保存一行，span_text 无法保存全部出现。双标识关系由后续 writer 核对，不用伪造 PMID 规避。
- **P3，字段约束**：confidence 可接受负数及大于 1 的可表示值，match_status 与绑定证据语义无跨字段强制约束；created_at 按要求有默认值但允许显式 NULL。接入写入层时需验证，尤其不能只凭人工填入 matched 来发出医学回答。
- **P3，幂等不等于漂移修复**：IF NOT EXISTS 可重复应用本迁移产物，但不会检查同名异形表／索引，也不提供并发迁移互斥。上线前需核对实际结构，并沿用串行迁移发布。
- **P3，敏感片段**：span_text 可能包含健康信息；当前仅使用合成数据。真实归档前须明确存取权限、最小化与保留期限，禁止把患者片段放入普通日志、测试或 commit。
