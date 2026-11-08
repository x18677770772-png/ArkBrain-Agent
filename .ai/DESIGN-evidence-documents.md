# DESIGN — evidence_documents 证据层（Phase 1 数据层第一张表）

> 状态：**R-fix 返工完成**（Codex 挑战评审 F1–F5 已修），待 Codex Verify
> 迁移：`migrations/0002_evidence_documents.sql` + `migrations/0003_evidence_version_fix.sql`
> 入口：`ark-api/evidence_query.py`（`eligible_evidence` / `retract_literature`）
> 测试：`ark-api/test_evidence.py`（15 项，每 run 独占 schema）
> 关联：`.ai/DECISIONS.md` D-004（证据分级）、D-014（证据层表结构裁决）、D-015（返工轮裁决）
> 被评审的原始评审报告：`.ai/REVIEW-evidence-documents.md`（结论：打回，F1–F5 必改）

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
且每张表都要有同名同义的 grade/status/doc_key 列——分表还会把「一次检索要跨六张表」的成本
推到每个调用点，索引维护与口径同步都要乘六。
【勘误】此前本节曾断言「漏建索引会导致静默少召回」，该论证不成立并已撤回：
漏索引的后果首先是**性能下降**，不是静默改变结果集；且跨表 UNION ALL／视图同样能统一查询。
共表裁决不依赖此论据。

**理由 2｜异构字段「多而浅」，拉平成宽表会产出上百个稀疏可空列。**
实测（见 §4）：Open Genes 有 34 个顶层键、DrugAge 有 15 个 CSV 列、Europe PMC 记录有 7 个键。
六类合计若各自拉平，宽度轻松过百列，而每列在六类中的填充率都极低——
一张 100 列、每行有效 8 列的表，扫描与维护成本都会被无效列拖累。
`payload jsonb` 做 schema-less 兜底 + GIN/表达式索引按需提升，是异构数据的标准解法。
【勘误】此前本节曾断言「稀疏宽表让 CHECK 约束写不出来」，该论证不成立并已撤回：
类型条件 CHECK（如 `CHECK (doc_type <> 'gene' OR …)`）在宽表上完全可表达，
见 §1.2 理由 3 与 §3 的约束清单；共表裁决不依赖此论据。

**理由 3｜类型特有约束用局部规则表达，不用拆表。**
真正需要强约束的只有两处，都已用**部分索引**就地表达（而非拆表）：
- 「一篇文献同时只有一个当前版本」→ `doi_pmid_norm` 部分唯一索引
  （仅 `doc_type='literature'` 且 `status='active'`，迁移 0003；
   此前 0002 的写法是对**全部** literature 行唯一，会挡住 v1 superseded → v2 active 的版本并存，
   Codex 已实测复现该冲突）；
- 「同一来源的同一记录不重复导入」→ `(source_system, source_id, source_version)` 全表唯一。

跨类型不一致的必填字段（如 literature 必须有 DOI）用**类型条件 CHECK** 表达即可
（`CHECK (doc_type <> 'literature' OR doi_pmid IS NOT NULL)`），不必拆表。
⚠️ 前提：CHECK 只保证「值域/存在性」，**不保证格式**（如 DOI 串是否合法、
cited_by 前缀是否合法、authors 是否为数组）——这些由导入层负责，见 §5 G12。

**理由 4｜演进路径存在且不需要提前拆。**
若某类型量级独大（如 literature 全量 OA 全文 XML），可在**同一张表**上按 `doc_type` 做
LIST 分区——表名与列不变，查询形态不变。反过来，若现在分表、将来某类型要合并或跨类型反查，
则需要跨表视图或数据迁移。**单表是这个演进方向的终点态。**

⚠️ **分区的真实代价（Codex 实测修正，勿再宣称"索引查询全部不变"）**：
PG 的**分区表唯一约束/唯一索引必须包含全部分区键**。本表的两个唯一性来源
（`evidence_documents_source_uniq` 三元组唯一、`evidence_documents_doi_pmid_active_uidx`
文献实体当前版本唯一）**都不含 `doc_type`** → 按 `doc_type` 做 LIST 分区后，
这两个唯一索引都必须改写为「含 `doc_type`」的形式，即**唯一性语义被分区键稀释**
（同一 `source_id` 可在多个 `doc_type` 下各存一份 active 行）。
Codex 在隔离库事务内建最小模型已实测返回
`unique constraint on partitioned table must include all partitioning columns`。
故分区是**有迁移代价的演进选项**，不是「平滑无感」——真要走这条路，须重做全局身份、
唯一键与引用外键的迁移方案。

### 1.3 反方论据（Codex 请重点挑战这里）与我们的回应

