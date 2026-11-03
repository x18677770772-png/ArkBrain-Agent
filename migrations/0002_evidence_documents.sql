-- 0002_evidence_documents.sql — Phase 1 证据层：evidence_documents 表（长寿医学垂直模型）
-- 目的：让每条 AI 推荐都能挂到一条可回溯的证据记录（基因/药物证据/文献/指南/数据集/时钟），
--       支撑 BP 承诺的「引用正确率」评测（AI 回答 → 引用 → 反向查证据）。
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）。
-- 设计裁决、语料实测数据与已知缺口见 .ai/DESIGN-evidence-documents.md（Codex 挑战评审对象）。
--
-- 【纪律】本迁移只建表结构与检索基建，不导入全量语料（语料在 teamserver:/opt/arkbrain/corpus/）。
--
-- 【共表 vs 分表裁决】采用「单表 + doc_type 判别 + payload jsonb 兜底」：
--   理由1 评测链路要跨类型反查：一次检索要同时命中 gene/drug/literature，分表则无法用
--          单一索引与统一 SQL 打通「引用 → 证据 → 分级 → 撤稿状态」。
--   理由2 异构字段多而浅：Open Genes 34 个顶层键、DrugAge 15 个 CSV 列、Europe PMC 7 个键，
--          强行拉平成宽表会产生上百个稀疏可空列；payload jsonb 做 schema-less 兜底，
--          需要被查询/排序的少数字段提升为真实列并建索引。
--   理由3 后续若某类型量级独大（如 literature 全文 XML），可按 doc_type 做 LIST 分区，
--          单表模型届时仍可演进，无需先拆表再合表。
--   代价明示（供 Codex 挑战）：类型安全由 CHECK(doc_type) + payload jsonb 承担，
--   不获得分表的强 schema 约束；换来的是评测查询单一索引/单一查询计划。

-- ---------------------------------------------------------------- 中英文混排分词
-- PG 默认解析器把整段 CJK 当作 1 个 token（'表观遗传时钟' 无法被 '遗传' 命中），
-- 任何现成配置都不切分 CJK。此处自建 IMMUTABLE 二元切分函数：
-- CJK 段切成重叠 bigram（表观遗传时钟 → 表观/观遗/遗传/传时/时钟），拉丁文保留原样。
-- 必须 IMMUTABLE（GENERATED 列与索引表达式要求），且入参出参对称，
-- 因此检索侧必须用同一函数构造 tsquery（见 evidence_search_query）。
-- 注1 范围用 COLLATE "C" 显式指定：字符区间按码位而非库默认 collation（en_US.utf8）解释。
-- 注2 选 'simple' 而非 'english'：english 的停用词表含 not/no/without（医学否定语义），
--      且随词典版本漂移，评测基线需可复现；simple 无词典依赖、无停用词，中文 bigram 不受影响。
CREATE OR REPLACE FUNCTION evidence_cjk_bigrams(t text)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $fn$
DECLARE
  -- CJK 扩展 A：U+3400–U+4DBF；CJK 统一表意文字：U+4E00–U+9FFF；兼容汉字：U+F900–U+FAFF
  cjk_re constant text :=
    '[' || chr(13312) || '-' || chr(19903) ||
           chr(19968) || '-' || chr(40959) ||
           chr(63744) || '-' || chr(64255) || ']';
  base text;
  seg text;
  i int;
  n int;
  toks text := '';
BEGIN
  -- 先把 CJK 段从正文剥离（正文保留拉丁文/数字/标点）
  base := regexp_replace(t, ((cjk_re || '+') COLLATE "C"), ' ', 'g');
  -- 再把每个 CJK 段切成重叠二元组追加到词袋
  FOR seg IN
    SELECT m[1] FROM regexp_matches(t, ((cjk_re || '+') COLLATE "C"), 'g') AS m
  LOOP
    n := length(seg);
    IF n = 1 THEN
      toks := toks || ' ' || seg;               -- 单字成词（如「中」）
    ELSE
      FOR i IN 1..(n - 1) LOOP
        toks := toks || ' ' || substr(seg, i, 2);
      END LOOP;
    END IF;
  END LOOP;
  RETURN trim(base || ' ' || toks);
END
$fn$;

COMMENT ON FUNCTION evidence_cjk_bigrams(text) IS
  '中英文混排分词：CJK 段切重叠二元组，拉丁文原样保留。IMMUTABLE，索引侧与检索侧必须同用。';

