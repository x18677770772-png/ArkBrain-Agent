"""evidence_documents 可引用候选的**唯一入口**（ark-api 侧门面）。

为什么必须有唯一入口（Codex 挑战评审 F2）：
  撤稿传播是**检索期**语义。派生证据行（gene / drug_evidence / clock）本身没被撤稿，
  只是它赖以成立的文献塌了。把派生行写成 status='retracted' 是**伪写**
  —— 会让审计误以为「该基因证据自身被撤稿」。因此：
    · 撤稿写入只作用于**文献版本行**（retract_literature()）；
    · 派生行的失格只在**取候选时**被排除（eligible_evidence()）。
  于是「哪些行可被引用」必须由一个统一谓词裁决，
  **禁止各业务方裸写 WHERE status='active'**（否则漏掉撤稿传播 → 引用正确率虚高）。

口径边界（本模块只回答第一个问题）：
  · 「当前是否已撤稿 / 失效」        → 本模块（eligible_evidence）
  · 「回答当时引用是否支持该论断」    → 下一张表 answer_citations（0004 迁移）：
                                        绑定精确 evidence_id + 逐字片段 + 引用时快照。
  两者不可互相替代：历史回答引用的行即使后来被撤稿，也不能倒推「当时就不该引用」。

标识符规范化：
  cited_by 元素形如 'pmid:19587680' / 'doi:10.7554/eLife.61073'，
  而文献行的 doi_pmid 存裸标识符。归一化（剥前缀 + 小写）由数据库函数
  evidence_cite_norm() 统一完成，检索侧与写入侧**必须同用**，禁止在 Python 侧另写一套。
  同一篇文献的 PMID 与 DOI 是两个不同字符串，归一化无法自动等价——
  导入层须把另一个放进 alt_ids（标识符别名集合），撤稿信号按任一标识符都能命中。

版本收敛（F3）：
  返回的是**候选集**，不是单行。调用方**不得**按 source_version 取「最新」——
  source_version 是各源自由文本、跨源无可比序（Codex F3），取「最新」会把真正被引用的
  证据替换成另一条。每行带 version_resolution 字段：
    · 'unique_current'                —— 该版本组内当前版本唯一
    · 'ambiguous_multiple_current'    —— 组内仍有多条 active（异常），须显式消歧
  doc_key_candidate_count > 1 时说明该 doc_key 下有多条**独立**证据
  （同 symbol / compound 天然对应多条，见 DESIGN §2.3），同样不得任挑一条。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Sequence

import asyncpg

from db import create_pool

__all__ = [
    "eligible_evidence",
    "retract_literature",
    "ELIGIBLE_SQL",
    "RETRACT_SQL",
]


# 取候选：撤稿排除（引用侧 + 实体侧）+ 版本收敛标记。
# 全部判定在数据库侧完成（evidence_eligible_candidates），Python 侧不复制谓词逻辑，
# 避免两处实现漂移（Codex F2：谓词只存在于文档里 = 没有入口）。
#
# evidence_eligible_candidates 返回 SETOF jsonb（一行一个 jsonb 对象），
# 故这里用 jsonb_array_elements + jsonb_populate_record 的等价写法展开为多列：
# 直接 `SELECT * FROM fn(...)` 只会得到一列 jsonb，调用方拿不到字段。
# 用 jsonb_each_text 展开成 (key, value) 行再转回 dict —— 但那样丢失类型。
# 故改为：把每个 jsonb 对象转成一条记录（jsonb_populate_record 需要复合类型，
# 此处用 to_jsonb(...) -> jsonb_populate_record(NULL::record) 不可行）。
# 最简做法：SQL 侧返回 jsonb，Python 侧解包（见 _fetch_candidates）。
ELIGIBLE_SQL = """
SELECT evidence_eligible_candidates($1, $2, $3) AS row_json
"""

# 撤稿写入：只作用于文献版本行（doc_type='literature'）。
# 派生证据行绝不被写成 retracted —— 它们的失格由 ELIGIBLE_SQL 在检索期排除（Codex F2b）。
# 匹配走 identifiers_norm（主标识符 ∪ 别名）：按 PMID 或 DOI 任一标识符发来的
# 撤稿信号都能命中同一文献实体。
RETRACT_SQL = """
UPDATE evidence_documents
   SET status                = 'retracted',
       retracted_at          = $2,
       retraction_source     = $3,
       retraction_notice_id  = $4,
       updated_at            = now()
 WHERE doc_type = 'literature'
   AND status = 'active'
   AND identifiers_norm && ARRAY[evidence_cite_norm($1)]
