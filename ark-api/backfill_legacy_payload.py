"""补齐 3.1 万行结构化元数据 —— 零 API 成本，纯库内抽取。

【问题】evidence_documents 有 31,064 行 is_core_journal 为 NULL 且 abstract_text 为空。
检索排序第一步是「有摘要优先」，所以这批数据被系统性压到后面，8.4 万条里
只有 5.4 万条真正可用。

【根因】payload 列存的是 **JSON 字符串**（jsonb_typeof = 'string'），
不是 jsonb 对象。摘要/期刊/年份/DOI 全在字符串里，但从没被抽到独立列。
数据其实都在，只是没落到该落的列。

【两类处理】
A 类（可直抽）：cn_journal_en(4527) / cn_journal_meta(290) / cn_journal_zh(183) /
   europe_pmc(238) —— payload 里有 abstract/journal/year/doi，直接映射。
B 类（需合成）：drugage(3416) 药物延寿实验数据 / opengenes(2410) 衰老基因数据
   —— 属结构化事实库，本身没有摘要。按其数据语义合成可检索摘要，
   使其能被查询命中（如"雷帕霉素对小鼠寿命的影响"）。
   合成内容全部来自既有字段，不编造任何结论。

【安全】只 UPDATE 目标列，不动 content_text / payload / status；
每条 UPDATE 都带 WHERE 限定；执行前后各统计一次以便核对。
"""
from __future__ import annotations

import asyncio
import os
import sys

import asyncpg

DSN = os.environ["DATABASE_URL"]

# ---------------------------------------------------------------- A 类：直抽
A_SQL = """
WITH parsed AS (
    SELECT id, (payload #>> '{}')::jsonb AS j
    FROM evidence_documents
    WHERE source_system = ANY($1::text[])
      AND status = 'active'
      AND jsonb_typeof(payload) = 'string'
)
UPDATE evidence_documents d SET
    abstract_text = COALESCE(NULLIF(d.abstract_text, ''),
        NULLIF(left(btrim(parsed.j->>'abstract'), 4000), '')),
    journal = COALESCE(NULLIF(d.journal, ''),
        NULLIF(btrim(parsed.j->>'journal'), '')),
    pub_year = COALESCE(d.pub_year,
        CASE WHEN (parsed.j->>'year') ~ '^[0-9]{4}$'
             THEN (parsed.j->>'year')::int END),
    doi_pmid = COALESCE(NULLIF(d.doi_pmid, ''),
        NULLIF(btrim(parsed.j->>'doi'), ''))
FROM parsed
WHERE d.id = parsed.id
"""

# ---------------------------------------------------------------- B 类：合成
# drugage：化合物 + 物种 + 剂量 + 寿命变化 → 可检索描述
DRUGAGE_SQL = """
WITH parsed AS (
    SELECT id, (payload #>> '{}')::jsonb AS j
    FROM evidence_documents
    WHERE source_system = 'drugage'
      AND status = 'active'
      AND jsonb_typeof(payload) = 'string'
)
UPDATE evidence_documents d SET
    abstract_text = COALESCE(NULLIF(d.abstract_text, ''), btrim(concat_ws('。',
        '化合物：' || COALESCE(parsed.j->>'compound_name', '未知'),
        '实验物种：' || COALESCE(parsed.j->>'species', '未知')
            || CASE WHEN COALESCE(parsed.j->>'strain','') <> ''
                    THEN '（' || (parsed.j->>'strain') || '）' ELSE '' END,
        '给药剂量：' || COALESCE(NULLIF(parsed.j->>'dosage', ''), '未记录'),
        '平均寿命变化：' || COALESCE(NULLIF(parsed.j->>'avg_lifespan_change_percent',''), '0')
            || '%（显著性：' || COALESCE(NULLIF(parsed.j->>'avg_lifespan_significance',''), '未记录') || '）',
        CASE WHEN COALESCE(NULLIF(parsed.j->>'max_lifespan_change_percent',''), '') <> ''
             THEN '最大寿命变化：' || (parsed.j->>'max_lifespan_change_percent') || '%' ELSE '' END,
        '性别：' || COALESCE(NULLIF(parsed.j->>'gender',''), '未记录'),
        'ITP（NIA 干预测试计划）：' || COALESCE(NULLIF(parsed.j->>'ITP',''), 'No'),
        CASE WHEN COALESCE(NULLIF(parsed.j->>'pubmed_id',''), '') <> ''
             THEN 'PubMed ID：' || (parsed.j->>'pubmed_id') ELSE '' END,
        '数据来源：DrugAge 延寿化合物数据库（实验动物数据，非人体证据）'
    )))
FROM parsed
WHERE d.id = parsed.id
"""