| 反方论点 | 回应 |
|---|---|
| 类型安全丢失，脏数据只能靠 payload 自律 | 接受。真实约束已提升为真实列 + CHECK + 部分唯一索引（理由 3）；payload 里的弱约束由导入层校验 + `checksum` 幂等导入兜底。**若 Codex 认为某类 payload 的必需字段必须强约束化，应指定具体字段与约束，我们再提升为列。** |
| 单表行宽被最宽的类型拉高 | 目前不成立：宽度由 `payload` 而非列决定，且 `payload` 是 TOASTable 的——超长自动外存，不占行内空间 |
| 六类的更新频率/生命周期差异大 | `status` + `source_version` + `updated_at` 已覆盖生命周期差异；更新频率差异在 PG 层不构成拆表理由（MVCC 本就为此设计） |
| 若某类型需要独立备份/归档策略 | 目前无此需求。将来需要时，分区表或 pg_partman 仍可在单表内解决 |

### 1.4 推翻本裁决的触发条件（写下来，避免变成"信仰"）

触发条件必须是**可证伪的**：即「某个可观测指标越过某条阈值」，
而不是「某类型占比高」这种无法证伪的定性说法。
Codex 的挑战意见（已采纳）：**9/10 行属于某类型也超过 90%，不能据此认定成本失控**——
占比本身不是成本证据。以下条件全部写成「指标 + 阈值 + 测量方法」：

1. **绝对体量**：单表行数 > 5,000 万，**且**代表性查询（按 `doc_key` 反查 / 候选集召回）
   的 p95 延迟 > 200ms，**且** `EXPLAIN (ANALYZE, BUFFERS)` 显示已退化为全表扫描
   （有 BUFFERS 读数为证，非估算）。三项同时成立才重开讨论。
2. **查询延迟**：候选集召回（`evidence_eligible_candidates`）的 p95 延迟 > 1s，
   且在**代表性规模**（非空表/单行）下的实测证实索引选择性不足
   —— 空表或单行实测**不构成**百~万级成本可接受的证据。
3. **维护成本**：单表 `VACUUM`/`ANALYZE` 时长 > 每日维护窗口的 30%，
   或膨胀率（`pg_stat_user_tables.n_dead_tup / n_live_tup`）持续 > 0.3
   且 autovacuum 无法在窗口内回收（连续 3 天观测为证）。
4. **权限/隔离**：需要按 `doc_type` 的独立授权（RLS 策略无法表达「按行类型分权」）。
   注意先评估 RLS + 视图 + 权限是否已足够，不必直接拆表。
5. **强约束不可表达**：某类型的必填字段必须由**数据库**拒绝（而非导入层拒绝），
   且类型条件 CHECK（`CHECK (doc_type <> 'literature' OR doi_pmid IS NOT NULL)`）
   确实表达不出来 —— 异构必填**通常**可以用类型条件 CHECK 表达，
   故本条需要给出「CHECK 表达不了」的具体反例才算数。

**不构成触发条件的**（Codex 已挑战，勿再写入）：
- ❌ 某类型行数占比高（如 > 90%）——占比不是成本证据；
- ❌ 「漏建索引会静默少召回」——跨表 UNION ALL／视图同样能统一查询，
  漏索引首先影响的是**性能**，不是召回正确性。

以上阈值是**本轮的初始标定值**：语料尚未入库，无法实测标定（§4 实测只覆盖设计依据，
不含性能基准）。语料入库后须按真实规模复核并更新本节数值 —— 在那之前，
本节阈值是**待标定的承诺**，不是已验证的结论。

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
| ① AI回答 → 引用 | ❌ **不覆盖** | — | 本表没有 answer 侧任何外键。回答→引用的映射必须另建 `answer_citations(answer_id, seq, evidence_id, doc_type, doc_key, doi_pmid, verbatim_span, ...)`。**这是 Phase 1 的下一张表（0004 迁移），不能靠 payload 硬塞**（回答与引用是多值关系，需独立生命周期与去重）。字段规格见 §2.4 |
| ② 引用 → 证据行 | ✅ 覆盖 | `doc_key` + `doc_type` + `evidence_documents_doc_key_idx`；文献另可走 `doi_pmid_norm` 索引 | `doc_key` 非唯一（实测依据见 §4）→ 反查返回**候选集**而非单行。**候选集不自动收敛成一行**（见 §2.5 的撤回承诺）；需要单行时由调用方按 §2.4 的不可变 `evidence_id` 绑定，或显式消歧 |
| ③ 证据行 → 分级/撤稿 | ✅ 覆盖 | `evidence_grade`（五档）、`grade_basis`（分级规则名@版本，可复核）、`status`、`retracted_at`、`retraction_source`、`retraction_notice_id`、`cited_by`/`identifiers_norm`（GIN 反查） | 无。`grade_basis` 存**规则名@版本**（非展开值）**且**分级输入快照（`payload`+`checksum`）被冻结，回放契约见 §2.6 |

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
   **⚠️ 撤回的承诺（Codex F3 挑战，已采纳）**：本节此前写「评测侧须按
   (status='active', source_version 最新) 收敛到一行」——**该承诺不成立，已删除**。
   理由见 §2.5。

