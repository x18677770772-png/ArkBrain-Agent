-- 0006_evidence_wanfang_corpus.sql — 万方中文医学语料（corpus/literature-wf）入库所需的 schema 放开
-- 前置：0001_init.sql + 0002_evidence_documents.sql + 0003_evidence_version_fix.sql
--       + 0004_answer_citations.sql + 0005_evidence_cn_corpus.sql
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）
--
-- 【编号说明】
--   本迁移编号 0006 —— main 分支已应用 0001~0005（2026-11-13 实测 schema_migrations
--   表内容为这 5 个文件），0006 是当前下一个可用编号，不与任何已有迁移撞号。
--
-- 【与 0005 的依赖关系】
--   **无**。0005 只改 source_system 的 CHECK 约束，0006 同样只改这一条约束，
--   两边不共享列、不互相引用。顺序上 0006 在 0005 之后纯属编号结果。
--
-- 【本迁移解决什么】
--   0005 给 source_system 建了枚举 CHECK（加 cn_journal_* 三个值后）：
--       CHECK (source_system IN ('opengenes','drugage','europe_pmc',
--                                'cn_journal_zh','cn_journal_en','cn_journal_meta',
--                                'nhanes','biolearn'))
--   万方语料（corpus/literature-wf，来自万方数据开放平台 AI HUB 的中文期刊库
--   OpenPeriodicalChi）必须与既有语料区分开：
--     · europe_pmc      —— Europe PMC 抓的英文/翻译版题录
--     · cn_journal_*    —— Europe PMC 的 language=chi 语料（摘要多为英文翻译版）
--     · wanfang_zh      —— 万方**真中文**题录：标题、摘要、期刊名全是中文原文
--
--   为什么必须单开一层（而不是塞进 cn_journal_zh）：
--     cn_journal_* 三层的语义是「同一批语料按**内容层级**分三层」
--     （zh 有真中文 / en 只有英文翻译摘要 / meta 仅元数据）—— 见 0005 头注释。
--     万方是**另一个采集通道**（不同平台、不同 ID 编号空间、不同采集批次），
--     与 Europe PMC 那批语料不是同一件事。混进 cn_journal_* 会让
--     「这批中文文献从哪来」在库里无法回溯，且两批语料的 ID 空间不同，
--     靠 source_id 前缀也区分不了「同一层里混了两个通道」。
--
-- 【为什么是**一层**而不是像 0005 那样分三层】
--   万方语料里「有摘要」与「无摘要」的区分**不改变检索用途**：
--     · 有摘要的：中文检索能命中标题 + 摘要正文
--     · 无摘要的：中文检索仍能命中中文标题 + 期刊名 + 关键词
--   两者都能被中文检索命中，分层反而让检索侧要写
--   「WHERE source_system IN ('wanfang_zh','wanfang_zh_meta')」这种自相矛盾的条件。
--   故合成一层，用 payload 里的 has_abstract 标记区分内容完整度
--   （是否要按「有摘要」过滤，是调用方的口径选择，不是「这批文献从哪来」）。
--   —— 这与 0005 分三层的理由正相反：0005 分层是因为 zh/en/meta 三者的
--   **可检索性**根本不同（只有 zh 才有真中文正文可命中）。
--
-- 【不动什么】
--   · doc_type 枚举不动 —— 万方文献同样是 'literature'。
--   · grade_basis 格式 CHECK 不动 —— 新规则名 wanfang.zh_design@v1 符合
--     '^[A-Za-z0-9][A-Za-z0-9_.\-/+]*@v[0-9]+$'（0003 建）。
--   · 冻结触发器不动 —— payload/evidence_grade/grade_basis/checksum 仍不可变。
--   · 唯一索引不动 —— 导入层对 wanfang_zh 行**不写 doi_pmid**（DOI 放 alt_ids），
--     故 evidence_documents_doi_pmid_active_uidx（UNIQUE doi_pmid_norm WHERE
--     doc_type='literature' AND status='active'）不会与既有 europe_pmc /
--     cn_journal_* 文献行撞键。原因见 ark-api/evidence_ingest.py 的
--     build_wanfang_zh_row() 注释。
--   · 全文检索索引不动 —— content_tsv 生成列已用 evidence_cjk_bigrams 做中英文混排
--     分词（0002 已建），中文语料入库后自动可被中文关键词命中，无需新索引。
--
-- 【回滚】
--   先把 wanfang_zh 的行移走（或删），再执行：
--   ALTER TABLE evidence_documents DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;
--   ALTER TABLE evidence_documents ADD CONSTRAINT evidence_documents_source_system_check
--     CHECK (source_system IN ('opengenes','drugage','europe_pmc',
--                              'cn_journal_zh','cn_journal_en','cn_journal_meta',
--                              'nhanes','biolearn'));
--
-- 说明：DDL 走 migrate.py 的隐式事务（asyncpg simple query 协议），
--       故此处不写显式 BEGIN/COMMIT（与 0002/0003/0005 一致）。

-- ---------------------------------------------------------------- 放开枚举
ALTER TABLE evidence_documents
  DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;

ALTER TABLE evidence_documents
  ADD CONSTRAINT evidence_documents_source_system_check
    CHECK (source_system IN ('opengenes','drugage','europe_pmc',
                             'cn_journal_zh','cn_journal_en','cn_journal_meta',
                             'wanfang_zh',
                             'nhanes','biolearn'));

COMMENT ON CONSTRAINT evidence_documents_source_system_check ON evidence_documents IS
  '来源系统枚举。cn_journal_zh/en/meta = Europe PMC 中文语料（corpus/literature-cn）'
  '按内容层级分的三层；wanfang_zh = 万方数据开放平台真中文语料'
  '（corpus/literature-wf，OpenPeriodicalChi 中文期刊，标题/摘要/期刊名均为中文原文），'
  '与 cn_journal_* 分属不同采集通道。';
