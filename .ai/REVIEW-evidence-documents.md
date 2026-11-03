# evidence_documents 挑战评审

**结论：打回。**

- 评审日期：2026-11-04（Asia/Beijing）。对象：commit `1867738`。
- 评审范围：DESIGN、迁移 0002、冒烟测试及相关 migration runner；已读 ARCHITECTURE、DECISIONS。
- 任务书来源：主工作目录 `/root/work2/ArkBrain-Agent/.ai/TASK-evidence-review.md`；当前 worktree 未包含该文件。被评审文件均来自当前 worktree，HEAD 为 `1867738`。
- 分工：两个独立 reviewer 分别核查设计语义、SQL／测试；主评审执行 PostgreSQL 实测并综合裁决，已等待两路独立意见。不修改业务代码，不部署。
- 决策依据以当前文件和实测为准；DESIGN §4 的远端语料统计本轮未重新核验，不能视为本轮实测。

## 1. 七项挑战裁决

| # | 任务要求 | 裁决 | 证据与处理 |
|---|---|---|---|
| 1 | §1.4 共表推翻条件 | CHALLENGE | 共表可以保留；90% 行数占比不能推出成本失控；类型条件 CHECK 可表达不同必填字段；分区承诺与现有唯一约束冲突。见 F4。 |
| 2 | 是否另立 answer_citations | PASS／CHALLENGE | 同意另立关系表；反对用 active＋最新版本把同 doc_key 的多条独立证据强行归一，以及据此宣称链路②已可复核。见 F3。 |
| 3 | G3 检索谓词还是第四态 | FAIL（当前实现）；选择 A | 保留生命周期三态，通过统一入口计算引用资格；当前谓词漏 DOI，且仅存在于文档。升级第四态不能自动解决漏传播及历史引用问题。见 F2。 |
| 4 | title 并入生成索引表达式 | PASS（批准此偏离） | SQL:139–142，title/content_text 均 NOT NULL；真实 PG 中空正文、仅标题可命中。恢复稿差异只有一处有效 SQL 行为变化，另有注释修改。 |
| 5 | PG 中文检索实测 | PASS | PostgreSQL 16.15，`遗传` 命中 `表观遗传时钟与衰老`；完整关键 SQL／输出见 §3。 |
| 6 | 8 索引／字段／CHECK 与设计一致 | FAIL（契约）；对象核对 PASS | 当前 catalog 为 27 列、8 索引、4 个枚举 CHECK＋PK＋FK。结构与 SQL 一致；文献唯一性与版本并存冲突，DESIGN 的“6 索引”错误。见 F1、§4。 |
| 7 | 冒烟是否真测幂等／撤稿／CJK | PASS（正常路径）；FAIL（充分性） | 隔离数据库重跑 5 passed；确实测试 DDL／runner 重跑、直接撤稿、title-only 中文检索；未测版本并存、派生传播、真实导入幂等。见 F5、§5。 |

## 2. 问题清单与必改要求

### F1 — P2：literature 的唯一索引阻止同文献版本并存【必改】

定位：`migrations/0002_evidence_documents.sql:185–198`；DESIGN:106、SQL:161–162。

`doi_pmid` 在全部 literature 历史行上唯一，而来源三元组增加 source_version 的明确目的，是让旧版本 superseded、新版本 active 并存。旧行即使 superseded，仍在 DOI/PMID 部分唯一索引里。实测新版本 INSERT 被 `evidence_documents_doi_pmid_uidx` 拒绝，无法履行已声明的版本契约。

必改：定义文献实体与证据版本的去重边界，调整唯一索引的键或作用域，使同 PMID/DOI 的历史版本可保留，并明确当前版本唯一性、跨通道合并和撤稿语义。不能简单去掉全部去重约束。补真实回归：v1 → superseded → v2 active 插入成功、重复当前版本按约定拒绝、历史行仍可按 id 定位。对于已记账的开发库，用新迁移或明确的安全重建流程更新；修改 0002 文件后 runner 会跳过，`IF NOT EXISTS` 也不会替换旧索引／生成列。

### F2 — P2：撤稿兜底漏 DOI，而且尚无可执行的统一候选入口【必改】

