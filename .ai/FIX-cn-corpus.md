# 中文文献语料补全与入库 — 实测报告

日期：2026-11-13
执行：Claude（开发）+ Hermes（收割验证）
分支：agent-79fc1f23 → main `5cc1693`

> 本文所有数字均为真实实测输出。凡"预计""应该"一律替换为实测值；测不出来的明确标注为未验证。

---

## 一、问题是什么

`corpus/literature-cn/literature-sample5000.jsonl` 有 5,000 条中文文献（`language=chi`），存在两个缺陷：

1. **`abstract` 字段 5,000 条全为空** —— RAG 没有摘要就无法生成有效回答
2. **从未入库** —— 数据库中中文条目数 = 0

### 根因不是「抓漏了」，是「没要」

原始抓取用的是 `resultType=lite`。**lite 不返回 `abstractText`**。
所以补全的正确方法是：按标识符回 Europe PMC 取 `resultType=core`。

---

## 二、补全结果（全量 5,000 条真实数据）

### 2.1 标识符结构（决定了查询方式）

| `_raw.source` | 条数 | 可查键 | 查询式 |
|---|---|---|---|
| MED | 4,259 | pmid | `EXT_ID:{pmid} AND SRC:MED` |
| CBA | 728 | `_raw.id` | `EXT_ID:{id} AND SRC:CBA` |
| PMC | 13 | pmcid | `EXT_ID:{pmcid} AND SRC:PMC` |

**741 条记录 pmid 为空**（CBA/PMC 源）。

### 2.2 关键护栏：必须校验回包 id

若照抄 `EXT_ID:{pmid} AND SRC:MED` 而 pmid 为空，查询会退化成宽泛检索。
**实测**：空 pmid 查询返回了完全无关的记录——

> 《Enhancing Manufacturing Precision: Leveraging Motor Currents Data of Computer Numerical Control...》(id 39796960)

因此导入器强制校验回包 `id` 与 `source`，不符即判 `not_found`。这是正确性护栏，不是可选优化。

### 2.3 补全统计（实测）

| 指标 | 数值 |
|---|---|
| 处理总数 | 5,183（含 CBA/PMC 额外 id） |
| status=ok | 4,881 |
| status=no_abstract | 302 |
| 输出文件条数 | 5,000 |
| abstract 非空 | 4,704（94.1%） |
| 摘要平均长度 | 1,458 字符（80 ~ 14,880） |
| 全量耗时 | 11.4 分钟（并发 8 路） |
| **abstract 含中文字符** | **181 条（3.7%）** |

---

## 三、核心发现：Europe PMC 对中国期刊只给英文摘要

**这不是我们的抓取问题，是数据源本身的限制。**

### 3.1 实测证据

| 检验 | 结果 |
|---|---|
| PMID 42927958《中华医学杂志》中文标题 | `abstractText` = "Aging is frequently accompanied by a variety of symptoms..."（英文） |
| CBA 库 id=640314 | `abstractText` = "D-galactose induced aging model was established..."（英文） |
| 全量 5,000 条含中文摘要 | 181 条（3.7%） |

期刊向 MED 提交的是英文题录，中文原文只在期刊官网/付费库。

### 3.2 真中文的唯一来源：PMC OA 全文 XML

接口：`https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML`

**实测 PMC13534516**（《口腔衰老：增龄性改变及其与全身衰老的关联》，四川大学华西口腔医院）：
- 全文 XML 67,837 字符，中文字符 8,137 个，中文段落 459 段
- `<abstract>` 节点是完整中文原文：
  > "衰老并非由单一事件驱动，而是遗传稳定性下降、表观遗传调控异常、代谢失衡以及细胞应激反应紊乱等多种机制共同作用的结果..."

### 3.3 但真中文有物理上限：183 条

| 检验 | 结果 |
|---|---|
| 语料中有 `pmcid` 的记录 | 633 条 |
| **`isOpenAccess=Y`** | **183 条** ← 这才是真中文物理上限 |
| 抽样 40 条 `fullTextXML` 实测 | 17 条拿到摘要，**17 条全含中文**（拿到即中文） |
| 失败 23 条原因 | HTTP 500，检查均为 `isOpenAccess=N`（非 OA 无开放全文） |

**结论：183 就是上限。不是抓得不够，是数据源只开放这么多。**

---

## 四、入库结果

### 4.1 三层分级（按内容质量分开）

| `source_system` | 条数 | 内容 |
|---|---|---|
| `cn_journal_zh` | **183** | 真中文（title + abstract 都是中文） |
| `cn_journal_en` | 4,527 | 英文摘要 |
| `cn_journal_meta` | 290 | 仅元数据（无摘要） |
| 合计 | 5,000 | |

**为什么分三层而不是一个**：检索用途完全不同。中文提问只能命中有真中文的那层，
`WHERE source_system='cn_journal_zh'` 一句就能路由，不必每次扫 payload 猜语种。

### 4.2 全库状态（导入后）

