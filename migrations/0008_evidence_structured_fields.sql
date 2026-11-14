-- 0008_evidence_structured_fields.sql —— 把语料里的结构化元数据提升为可查询的列
--
-- 前置：0001..0007
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）
--
-- 【为什么需要】
-- 万方语料导出文件每条有 20 个字段（title_en / abstract / journal_en / doi / authors /
-- keywords / cited_count / has_fulltext / class_codes / periodical_class_code /
-- core_tags / is_core_journal / quality_score / tier …），
-- 但入库时只把 doi 塞进 payload，其余全部丢弃（实测 payload 只有一个键：{"doi": "..."}）。
--
-- 后果：这些字段无法查询，只能扫 35MB 的 jsonl 文件。具体做不到的事：
--   · 按期刊筛选（"只看中华老年医学杂志"）
--   · 按核心期刊筛选（B 层的判据无法在 SQL 里复现）
--   · 按中图分类号筛选（R2 中医 / R5 内科 / R7 妇产儿科…）
--   · 按被引次数排序（找不到高影响力文献）
--   · 排除科普/通知类（刊名黑名单无法在库里生效）
--
-- 【设计原则：新增列而非改 payload】
-- payload 是冻结列（DESIGN 契约规定不可改），且清空它等于丢掉源数据。
-- 故本迁移只 ADD COLUMN，全部 NULLABLE 或带 DEFAULT —— 对既有 66,038 行零影响，
-- 回填由 0008 之后的独立脚本做（可中断、可验证、可回滚）。
--
-- 【为什么不用 GENERATED 列从 payload 抽取】
-- payload 里的结构化数据本来就不存在（只有 doi），生成列无从抽取。
-- 数据源是 corpus/*.jsonl，故回填必须走脚本按 source_id 匹配写入。

BEGIN;

-- ---- 文本/标识类（多为可空，源数据可能缺失）----
ALTER TABLE evidence_documents
    ADD COLUMN IF NOT EXISTS title_en text,            -- 英文标题（中英双语题录）
    ADD COLUMN IF NOT EXISTS journal_en text,          -- 英文刊名
    ADD COLUMN IF NOT EXISTS abstract_text text,       -- 摘要正文（与 content_text 分开存，便于按摘要长度筛选）
    ADD COLUMN IF NOT EXISTS doi text,                 -- 独立 DOI 列（此前混在 doi_pmid 的合并串里）
    ADD COLUMN IF NOT EXISTS pmid text;                -- 独立 PMID 列

-- ---- 整型/布尔类（可空以避免误判"0 就是没有"）----
ALTER TABLE evidence_documents
    ADD COLUMN IF NOT EXISTS cited_count integer,           -- 被引次数（源库给的真实引用数）
    ADD COLUMN IF NOT EXISTS has_fulltext boolean,          -- 源库是否有全文（不代表我们能取到）
    ADD COLUMN IF NOT EXISTS has_abstract boolean;          -- 是否有摘要（源库口径）

-- ---- 分类/质量类（可空 + 数组）----
ALTER TABLE evidence_documents
    ADD COLUMN IF NOT EXISTS class_codes text[],            -- 文中图分类号（可能多个，如 {R285.5,TS218}）
    ADD COLUMN IF NOT EXISTS periodical_class_code text,    -- 期刊中图分类号首选（A/B 层判据的权威依据）
    ADD COLUMN IF NOT EXISTS core_tags text[],              -- 核心期刊标记（PKU/CSCD/ISTIC/SCI/EI）
    ADD COLUMN IF NOT EXISTS is_core_journal boolean,       -- 严格核心（PKU/CSCD/SCI，不含 ISTIC）
    ADD COLUMN IF NOT EXISTS quality_score integer;         -- 质量分（核心期刊+DOI+基金+摘要长度+被引）

-- ---- 语料归属：哪一批、哪一层、哪个主题 ----
ALTER TABLE evidence_documents
    ADD COLUMN IF NOT EXISTS corpus_batch text,             -- 语料批次标识，如 'wfdata-v2'
    ADD COLUMN IF NOT EXISTS topic_tags text[];             -- 命中的抓取主题（跨主题可多个）

-- ---- 索引：只建真正会用的，不为了"看起来完整"堆索引 ----
-- 期刊筛选（门诊场景高频：只看核心期刊/某几本刊）
CREATE INDEX IF NOT EXISTS evidence_documents_journal_idx
    ON evidence_documents (journal) WHERE journal IS NOT NULL;

-- 核心期刊筛选（B 层检索用）
CREATE INDEX IF NOT EXISTS evidence_documents_core_idx
    ON evidence_documents (tenant_id, is_core_journal, status)
    WHERE is_core_journal IS TRUE;

-- 中图分类号（GIN 数组，支持 && 交集查询）
CREATE INDEX IF NOT EXISTS evidence_documents_class_codes_gin
    ON evidence_documents USING gin (class_codes);

-- 主题标签（GIN）
CREATE INDEX IF NOT EXISTS evidence_documents_topic_tags_gin
    ON evidence_documents USING gin (topic_tags);

-- 被引次数排序（找高影响力文献）
CREATE INDEX IF NOT EXISTS evidence_documents_cited_idx
    ON evidence_documents (cited_count DESC NULLS LAST)
    WHERE cited_count IS NOT NULL;

-- 年份 + 学科组合（常见查询模式："近五年的 R 类文献"）
CREATE INDEX IF NOT EXISTS evidence_documents_year_pcc_idx
    ON evidence_documents (pub_year, periodical_class_code)
    WHERE pub_year IS NOT NULL;

COMMIT;

-- 【已知缺口，不粉饰】
-- 1. 本迁移只建列与索引，**不回填** —— 66,038 行新列当前全是 NULL。
--    回填由 ark-api/backfill_structured.py 单独执行（按 source_id 匹配 jsonl 写入），
--    理由：回填要读 35MB+ 文件、逐行匹配，放在迁移里会让 migrate.py 变成数据管道，
--    且中途失败会留下"迁移已记账但数据没回填"的难排查状态。
-- 2. keywords（关键词）暂未入库。源数据里它是数组、含中文、可直接用于检索加权，
--    但当前 tsvector 生成列只看 title+content_text，加关键词需要重建生成列
--    （要 UPDATE 全部行并重算 tsv），成本高、风险大，留作独立迁移。
-- 3. url 列已存在但源数据无 URL，回填时留 NULL。
-- 4. 回填后必须验证：非空率、与 jsonl 抽样逐字段比对、原有 66,038 行内容 hash 不变。