定位：DESIGN:158–170、193–212、285；SQL:127–129；`ark-api/test_evidence.py:265–305`。

设计支持 `pmid:` 与 `doi:` 两种 cited_by 元素，但示例只拼接 `'pmid:' || up.doi_pmid`。实测撤稿文献 `doi_pmid='10.9999/review.fake'` 与派生行 `cited_by={'doi:10.9999/review.fake'}`，执行原谓词后派生行仍被返回为可引用。测试样例本身也使用 DOI 依赖，现有撤稿测试却只插文献本体。

此外，`ark-api` 中 evidence 读写仅存在于该冒烟文件，未找到设计要求的唯一候选入口。DESIGN:170 的 `WHERE <②命中的行>` 包含文献与派生行，照字面实施会把派生行也写成 retracted，直接违背 §3.3 的生命周期语义。

裁定 **A：保留生命周期三态＋统一检索资格谓词**。一条证据有多篇背书，哪些撤稿会使其失去资格也必须明确；本轮可选择保守排除，但不能把它等同于所有论断均已被推翻。

必改：统一 PMID／DOI 规范化与别名匹配，避免漏匹配及重复前缀；撤稿 UPDATE 只作用于对应文献版本，不把派生证据伪写成“自身撤稿”；将正确谓词落入单一可执行入口，并补 PMID、DOI 两类传播及未受影响对照测试。若坚持本轮仅建结构，也可将其明确标为“未实现、禁止用于可引用评测”，删除“本轮已兜底”表述并设后续接入门槛；不得继续宣称当前已具备安全候选筛选能力。

### F3 — P2：active／latest 收敛不能恢复实际引用，评测可随时间漂移【设计必改】

定位：DESIGN:105–107、119–123、131–132、289。

doc_key 非唯一的原因恰是同 symbol／compound 对应多条独立证据，而非全是同一记录的版本。按 active 与 source_version 最新选一条，会把真正引用的证据替换为另一条；source_version 是任意 text，跨源也没有共同可排序含义。历史回答引用的行 superseded 或 retracted 后，按当前 active 反查甚至会消失，或错误绑定到后来新行。

另立 `answer_citations` 的方向批准，当前表不用添加 answer 外键；但建议字段仍需包含精确 `evidence_id`／不可变版本绑定、回答及引用片段、引用时的必要快照。原始 doc_key／DOI 可保留为解析输入；歧义应显式标为未解析或多候选，不能任挑最新。分别评测“回答当时引用是否支持论断”和“当前是否已撤稿／失效”。

必改限于本轮设计承诺：撤回“②③无缺口／规则名保证可回放”的结论，补身份、时间和分级规则版本契约。规则名相同但实现更新不能复现旧分级，需固定规则版本及输入快照或承诺其不可变性。answer 表的实现可按已声明范围后置，本轮不要求扩建完整评测系统。

### F4 — P2：拆表触发条件与“平滑分区”论证不成立【设计必改】

定位：DESIGN:25–45、56–62；SQL:87、185–198。

- 9/10 行属于某类型也超过 90%，不能据此认定 vacuum 或扫描失控。应结合绝对体量、查询延迟目标、执行计划、更新／膨胀／维护时间衡量。
- 异构必填可通过 `CHECK (doc_type <> 'gene' OR ...)` 等类型条件表达，不必因为数据库强约束而拆表。策略隔离也应先判断 RLS、分区及权限是否足够。
- 现有 PK(id)、来源三元组唯一、doi_pmid 唯一均不含 doc_type；PG 的分区表唯一约束要求包含分区键。按 doc_type LIST 分区时，不能保持“列、索引、查询全部不变”。隔离库事务内创建最小模型已返回 `unique constraint on partitioned table must include all partitioning columns`。
- 跨表 UNION ALL／视图并非无法实现统一查询；漏索引通常首先影响性能，不能直接推出“静默少召回”。

必改：保留共表但改成可证伪的条件性裁决，补维护／性能／权限指标和分区时全局身份、唯一键、引用外键的迁移代价。无需为此现在拆表。

