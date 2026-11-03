# DESIGN — evidence_documents 证据层（Phase 1 数据层第一张表）

> 状态：Build 完成，待 Codex Review（本文件即挑战评审对象）
> 迁移：`migrations/0002_evidence_documents.sql`　冒烟：`ark-api/test_evidence.py`
> 关联：`.ai/DECISIONS.md` D-004（证据分级）、D-014（证据层表结构裁决）

---

## 0. 一句话

**单表 + `doc_type` 判别 + `payload jsonb` 兜底**，让 AI 回答里的每一句引用都能落到一条
可回溯、可分级、可撤稿、可检索的证据行上——支撑 BP 承诺的「引用正确率」评测。

---

## 1. 硬题 (a)：六类异构记录 —— 共表 vs 分表

### 1.1 裁决

**共表**（单张 `evidence_documents`，`doc_type` ∈ {gene, drug_evidence, literature, guideline, dataset, clock} 判别，
类型特有字段落 `payload jsonb`，只有需查询/排序/唯一约束的字段提升为真实列）。

### 1.2 理由

**理由 1｜评测链路天然跨类型，分表则无法用单一索引打通。**
引用正确率评测的最小查询单元是「一次检索同时命中 gene/drug/literature，取回每条的
分级 + 撤稿状态 + 反查锚点」。共表下这是**一条 SQL + 一套索引**；分表下必须 UNION ALL 六张表，
且每张表都要有同名同义的 grade/status/doc_key 列——一旦某类型漏建索引，评测结果就静默失真
（少召回而非报错，这是最坏的失败模式）。

**理由 2｜异构字段「多而浅」，拉平成宽表会产出上百个稀疏可空列。**
实测（见 §4）：Open Genes 有 34 个顶层键、DrugAge 有 15 个 CSV 列、Europe PMC 记录有 7 个键。
六类合计若各自拉平，宽度轻松过百列，而每列在六类中的填充率都极低——
一张 100 列、每行有效 8 列的表，既拖慢扫描也让 CHECK 约束写不出来。
`payload jsonb` 做 schema-less 兜底 + GIN/表达式索引按需提升，是异构数据的标准解法。

**理由 3｜类型特有约束用局部规则表达，不用拆表。**
真正需要强约束的只有两处，都已用**部分索引**就地表达（而非拆表）：
- 「一篇文献一个 DOI/PMID」→ `doi_pmid` 部分唯一索引，仅对 `doc_type='literature'` 生效；
- 「同一来源的同一记录不重复导入」→ `(source_system, source_id, source_version)` 全表唯一。

**理由 4｜演进路径存在且不需要提前拆。**
若某类型量级独大（如 literature 全量 OA 全文 XML），可在**同一张表**上按 `doc_type` 做
LIST 分区——表名、列、索引、查询全部不变，共表模型平滑演进。反过来，若现在分表、
将来某类型要合并或跨类型反查，则需要跨表视图或数据迁移。**单表是这个演进方向的终点态。**

### 1.3 反方论据（Codex 请重点挑战这里）与我们的回应

| 反方论点 | 回应 |
|---|---|
| 类型安全丢失，脏数据只能靠 payload 自律 | 接受。真实约束已提升为真实列 + CHECK + 部分唯一索引（理由 3）；payload 里的弱约束由导入层校验 + `checksum` 幂等导入兜底。**若 Codex 认为某类 payload 的必需字段必须强约束化，应指定具体字段与约束，我们再提升为列。** |
| 单表行宽被最宽的类型拉高 | 目前不成立：宽度由 `payload` 而非列决定，且 `payload` 是 TOASTable 的——超长自动外存，不占行内空间 |
| 六类的更新频率/生命周期差异大 | `status` + `source_version` + `updated_at` 已覆盖生命周期差异；更新频率差异在 PG 层不构成拆表理由（MVCC 本就为此设计） |
| 若某类型需要独立备份/归档策略 | 目前无此需求。将来需要时，分区表或 pg_partman 仍可在单表内解决 |

### 1.4 推翻本裁决的触发条件（写下来，避免变成"信仰"）

