-- 0003_evidence_version_fix.sql — Phase 1 证据层返工轮（R-fix）：Codex 挑战评审 F1 + F2 + F3
-- 依据：.ai/REVIEW-evidence-documents.md（F1 版本唯一性冲突 / F2 撤稿漏 DOI + 无统一入口 / F3 分级可回放）
--       .ai/DESIGN-evidence-documents.md §2.2 / §3.2 / §3.3 / §5 G3 / G4
-- 前置：0001_init.sql + 0002_evidence_documents.sql（已记账，runner 跳过）
-- 执行方：ark-api/migrate.py（schema_migrations 记账，幂等）
--
-- 【本迁移解决什么】
--   F1 文献实体/证据版本的去重边界：
--       0002 的 doi_pmid **全行**唯一索引让「v1 superseded → v2 active」永远插不进 v2
--       （Codex 已实测复现：duplicate key ... evidence_documents_doi_pmid_uidx）。
--       本迁移把它收窄为「同一文献实体同时至多一条 active（当前）版本」，
--       历史版本（superseded / retracted）自由共存且仍可按 id 定位。
--   F2 撤稿传播漏 DOI + 无可执行入口：
--       0002 的检索期谓词只拼 'pmid:'||doi_pmid，cited_by 里存 'doi:' 的派生行全漏
--       （Codex 已实测：撤稿后派生证据仍被当作可引用）。
--       本迁移引入**标识符归一化 + 别名集合**，并把「可引用候选」落成**唯一可执行入口**
--       （数据库函数 evidence_eligible_candidates + Python 门面 ark-api/evidence_query.py）。
--   F3 分级可回放契约：
--       规则名不足以复现旧分级（同名规则改了实现就漂移）→ 规则名必须带版本
--       （<rule>@v<n>），并冻结「分级输入快照 + 等级 + 规则名@版本」四元组。
--
-- 【纪律】
--   1. 不改 0002 已记账文件的语义（仅补注释）；本迁移承担全部结构变更。
--   2. 不导入任何语料，不新增业务数据。
--   3. 不把派生证据伪写成 status='retracted' —— 派生行的失格只在**取候选时**排除。
--
-- 【幂等性】本文件可重复执行：DDL 均带 IF NOT EXISTS / DROP IF EXISTS，
--   约束与触发器用 DO 块判存在后添加。重复执行不产生第二份对象。
--
-- 【事务约束】ark-api/migrate.py 用 asyncpg 简单查询协议执行整个文件
--   → 多语句落在同一隐式事务内。故本文件**禁用** CREATE/DROP INDEX CONCURRENTLY
--   （事务内不可用）。开发库 evidence_documents 当前 0 行，ACCESS EXCLUSIVE 锁窗口可忽略；
--   未来生产导入前若表已大，须改造 runner 为「事务外 CONCURRENTLY + 单独记账」。

-- ================================================================== 1. 标识符归一化
-- cited_by 元素的规范格式是 'pmid:19587680' / 'doi:10.7554/eLife.61073'，
-- 而文献行的 doi_pmid 列存的是**裸标识符**（'19587680' / '10.7554/eLife.61073'）。
-- 0002 的谓词只拼 'pmid:'||doi_pmid，于是 'doi:' 形态的引用全部漏排（Codex F2 实测）。
--
-- 归一化规则（两侧统一，剥前缀可重复）：
--   1) 去首尾空白；2) 反复剥掉 pmid:/pubmed:/doi: 前缀（避免 'doi:doi:x' 重复前缀）；
--   3) 转小写（DOI 大小写不敏感；PMID 为数字）。
-- 归一化后 PMID 与 DOI 落在同一裸标识符空间，
-- 因此「同一实体无论以哪种前缀被引用」都能命中撤稿传播谓词。
-- 撞车评估：PMID 恒为纯数字，DOI 恒含 '/'（DOI 语法 10.NNNN/suffix），两者在裸标识符空间不撞车。
CREATE OR REPLACE FUNCTION evidence_cite_norm(p_ref text)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $fn$
DECLARE
  v text := lower(btrim(p_ref));
BEGIN
  LOOP
    EXIT WHEN v !~ '^(pmid|pubmed|doi)[[:space:]]*:[[:space:]]*';
    v := btrim(regexp_replace(v, '^(pmid|pubmed|doi)[[:space:]]*:[[:space:]]*', ''));
  END LOOP;
  RETURN v;
END
$fn$;