-- 检索侧对称入口：与 content_tsv 的生成表达式严格同构。
-- 用 plainto_tsquery（词间 AND），不用 to_tsquery（需要显式 &，对多词输入直接报错）。
CREATE OR REPLACE FUNCTION evidence_search_query(q text)
RETURNS tsquery
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $fn$
  SELECT plainto_tsquery('simple'::regconfig, evidence_cjk_bigrams(q))
$fn$;

COMMENT ON FUNCTION evidence_search_query(text) IS
  '检索侧 tsquery 构造：必须与 content_tsv 生成表达式同构（simple 配置 + 同一二元切分）。';

-- ---------------------------------------------------------------- 主表
CREATE TABLE IF NOT EXISTS evidence_documents (
  id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     smallint    NOT NULL DEFAULT 1 REFERENCES tenants(id),

  -- 类型判别
  doc_type      text        NOT NULL
                CHECK (doc_type IN ('gene','drug_evidence','literature','guideline','dataset','clock')),

  -- 来源溯源三元组
  source_system text        NOT NULL
                CHECK (source_system IN ('opengenes','drugage','europe_pmc','nhanes','biolearn')),
  source_id     text        NOT NULL,          -- 源库原生 ID；无原生 ID 的源用内容哈希派生
  source_version text       NOT NULL DEFAULT '', -- 源记录版本/快照标识（区分同 ID 不同版本）

  -- 业务主键：AI 回答里的引用通常指向业务标识而非源库 ID（不唯一，见下方索引说明）
  doc_key       text        NOT NULL,          -- 基因 symbol / 药物 compound|species / 文献 pmid

  -- 文献型元数据（文献/指南用；其余类型留空）
  title         text        NOT NULL DEFAULT '',
  authors       jsonb       NOT NULL DEFAULT '[]'::jsonb,
  journal       text,
  pub_year      integer,
  doi_pmid      text,                          -- 可空；唯一性仅在文献型成立，见下方部分索引
  url           text,

  -- 证据分级（D-004 改良 GRADE 五档）：strongest > high > moderate > low > weakest
  evidence_grade text       NOT NULL
                CHECK (evidence_grade IN ('strongest','high','moderate','low','weakest')),
  -- 分级依据规则名：opengenes.confidence_level / drugage.species_strain_sig / ... 供复核追溯
  grade_basis   text        NOT NULL DEFAULT '',

  -- 生命周期：active 可引用 / superseded 已被新版取代 / retracted 已撤稿
  status        text        NOT NULL DEFAULT 'active'
                CHECK (status IN ('active','superseded','retracted')),
  -- 撤稿留证（挑战 c 的写入路径）：撤稿由上游信号驱动，字段级留痕以便审计
  retracted_at  timestamptz,
  retraction_source text,                      -- 如 'europe_pmc' / 'pubmed' / 'manual'

  -- 原始记录全量 JSON：schema-less 兜底，源库字段不丢
  payload       jsonb       NOT NULL DEFAULT '{}'::jsonb,

  -- 被引关系（引用正确率评测对账 + 撤稿级联）：本条证据引用了哪些上游文献
  -- 规范化格式：'pmid:19587680' / 'doi:10.7554/eLife.61073'
  cited_by      text[]      NOT NULL DEFAULT '{}',

  -- 检索基建
  content_text  text        NOT NULL DEFAULT '',
  -- 【相对恢复稿的唯一改动】生成表达式并入 title：
  --   恢复稿只索引 content_text，导致「只填了 title 的行」检索不到——而 title 正是
  --   AI 引用反查最常命中的字段。改为索引 title + content_text 后，
  --   行是否可检索不再依赖导入层是否把 title 复制进 content_text（隐式契约 → 显式列）。
  --   代价：导入层若已把 title 平铺进 content_text，标题词在 tsvector 中重复一次
  --   （只影响 rank 位置偏移，不影响命中与否）。
  content_tsv   tsvector    GENERATED ALWAYS AS (
                  to_tsvector('simple'::regconfig,
                              evidence_cjk_bigrams(title || ' ' || content_text))
                ) STORED,
  -- 向量检索占位：开发库 PG 16 官方镜像无 pgvector（实测 CREATE EXTENSION vector 不可用），
  -- 故先用 real[]；嵌入模型定维度后由迁移 0003 改为 vector(N) + hnsw 索引
  embedding     real[],
  embedding_model text,

  -- 幂等导入：同来源三元组 + 同 checksum 视为同一条记录，重复导入不产生新行
  checksum      text        NOT NULL,

  ingested_at   timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE evidence_documents IS
  'Phase 1 证据层：长寿医学垂直模型的可引用证据记录（单表 + doc_type + payload jsonb）';
COMMENT ON COLUMN evidence_documents.doc_key IS
  '业务引用锚点（基因 symbol / 药物 compound|species / 文献 pmid）：AI 回答引用→证据反查入口';
COMMENT ON COLUMN evidence_documents.source_id IS
  '源库原生 ID；无原生 ID 的源（DrugAge）用规范化行内容 sha256 派生，见 .ai/DESIGN-evidence-documents.md';
COMMENT ON COLUMN evidence_documents.source_version IS
  '源记录版本标识；与 (source_system, source_id) 共同构成记录身份，使新旧版本可并存（superseded 链）';
COMMENT ON COLUMN evidence_documents.evidence_grade IS
  '证据分级 strongest>high>moderate>low>weakest（D-004 改良 GRADE 五档），各源映射规则见设计文档';
COMMENT ON COLUMN evidence_documents.status IS
  'active 可引用 / superseded 已被新版取代 / retracted 已撤稿（撤稿写入路径见设计文档挑战 c）';
COMMENT ON COLUMN evidence_documents.cited_by IS
  '本条证据引用的上游文献标识数组（pmid:/doi: 前缀），用于引用正确率评测对账与撤稿级联';
COMMENT ON COLUMN evidence_documents.checksum IS
  '规范化 payload 的 sha256：幂等导入判据（同来源三元组 + 同 checksum 不新增行）';
COMMENT ON COLUMN evidence_documents.embedding IS
  '向量检索占位 real[]；待嵌入模型定维度后迁移为 pgvector vector(N) + hnsw';

-- ---------------------------------------------------------------- 索引
-- 复合索引（任务书指定）：按类型 + 分级筛候选集，是评测「高等级证据召回」的主路径
CREATE INDEX IF NOT EXISTS evidence_documents_type_grade_idx
  ON evidence_documents (doc_type, evidence_grade);

-- doi_pmid 部分唯一索引（任务书指定，按实测语料收窄作用域）。
-- 【实测依据】DrugAge 3423 行仅 664 个不同 pubmed_id（PMID 33008901 独占 449 行），
--   clock_descriptions 233 行仅 60 个不同 doi —— 对全表建唯一索引，真实语料导入必然冲突。
--   故唯一性只落在 doc_type='literature'（一篇文献一个 PMID/DOI）；
--   药物/时钟等「一篇文献派生多条证据」的场景由来源三元组唯一索引保证不重复。
-- 跨通道重复（同一文献的元数据 JSONL 与 OA 全文 XML）由导入层按 doi_pmid 合并，不新增行。
CREATE UNIQUE INDEX IF NOT EXISTS evidence_documents_doi_pmid_uidx
  ON evidence_documents (doi_pmid)
  WHERE doi_pmid IS NOT NULL AND doc_type = 'literature';

-- 全文检索（任务书指定）：中英文混排，GIN + tsvector
CREATE INDEX IF NOT EXISTS evidence_documents_content_tsv_idx
  ON evidence_documents USING gin (content_tsv);

-- 来源三元组唯一（任务书指定 source_system+source_id，本处加 source_version）：
-- 加版本维度的理由：任务书同时要求 source_version 字段与 status='superseded' 状态，
-- 二者只有在「新旧版本可并存」时才自洽——旧行转 superseded、新行插入，
-- 若按两列唯一则新版本无处安放，superseded 永远不可达。
CREATE UNIQUE INDEX IF NOT EXISTS evidence_documents_source_uniq
  ON evidence_documents (source_system, source_id, source_version);

-- 反查锚点：AI 回答中的引用 → 证据行候选集。
-- 【非唯一，实测依据】Open Genes 2410 行仅 2406 个不同 symbol（4 个 symbol 各有 2 条记录），
--   DrugAge 3423 行按 compound|species 仅 1335 个不同组合（单组合最多 76 行）；
--   故 doc_key 只作反查锚点，唯一性由来源三元组保证。
CREATE INDEX IF NOT EXISTS evidence_documents_doc_key_idx
  ON evidence_documents (doc_type, doc_key);

-- 评测筛选：按状态 + 类型取可引用候选
CREATE INDEX IF NOT EXISTS evidence_documents_status_idx
  ON evidence_documents (status, doc_type);

-- cited_by 反查（评测对账：某篇文献被哪些证据引用；撤稿级联）
CREATE INDEX IF NOT EXISTS evidence_documents_cited_by_gin
  ON evidence_documents USING gin (cited_by);

-- ================================================================== DOWN
-- 回滚顺序：先删依赖函数与索引，再删表。
-- DROP TABLE IF EXISTS evidence_documents;
-- DROP FUNCTION IF EXISTS evidence_search_query(text);
-- DROP FUNCTION IF EXISTS evidence_cjk_bigrams(text);