RETURNING id, doc_type, source_system, source_id, source_version, doc_key,
          doi_pmid, alt_ids, status, retracted_at, retraction_source, retraction_notice_id
"""


async def _with_conn(fn):
    """没有传 conn 时开一条短连接（自建自销），传了就复用调用方的连接。"""
    pool = await create_pool()
    try:
        async with pool.acquire() as conn:
            return await fn(conn)
    finally:
        await pool.close()


async def eligible_evidence(
    doc_key: str,
    tenant_id: int = 1,
    *,
    conn: asyncpg.Connection | None = None,
    doc_types: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """取某 doc_key 的**可引用候选集**（撤稿排除 + 版本收敛标记）。

    返回每行是 evidence_documents 的一行，外加三个判定字段：
      version_group           —— 版本组键（文献按实体标识符，其余按 source_system/source_id）
      version_resolution      —— 'unique_current'（组内当前版本唯一）
                                 | 'ambiguous_multiple_current'（组内多条 active，须消歧）
      version_group_size      —— 组内 active 行数
      doc_key_candidate_count —— 该 doc_key 下独立候选条数

    【重要】同一 doc_key 返回多条候选是**正常**的：同 symbol / compound 天然对应多条
    独立证据（DESIGN §2.3）。调用方**不得**在此按 source_version 取「最新」——
    source_version 是各源自由文本、跨源无可比序（Codex F3）；歧义必须显式保留，
    交由 answer_citations 绑定精确 evidence_id 或人工消歧。

    用法:
        rows = await eligible_evidence("TERT", tenant_id=1)
    """
    if conn is not None:
        return await _fetch_candidates(conn, doc_key, tenant_id, doc_types)
    return await _with_conn(
        lambda c: _fetch_candidates(c, doc_key, tenant_id, doc_types)
    )


async def _fetch_candidates(
    conn: asyncpg.Connection,
    doc_key: str,
    tenant_id: int,
    doc_types: Sequence[str] | None,
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        ELIGIBLE_SQL, doc_key, tenant_id, list(doc_types) if doc_types else None
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        payload = r["row_json"]
        # asyncpg 已注册 jsonb codec 时是 dict；未注册（外部自建连接）时是 str。
        if isinstance(payload, str):
            payload = json.loads(payload)
        out.append(payload)
    return out


async def retract_literature(
    ref: str,
    *,
    retracted_at: datetime | None = None,
    retraction_source: str = "manual",
    notice_id: str | None = None,
    conn: asyncpg.Connection | None = None,
) -> list[dict[str, Any]]:
    """撤稿写入：把**文献实体**的当前版本行标为 retracted。

    ref 可以是 'pmid:19587680' / 'doi:10.7554/eLife.61073' / 裸标识符，
    内部用 evidence_cite_norm() 归一化，并按标识符**别名集合**匹配
    （同一篇文献的 PMID 与 DOI 都能命中，见 DESIGN §5 G4 与 alt_ids 列）。

    只改文献版本行（doc_type='literature' 且 status='active'）；派生证据行保持
    status='active'，它们的失格由 eligible_evidence() 在检索期排除（Codex F2b）。
    历史版本行（superseded）不改 —— 撤稿是实体级事实，由传播谓词覆盖。

    返回被撤稿的行（通常 0 或 1 条）。
    """
    async def _run(c: asyncpg.Connection) -> list[dict[str, Any]]:
        rows = await c.fetch(
            RETRACT_SQL,
            ref,
            retracted_at or datetime.now(),
            retraction_source,
            notice_id,
        )
        return [dict(r) for r in rows]

    if conn is not None:
        return await _run(conn)
    return await _with_conn(_run)