COMMENT ON FUNCTION evidence_cite_norm(text) IS
  '引用标识符归一化：剥 pmid:/pubmed:/doi: 前缀（可重复）+ 去空白 + 小写。引用侧与文献侧必须同用。';

-- 数组版：逐元素归一化、去空、去重、排序（保证结果确定且可比较）。
CREATE OR REPLACE FUNCTION evidence_cite_norm_array(p_refs text[])
RETURNS text[]
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $fn$
  SELECT COALESCE(
           (SELECT array_agg(DISTINCT n ORDER BY n)
              FROM (SELECT evidence_cite_norm(x) AS n
                      FROM unnest(COALESCE(p_refs, '{}'::text[])) AS x) s
             WHERE n IS NOT NULL AND n <> ''),
           '{}'::text[])
$fn$;

COMMENT ON FUNCTION evidence_cite_norm_array(text[]) IS
  '引用标识符数组归一化：逐元素 evidence_cite_norm + 去空 + 去重 + 排序。';

-- ---------------------------------------------------------------- 别名集合
-- 一篇文献可能有多个标识符（Europe PMC 同时给 PMID 与 DOI；不同通道用不同标识符）。
-- 只存一个 doi_pmid 会让「按另一个标识符发来的撤稿信号」匹配不上 → 传播漏排。
-- alt_ids 存该文献的**其它**标识符；identifiers_norm = 主标识符 ∪ 别名（归一化后）。
-- 导入层契约：doi_pmid 必须选一个**规范主标识符**（优先 DOI，无则 PMID），
--   其余别名放 alt_ids。DOI 与 PMID 的对应关系只能来自源记录（Europe PMC 两者都给），
--   归一化本身无法把 '19587680' 推成 '10.7554/eLife.61073'。
ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS alt_ids text[] NOT NULL DEFAULT '{}';

COMMENT ON COLUMN evidence_documents.alt_ids IS
  '文献实体的其它标识符（如 PMID 与 DOI 并存时的另一项）；与 doi_pmid 一起构成标识符集合，用于撤稿传播与别名匹配';

-- 撤稿通知自身标识（DESIGN §5 G4，本迁移关闭该缺口）：
-- 写进 payload 会被分级冻结触发器挡住（payload 是分级输入快照，不可变），故独立成列；
-- 由 ark-api/evidence_query.retract_literature() 在撤稿写入时落库。
ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS retraction_notice_id text;

COMMENT ON COLUMN evidence_documents.retraction_notice_id IS
  '撤稿通知自身的标识（PMID/DOI）：回答「据哪份撤稿通知撤的这条」（DESIGN §5 G4）';

-- 文献实体的完整标识符集合（主标识符 + 别名，归一化后）。
CREATE OR REPLACE FUNCTION evidence_identifiers_norm(p_doi_pmid text, p_alt_ids text[])
RETURNS text[]
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $fn$
  SELECT COALESCE(
           (SELECT array_agg(DISTINCT n ORDER BY n)
              FROM (SELECT evidence_cite_norm(p_doi_pmid) AS n
                    UNION ALL
                    SELECT unnest(evidence_cite_norm_array(p_alt_ids))) s
             WHERE n IS NOT NULL AND n <> ''),
           '{}'::text[])
$fn$;

COMMENT ON FUNCTION evidence_identifiers_norm(text, text[]) IS
  '文献实体的完整标识符集合（主标识符 + 别名，归一化后）：撤稿信号按任一标识符都能命中该实体。';

-- ================================================================== 2. 生成列（归一化两侧 + 版本组）
-- 引用侧与文献侧都归一化，才能做集合匹配：
--   文献侧 identifiers_norm —— 本行是哪个文献实体（含别名）
--   引用侧 cited_by_norm     —— 本行引用了哪些文献实体
--
-- version_group = 版本组键，「版本收敛」的分组依据：
--   · literature 且有主标识符 → 'lit:'||归一化主标识符（同一篇文献 = 同一实体，跨通道副本与多版本同组）
--   · 其余 → 'src:'||source_system||'|'||source_id（同一来源记录，其不同 source_version 版本同组）
-- 生成列表达式**不能引用其它生成列**，故直接调用 evidence_cite_norm()。
ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS doi_pmid_norm text
    GENERATED ALWAYS AS (evidence_cite_norm(doi_pmid)) STORED;

ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS cited_by_norm text[]
    GENERATED ALWAYS AS (evidence_cite_norm_array(cited_by)) STORED;

ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS identifiers_norm text[]
    GENERATED ALWAYS AS (evidence_identifiers_norm(doi_pmid, alt_ids)) STORED;