### F5 — P2：测试依赖空库、共享前缀清理，且缺失阻断问题回归【必改】

定位：`ark-api/test_evidence.py:26、118–120、223–233、245–255、265–305`。

所有进程共享 `pytest-%` 和固定 source_id，清理可互删并行测试数据；全库查 TERT／遗传／CRISPR 并断言 1／1／0，在合法语料导入后会失败。固定前缀只能减少误删真实语料的风险，不能构成会话隔离。

必改：提供测试独占 DB／schema 的设置与运行方式，或实现每次运行独立命名空间并限定所有查询／清理范围；补 F1、F2 回归。负向测试精确断言 `asyncpg.UniqueViolationError`、`asyncpg.CheckViolationError` 和相应约束名，避免任意异常被误当约束通过。不要把“重复 INSERT 抛异常”称为真实导入幂等；本轮没有实际导入器／checksum UPSERT 链路。

## 3. PostgreSQL 实测与复现证据

开发库：`docker exec arkbrain-pg psql`，实际连接用户／数据库均为 arkbrain，PostgreSQL 16.15。使用如下调用形式，不读取或输出口令：

```bash
docker exec -i arkbrain-pg sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -X -v ON_ERROR_STOP=1' < probes.sql
```

关键复现 SQL（假数据，事务末尾回滚）：

```sql
BEGIN;
INSERT INTO evidence_documents
  (doc_type,source_system,source_id,doc_key,title,evidence_grade,checksum)
VALUES ('clock','europe_pmc','review-cjk','review-clock',
        '表观遗传时钟与衰老','high','fake');
SELECT title,content_text,content_tsv FROM evidence_documents
 WHERE source_id='review-cjk'
   AND content_tsv @@ evidence_search_query('遗传');
SELECT evidence_cjk_bigrams('表观遗传时钟与衰老') AS bigrams;

INSERT INTO evidence_documents
  (doc_type,source_system,source_id,source_version,doc_key,doi_pmid,
   evidence_grade,status,checksum)
VALUES ('literature','europe_pmc','review-version','v1','review-pmid',
        '999999991','high','superseded','fake');
DO $$ BEGIN
  INSERT INTO evidence_documents
    (doc_type,source_system,source_id,source_version,doc_key,doi_pmid,
     evidence_grade,checksum)
  VALUES ('literature','europe_pmc','review-version','v2','review-pmid',
          '999999991','high','fake');
  RAISE EXCEPTION 'Unexpected: literature versions inserted';
EXCEPTION WHEN unique_violation THEN
  RAISE NOTICE 'Reproduced version conflict: %', SQLERRM;
END $$;

INSERT INTO evidence_documents
  (doc_type,source_system,source_id,doc_key,doi_pmid,evidence_grade,
   status,retracted_at,retraction_source,checksum)
VALUES ('literature','europe_pmc','review-doi','review-doi',
        '10.9999/review.fake','high','retracted',now(),'manual','fake');
INSERT INTO evidence_documents
  (doc_type,source_system,source_id,doc_key,evidence_grade,cited_by,checksum)
VALUES ('drug_evidence','drugage','review-derived','review-drug','low',
        ARRAY['doi:10.9999/review.fake'],'fake');
SELECT d.source_id,d.status,d.cited_by FROM evidence_documents d
 WHERE d.source_id='review-derived' AND d.status='active'
   AND d.doc_type=ANY(ARRAY['drug_evidence'])
   AND NOT EXISTS (
     SELECT 1 FROM evidence_documents up WHERE up.status='retracted'
       AND up.doc_type='literature'
       AND d.cited_by @> ARRAY['pmid:'||up.doi_pmid]);
ROLLBACK;
SELECT count(*) AS rows_after FROM evidence_documents;
```

本轮实际输出（省略 INSERT／DO 标签）：

```text
       title        | content_text |                               content_tsv
--------------------+--------------+-------------------------------------------------------------------------
 表观遗传时钟与衰老 |              | '与衰':7 '传时':4 '时钟':5 '表观':1 '衰老':8 '观遗':2 '遗传':3 '钟与':6
(1 row)

bigrams: 表观 观遗 遗传 传时 时钟 钟与 与衰 衰老

NOTICE: Reproduced version conflict: duplicate key value violates unique constraint "evidence_documents_doi_pmid_uidx"

   source_id    | status |         cited_by
----------------+--------+---------------------------
 review-derived | active | {doi:10.9999/review.fake}
(1 row)

ROLLBACK
 rows_after
------------
          0
```