2. **`cited_by` 是数组而不是关联表**，本轮刻意保持简单：它服务的是「反向找出引用了某文献的证据行」
   这一单一查询（撤稿级联 + 引用对账），GIN 索引足够；且它随证据行整体读写，无需独立生命周期。
   **代价**：无法记录「引用该文献的哪一段/在什么语境下」，也无法表达引用关系自身的元数据。
   若评测要做到「逐条核对引用是否支持论断」，`cited_by` 必须在 0004 升级为
   `evidence_citations(evidence_id, ref_type, ref_id, span, relation)` 关联表。

3. **`grade_basis` 存规则名@版本**（如 `opengenes.confidence_level@v1`）而非展开后的分值，
   且**分级输入快照（`payload` + `checksum`）写入后被冻结**——使分级可回放复核。
   完整契约见 §2.6。评测基线需要可复现，这与 CJK 分词选 `simple` 而非 `english` 是同一条原则。
   ⚠️ 此前本节写「`grade_basis` 存规则名而非展开值，保证复核时可回放同一规则」——
   **该表述不成立，已更正**：规则名相同但实现更新会漂移，光有规则名无法复现旧分级。

4. **分级五档直接复用 D-004**（strongest > high > moderate > low > weakest），
   不另起炉灶。`source_system` 的 CHECK 枚举目前只有 5 个值（opengenes/drugage/europe_pmc/
   nhanes/biolearn），**新源接入需改 CHECK**（PG 不支持 ALTER CHECK，等价于重建约束）——
   这是一个已知摩擦点，记在 §5。

### 2.4 引用身份：`answer_citations` 字段规格（0004 预留，本轮不建表）

Codex F3 已批准「另立 `answer_citations` 表」的方向，但要求字段能表达
**不可变绑定 + 逐字片段 + 引用时快照 + 歧义显式化**。规格如下（本轮只定契约，不实现）：

| 字段 | 类型 | 语义 |
|---|---|---|
| `answer_id` | FK → answer 侧 | 回答标识 |
| `seq` | int | 回答内引用序号（配合 UNIQUE(answer_id, seq)） |
| `evidence_id` | uuid FK → evidence_documents(id) | **不可变绑定**：指向具体那一行证据（哪一条版本），而非 doc_key |
| `doc_type` / `doc_key` / `doi_pmid` | text | **解析输入**（可空）：当初怎么找到它的，用于审计与重解析，**不作为身份** |
| `verbatim_span` | text | 引用时的**逐字片段**（回答里引的那句话/那段），用于「引用是否真的支持论断」判定 |
| `citation_snapshot` | jsonb | **引用时快照**：当时的 `evidence_grade`/`grade_basis`（含规则版本）/`status`/`cited_by` 等 |
| `resolve_status` | text CHECK | `'resolved'` / `'ambiguous'` / `'unresolved'` —— 歧义**显式标为未解析或多候选**，禁止任挑最新 |
| `resolved_at` | timestamptz | 解析时刻（与 `snapshot` 里的状态同一时点） |

**关键约束**：
- `evidence_id` 是**唯一身份**。doc_key/DOI 只是解析输入，改名/换版本不影响历史引用。
- 快照与 `evidence_id` 并存：既能在**回答当时**复现「引用是否支持论断」，
  又能在**当前**复现「这行现在是否已撤稿/失效」——两问分开裁决，互不替代。
- `resolve_status='ambiguous'` 的行**不得**被评测当成已定位的引用计入分母之外的确定集。

### 2.5 版本收敛：撤回的承诺与替代口径（Codex F3）

**已撤回的承诺**（此前 DESIGN 多处写「按 (status='active', source_version 最新) 收敛到一行」）：
- ✗ 该承诺**不成立**：同 `doc_key` 下可能对应多条**独立**证据（Open Genes 4 个 symbol 各 2 条；
  DrugAge 单组合最多 76 行），取「最新」会把真正被引用的那条**替换成另一条**。
- ✗ `source_version` 是各源自由文本、跨源**无可比排序**（如 'v2' / '2024-03' / 'final'），
  「最新」没有跨源定义。
- ✗ 历史回答引用的行若后来 superseded/retracted，按当前 active 反查会**消失**或**错绑**到后来的新行。

**替代口径（本轮实现）**：
- 版本收敛**只以生命周期状态判定**，不用 `source_version` 排序：
  组内 `status='active'` 的行即当前版本；组内仍有多条 active（异常）时
  **不任挑**，逐条标 `version_resolution='ambiguous_multiple_current'`。