ALTER TABLE evidence_documents
  ADD COLUMN IF NOT EXISTS version_group text
    GENERATED ALWAYS AS (
      CASE
        WHEN doc_type = 'literature' AND evidence_cite_norm(doi_pmid) IS NOT NULL
          THEN 'lit:' || evidence_cite_norm(doi_pmid)
        ELSE 'src:' || source_system || '|' || source_id
      END) STORED;

COMMENT ON COLUMN evidence_documents.doi_pmid_norm IS
  'doi_pmid 的归一化形态（去 pmid:/doi: 前缀 + 小写）：文献实体的规范主标识符';
COMMENT ON COLUMN evidence_documents.cited_by_norm IS
  'cited_by 的归一化形态：引用到的文献实体标识符集合，用于撤稿传播与引用对账';
COMMENT ON COLUMN evidence_documents.identifiers_norm IS
  '本文献实体的全部标识符（主 + 别名，归一化后）：撤稿信号按任一标识符都能命中';
COMMENT ON COLUMN evidence_documents.version_group IS
  '版本组键：文献按实体标识符分组，其余按来源记录分组；组内 active 行数即当前版本数';

-- ================================================================== 3. F3 分级可回放契约
-- 【契约：规则名+规则版本 + 输入快照】（DESIGN §2.3 第 3 点、§2.4）
--   规则名+版本：grade_basis 固定格式 '<rule_name>@v<rule_version>'
--                 （如 'opengenes.confidence_level@v1'）——同名不同实现视为不同规则。
--   输入快照：   本行的 payload（源记录全量 JSON）+ checksum（其 sha256）
--                 —— 分级输入即快照本身，回放 = 对同一 payload 跑同一规则版本。
-- 因此 payload / evidence_grade / grade_basis / checksum 四元组写入后**不可变**：
--   修订走「新版本行 + 旧行 status='superseded'」，与版本链语义一致。
--   状态字段（status/retracted_at/retraction_source/retraction_notice_id/updated_at）仍可写。
--   代价明示：payload 不能就地补写（如补撤稿通知 ID）→ 故另设 retraction_notice_id 列。
--   grade_basis 取消默认值：必须显式声明规则名@版本（NOT NULL 且无 DEFAULT），否则插入失败。
ALTER TABLE evidence_documents
  ALTER COLUMN grade_basis DROP DEFAULT;

-- 前置自检：已有行若不带规则版本，先修数据再改约束（不静默替人编版本号）。
DO $do$
DECLARE
  n bigint;
BEGIN
  SELECT count(*) INTO n
    FROM evidence_documents
   WHERE grade_basis !~ '^[A-Za-z0-9][A-Za-z0-9_.\-/+]*@v[0-9]+$';
  IF n > 0 THEN
    RAISE EXCEPTION
      '0003 前置条件不满足：% 行 grade_basis 不符合 <rule_name>@v<version> 格式；'
      '请先为这些行补齐规则版本（规则版本号须由分级实现方给出，不可臆造）再重跑本迁移',
      n;
  END IF;
END
$do$;

DO $do$
BEGIN
  -- 先删后建：约束定义以本迁移为准（若库中已有同名但规则不同的约束，
  -- 例如早期草稿版本，必须被本迁移的规则替换掉，而不是被 IF NOT EXISTS 跳过）。
  ALTER TABLE evidence_documents
    DROP CONSTRAINT IF EXISTS evidence_documents_grade_basis_check;
  ALTER TABLE evidence_documents
    ADD CONSTRAINT evidence_documents_grade_basis_check
      CHECK (grade_basis ~ '^[A-Za-z0-9][A-Za-z0-9_.\-/+]*@v[0-9]+$');
END
$do$;

-- checksum = 规范 payload 的 sha256（DESIGN §2.6 输入快照的摘要、§4.2 幂等判据）。
-- 格式受 CHECK 保护：否则「快照摘要」只是口头约定，任何字符串都能塞进这个列，
-- 分级回放契约的另一半（输入快照可验证）就落空了。
DO $do$
DECLARE
  n bigint;
BEGIN
  SELECT count(*) INTO n
    FROM evidence_documents
   WHERE checksum !~ '^[0-9a-f]{64}$';
  IF n > 0 THEN
    RAISE EXCEPTION
      '0003 前置条件不满足：% 行 checksum 不是 sha256 十六进制（64 位小写）；'
      '请先按规范 payload 重算 checksum 再重跑本迁移', n;
  END IF;