开发库操作前也是 0 行。实际执行文件 `/tmp/ark-evidence-review-probes.sql` 还检查了单字及词袋边界：查“遗”不命中该标题；“高血压”会命中“无高血压”。这不是本任务双字检索目标的失败，但证明保留 not/no 的 lexeme 不等于理解否定。候选召回不能直接充当医学论断支持判定。

## 4. 表结构核对

通过 `pg_indexes`、`pg_constraint`、`information_schema.columns` 读取实际 public schema：

| 核对项 | 实际值 | 判断 |
|---|---|---|
| 列数 | 27 | 与迁移相符；测试只核对其中 24 个列名，未核全类型 |
| id／tenant_id | uuid PK＋gen_random_uuid()；smallint NOT NULL DEFAULT 1，FK tenants(id) | PASS |
| 文本类列 | doc_type/source_system/source_id/source_version/doc_key/title/doi_pmid 等为 text；pub_year 为 integer | PASS |
| JSON／引用 | authors jsonb NOT NULL DEFAULT []；payload jsonb NOT NULL DEFAULT {}；cited_by text[] NOT NULL DEFAULT {} | PASS（类型，不包含 JSON 形态及引用格式校验） |
| 全文列 | content_tsv 为 STORED generated tsvector，表达式确含 title＋空格＋content_text | PASS |
| embedding | real[] 可空；embedding_model text 可空 | PASS（仅占位） |
| 时间列 | retracted_at 可空；ingested_at/updated_at 为 timestamptz NOT NULL DEFAULT now() | PASS；无自动更新 trigger |
| 枚举 CHECK | doc_type 六值、source_system 五值、evidence_grade 五值、status 三值 | PASS |
| 约束合计 | 4 CHECK＋1 PRIMARY KEY＋1 FOREIGN KEY | PASS；两个额外唯一性由唯一索引实现 |

8 个实际索引：`evidence_documents_pkey`、`evidence_documents_type_grade_idx`、`evidence_documents_doi_pmid_uidx`、`evidence_documents_content_tsv_idx`、`evidence_documents_source_uniq`、`evidence_documents_doc_key_idx`、`evidence_documents_status_idx`、`evidence_documents_cited_by_gin`。其中显式 CREATE INDEX 为 7 个，另 1 个由主键建立。DESIGN:311 的“6 个索引”应更正。

CHECK 并未保证 retracted 必填撤稿时间／来源、authors 必为数组、payload 必为对象、cited_by 前缀合法、checksum 为 SHA-256。需明确这些由未来导入层负责还是升级为 DB 约束，不能从字段存在推出已经强校验。

`diff -u .ai/recovered/0002_evidence_documents.recovered.sql migrations/0002_evidence_documents.sql` 返回 1（有差异，符合预期）：除 title 索引表达式外，增加／修改了注释。DESIGN:311 的“其余逐字一致”应改为“其余有效 SQL 逻辑一致”。

## 5. 验证命令、结果与测试覆盖

1. 创建独占临时库 `arkbrain_evidence_review_ac57f6cc`，通过主目录配置在内存中构造该库 DSN，不输出凭据；先运行 migrations bootstrap，再执行当前 worktree 的原始测试。
2. 执行 `/usr/bin/python3 /tmp/ark-evidence-review-tests.py`；脚本内依次调用 `run_migrations(pool)` 和 `/usr/bin/python3 -m pytest ark-api/test_evidence.py -q`，DATABASE_URL 仅指向临时库。

```text
isolated bootstrap: ['0001_init.sql', '0002_evidence_documents.sql']
.....                                                                    [100%]
5 passed in 1.93s
```

3. `/usr/bin/python3 -m pytest ark-api/test_evidence.py --collect-only -q`：**5 tests collected in 0.05s**；任务书“6 passed”不能作为当前事实。
4. 测试后临时库 evidence_documents 剩余 0 行；开发库事务复现后也为 0 行。临时库已在核验后删除。

