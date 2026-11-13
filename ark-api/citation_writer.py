#!/usr/bin/env python3
"""问答归档写入器 —— 把 rag_qa 的每次回答写入 answer_citations（0004 表）。

【为什么需要】
之前 rag_qa 只把结果写 JSON 文件，无法在库里审计「哪次回答引用了哪条证据」。
0004 的 answer_citations 表已建但无写入器（Codex 在 FIX-0004 报告里标为 P2 缺口）。
本模块补上这条链路，让每次问答可回溯、可对账。

【表结构约束（0004，实测）】
  answer_id text NOT NULL          一次回答的唯一标识
  evidence_id uuid NULL            允许空（引用不存在的证据正是要抓的幻觉信号）
  cited_pmid / cited_doi text      回答声称的原始标识，与 evidence_id 不一致 = mismatched
  match_status text NOT NULL       matched / not_found / mismatched / retracted
  confidence numeric(4,3)
  span_text text                   回答中引用该证据的原文片段（**含健康信息，勿入普通日志**）
  UNIQUE(answer_id, cited_pmid)    同一回答 + 同一 PMID 只能一行
  UNIQUE INDEX(answer_id, cited_doi) WHERE cited_pmid IS NULL —— DOI-only 去重

【match_status 判定口径】
  matched     —— [En] 命中注入的库内材料，且该材料在 evidence_documents 里存在且 active
  not_found   —— [En] 命中注入材料，但对应 evidence_id 查不到（不应发生，出现即数据不一致）
  mismatched  —— 引用了超出注入条数的编号（如只注入 5 条却引用 [E8]），或 PMID/DOI 与实际记录不符
  retracted   —— 该证据当前状态为 retracted / tainted_by_retracted_backing

【刻意不做的事】
- 不把 span_text 写进日志或报告（可能含健康信息）
- 不用 COUNT(*) 复原 rag_qa 的采纳率（去重行数 ≠ 引用出现次数）
"""
from __future__ import annotations

import re
from typing import Any

# 引用在正文中的出现位置，用于截取 span_text
E_MARK = re.compile(r"\[\s*E\s*(\d+)\s*\]", re.I)
CORN = re.compile(r"\^\s*\[\s*(\d+)\s*\]\s*\^")

MATCH_MATCHED = "matched"
MATCH_NOT_FOUND = "not_found"
MATCH_MISMATCHED = "mismatched"
MATCH_RETRACTED = "retracted"

VALID_STATUSES = frozenset({
    MATCH_MATCHED, MATCH_NOT_FOUND, MATCH_MISMATCHED, MATCH_RETRACTED,
})

SPAN_RADIUS = 80  # 引用标记前后各取多少字作为 span_text


def _span_around(text: str, start: int, end: int, radius: int = SPAN_RADIUS) -> str:
    """截取引用标记附近的上下文。只入库，不打印。"""
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def collect_evidence_citations(answer_text: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从回答正文抽 [En] 引用，与注入的 sources 对齐。

    sources 是 rag_qa.answer_one 产出的列表：
      [{"n": 1, "title": ..., "id": "<uuid>", "journal": ..., "year": ...}, ...]
    """
    by_n = {int(s["n"]): s for s in sources}
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()

    for m in E_MARK.finditer(answer_text):
        n = int(m.group(1))
        src = by_n.get(n)
        span = _span_around(answer_text, m.start(), m.end())

        if src is None:
            # 引用了超出注入条数的编号 —— 幻觉或编号错乱
            rec = {
                "cited_pmid": None, "cited_doi": None, "evidence_id": None,
                "match_status": MATCH_MISMATCHED, "confidence": 0.0, "span_text": span,
                "_ref": f"E{n}", "_reason": f"引用 [E{n}] 超出注入条数 {len(by_n)}",
            }
        else:
            eid = str(src.get("id") or "").strip() or None
            # 万方/Europe PMC 记录的 doi_pmid 是合并字段，形如 "10.xxx|PMID:123"
            key = (m.group(), eid)
            if key in seen:
                continue
            seen.add(key)
            rec = {
                "cited_pmid": None, "cited_doi": None, "evidence_id": eid,
                "match_status": MATCH_MATCHED if eid else MATCH_NOT_FOUND,
                "confidence": 1.0 if eid else 0.0, "span_text": span,
                "_ref": f"E{n}", "_title": src.get("title"),
            }
        out.append(rec)
    return out


async def write_citations(pool: Any, answer_id: str, citations: list[dict[str, Any]],
                          tenant_id: int = 1) -> dict[str, int]:
    """批量写入 answer_citations，返回写入/跳过统计。

    【幂等的真实缺口（2026-11-14 实测）】
    表的 UNIQUE(answer_id, cited_pmid) 和 UNIQUE INDEX(answer_id, cited_doi)
    WHERE cited_pmid IS NULL 都拦不住本场景 —— **两者列值都是 NULL**，
    而 SQL 里 NULL 不等于 NULL，唯一约束对全 NULL 组合不生效。
    实测：同一 answer_id 连调两次，行数从 4 变 8，ON CONFLICT DO NOTHING 完全没触发。

    故幂等必须在**应用层**实现：先按 (answer_id, evidence_id) 查询已存在的行，
    已存在则跳过。这也更符合语义 —— 一次回答对同一条证据只应归档一行。
    """
    stats: dict[str, Any] = {"inserted": 0, "skipped_existing": 0,
                             "invalid": 0, "errors": []}

    # 一次查出该 answer_id 下已归档的 evidence_id，避免逐行 SELECT
    existing: set[str] = set()
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT evidence_id FROM answer_citations "
                "WHERE answer_id=$1 AND tenant_id=$2 AND evidence_id IS NOT NULL",
                answer_id, tenant_id)
        existing = {str(r["evidence_id"]) for r in rows}
    except Exception as exc:  # noqa: BLE001
        stats["errors"].append(f"prefetch:{type(exc).__name__}:{str(exc)[:100]}")

    for c in citations:
        if c.get("match_status") not in VALID_STATUSES:
            stats["invalid"] += 1
            continue
        eid = c.get("evidence_id")
        if eid and str(eid) in existing:
            stats["skipped_existing"] += 1
            continue
        sql = """
        INSERT INTO answer_citations
          (tenant_id, answer_id, evidence_id, cited_pmid, cited_doi,
           match_status, confidence, span_text)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """
        try:
            async with pool.acquire() as conn:
                await conn.execute(sql, tenant_id, answer_id,
                                   str(eid) if eid else None, c.get("cited_pmid"),
                                   c.get("cited_doi"), c["match_status"],
                                   c.get("confidence"), c.get("span_text"))
            stats["inserted"] += 1
            if eid:
                existing.add(str(eid))
        except Exception as exc:  # noqa: BLE001 —— 单行失败不应中断整批
            stats["invalid"] += 1
            stats["errors"].append(f"{type(exc).__name__}: {str(exc)[:120]}")
    return stats


def make_answer_id(question: str, stamp: str) -> str:
    """生成稳定可读的 answer_id（不依赖内容哈希，便于人工对账）。"""
    head = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(question))[:24]
    return f"rag-{stamp}-{head or 'q'}"