END
$do$;

DO $do$
BEGIN
  ALTER TABLE evidence_documents
    DROP CONSTRAINT IF EXISTS evidence_documents_checksum_check;
  ALTER TABLE evidence_documents
    ADD CONSTRAINT evidence_documents_checksum_check
      CHECK (checksum ~ '^[0-9a-f]{64}$');
END
$do$;

CREATE OR REPLACE FUNCTION evidence_documents_freeze_grading()
RETURNS trigger
LANGUAGE plpgsql
AS $fn$
BEGIN
  IF NEW.payload          IS DISTINCT FROM OLD.payload
     OR NEW.evidence_grade IS DISTINCT FROM OLD.evidence_grade
     OR NEW.grade_basis    IS DISTINCT FROM OLD.grade_basis
     OR NEW.checksum       IS DISTINCT FROM OLD.checksum THEN
    RAISE EXCEPTION
      'evidence_documents: 分级四元组（payload/evidence_grade/grade_basis/checksum）写入后不可变（row id=%）；'
      '请改为插入新版本行并把旧行置 status=''superseded''', OLD.id;
  END IF;
  RETURN NEW;
END
$fn$;

COMMENT ON FUNCTION evidence_documents_freeze_grading() IS
  '冻结分级四元组（输入快照 + 摘要 + 等级 + 规则名@版本），使分级可回放；修订走新版本行。';

DROP TRIGGER IF EXISTS evidence_documents_freeze_grading_trg ON evidence_documents;
CREATE TRIGGER evidence_documents_freeze_grading_trg
  BEFORE UPDATE ON evidence_documents
  FOR EACH ROW EXECUTE FUNCTION evidence_documents_freeze_grading();

-- ================================================================== 4. F1 文献实体/版本去重边界
-- 【裁决：两层边界】
--   ① 文献实体（entity）= literature 行的规范主标识符 doi_pmid_norm
--      —— 一篇文献 = 一个实体；跨通道（元数据 JSONL / OA 全文 XML）同 DOI 属同一实体。
--      规则：同一实体同一时刻**至多一个 active（当前）版本**（本索引强制）。
--         历史版本（superseded / retracted）不参与唯一性，可自由共存并按 id 定位。
--   ② 证据版本（version）= (source_system, source_id, source_version) 三元组
--      —— 0002 已有全表唯一索引 evidence_documents_source_uniq，本迁移不动它。
--
-- 【为何不选 (doi_pmid, source_version) 复合唯一】
--   source_version 是各源自由文本、跨源无可比排序（Codex F3 已指出）：把它写进唯一键，
--   等于把「版本语义」硬塞进 DB 约束，且**表达不了**「同一实体同时只有一条 active」
--   这条更重要的约束 —— 那样 v1 active 与 v2 active 可以并存，「当前版本」失去定义。
--   部分唯一索引（WHERE status='active'）直接把「当前版本唯一」变成 DB 不变量，
--   且历史版本完全不受约束。
--
-- 【跨通道合并】
--   同一文献的元数据 JSONL 与 OA 全文 XML：两条若都 active → 被规则①拒绝
--   （导入层须按 doi_pmid 合并到一行，不新增行）。导入层契约：主标识符必须一致
--   （规范主标识符优先 DOI，无则 PMID），否则 DB 抓不到跨通道重复。
--
-- 【本轮不加的约束（记为设计文档 G11）】
--   「同一来源记录 (source_system, source_id) 至多一条 active」的全局唯一索引**不加**：
--   source_id 在各源的语义未在真实语料上核验（clock_descriptions 233 行仅 60 个不同 doi，
--   实测见 DESIGN §4），若某源的 source_id 是「按文献/按条目」而非「按记录」，
--   该索引会逼导入层把**独立证据**误标成 superseded —— 那正是 F3 要避免的丢数据行为。
--   版本收敛改为**读取期检测**（见 evidence_eligible_candidates 的 version_resolution）：
--   组内出现多条 active 即标 ambiguous_multiple_current，交由评测侧消歧，不丢数据。
--   等语料入库后按实际 source_id 语义裁定是否升级为 DB 约束。
DROP INDEX IF EXISTS evidence_documents_doi_pmid_uidx;