| 测试目标 | 实际覆盖 | 尚未证明 |
|---|---|---|
| DDL 幂等 | SQL 连跑两次、runner 连跑两次、第二次无新增、迁移记账及对象存在 | 已有错误结构会被修正、真实导入 UPSERT／checksum 幂等 |
| 三类样例 | gene/drug_evidence/literature 插入回读、doc_key 反查、重复三元组报任意异常 | 精确异常原因、同文献多版本、DOI 唯一性边界 |
| CJK | title-only 中文双字命中、CRISPR 不命中、8 个 bigram 存在 | 通用中文子串／短语、否定含义、非空语料库隔离 |
| 撤稿 | 文献 active→retracted、时间／来源写入、直接文献被 active 排除、非法 status 报任意异常 | 派生证据传播、PMID／DOI 别名、文献版本撤稿、公告 ID |
| teardown | 删除共享 pytest-% 前缀并检查为空 | 并发隔离、不会删其他测试会话 |

因此这批测试确实执行了正常路径，但绿灯不能覆盖 F1／F2。没有运行会 TRUNCATE 业务表的 test_slice.py。

## 6. 其余设计挑战及可后置事项

- **Open Genes 分级：CHALLENGE。** DESIGN:261–265 用 `cited_by` 非空等价于“独立文献背书”，并不成立：可能是重复、撤稿、无关或不支持该论断的引用。88% 最低等级可以是数据质量的真实反映，不能为了分布好看调整等级。保留 low→weakest 的保守降级也应基于明确质量标准；需版本化规则、区分原始置信度和本地证据等级。表格与后文规则当前也不一致。本轮修订设计说法，实际分级实现与临床适用性验证可后置；系统综述也不能仅凭 pub_type 自动等于最高可信度。
- **DrugAge identity：CHALLENGE。** DESIGN:269–275 的内容哈希适合作为固定规范下的“行内容身份”，不天然等于跨修订的稳定实体身份。字段增删、规范化规则变化、NULL 与空串合并都会影响身份。导入前固定字段白名单、编码／转义／缺失值和 canonicalization 版本；内容修订导致换 ID 时另行定义跨快照匹配、消失行及 superseded 策略。导入器可后置，但不能声称此哈希已解决稳定版本链。
- **real[]：PASS（占位）。** 改 text 存 JSON 不会免除未来到 vector(N) 的类型迁移，反而削弱当前类型约束。保留 real[]，到实际写入时再确定维度、模型、有限数校验及迁移／重算策略。
- **性能说法：CHALLENGE。** DESIGN:210 的相关 NOT EXISTS 不是必然使用派生行 cited_by 的 GIN；实际访问路径须用代表性规模 EXPLAIN (ANALYZE, BUFFERS) 证明。空表／单行实测不证明百至万级成本可接受。
- G1/G2/G4/G5/G8/G9 可按已披露边界后置；它们是启用完整引用正确率评测前的门槛。当前评审不要求马上导入语料、建 answer 表、实现向量检索或增加第四态。

## 7. 重新送审的必改清单

1. 修复 F1 的文献版本唯一性冲突，并明确已应用迁移的升级方法，补新旧版本共存回归。
2. 修复 F2 的 PMID／DOI 规范化、撤稿写入范围和派生传播；落地统一候选入口与回归，或如实降级为结构占位并禁止用于可引用评测。
3. 修正 F3 的引用身份／时序和分级规则可回放契约，移除 doc_key＋active/latest 必然收敛一行的承诺。
4. 修正 F4 的拆表触发条件及分区唯一性代价；更正索引数量、测试数量、恢复稿差异描述，以及 §6 所列分级／身份过度承诺。
5. 提供隔离运行测试的方法、精确异常断言及 F1／F2 回归，重新给出真实测试结果。

**最终裁决：打回。** title 并入索引单项批准；当前 5 项冒烟通过不抵消已复现的版本冲突和撤稿漏排。由 Claude Fix 后再走 Codex Review／Verify。