- 分组键 `version_group`：文献按**实体标识符**（归一化主标识符）分组，
  其余按 `source_system|source_id`（同一来源记录）分组 —— 同一记录的不同 `source_version` 同组。
- 需要的单行来自**不可变绑定**（`answer_citations.evidence_id`，见 §2.4），不是运行时反查收敛。
- 取候选一律走**唯一入口** `ark-api/evidence_query.py::eligible_evidence(doc_key, tenant_id=1)`
  （底层 DB 函数 `evidence_eligible_candidates`），禁止各业务方裸写 `WHERE status='active'`
  —— 裸写会漏掉撤稿传播，得到虚高的引用正确率。

### 2.6 分级可回放契约（F3，DB 层已落地）

**契约：分级可回放 = 规则名+规则版本 + 输入快照。**（本轮选择「规则名+版本+输入快照」，
而非「承诺规则不可变性」——前者可验证，后者只是口头承诺。）

| 要素 | 落地形态 | 强制手段 |
|---|---|---|
| 规则名 + 规则版本 | `grade_basis` 固定格式 `<rule_name>@v<version>`（如 `opengenes.confidence_level@v1`） | DB CHECK `evidence_documents_grade_basis_check`；同名不同实现视为不同规则 |
| 输入快照 | 本行 `payload`（源记录全量 JSON）+ `checksum`（其 sha256） | DB CHECK `evidence_documents_checksum_check`（sha256 十六进制格式） |
| 快照不可变 | `payload`/`evidence_grade`/`grade_basis`/`checksum` 四元组写入后不可变 | DB 触发器 `evidence_documents_freeze_grading_trg` → 违规即抛错；修订走「新版本行 + 旧行 superseded」 |

**回放操作**：给定一行证据 → 取 `payload`（快照）与 `grade_basis`（规则名@版本）→
对该 payload 跑该版本规则 → 应得回同一 `evidence_grade`。四元组被冻结保证输入不变；
规则名带版本保证实现不变。**两者缺一，回放不成立**（这正是此前「规则名保证可回放」错在哪）。

**代价明示**：payload 不可就地补写（例如补撤稿通知 ID）→ 故另设 `retraction_notice_id` 独立列；
修订内容一律走新版本行，与版本链语义一致。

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
  ② 定位受影响的**文献版本行**
     a. 文献本体：文献实体的标识符集合含 X 且 doc_type='literature' 且 status='active'
        → 走 evidence_documents_identifiers_norm_gin（GIN 数组重叠）✅
        → 走 ark-api/evidence_query.retract_literature(ref) ✅
     b. 派生证据：**不在本步写**（见 ④）
                    │
  ③ 写入留痕（只作用于文献版本行）
     UPDATE evidence_documents
        SET status='retracted',
            retracted_at = <撤稿公告时间>,
            retraction_source = 'europe_pmc',
            retraction_notice_id = <notice_pmid>,
            updated_at = now()
      WHERE doc_type='literature'
        AND status='active'
        AND identifiers_norm && ARRAY[evidence_cite_norm(X)];
                    │
  ④ 派生证据的连带失效 = **检索期排除**，不写派生行的 status
     → 见 §3.3 与唯一入口 evidence_eligible_candidates()