出现以下任一，**立即重开拆表讨论**：
1. 某 `doc_type` 的行数 > 全表 90%（单表扫描与 vacuum 成本失控）；
2. 某类型的必填字段需要**跨类型不一致**的强约束（如 literature 必须有 DOI、gene 必须有 HGNC ID，
   且这些约束需要被数据库拒绝而不是被导入层拒绝）；
3. 某类型需要独立的保留期/归档/权限策略（不是按 tenant，是按 doc_type）。

---

## 2. 硬题 (b)：引用正确率评测的字段齐不齐？

### 2.1 评测链路图

```
      ┌─────────────────────────────┐
      │ AI 回答（answer 记录）        │  ← 不在本表
      │  answer_id / member_id /     │
      │  model / 提问 / 回答正文      │
      └──────────────┬──────────────┘
                     │ 回答正文里的引用（citations 列表）
                     ▼
      ┌─────────────────────────────┐
      │ 【链路①】AI回答 → 引用        │  ← 本表不覆盖，需 answer_citations 表
      │  每条引用 = (doc_type?,       │
      │               doc_key 或       │
      │               doi_pmid)        │
      └──────────────┬──────────────┘
                     │  反查
                     ▼
      ┌─────────────────────────────┐
      │ 【链路②】引用 → 证据行        │  ← 本表覆盖 ✅
      │  doc_key + doc_type          │
      │  → evidence_documents_doc_key_idx │
      └──────────────┬──────────────┘
                     │  取属性
                     ▼
      ┌─────────────────────────────┐
      │ 【链路③】证据行 → 分级/撤稿    │  ← 本表覆盖 ✅
      │  evidence_grade / grade_basis│
      │  status / retracted_at       │
      │  cited_by（反查上游文献）      │
      └─────────────────────────────┘
```

### 2.2 逐段裁决

| 段 | 本表是否覆盖 | 依据字段 | 缺口 |
|---|---|---|---|
| ① AI回答 → 引用 | ❌ **不覆盖** | — | 本表没有 answer 侧任何外键。回答→引用的映射必须另建 `answer_citations(answer_id, seq, doc_type, doc_key, doi_pmid, verbatim_span)`。**这是 Phase 1 的下一张表（0003 迁移），不能靠 payload 硬塞**（回答与引用是多值关系，需独立生命周期与去重） |
| ② 引用 → 证据行 | ✅ 覆盖 | `doc_key` + `doc_type` + `evidence_documents_doc_key_idx`；文献另可走 `doi_pmid` 部分唯一索引 | `doc_key` 非唯一（实测依据见 §4）→ 反查返回**候选集**而非单行，评测侧须按 (status='active', source_version 最新) 收敛到一行 |
| ③ 证据行 → 分级/撤稿 | ✅ 覆盖 | `evidence_grade`（五档）、`grade_basis`（分级规则名，可复核）、`status`、`retracted_at`、`retraction_source`、`cited_by`（GIN 反查） | 无。`grade_basis` 存规则名而非展开值，保证复核时可回放同一规则 |

### 2.3 结论与本表为此做的具体设计

**结论：本表覆盖评测链路的②③段（反查与判定），不覆盖①段（回答→引用的绑定）。**
①段的缺失是**表数量问题，不是字段问题**，因此不能在本表里将就——
必须另立 `answer_citations` 表。理由：一条回答可引多条、一条证据可被多条回答引用（M:N），
且引用侧需要保留**逐字引用片段**（verbatim span）用于「引用是否真的支持该论断」的判定，
这在 payload 里既无约束也不便查询。

本表为链路②③做的、值得记录的取舍：

1. **`doc_key` 非唯一是刻意的**（`evidence_documents_doc_key_idx` 用普通索引而非唯一索引）。
   实测依据：Open Genes 2410 行只有 2406 个不同 symbol（4 个 symbol 各 2 条）；DrugAge 3423 行按
   compound|species 只有 1335 个不同组合（单组合最多 76 行）。唯一性由来源三元组保证，
   doc_key 只做反查锚点——**反查返回候选集，是正确语义**（同 symbol 有多条证据是真实世界事实，
   强行唯一会逼导入层丢数据或造假）。