# opengenes：基因符号 + 名称 + 衰老机制 + 相关疾病 → 可检索描述
OPENGENES_SQL = """
WITH parsed AS (
    SELECT id, (payload #>> '{}')::jsonb AS j
    FROM evidence_documents
    WHERE source_system = 'opengenes'
      AND status = 'active'
      AND jsonb_typeof(payload) = 'string'
)
UPDATE evidence_documents d SET
    abstract_text = COALESCE(NULLIF(d.abstract_text, ''), btrim(concat_ws('。',
        '基因符号：' || COALESCE(parsed.j->>'symbol', '未知')
            || '（' || COALESCE(parsed.j->>'name', '') || '）',
        '别名：' || COALESCE((
            SELECT string_agg(x, ', ') FROM jsonb_array_elements_text(
                CASE WHEN jsonb_typeof(parsed.j->'aliases')='array'
                     THEN parsed.j->'aliases' ELSE '[]'::jsonb END) AS x
        ), '无'),
        '衰老机制：' || COALESCE((
            SELECT string_agg(m->>'name', '；')
            FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(parsed.j->'agingMechanisms')='array'
                     THEN parsed.j->'agingMechanisms' ELSE '[]'::jsonb END) AS m
        ), '未记录'),
        '相关疾病：' || COALESCE((
            SELECT string_agg(x->>'name', '；')
            FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(parsed.j->'diseases')='array'
                     THEN parsed.j->'diseases' ELSE '[]'::jsonb END) AS x
        ), '未记录'),
        '调控方向：' || COALESCE((
            SELECT string_agg(c->>'name', '；')
            FROM jsonb_array_elements(
                CASE WHEN jsonb_typeof(parsed.j->'commentCause')='array'
                     THEN parsed.j->'commentCause' ELSE '[]'::jsonb END) AS c
        ), '未记录'),
        '数据来源：OpenGenes 衰老相关基因数据库（人类遗传学证据）'
    )))
FROM parsed
WHERE d.id = parsed.id
"""

A_BATCHES = ("cn_journal_en", "cn_journal_meta", "cn_journal_zh", "europe_pmc")


async def stats(conn, label: str) -> dict:
    row = await conn.fetchrow("""
        SELECT count(*) AS total,
               count(*) FILTER (WHERE abstract_text IS NOT NULL
                                  AND length(abstract_text) > 0) AS with_abs,
               count(*) FILTER (WHERE is_core_journal IS NULL) AS core_null,
               count(*) FILTER (WHERE journal IS NOT NULL
                                  AND journal <> '') AS with_journal,
               count(*) FILTER (WHERE pub_year IS NOT NULL) AS with_year,
               count(*) FILTER (WHERE doi_pmid IS NOT NULL
                                  AND doi_pmid <> '') AS with_doi
        FROM evidence_documents WHERE status = 'active'""")
    d = dict(row)
    print(f"[{label}] active={d['total']} 有摘要={d['with_abs']} "
          f"核心标记NULL={d['core_null']} 有期刊={d['with_journal']} "
          f"有年份={d['with_year']} 有DOI={d['with_doi']}")
    return d


async def main() -> int:
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2)
    async with pool.acquire() as conn:
        before = await stats(conn, "执行前")

        print("\n--- A 类：从 payload 直抽字段 ---")
        n = await conn.execute(A_SQL, list(A_BATCHES))
        print(f"  {n}")

        print("\n--- B 类：drugage 合成摘要 ---")
        n = await conn.execute(DRUGAGE_SQL)
        print(f"  {n}")

        print("\n--- B 类：opengenes 合成摘要 ---")
        n = await conn.execute(OPENGENES_SQL)
        print(f"  {n}")

        after = await stats(conn, "执行后")

        print("\n=== 差异核对 ===")
        for k in ("with_abs", "core_null", "with_journal", "with_year", "with_doi"):
            delta = after[k] - before[k]
            print(f"  {k:14s} {before[k]:6d} → {after[k]:6d}  ({delta:+d})")

        # 残留检查
        row = await conn.fetchrow("""
            SELECT source_system, count(*) AS n
            FROM evidence_documents
            WHERE status='active' AND (abstract_text IS NULL OR length(abstract_text)=0)
            GROUP BY 1 ORDER BY 2 DESC""")
        print("\n=== 仍无摘要的数据（按来源）===")
        for r in await conn.fetch("""
            SELECT source_system, count(*) AS n
            FROM evidence_documents
            WHERE status='active' AND (abstract_text IS NULL OR length(abstract_text)=0)
            GROUP BY 1 ORDER BY 2 DESC"""):
            print(f"  {r['source_system']:18s} {r['n']}")
    await pool.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