```

**关键设计点 1**：③ 写入的是**上游撤稿公告的时间**（`retracted_at`），不是本地处理时间——
后者由 `updated_at` 承载。这样「论文何时被撤」与「系统何时知道」两件事不混淆，审计可对账。

**关键设计点 2（Codex F2b，必改项）**：③ 的 UPDATE **只作用于文献版本行**
（`doc_type='literature'`）。派生证据行（gene/drug_evidence/clock）**绝不被写成
`status='retracted'`** —— 那是**伪写**：派生行本身没被撤稿，只是它赖以成立的文献塌了，
伪写会让审计误以为「该基因证据自身被撤稿」，也会污染生命周期语义。
派生行的失格在**取候选时**排除（§3.3）。

**关键设计点 3（Codex F2，必改项）**：② 的标识符匹配走**归一化 + 别名集合**：
`identifiers_norm` = 归一化主标识符 ∪ 归一化别名（`alt_ids`），两侧都经
`evidence_cite_norm()` 剥 `pmid:`/`pubmed:`/`doi:` 前缀并小写化。
此前 DESIGN 的谓词只拼 `'pmid:'||up.doi_pmid`，导致 `cited_by` 里存 `'doi:'` 的引用
**全部漏排**（Codex 已实测复现：撤稿后派生证据仍被当作可引用）。

### 3.3 ★ 缺口：派生证据（gene/drug_evidence/clock）无处安放「背书已撤稿」

一条 gene 证据行引用了 PMID X，而 X 被撤稿。**gene 行本身没有被撤稿**（它没被撤回，
只是它赖以成立的文献塌了），但它作为「可引用证据」的资格已经受损。

现有 `status` 三态枚举 {active, superseded, retracted} 里**没有第四个位置**：

- 标 `retracted` → 语义错误（基因证据本身没被撤稿，会误导审计）
- 标 `superseded` → 语义错误（superseded 意为「被新版取代」，此处无新版）
- 保持 `active` → **危险**：评测会把一条背书已塌的证据算作「引用正确」，得到虚高的引用正确率

**我们的处置（Codex 裁定选项 A：保留三态 + 统一检索资格谓词，本轮已落地）**：

**本轮不是「只在文档里写个谓词」** —— 谓词落成**唯一可执行入口**：
DB 函数 `evidence_eligible_candidates(doc_key, tenant_id, doc_types)`
（迁移 0003）+ Python 门面 `ark-api/evidence_query.py::eligible_evidence(doc_key, tenant_id=1)`。
**业务方一律调这个入口，禁止裸写 `WHERE status='active'`**（裸写会漏掉撤稿传播 → 引用正确率虚高）。

```sql
-- 可引用候选 = active ∧ 未撤稿 ∧ 其背书文献实体未撤稿
--             ∧ 本行所属文献实体未撤稿
-- 两侧都走归一化集合（cited_by_norm / identifiers_norm），pmid: 与 doi: 两种前缀都能命中
SELECT ...
  FROM evidence_documents d
 WHERE d.status = 'active'
   AND NOT EXISTS (                    -- 传播①：引用侧
         SELECT 1
           FROM evidence_documents up
          WHERE up.doc_type = 'literature'
            AND up.status = 'retracted'
            AND up.identifiers_norm && d.cited_by_norm)
   AND NOT EXISTS (                    -- 传播②：实体侧
         SELECT 1
           FROM evidence_documents up
          WHERE up.doc_type = 'literature'
            AND up.status = 'retracted'
            AND d.doc_type = 'literature'
            AND up.identifiers_norm && d.identifiers_norm)