2. **`cited_by` 是数组而不是关联表**，本轮刻意保持简单：它服务的是「反向找出引用了某文献的证据行」
   这一单一查询（撤稿级联 + 引用对账），GIN 索引足够；且它随证据行整体读写，无需独立生命周期。
   **代价**：无法记录「引用该文献的哪一段/在什么语境下」，也无法表达引用关系自身的元数据。
   若评测要做到「逐条核对引用是否支持论断」，`cited_by` 必须在 0003 升级为
   `evidence_citations(evidence_id, ref_type, ref_id, span, relation)` 关联表。

3. **`grade_basis` 存规则名**（如 `opengenes.confidence_level`）而非展开后的分值，
   使分级可回放复核——评测基线需要可复现，这与 CJK 分词选 `simple` 而非 `english` 是同一条原则。

4. **分级五档直接复用 D-004**（strongest > high > moderate > low > weakest），
   不另起炉灶。`source_system` 的 CHECK 枚举目前只有 5 个值（opengenes/drugage/europe_pmc/
   nhanes/biolearn），**新源接入需改 CHECK**（PG 不支持 ALTER CHECK，等价于重建约束）——
   这是一个已知摩擦点，记在 §5。

---

## 3. 硬题 (c)：PubMed retraction 追踪的写入路径

### 3.1 上游信号

- **PubMed**：`publication type = "Retracted Publication"`，并在 `CommentsCorrectionsList` 里带
  `RefType = "RetractionIn"` 指向被撤稿的原文献（撤稿通知本身是另一条 PMID）。
- **Europe PMC**：检索结果带 `isRetracted` 标记，REST 返回亦含撤稿标志（OA 通道同源可用）。
- 两者可交叉校验，Europe PMC 作为主通道（与本表 `source_system='europe_pmc'` 同源，
  避免一次评测跨两套 ID 空间）。

### 3.2 写入路径（分四步）

```
  ① 撤稿信号采集
     周期任务（未来 ark-api 侧 job，本轮不实现）
     拉 Europe PMC 撤稿清单 → 得到 (retracted_pmid, notice_pmid, retracted_at)
                    │
  ② 定位受影响的证据行
     a. 文献本体：doi_pmid = X 且 doc_type='literature'
        → 走 evidence_documents_doi_pmid_uidx（部分唯一，命中至多 1 行）✅
     b. 派生证据：cited_by @> ARRAY['pmid:X']
        → 走 evidence_documents_cited_by_gin（GIN 数组包含）✅
                    │
  ③ 写入留痕
     UPDATE evidence_documents
        SET status='retracted',
            retracted_at = <撤稿公告时间>,
            retraction_source = 'europe_pmc',
            updated_at = now()
      WHERE <②命中的行>;
                    │
  ④ 派生证据的连带失效（★ 本表设计的已知缺口，见 §3.3）
```

**关键设计点**：③ 写入的是**上游撤稿公告的时间**（`retracted_at`），不是本地处理时间——
后者由 `updated_at` 承载。这样「论文何时被撤」与「系统何时知道」两件事不混淆，审计可对账。

### 3.3 ★ 缺口：派生证据（gene/drug_evidence/clock）无处安放「背书已撤稿」

一条 gene 证据行引用了 PMID X，而 X 被撤稿。**gene 行本身没有被撤稿**（它没被撤回，
只是它赖以成立的文献塌了），但它作为「可引用证据」的资格已经受损。

现有 `status` 三态枚举 {active, superseded, retracted} 里**没有第四个位置**：

- 标 `retracted` → 语义错误（基因证据本身没被撤稿，会误导审计）
- 标 `superseded` → 语义错误（superseded 意为「被新版取代」，此处无新版）
- 保持 `active` → **危险**：评测会把一条背书已塌的证据算作「引用正确」，得到虚高的引用正确率

**我们的处置（本轮不改枚举，改在检索期排除）**：

