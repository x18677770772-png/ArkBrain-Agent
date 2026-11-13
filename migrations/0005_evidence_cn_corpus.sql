-- 0005_evidence_cn_corpus.sql — 中文文献语料（corpus/literature-cn）入库所需的 schema 放开
-- 前置：0001_init.sql + 0002_evidence_documents.sql + 0003_evidence_version_fix.sql
--       + 0004_answer_citations.sql（已记账，runner 跳过）
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）
--
-- 【编号说明】
--   本迁移原拟编号 0004，但 main 分支已合入 Codex 交付的
--   0004_answer_citations.sql（commit b4b88a6，answer_citations 表），
--   两个 0004 会在 schema_migrations 记账表撞车，故改号为 0005。
--   应用顺序因此为 0001 → 0002 → 0003 → 0004(answer_citations) → 0005(本迁移)。
--
-- 【与 answer_citations 的依赖关系】
--   **无**。本迁移只 ALTER evidence_documents 的 source_system CHECK 约束；
--   answer_citations 表由 0004 独立创建，两边不互相引用，也不共享列。
--   顺序上 0005 在 0004 之后纯属编号结果，不构成依赖。
--
-- 【本迁移解决什么】
--   0002 给 source_system 建了枚举 CHECK：
--       CHECK (source_system IN ('opengenes','drugage','europe_pmc','nhanes','biolearn'))
--   中文文献语料（5,000 条 language=chi，来自 Europe PMC 但与现有 europe_pmc 语料是
--   **不同的采集批次**：literature-cn/ 目录，摘要经 ark-api/enrich_abstracts.py 回补）
--   必须与现有 europe_pmc 文献行区分开 —— 否则同一 (source_system, source_id, source_version)
--   三元组会与既有 europe_pmc 文献行撞车，且「这批中文文献从哪来」在库里无法回溯。
--
-- 【为什么是三个枚举值（cn_journal_zh / cn_journal_en / cn_journal_meta）而不是一个】
--   这批语料的关键事实（2026-11-13 实测，全量 5,000 条）：
--     · Europe PMC 的 search 接口对中国医学期刊只给**英文翻译版**摘要
--       （期刊向 MED 提交的是英文题录），中文原文只在期刊官网/付费库里；
--     · 唯独有真中文的是 183 条 OA 记录 —— 其 PMC 全文 XML 里有中文 <abstract>。
--   故同一批语料里同时存在「有真中文」「只有英文摘要」「连摘要都没有」三种内容状态，
--   而它们的**检索用途完全不同**：中文提问只能命中有真中文的那层。
--   把内容层级放进 source_system，检索侧一句 WHERE source_system='cn_journal_zh'
--   就能路由，不必每次扫 payload 猜语种（payload 是冻结列，还不可改）。
--
--   代价（已知并接受）：同一篇论文的层级可能随「中文摘要是否补到」而变化
--   （en -> zh）。导入器为此在写新层之前先把旧层的行置为 superseded，
--   否则同一 doi_pmid_norm 会在 evidence_documents_doi_pmid_active_uidx
--   （UNIQUE doi_pmid_norm WHERE doc_type='literature' AND status='active'）上撞车。
--   见 ark-api/evidence_ingest.py 的 _retire_other_tier()。
--
-- 【为什么是「加枚举值」而不是「放宽 CHECK」】
--   放宽成自由文本会让 source_system 失去判别力（写错一个字母不会报错，
--   而 source_system 参与 version_group 分组与撤稿传播的判别）。
--   枚举 CHECK 是「新增几个已知来源」的最小改动：老数据一行不动，
--   既有 CHECK 约束语义（来源必须是已知集合之一）保持不变。
--
-- 【不动什么】
--   · doc_type 枚举不动 —— 中文文献同样是 'literature'。
--   · grade_basis 格式 CHECK 不动 —— 中文文献复用 europe_pmc.pub_type@v1
--     （同一套研究设计关键词判定实现，不另造规则名：规则名要能定位实现，
--     见 .ai/DESIGN-evidence-documents.md §4.1 与 DESIGN §2.3 第 3 点）。
--   · 冻结触发器不动 —— payload/evidence_grade/grade_basis/checksum 仍不可变。
--   · 全文检索索引不动 —— content_tsv 生成列已用 evidence_cjk_bigrams 做中英文混排分词
--     （0002 已建），中文语料入库后自动可被中文关键词命中，无需新索引。
--
-- 【回滚】
--   先把 cn_journal_* 的行移走（或删），再执行：
--   ALTER TABLE evidence_documents DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;
--   ALTER TABLE evidence_documents ADD CONSTRAINT evidence_documents_source_system_check
--     CHECK (source_system IN ('opengenes','drugage','europe_pmc','nhanes','biolearn'));
--
-- 说明：DDL 走 migrate.py 的隐式事务（asyncpg simple query 协议），
--       故此处不写显式 BEGIN/COMMIT（与 0002/0003 一致）。

-- ---------------------------------------------------------------- 放开枚举
ALTER TABLE evidence_documents
  DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;

ALTER TABLE evidence_documents
  ADD CONSTRAINT evidence_documents_source_system_check
  CHECK (source_system IN ('opengenes','drugage','europe_pmc',
                           'cn_journal_zh','cn_journal_en','cn_journal_meta',
                           'nhanes','biolearn'));

COMMENT ON CONSTRAINT evidence_documents_source_system_check ON evidence_documents IS
  '来源系统枚举。cn_journal_zh/en/meta = 中文期刊文献语料（corpus/literature-cn，'
  '5,000 条 language=chi，摘要经 ark-api/enrich_abstracts.py 从 Europe PMC 回补）'
  '按**内容层级**分的三层：zh=有真中文（OA 全文 XML）/ en=仅英文翻译摘要 / '
  'meta=仅元数据无摘要。与 europe_pmc 语料区分。';