```

传播② 的语义：v1 被撤稿后，即使 v2 还是 active 也不可引用 —— **实体已失效，不是版本失效**。
一条证据有多篇背书时，**任一**背书被撤稿即失去资格（本轮取保守口径：
保守排除 ≠ 认定所有论断已被推翻，两问分开裁决，见 §2.4）。

代价与收益：
- **收益**：不动 `status` 枚举 = 不引入第四态的语义争议与迁移成本；撤稿传播实时生效
  （不需要级联 UPDATE 派生行）；派生行的历史状态不被污染（仍可说「该基因证据于某日引用了 PMID X」）。
- **代价 1**：每次候选集查询多一次 GIN 反查（`identifiers_norm &&` 走
  `evidence_documents_identifiers_norm_gin`）。**性能未经代表性规模实测**——
  空表/单行实测不证明百~万级成本可接受（Codex F4 已挑战），须用
  `EXPLAIN (ANALYZE, BUFFERS)` 在代表性规模上验证后回填本节。
- **代价 2**：任何绕过该入口的查询都会漏掉撤稿传播 —— 故入口唯一 + 禁止裸写，
  这是**约定 + 代码组织**保证的，不是 DB 强制（裸写 SQL 仍能绕过）。
  本轮已把它固化为：谓词只在 DB 函数里实现一份（Python 侧不复制逻辑，避免两处漂移）。

**升级选项（留待后续，Codex 已裁定本轮走 A）**：
- 选项 B：加第四态 `status='invalidated'`（或 `backing_retracted`），撤稿任务级联 UPDATE 派生行。
  语义更显式、可直接索引筛选，但引入枚举扩张 + 级联写放大 + 「何时失效」的时序问题
  （撤稿信号是异步到达的，派生行的失效时刻与上游撤稿时刻之间存在窗口）。
- 选项 C：混合——派生行保持 `active`，但把「背书撤稿」标记写入独立列，
  取候选集时过滤该标记。写入轻量、无枚举扩张，但列过滤需表达式索引。

**已采纳 A**（改动最小、可回滚、无枚举语义争议），并把 B 留作「当撤稿量级大到需要显式筛选时」的升级路径。

### 3.4 其余撤稿路径

- **手动撤稿**：评测或医生发现某条证据不可用时，`retraction_source='manual'` 直接 UPDATE。
  与上游撤稿共用同一套字段与同一套审计口径，不另开表。
- **撤稿通知溯源**：**本轮已关闭该缺口**（原 G4）——新增独立列 `retraction_notice_id`
  （迁移 0003），由 `evidence_query.retract_literature(ref, notice_id=...)` 在撤稿写入时落库，
  事后可回答「我们据哪份撤稿通知撤的这条」。
  注：不能写进 `payload`——payload 是分级输入快照，已被冻结触发器设为不可变（§2.6）。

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
| Open Genes | confidence_level = high | high | `opengenes.confidence_level@v1` |
| Open Genes | confidence_level = moderate | moderate | 同上 |
| Open Genes | confidence_level = low / 其他 | low | 同上 |
| DrugAge | species_strain_sig = true | moderate | `drugage.species_strain_sig@v1` |
| DrugAge | species_strain_sig = false | weakest | 同上 |
| Europe PMC | 系统综述 / meta-analysis | strongest | `europe_pmc.pub_type@v1` |
| Europe PMC | RCT | high | 同上 |
| Europe PMC | 队列/病例对照 | moderate | 同上 |
| Europe PMC | 病例报告/观点 | weakest | 同上 |

⚠️ `grade_basis` 现强制 `<rule_name>@v<version>` 格式（DB CHECK，见 §2.6），
上表已按此格式书写 —— 规则名不带版本**写不进去**。

**Open Genes 的压缩规则**：原始三档（high/moderate/low）直接映射会把 88% 压进 low 一档。
压缩方案：Open Genes 的 low 档按「是否有独立文献背书」再分为 low 与 weakest——
即 `cited_by` 非空 → low，为空 → weakest。这样五档分布才有区分度，
且 `grade_basis` 记 `opengenes.confidence_level+citation@v1` 以便回放。
**具体阈值待语料实际入库后按分布标定**（本轮不导入语料，不预设数字）。

⚠️ **该压缩依据不严谨（Codex 已挑战，记为 G14）**：`cited_by` 非空**不等于**「有独立文献背书」——
可能是重复引用、已撤稿的引用、无关引用，或不支持该论断的引用。
故本轮**不实现**分级压缩，只保留映射规则表；压缩实现推迟到语料入库后，
按明确的质量标准重新定义。88% 落在最低置信级**可以是数据质量的真实反映**，
不得为让分布好看而调整等级；low→weakest 的保守降级也须基于明确质量标准。
另注：系统综述**不能仅凭 `pub_type` 自动等于最高可信度**，映射表须经人工复核后才生效。

### 4.2 DrugAge source_id 派生规则（无原生 ID 时的幂等键）

`source_id = sha256(规范化行内容)`，规范化顺序：
`compound | species | strain | sex | lifespan_class | max_lifespan | pubmed_id | ...`（列名固定顺序，
值去首尾空白、内部空白折叠、NULL → 空串、分隔符转义），再 hex 编码。
**理由**：DrugAge 无稳定原生 ID，若用行号则语料重排即全表失效；
内容哈希使「同一行内容」在多次导入间保持同一 identity，与 `checksum` 语义一致
（`checksum` 存 payload 哈希，`source_id` 存规范化关键列哈希——两者可不同，职责不同：
前者判「内容是否变」，后者判「是不是同一条记录」）。

⚠️ **边界（Codex 已挑战）**：内容哈希适合作为「**固定规范下的行内容身份**」，
**不天然等于跨修订的稳定实体身份**。字段增删、规范化规则变更、NULL 与空串的合并
都会改变哈希 → 同一实体换个修订就换 ID。导入前须**固定**：字段白名单、编码/转义/缺失值规则、
canonicalization 版本号。内容修订导致换 ID 时，另行定义跨快照匹配、消失行及 superseded 策略。
**导入器可后置，但不得声称该哈希已解决稳定版本链**。

---

## 5. 已知缺口（明确记录，不粉饰）

| # | 缺口 | 影响 | 处置时机 |
|---|---|---|---|
| G1 | **pgvector 不可用**，`embedding` 为 `real[]` 占位 | 无向量检索；维度未定 | 嵌入模型选定后由迁移 0004 改 `vector(N)` + hnsw 索引（**维度未定，故本轮无法定**） |
| G2 | **`answer_citations` 表不存在** | 引用正确率评测链路①断裂（见 §2.2） | Phase 1 下一张表（0004）；字段规格已定，见 §2.4 |
| G3 | **撤稿传播未落库为行状态**（派生证据的「背书已塌」不在 `status` 里） | 裸查 `status='active'` 会虚高引用正确率 | **本轮已用检索期谓词落地**（§3.3，DB 函数 + Python 唯一入口 `eligible_evidence`）；Codex 已裁定保留三态不升第四态 |
| G4 | ~~撤稿通知自身标识未存~~ | — | **本轮已关闭**：新增 `retraction_notice_id` 列（迁移 0003），`retract_literature()` 写入 |
| G5 | **`cited_by` 是数组不是关联表** | 无法记录逐字引用片段/引用语境 | 评测要做到「引用是否支持论断」时必须升级为关联表（0004+） |
| G6 | **`source_system` CHECK 枚举写死 5 个源** | 新源接入需 ALTER 约束（PG 不支持直接改 CHECK） | 新源接入时同批处理；或改为独立 `source_systems` 参照表 + 外键 |
| G7 | **`doc_key` 反查返回候选集**（非唯一） | **不再要求「收敛到 1 行」**（见 §2.5，该承诺已撤回） | 取候选集走统一入口 `eligible_evidence`；需要单行时靠 `answer_citations.evidence_id` 不可变绑定（0004） |
| G8 | **无 `answer` 侧时序/版本** | 无法回答「同一问题的不同次回答引用是否一致」 | 待 answer_citations 表定型时一并设计（§2.4 已含 `citation_snapshot` / `resolved_at`） |
| G9 | **embedding 写入无产出链路** | 字段存在但恒为 NULL | 嵌入模型 + 批处理任务落地时 |
| G10 | **Open Genes 分级压缩的具体阈值未定** | 依赖语料实际分布 | 语料入库后标定（本轮不导入语料） |
| G11 | **未加「同一来源记录至多一条 active」的全局唯一索引** | 某些源若 `source_id` 语义是「按文献」而非「按记录」，版本收敛会误判 | 读取期检测（`version_resolution='ambiguous_multiple_current'`）先兜；语料入库后按实际 `source_id` 语义裁定是否升级为 DB 约束（迁移 0003 注释已记） |
| G12 | **CHECK 不保证格式**：DOI 串是否合法、`cited_by` 前缀是否合法、`authors` 是否为数组 | 脏数据可入库 | 由导入层负责（本轮不建导入器）；如需 DB 强制须增 CHECK 或改用域类型 |
| G13 | **撤稿传播的 GIN 反查性能未经代表性规模实测** | 候选集查询开销未知 | 语料入库后用 `EXPLAIN (ANALYZE, BUFFERS)` 在百~万级实测并回填 §3.3 性能结论 |
| G14 | **分级压缩依据「`cited_by` 非空」不严谨** | 非空 cited_by 不等于「有独立文献背书」（可能是重复/无关/不支持该论断的引用） | 分级实现推迟到语料入库后，按明确质量标准重新定义（见 §4.1 备注） |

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

**其余部分与恢复稿的**有效 SQL 逻辑**一致**（2 个 IMMUTABLE 函数、来源三元组唯一性收窄的全部实测依据）。

⚠️ **更正（Codex 实测核对）**：本节此前写「其余部分与恢复稿**逐字一致**（含 **6 个索引**…）」——
两处都不准确，已更正：
- 「逐字一致」不成立：`diff -u` 对恢复稿与本仓 0002 实际返回差异（注释增补 +
  上面的 title 索引表达式改动 + 一处 `cited_by` 列注释措辞），
  应表述为「**其余有效 SQL 逻辑一致**」。
- 「6 个索引」不成立：0002 实际建 **8 个索引**（7 个显式 `CREATE INDEX` + 1 个主键索引
  `evidence_documents_pkey`）。恢复稿同样是 7 显式 + 1 主键。
  **迁移 0003 之后本表共 12 个索引**（11 显式 + 1 主键）——新增的是
  `doi_pmid_active_uidx`（替换掉旧的 `doi_pmid_uidx`）、`doi_pmid_norm_idx`、
  `cited_by_norm_gin`、`identifiers_norm_gin`、`version_group_idx`。

---

## 7. 本轮验证结果

### 7.1 迁移与结构

| 验证项 | 方法 | 结果 |
|---|---|---|
| 迁移可执行 | `psql` 全量跑 0001→0002→0003 | ✅ 无错误（函数/表/索引/约束/触发器全建） |
| 迁移幂等 | 0003 连跑两次；`run_migrations` 连跑两次 | ✅ 第二次无新增、对象无重复 |
| 遗留重载清理 | 在「已有旧签名 (text,smallint,text[])」的库上跑 0003 | ✅ 旧签名被删，只剩 (text,integer,text[]) 一个，无二义 |
| 表结构核对 | `pg_indexes`/`pg_constraint`/`information_schema.columns`（public schema 实测） | **12 索引、33 列、6 个 CHECK 约束 + PK + FK**。六个 CHECK：`doc_type_check` / `source_system_check` / `evidence_grade_check` / `status_check` / **`checksum_check`（`^[0-9a-f]{64}$`，此前实测表漏记）** / `grade_basis_check`（`<rule>@v<N>` 格式，0003 引入） |
| CJK 二元切分 | `evidence_cjk_bigrams('表观遗传时钟与衰老')` | ✅ `表观 观遗 遗传 传时 时钟 钟与 与衰 衰老`（重叠 bigram） |
| 中英混排 | `evidence_cjk_bigrams('Telomere shortening 表观遗传')` | ✅ `Telomere shortening 表观 观遗 遗传`（拉丁文原样保留） |
| 中文检索命中 | `content_tsv @@ evidence_search_query('遗传')` | ✅ 命中（title-only 行） |
| 无关词不误命中 | 同式查 `'CRISPR'` | ✅ 0 行 |

### 7.2 F1/F2/F3 回归（对照 Codex 复现脚本）

| 场景 | Codex 原实测 | 本轮结果 |
|---|---|---|
| v1 superseded → v2 active 插入 | ❌ `duplicate key ... evidence_documents_doi_pmid_uidx` | ✅ 两条并存（v1 superseded / v2 active） |
| 同实体第二条 active | （未覆盖） | ✅ 被拒，`UniqueViolationError` + 约束名 `evidence_documents_doi_pmid_active_uidx` |
| 历史版本按 id 定位 | （未覆盖） | ✅ 仍可按 id 取回，status/source_version 完整 |
| 撤稿后 `cited_by={'doi:…'}` 的派生行 | ❌ 仍返回为可引用 | ✅ 候选集 0 条 |
| 撤稿后 `cited_by={'pmid:…'}` 的派生行 | （未覆盖） | ✅ 候选集 0 条 |
| 撤稿传播（别名标识符） | （未覆盖） | ✅ 候选集 0 条 |
| 未受影响的派生行（对照） | （未覆盖） | ✅ 仍可引用（防「一刀切全排除」） |
| 撤稿写入的作用范围 | （未覆盖） | ✅ 只改文献行；派生行 status 仍为 active、无撤稿留痕 |
| `grade_basis` 缺规则版本 | （未覆盖） | ✅ 被拒，`CheckViolationError` + 约束名 `evidence_documents_grade_basis_check` |
| 分级四元组改写 | （未覆盖） | ✅ 被触发器拒绝（`RaiseError`） |

### 7.3 测试

- **15 项测试全绿**（`ark-api/test_evidence.py`，pytest 与脚本双模式均可跑）。
- **测试隔离**：每次 run 独占一个 schema（`pytest_ev_<uuid4>`，连接 `search_path` 钉住），
  迁移与全部查询都在该 schema 内，结束整体 DROP；
  与 `public` 及其它 run 完全隔离，既不误删真实语料也不互相踩踏。
  **实测**：3 个测试进程并发跑，15/15 全绿、互不干扰；跑完 `information_schema.schemata`
  中 `pytest_ev_%` 计数为 0，`public.evidence_documents` 行数为 0（未被触碰）。
- **负向断言精确化**：负向用例断言 `asyncpg.UniqueViolationError` /
  `asyncpg.CheckViolationError` / `asyncpg.exceptions.RaiseError`
  **及其约束名**，不再「抛了任意异常就算约束生效」。

### 7.4 本轮**未**验证的（不粉饰）

- **性能未实测**：撤稿传播的 GIN 反查开销、候选集召回延迟均**未**在代表性规模（百~万级）
  测过。空表/单行实测不证明规模下的成本可接受（记为 G13）。
- **真实导入幂等未测**：本轮**没有**导入器，也**没有** checksum UPSERT 链路。
  测试覆盖的是「同来源三元组重复插入被唯一索引拒绝」，
  这**不等于**「重复导入不产生新行」的完整幂等（那是导入器职责）。
- **语料未入库**：Open Genes 88% 分级压缩阈值（§4.1）仍未标定。

---

## 8. 给 Codex 的挑战清单

1. **§1.4 的推翻条件**是否设得够狠？阈值是「指标+阈值+测量方法」，但阈值本身是**待标定的承诺**
   （语料未入库，无法实测）——这个「未验证的阈值」是否可接受？
2. **§2.2 链路①的裁决**：接受「另立 answer_citations 表」+ §2.4 的字段规格
   （`evidence_id` 不可变绑定 + `verbatim_span` + `citation_snapshot` + `resolve_status` 歧义显式化）吗？
3. **§3.3 撤稿传播**：已按选项 A 落地为唯一入口（DB 函数 + Python 门面）。
   传播②（实体侧：v1 撤稿后 v2 即使 active 也不可引用）是否过严？
   保守排除是否被正确表述为「不等于所有论断均已被推翻」？
4. **§6 的偏离**：title 进索引表达式，是否认可？
5. **§4.1 分级压缩**：`cited_by` 非空当「独立文献背书」不严谨（G14）——
   在阈值未标定前，是否应整条延后到语料入库后再实现？
6. **§4.2 DrugAge source_id**：sha256(规范化关键列) 作为身份键，
   是否会因源数据列增删而全表失效？
7. **G1**：嵌入模型未定时 `real[]` 占位，是否该改为 `text`（存原始 JSON）以避免类型二次迁移？
8. **F1 去重边界**：为何选「部分唯一索引 WHERE status='active'」而非
   `(doi_pmid, source_version)` 复合唯一（理由见迁移 0003 注释）——是否认可该裁定？
9. **F3 可回放契约**：选「规则名@版本 + 输入快照」并由 DB CHECK/触发器强制，
   代价是 payload 不可就地补写（须走新版本行）——该代价是否可接受？
