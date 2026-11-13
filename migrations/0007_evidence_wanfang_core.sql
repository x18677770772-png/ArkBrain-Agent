-- 0007_evidence_wanfang_core.sql — 万方语料 B 层（严格核心期刊）所需的 schema 放开
-- 前置：0001..0006（0006 已加 wanfang_zh）
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）
--
-- 【编号说明】
--   本迁移编号 0007 —— main 分支已应用 0001~0006（2026-11-13 实测 schema_migrations
--   表内容），0007 是当前下一个可用编号，不与任何已有迁移撞号。
--
-- 【与 0006 的依赖关系】
--   **无**。0006 只加 wanfang_zh，0007 只加 wanfang_zh_core，两边不共享列、
--   不互相引用。顺序上 0007 在 0006 之后纯属编号结果。
--
-- 【本迁移解决什么】
--   万方中文语料按**两层**入库（一次抓取、双份输出，见 ark-api/wfdata_harvest.py）：
--
--   | 层 | source_system | 判据 | 语料文件 |
--   |---|---|---|---|
--   | A（宽松） | wanfang_zh      | 期刊分类号首选 R + 非通知类标题 + 非农学刊名 + 有摘要 | corpus/literature-wf/a_tier/ |
--   | B（严格） | wanfang_zh_core | A 层之上再加核心期刊（PKU/CSCD/SCI，**不含 ISTIC**） | corpus/literature-wf/b_tier/ |
--
--   B 层是 A 层的**子集**（同一条文献可同时落两层）。分两层的理由与 0005 的
--   cn_journal_* 三层**方向相反**：
--     · cn_journal_* 分三层是因为那批语料里 zh/en/meta 三者**可检索性**根本不同
--       （只有 zh 有真中文正文可命中），分层是为了让检索侧一句 WHERE 就能路由；
--     · wanfang A/B 两层的**可检索性完全相同**（都是真中文标题+摘要），
--       区别在**证据质量**（B 层只收核心期刊，可直接用于「高质量引用」）。
--       A 层覆盖面广，用于检索召回；B 层精准，用于引用与训练。
--       同一层内用 payload._derived.tier 区分即可，不需要拆成两个 source_system。
--
--   —— 那为什么还是拆成两个 source_system？
--     因为下游要按「能否直接引用」分流，而 source_system 参与 version_group 分组
--     与撤稿传播的判别；把质量档位放进 source_system 后，检索侧可以
--     「WHERE source_system = 'wanfang_zh_core'」一步取到严格层，
--     不必每次扫 payload 猜质量（payload 是冻结列，扫不动）。
--
-- 【为什么不并进 0006 一条约束】
--   0006 已应用（schema_migrations 已记账），改它等于改历史迁移 ——
--   迁移一旦应用就是既成事实，重跑不会执行第二次。故只能新增 0007。
--
-- 【不动什么】
--   · doc_type 枚举不动 —— 两层都是 'literature'。
--   · grade_basis 格式 CHECK 不动 —— 两层都用 wanfang.zh_design@v1。
--   · 冻结触发器不动 —— payload/evidence_grade/grade_basis/checksum 仍不可变。
--   · 唯一索引不动 —— 两层的 doi_pmid 都留空（DOI 进 alt_ids），
--     故 evidence_documents_doi_pmid_active_uidx（UNIQUE doi_pmid_norm WHERE
--     doc_type='literature' AND status='active'）不会被两层之间或与既有
--     europe_pmc / cn_journal_* 文献行撞键。
--     两层用不同 source_system，version_group 也天然分属
--     'src:wanfang_zh|<id>' 与 'src:wanfang_zh_core|<id>' 两组。
--
-- 【回滚】
--   先把 wanfang_zh_core 的行移走（或删），再执行：
--   ALTER TABLE evidence_documents DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;
--   ALTER TABLE evidence_documents ADD CONSTRAINT evidence_documents_source_system_check
--     CHECK (source_system IN ('opengenes','drugage','europe_pmc',
--                              'cn_journal_zh','cn_journal_en','cn_journal_meta',
--                              'wanfang_zh','nhanes','biolearn'));
--
-- 说明：DDL 走 migrate.py 的隐式事务（asyncpg simple query 协议），
--       故此处不写显式 BEGIN/COMMIT（与 0002/0003/0005/0006 一致）。

-- ---------------------------------------------------------------- 放开枚举
ALTER TABLE evidence_documents
  DROP CONSTRAINT IF EXISTS evidence_documents_source_system_check;

ALTER TABLE evidence_documents
  ADD CONSTRAINT evidence_documents_source_system_check
    CHECK (source_system IN ('opengenes','drugage','europe_pmc',
                             'cn_journal_zh','cn_journal_en','cn_journal_meta',
                             'wanfang_zh','wanfang_zh_core',
                             'nhanes','biolearn'));

COMMENT ON CONSTRAINT evidence_documents_source_system_check ON evidence_documents IS
  '来源系统枚举。cn_journal_zh/en/meta = Europe PMC 中文语料（corpus/literature-cn）'
  '按内容层级分的三层；wanfang_zh = 万方数据开放平台真中文语料 A 层'
  '（corpus/literature-wf/a_tier，标题/摘要/期刊名均为中文原文）；'
  'wanfang_zh_core = 同源的 B 层严格集（corpus/literature-wf/b_tier，'
  '仅核心期刊 PKU/CSCD/SCI，不含 ISTIC），是 wanfang_zh 的子集。';