-- 规则①：文献实体的当前版本唯一（同一实体跨版本/跨通道只能有一条 active）
CREATE UNIQUE INDEX IF NOT EXISTS evidence_documents_doi_pmid_active_uidx
  ON evidence_documents (doi_pmid_norm)
  WHERE doc_type = 'literature'
    AND doi_pmid_norm IS NOT NULL
    AND status = 'active';

-- 文献实体查询索引（覆盖全部版本，供撤稿写入路径按实体定位与历史回溯）
CREATE INDEX IF NOT EXISTS evidence_documents_doi_pmid_norm_idx
  ON evidence_documents (doi_pmid_norm)
  WHERE doc_type = 'literature' AND doi_pmid_norm IS NOT NULL;

-- ================================================================== 5. F2 撤稿传播索引
-- 传播谓词两侧都走 GIN：up.identifiers_norm && d.cited_by_norm（引用侧）
--                       up.identifiers_norm && d.identifiers_norm（实体侧）
CREATE INDEX IF NOT EXISTS evidence_documents_identifiers_norm_gin
  ON evidence_documents USING gin (identifiers_norm)
  WHERE doc_type = 'literature';

-- 引用侧反查索引（引用对账：哪些证据行引用了某个文献实体）
CREATE INDEX IF NOT EXISTS evidence_documents_cited_by_norm_gin
  ON evidence_documents USING gin (cited_by_norm);

-- 版本组计数（读取期版本收敛的分组统计）
CREATE INDEX IF NOT EXISTS evidence_documents_version_group_idx
  ON evidence_documents (version_group)
  WHERE status = 'active';

-- ================================================================== 6. 可引用候选的唯一入口（数据库侧）
-- 为什么必须有单一入口：
--   撤稿传播是**检索期**语义 —— 派生证据行（gene/drug_evidence/clock）本身没被撤稿，
--   只是赖以成立的文献塌了。把它写进派生行的 status='retracted' 是**伪写**
--   （Codex F2b：撤稿 UPDATE 只作用于对应文献版本行）。
--   于是「哪些行可被引用」必须由一个统一谓词裁决，禁止各业务方裸写 status='active'。
--
-- 口径（与 0004 answer_citations 配套）：
--   本函数只回答「当前是否已撤稿 / 失效」；
--   「回答当时引用是否支持论断」需要 answer_citations 的逐字片段 + 引用时快照，另表裁决。
--
-- 版本收敛口径（F3，刻意**不用** source_version 排序）：
--   source_version 是各源自由文本、跨源无可比序，取「最新」会把真正引用的证据
--   替换成另一条（Codex F3 实测风险）。本函数只用**生命周期状态**判定当前版本：
--   组内 status='active' 的行即当前版本；若组内仍有多条 active（异常），
--   **不任挑**，逐条标 ambiguous_multiple_current 交由评测侧消歧。
--
-- 返回每行是 jsonb = 整行字段 + 四个判定字段：
--   version_group           —— 版本组键（见 version_group 列注释）
--   version_group_size      —— 该组在全表的 active 行数（1 = 当前版本唯一）
--   version_resolution      —— 'unique_current' | 'ambiguous_multiple_current'
--   doc_key_candidate_count —— 该 doc_key 下独立候选条数（>1 时不得任挑一条）
--   content_tsv 字段在转 jsonb 时剔除（体积大，且 JSON 无原生 tsvector 表示）

-- 【先清遗留重载】同名不同签名的重载会让 `evidence_eligible_candidates($1,$2,$3)`
--   的调用解析产生二义（PG 无法在多个候选间定夺）。本迁移定义的签名是唯一真源，
--   故先把**非本签名**的同族重载全部删掉，再建本签名。
--   （开发库上可能存在早期草稿版本的 (text, smallint, text[]) 重载 —— 见 F1 升级说明。）
DO $do$
DECLARE
  r record;
BEGIN
  FOR r IN
    SELECT p.oid::regprocedure AS sig
      FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = current_schema()
       AND p.proname = 'evidence_eligible_candidates'
       AND p.oid::regprocedure::text
           <> 'evidence_eligible_candidates(text,integer,text[])'
  LOOP
    EXECUTE format('DROP FUNCTION %s', r.sig);
  END LOOP;