评测取候选集时，把「撤稿传播」写进查询谓词，而不是写进行状态：

```sql
-- 可引用候选 = active ∧ 未撤稿 ∧ 其背书文献未撤稿
SELECT d.*
  FROM evidence_documents d
 WHERE d.status = 'active'
   AND d.doc_type = ANY($1)
   AND NOT EXISTS (                       -- 背书撤稿传播（cite 反查）
         SELECT 1
           FROM evidence_documents up
          WHERE up.status = 'retracted'
            AND up.doc_type = 'literature'
            AND d.cited_by @> ARRAY['pmid:' || up.doi_pmid])
```

代价与收益：
- **收益**：不动 `status` 枚举 = 不引入第四态的语义争议与迁移成本；撤稿传播实时生效
  （不需要级联 UPDATE 派生行）；派生行的历史状态不被污染（仍可说「该基因证据于某日引用了 PMID X」）。
- **代价**：每次候选集查询多一次 GIN 反查（`cited_by @>` 走 `evidence_documents_cited_by_gin`），
  性能开销可接受（候选集规模是百~万级）；且**任何绕过该谓词的查询都会漏掉撤稿传播**——
  因此该谓词必须封装成唯一的取候选入口，禁止各业务方裸写 `WHERE status='active'`。

**留给 0003 的升级选项**（Codex 请裁定）：
- 选项 A（当前）：检索期谓词传播，如上。
- 选项 B：加第四态 `status='invalidated'`（或 `backing_retracted`），撤稿任务级联 UPDATE 派生行。
  语义更显式、可直接索引筛选，但引入枚举扩张 + 级联写放大 + 「何时失效」的时序问题
  （撤稿信号是异步到达的，派生行的失效时刻与上游撤稿时刻之间存在窗口）。
- 选项 C：混合——派生行保持 `active`，但把「背书撤稿」标记写入 `payload`
  （如 `payload->'retraction_watch'`），取候选集时过滤该标记。
  写入轻量、无枚举扩张，但 `payload` 过滤无法走索引（除非加表达式索引）。

**推荐 A**（改动最小、可回滚、无枚举语义争议），并把 B 留作「当撤稿量级大到需要显式筛选时」的升级路径。

### 3.4 其余撤稿路径

- **手动撤稿**：评测或医生发现某条证据不可用时，`retraction_source='manual'` 直接 UPDATE。
  与上游撤稿共用同一套字段与同一套审计口径，不另开表。
- **撤稿通知溯源**：当前 `payload` 未存撤稿公告自身的 PMID/DOI（notice）。
  **这是缺口**，记在 §5——否则事后无法回答「我们据哪份撤稿通知撤的这条」。

---

## 4. 语料实测数据（上一轮实测，语料在 teamserver:/opt/arkbrain/corpus/，未入库）

> 下表是本轮若干设计裁决的**依据**。数字来自实测而非估算，Codex Review 请以此挑战设计。

| 语料 | 实测 | 对设计的影响 |
|---|---|---|
| **Open Genes** | 2410 行；仅 **2406** 个不同 symbol（4 个 symbol 各有 2 条记录）；**88% 落在最低置信级**；34 个顶层键 | ① `doc_key` 不可设唯一 → 普通索引反查；② 88% 最低置信级 → 不能用 `confidence_level` 直接映射 evidence_grade 的五档（否则 88% 证据挤在同一档，分级失去区分度），须做**分级压缩**（见下）；③ 34 键 → payload jsonb 兜底 |
| **DrugAge** | 3423 行；仅 **664** 个不同 pubmed_id（PMID **33008901 独占 449 行**）；按 compound\|species 仅 **1335** 个不同组合（单组合最多 76 行）；15 个 CSV 列；无原生 ID | ① 全表唯一索引必冲突 → `doi_pmid` 部分唯一仅限 literature；② 无原生 ID → `source_id` 用**规范化行内容 sha256** 派生；③ 15 列 → payload |
| **Europe PMC** | 元数据记录 7 个键；`clock_descriptions` 233 行仅 **60** 个不同 doi；**OA 通道可用**（可取全文 XML） | ① 60 个不同 doi 对应 233 行 → clock 类同样不能按 doi 唯一；② OA 通道可用 → 文献类可补全文，提升检索召回（`content_text` 可含摘要/全文片段） |
| **pgvector** | 开发库为 PG 16 官方镜像，**无 pgvector**（实测 `CREATE EXTENSION vector` 不可用） | `embedding` 先用 `real[]` 占位，迁移 0003 改 `vector(N)` + hnsw |