```
   doc_type    |  source_system  | count
---------------+-----------------+-------
 literature    | cn_journal_en   |  4527
 drug_evidence | drugage         |  3416
 gene          | opengenes       |  2410
 literature    | cn_journal_meta |   290
 clock         | europe_pmc      |   233
 literature    | cn_journal_zh   |   183
 literature    | europe_pmc      |     5
```

**总库 6,064 → 11,064，原有数据零变动。**

### 4.3 幂等验证（实测）

复跑导入器 `--sources literature_cn`：

```
写入: 新增 0 / 更新 100 / 内容已变跳过 0
库内 evidence_documents 总行数: 11064
```

**新增 0，幂等成立。**

---

## 五、中文检索实测（核心功能验证）

用 `evidence_search_query()`（内部 = `plainto_tsquery('simple', evidence_cjk_bigrams(q))`）：

| 查询 | 命中条数 |
|---|---|
| 「糖尿病」 | 70 |
| 「衰老」 | 50 |
| 「线粒体」 | 38 |
| 「表观遗传」 | 33 |
| 「口腔」 | 16 |
| 「长寿」 | 9 |

命中均来自 `cn_journal_zh` 层，主题对口长寿医学：
- 《口腔衰老：增龄性改变及其与全身衰老的关联》
- 《AI 与长寿医学的交叉融合》
- 《cGAS-STING 介导的慢性炎症机制》
- 《细胞衰老的系统性重编程》

### 5.1 主题相关性量化

181 条真中文的主题分布（可多重命中）：

| 主题 | 条数 | 占比 |
|---|---|---|
| 肿瘤 | 68 | 38% |
| 炎症/免疫 | 62 | 34% |
| 代谢/糖尿病 | 59 | 33% |
| 衰老/抗衰 | 55 | 30% |
| 心血管 | 34 | 19% |
| 神经/脑 | 31 | 17% |
| NAD/线粒体 | 15 | 8% |
| 表观遗传时钟 | 10 | 6% |
| 肌少症/衰弱 | 8 | 4% |
| 长寿干预 | 4 | 2% |
| 菌群 | 4 | 2% |

**命中至少一个核心长寿主题：73 条 / 181（40.3%）**
其余约 60% 是临床专科内容（取栓、肺癌、颈椎、人工胰腺、压力性损伤护理）——有余量但非核心。

---

## 六、schema 变更

### `migrations/0005_evidence_cn_corpus.sql`

**编号说明**：原拟 0004，但 main 已合入 Codex 的 `0004_answer_citations.sql`（`b4b88a6`），
两个 0004 会在 `schema_migrations` 撞车，故改号 0005。应用顺序 0001→0002→0003→0004→0005。

**与 `answer_citations` 的依赖关系：无。** 本迁移只 ALTER `evidence_documents` 的 `source_system` CHECK 约束。

**解决什么**：0002 给 `source_system` 建了枚举 CHECK，中文语料必须与现有 `europe_pmc` 区分开，
否则同一 `(source_system, source_id, source_version)` 与既有行撞车，且"这批从哪来"无法回溯。

**踩到的坑**：`evidence_documents_doi_pmid_active_uidx`
（`UNIQUE doi_pmid_norm WHERE doc_type='literature' AND status='active'`）会在
同一篇论文的层级变化（en→zh）时撞车。导入器为此实现 `_retire_other_tier()`，
写新层前先把旧层置为 `superseded`。

**另一项判断**：三源标识符全空的行（会退化成内容哈希派生 id）在**导入层直接拒绝**，
不静默落库——那种行无法回溯到源库标识，且哈希会随任何字段变动而变。

---

## 七、测试

| 测试文件 | 项数 | 状态 |
|---|---|---|
| `test_ingest_cn.py` | 16 | PASS |
| `test_enrich_abstracts.py` | 619 行 | PASS |
| 联合回归（含 0004/评测器/evidence） | **114** | **PASS** |

复跑命令：
```
cd ark-api && env -i HOME=/root PATH=/usr/bin:/bin /usr/bin/python3 \
  -m pytest test_ingest_cn.py test_enrich_abstracts.py \
    test_answer_citations_migration.py test_evaluate_citations.py test_evidence.py -q
```

---

## 八、未验证 / 已知限制（不粉饰）

1. **真中文只有 183 条** —— 这是数据源上限，不是工程问题。训练中文医疗模型远远不够。
2. **未做中文摘要的规模化补充** —— 万方 APPCODE 已加入待办，是唯一规模化路径。
3. **`cn_journal_en` 层的 4,527 条英文摘要未做质量抽检** —— 只验证了 49/50 抽样无串错，全量未逐条核。
4. **翻译模型反译方案未采用** —— 医疗场景引入翻译误差风险高，明确不做。
5. **OpenAlex 补中文标题未实施** —— 实测 OpenAlex 中文标题覆盖不齐（抽样 0-6/10），且摘要多为英文，暂不用。

---

## 九、下一步建议

1. **申请万方 APPCODE**（待用户操作，已入 TODO + cron 提醒 11-16 起每 3 天）
2. **OpenAlex 补中文标题做元数据层** —— 免费，可测
3. **评测链路挂到真实回答** —— `answer_citations` 表已建但无写入器（Codex 标为 P2）
