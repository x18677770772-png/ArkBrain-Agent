-- 0004：回答→证据的最小归档表。前置：0001/0002/0003。
-- 由 ark-api/migrate.py 在同一隐式事务内执行；重复执行不重建、不清空数据。
-- 使用调用方 search_path，隔离测试必须仅指定独占 schema，禁止回落 public。
-- answer_id 使用 text 以兼容评测器的 ans-001；写入方必须生成全局唯一回答 ID。
-- cited_* 保留回答声称的原始标识；禁止用实际 evidence_id 的标识覆盖幻觉线索。
-- 去重按原始字符串精确比较；归一化别名、逐次出现数、doc_key-only 的幂等留待写入层。
-- 回滚：未有真实归档前可在受控事务内 DROP TABLE answer_citations；有数据后须先备份，
-- 不提供自动破坏性 DOWN；生产回退用新的 forward migration，本文件不改既有表结构。

CREATE TABLE IF NOT EXISTS answer_citations (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    smallint NOT NULL DEFAULT 1,
    answer_id    text NOT NULL,
    evidence_id  uuid REFERENCES evidence_documents(id),
    cited_pmid   text,
    cited_doi    text,
    match_status text NOT NULL,
    confidence   numeric(4,3),
    span_text    text,
    created_at   timestamptz DEFAULT now(),
    CONSTRAINT answer_citations_match_status_check
        CHECK (match_status IN ('matched', 'not_found', 'mismatched', 'retracted')),
    CONSTRAINT answer_citations_answer_pmid_key UNIQUE (answer_id, cited_pmid)
);

CREATE INDEX IF NOT EXISTS answer_citations_answer_id_idx
    ON answer_citations (answer_id);
CREATE INDEX IF NOT EXISTS answer_citations_evidence_id_idx
    ON answer_citations (evidence_id);
CREATE INDEX IF NOT EXISTS answer_citations_match_status_idx
    ON answer_citations (match_status);
CREATE INDEX IF NOT EXISTS answer_citations_tenant_created_idx
    ON answer_citations (tenant_id, created_at);

-- 普通 UNIQUE 不去重 NULL PMID；独立索引允许同回答引用多条不同 DOI。
CREATE UNIQUE INDEX IF NOT EXISTS answer_citations_answer_doi_uidx
    ON answer_citations (answer_id, cited_doi)
    WHERE cited_pmid IS NULL AND cited_doi IS NOT NULL;