### 4.1 Open Genes 88% 最低置信级的分级映射（必须做压缩，否则分级无意义）

各源 → 五档的映射规则（`grade_basis` 存规则名，供复核回放）：

| 源 | 原始置信度 | → evidence_grade | grade_basis |
|---|---|---|---|
| Open Genes | confidence_level = high | high | `opengenes.confidence_level` |
| Open Genes | confidence_level = moderate | moderate | 同上 |
| Open Genes | confidence_level = low / 其他 | low | 同上 |
| DrugAge | species_strain_sig = true | moderate | `drugage.species_strain_sig` |
| DrugAge | species_strain_sig = false | weakest | 同上 |
| Europe PMC | 系统综述 / meta-analysis | strongest | `europe_pmc.pub_type` |
| Europe PMC | RCT | high | 同上 |
| Europe PMC | 队列/病例对照 | moderate | 同上 |
| Europe PMC | 病例报告/观点 | weakest | 同上 |

**Open Genes 的压缩规则**：原始三档（high/moderate/low）直接映射会把 88% 压进 low 一档。
压缩方案：Open Genes 的 low 档按「是否有独立文献背书」再分为 low 与 weakest——
即 `cited_by` 非空 → low，为空 → weakest。这样五档分布才有区分度，
且 `grade_basis` 记 `opengenes.confidence_level+citation` 以便回放。
**具体阈值待语料实际入库后按分布标定**（本轮不导入语料，不预设数字）。

### 4.2 DrugAge source_id 派生规则（无原生 ID 时的幂等键）

`source_id = sha256(规范化行内容)`，规范化顺序：
`compound | species | strain | sex | lifespan_class | max_lifespan | pubmed_id | ...`（列名固定顺序，
值去首尾空白、内部空白折叠、NULL → 空串、分隔符转义），再 hex 编码。
**理由**：DrugAge 无稳定原生 ID，若用行号则语料重排即全表失效；
内容哈希使「同一行内容」在多次导入间保持同一 identity，与 `checksum` 语义一致
（`checksum` 存 payload 哈希，`source_id` 存规范化关键列哈希——两者可不同，职责不同：
前者判「内容是否变」，后者判「是不是同一条记录」）。

---

## 5. 已知缺口（明确记录，不粉饰）

| # | 缺口 | 影响 | 处置时机 |
|---|---|---|---|
| G1 | **pgvector 不可用**，`embedding` 为 `real[]` 占位 | 无向量检索；维度未定 | 嵌入模型选定后由迁移 0003 改 `vector(N)` + hnsw 索引（**维度未定，故本轮无法定**） |
| G2 | **answer_citations 表不存在** | 引用正确率评测链路①断裂（见 §2.2） | Phase 1 下一张表（0003） |
| G3 | **撤稿传播未落库**（派生证据的「背书已塌」状态无处安放） | 裸查 `status='active'` 会虚高引用正确率 | 本轮用检索期谓词兜（§3.3），Codex 裁定是否升级为第四态 |
| G4 | **撤稿通知自身标识未存**（`payload` 无 notice PMID/DOI） | 无法回答「据哪份撤稿通知撤的这条」 | 0003 增列 `retraction_notice_id` 或写 payload |
| G5 | **`cited_by` 是数组不是关联表** | 无法记录逐字引用片段/引用语境 | 评测要做到「引用是否支持论断」时必须升级为关联表 |
| G6 | **`source_system` CHECK 枚举写死 5 个源** | 新源接入需 ALTER 约束（PG 不支持直接改 CHECK） | 新源接入时同批处理；或 0003 改为独立 `source_systems` 参照表 + 外键 |
| G7 | **`doc_key` 反查返回候选集**（非唯一） | 评测侧必须自行收敛到 1 行 | 取候选集入口统一封装（与 G3 的谓词同一入口） |
| G8 | **无 `answer` 侧时序/版本** | 无法回答「同一问题的不同次回答引用是否一致」 | 待 answer_citations 表定型时一并设计 |
| G9 | **embedding 写入无产出链路** | 字段存在但恒为 NULL | 嵌入模型 + 批处理任务落地时 |
| G10 | **Open Genes 分级压缩的具体阈值未定** | 依赖语料实际分布 | 语料入库后标定（本轮不导入语料） |