END
$do$;
-- tenant 参数取 integer（而非列类型 smallint）：调用方写 `1` 字面量即可，
-- 不必为 PG 的 int4→int2 隐式转换踩坑；比较时 PG 自动把 smallint 提升为 integer。
CREATE OR REPLACE FUNCTION evidence_eligible_candidates(
    p_doc_key    text,
    p_tenant_id  integer DEFAULT 1,
    p_doc_types  text[]  DEFAULT NULL
) RETURNS SETOF jsonb
LANGUAGE sql
STABLE
AS $fn$
  WITH base AS (
    SELECT d.*
      FROM evidence_documents d
     WHERE d.tenant_id = p_tenant_id
       AND d.doc_key = p_doc_key
       AND d.status = 'active'
       AND (p_doc_types IS NULL OR d.doc_type = ANY (p_doc_types))
       -- 传播①：引用侧 —— 本行引用的文献实体（含其别名）存在被撤稿的版本 → 本行失去引用资格
       AND NOT EXISTS (
             SELECT 1
               FROM evidence_documents up
              WHERE up.doc_type = 'literature'
                AND up.status = 'retracted'
                AND up.identifiers_norm <> '{}'
                AND up.identifiers_norm && d.cited_by_norm)
       -- 传播②：实体侧 —— 本行所属文献实体存在被撤稿的版本 → 本行失去引用资格
       --   （v1 被撤稿后 v2 即使还是 active 也不可引用：实体已失效，不是版本失效）
       AND NOT EXISTS (
             SELECT 1
               FROM evidence_documents up
              WHERE up.doc_type = 'literature'
                AND up.status = 'retracted'
                AND up.identifiers_norm <> '{}'
                AND d.doc_type = 'literature'
                AND up.identifiers_norm && d.identifiers_norm)
  ),
  grp AS (
    SELECT version_group, count(*)::bigint AS n
      FROM evidence_documents
     WHERE status = 'active'
     GROUP BY version_group
  ),
  dk AS (
    SELECT count(*)::bigint AS n FROM base
  )
  SELECT (to_jsonb(b) - 'content_tsv')
         || jsonb_build_object(
              'version_group', b.version_group,
              'version_group_size', COALESCE(g.n, 1),
              'version_resolution',
                CASE WHEN COALESCE(g.n, 1) = 1
                     THEN 'unique_current'
                     ELSE 'ambiguous_multiple_current'
                END,
              'doc_key_candidate_count', dk.n)
    FROM base b
    LEFT JOIN grp g ON g.version_group = b.version_group
    CROSS JOIN dk
   ORDER BY b.doc_type, b.version_group, b.ingested_at
$fn$;

COMMENT ON FUNCTION evidence_eligible_candidates(text, integer, text[]) IS
  '可引用候选的唯一入口：active + 撤稿传播排除（引用侧 + 实体侧）+ 版本收敛与歧义标记。';

-- ================================================================== DOWN
-- 回滚顺序：先删触发器/约束/函数/索引，再删新增列。
-- DROP TRIGGER IF EXISTS evidence_documents_freeze_grading_trg ON evidence_documents;
-- DROP FUNCTION IF EXISTS evidence_documents_freeze_grading();
-- ALTER TABLE evidence_documents DROP CONSTRAINT IF EXISTS evidence_documents_grade_basis_check;
-- ALTER TABLE evidence_documents ALTER COLUMN grade_basis SET DEFAULT '';
-- DROP FUNCTION IF EXISTS evidence_eligible_candidates(text, integer, text[]);
-- DROP FUNCTION IF EXISTS evidence_identifiers_norm(text, text[]);
-- DROP FUNCTION IF EXISTS evidence_cite_norm_array(text[]);
-- DROP FUNCTION IF EXISTS evidence_cite_norm(text);
-- DROP INDEX IF EXISTS evidence_documents_version_group_idx;
-- DROP INDEX IF EXISTS evidence_documents_cited_by_norm_gin;
-- DROP INDEX IF EXISTS evidence_documents_identifiers_norm_gin;
-- DROP INDEX IF EXISTS evidence_documents_doi_pmid_norm_idx;
-- DROP INDEX IF EXISTS evidence_documents_doi_pmid_active_uidx;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS version_group;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS identifiers_norm;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS cited_by_norm;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS doi_pmid_norm;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS retraction_notice_id;
-- ALTER TABLE evidence_documents DROP COLUMN IF EXISTS alt_ids;
-- CREATE UNIQUE INDEX IF NOT EXISTS evidence_documents_doi_pmid_uidx
--   ON evidence_documents (doi_pmid)
--   WHERE doi_pmid IS NOT NULL AND doc_type = 'literature';