---

## 6. 本轮对恢复稿的唯一偏离（明示，供裁定）

恢复稿（`.ai/recovered/0002_evidence_documents.recovered.sql`）的 `content_tsv` 生成表达式为
`evidence_cjk_bigrams(content_text)`——**只索引 content_text，不索引 title**。

**偏离**：`evidence_cjk_bigrams(title || ' ' || content_text)`。

**理由**：任务书要求「插一条 `title='表观遗传时钟与衰老'`，用 `evidence_search_query('遗传')` 必须命中」。
若只索引 content_text，则该行的 content_text 为空 → 检索不到；要么让导入层把 title 复制进
content_text（**隐式契约**，忘了就静默检索不到——最坏的失败模式），要么把 title 提升进索引表达式
（**显式**，行是否可检索不依赖导入层是否记得复制）。选后者。

**代价**：导入层若已把 title 平铺进 content_text，标题词在 tsvector 中重复一次
（只影响 rank 的位置偏移，**不影响命中与否**，已实测：两种路径产出的 tsvector lexeme 集合相同）。

**其余部分与恢复稿逐字一致**（含 6 个索引、2 个 IMMUTABLE 函数、唯一性收窄的全部实测依据）。

---

## 7. 语料实测之外的本轮验证结果

| 验证项 | 方法 | 结果 |
|---|---|---|
| 迁移可执行 | `psql` 在事务内跑 0002 全量 → ROLLBACK | ✅ 无错误（函数/表/索引全建） |
| 迁移幂等 | 连跑两次；`run_migrations` 连跑两次 | ✅ 第二次无新增 |
| CJK 二元切分 | `evidence_cjk_bigrams('表观遗传时钟与衰老')` | ✅ `表观 观遗 遗传 传时 时钟 钟与 与衰 衰老`（重叠 bigram） |
| 中英混排 | `evidence_cjk_bigrams('Telomere shortening 表观遗传')` | ✅ `Telomere shortening 表观 观遗 遗传`（拉丁文原样保留） |
| 中文检索命中 | `content_tsv @@ evidence_search_query('遗传')` | ✅ 命中 1 行 |
| 无关词不误命中 | 同式查 `'CRISPR'` | ✅ 0 行 |
| tsvector lexeme | `to_tsvector('simple', ...)` | ✅ 含 `'遗传':3`（simple 配置下 CJK bigram 完整成词） |

---

## 8. 给 Codex 的挑战清单

1. **§1.4 的推翻条件**是否设得够狠？有没有第 4 条该写没写的？
2. **§2.2 链路①的裁决**：接受「另立 answer_citations 表」，还是认为本表该加 answer 侧外键？
3. **§3.3 撤稿传播**：检索期谓词（选项 A）vs 第四态（选项 B）——倾向哪个？
4. **§6 的偏离**：title 进索引表达式，是否认可？若不认可，是否有更优的第三路
   （如导入层强契约 + 入库校验拒绝 content_text 为空且 title 非空的行）？
5. **§4.1 分级压缩**：Open Genes 88% 最低置信级时的五档压缩规则是否站得住？
6. **§4.2 DrugAge source_id**：sha256(规范化关键列) 作为身份键，是否会因源数据列增删而全表失效？
7. **G1**：嵌入模型未定时 `real[]` 占位，是否该改为 `text`（存原始 JSON）以避免类型二次迁移？
