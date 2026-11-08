#!/usr/bin/env python3
"""评测当前证据可定位性与可引用性（链路②③），不判定论断的语义支持。

输入：UTF-8 JSON 数组或 JSONL（每行一个对象，允许空行）。每条必填：
  {"answer_id":"ans-001", "question":"问题", "answer_text":"回答 ^[1]^",
   "citations":[{"raw":"^[1]^", "ref_type":"pmid", "ref_id":"19587680"}]}
answer_id 非空且批内唯一；question/answer_text/raw 为字符串；ref_type 为
pmid/doi/doc_key，ref_id 为非空字符串。可选 citation.evidence_id 为 UUID 字符串，
须属于该标识符、该租户的候选集。JSONL 模拟绑定，不校验 raw 是否在正文出现，
不建 answer_citations，也不评价引用片段是否支持论断或历史时点是否有效。

判定口径（一次引用出现计一次，包括同一文献的重复引用）：
* hit_rate = 命中数 / 总引用数。doc_key 精确匹配；PMID/DOI 按 identifiers_norm
  （主标识符 + alt_ids）反查，不能把 cited_by 背书数组当作被引文献本身。
  DOI URL 先复用导入器去 URL 包装，再由数据库 evidence_cite_norm 统一归一化；
  PMID 须为 ASCII 数字，DOI 须符合 10.<4-9 位数字>/<非空无空白后缀>，否则未命中。
* valid_rate = 唯一定位且通过 eligible_evidence 的引用数 / 命中数。
* citation_accuracy = 唯一定位且有效数 / 总引用数。空分母统一返回 0.0。
* grade_distribution：已唯一定位的命中引用（含失效引用）按五档统计，每次引用
  计一次；未消歧候选不计，避免把一个引用膨胀成多份低/高等级证据。
* failure_reasons：未命中 not_found；已定位行按自身状态优先判 retracted /
  superseded；active 但被统一入口排除判 tainted_by_retracted_backing（包含
  backing 文献或同一文献实体历史版本撤稿）。不另写有效性 SQL。

多候选保留所有候选及逐行状态；不任挑最高等级/最新版本，即便只有一个 active。
无 evidence_id 时 reason=ambiguous、hit=true、valid=false；ambiguous_count 单列，
仍留在总引用和命中分母内。精确绑定后只按所绑定行裁决。绑定 UUID 不在候选集内
时，若标识符有候选仍 hit=true，但 valid=false，reason=binding_mismatch，并单列
binding_mismatch_count；没有候选时仍是 not_found。所有候选仍供审计查看。
数据库读取在只读 REPEATABLE READ 快照中执行；传入已有事务时沿用调用方快照。
CLI --output 始终写完整 JSON；--format json|text 只控制控制台表现，默认 text。
为防覆盖，output 必须是新路径；输入错误/DB 错误返回非零，不输出成功报告。

用法：/usr/bin/python3 ark-api/evaluate_citations.py \
  --input ark-api/fixtures/citations_sample.jsonl --output /tmp/citations.json --format text
医疗相关 AI 输出需医学顾问审核；此工具不会生成诊断或处方。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from db import create_pool
from evidence_ingest import normalize_doi
from evidence_query import eligible_evidence

GRADES = ("strongest", "high", "moderate", "low", "weakest")
FAILURES = ("not_found", "retracted", "superseded", "tainted_by_retracted_backing")


def _string(value, field, *, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        raise ValueError(f"{field} 必须是{'非空' if nonempty else ''}字符串")


def validate_answers(records):
    """数据库访问前校验整批输入；格式错误不应被伪装为零命中。"""
    if not isinstance(records, list):
        raise ValueError("输入必须是 JSON 数组或 JSONL 对象序列")
    seen = set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("answer 必须是对象")
        for field in ("answer_id", "question", "answer_text"):
            _string(row.get(field), field, nonempty=field == "answer_id")
        if row["answer_id"] in seen:
            raise ValueError("answer_id 不能重复")
        seen.add(row["answer_id"])
        if not isinstance(row.get("citations"), list):
            raise ValueError("citations 必须是数组")
        for cite in row["citations"]:
            if not isinstance(cite, dict):
                raise ValueError("citation 必须是对象")
            _string(cite.get("raw"), "raw")
            if cite.get("ref_type") not in ("pmid", "doi", "doc_key"):
                raise ValueError("ref_type 必须是 pmid/doi/doc_key")
            _string(cite.get("ref_id"), "ref_id", nonempty=True)
            if "evidence_id" in cite:
                _string(cite["evidence_id"], "evidence_id", nonempty=True)
                try:
                    UUID(cite["evidence_id"])
                except ValueError as exc:
                    raise ValueError("evidence_id 必须是 UUID") from exc


def load_answers(path: str | Path) -> list[dict[str, Any]]:
    """.jsonl 按行读，其余路径按 JSON 数组读；空 JSONL 合法。"""
    path = Path(path)
    content = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        records = []
        for line_no, line in enumerate(content.splitlines(), 1):
            if line.strip():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise ValueError(f"JSONL 第 {line_no} 行无效: {exc.msg}") from exc
    else:
        records = json.loads(content)
    validate_answers(records)
    return records


async def _lookup(conn, cite, tenant_id):
    """仅做反查；不在 SQL 内复制有效性或撤稿传播谓词。"""
    ref = cite["ref_id"]
    if cite["ref_type"] == "doc_key":
        normalized = ref
        rows = await conn.fetch(
            "SELECT id, doc_key, doc_type, status, evidence_grade, grade_basis, "
            "source_system, source_id, source_version FROM evidence_documents "
            "WHERE tenant_id=$1 AND doc_key=$2 ORDER BY id", tenant_id, ref)
    else:
        if cite["ref_type"] == "doi":
            ref = normalize_doi(ref)
        normalized = await conn.fetchval("SELECT evidence_cite_norm($1)", ref)
        pattern = r"[0-9]+" if cite["ref_type"] == "pmid" else r"10\.[0-9]{4,9}/[^\s]+"
        if not normalized or not re.fullmatch(pattern, normalized):
            return normalized, []
        rows = await conn.fetch(
            "SELECT id, doc_key, doc_type, status, evidence_grade, grade_basis, "
            "source_system, source_id, source_version FROM evidence_documents "
            "WHERE tenant_id=$1 AND identifiers_norm && ARRAY[$2::text] ORDER BY id",
            tenant_id, normalized)
    return normalized, rows


async def _judge_citation(conn, cite, tenant_id, eligible_cache):
    normalized, rows = await _lookup(conn, cite, tenant_id)
    candidates = []
    for row in rows:
        key = row["doc_key"]
        if key not in eligible_cache:
            eligible = await eligible_evidence(key, tenant_id, conn=conn)
            eligible_cache[key] = {str(r["id"]) for r in eligible}
        valid = str(row["id"]) in eligible_cache[key]
        reason = None if valid else (
            row["status"] if row["status"] in ("retracted", "superseded")
            else "tainted_by_retracted_backing")
        candidates.append({**dict(row), "id": str(row["id"]),
                           "valid": valid, "reason": reason})
    selected = candidates
    if "evidence_id" in cite:
        bound_id = str(UUID(cite["evidence_id"]))
        selected = [r for r in candidates if r["id"] == bound_id]
    resolved = selected[0] if len(selected) == 1 else None
    reason = resolved["reason"] if resolved else (
        "ambiguous" if selected else ("binding_mismatch" if candidates else "not_found"))
    return {**cite, "normalized_ref_id": normalized, "candidates": candidates,
            "hit": bool(candidates), "valid": bool(resolved and resolved["valid"]),
            "reason": reason, "resolved_evidence_id": resolved["id"] if resolved else None,
            "resolve_status": "resolved" if resolved else (
                "ambiguous" if selected else "unresolved")}


def _summarize(answers):
    citations = [c for a in answers for c in a["citations"]]
    total = len(citations)
    hits = sum(c["hit"] for c in citations)
    valid = sum(c["valid"] for c in citations)
    reasons = Counter(c["reason"] for c in citations)
    grades = Counter()
    for cite in citations:
        if cite["resolved_evidence_id"]:
            row = next(r for r in cite["candidates"] if r["id"] == cite["resolved_evidence_id"])
            grades[row["evidence_grade"]] += 1
    return {"total_answers": len(answers), "total_citations": total,
            "hit_count": hits, "valid_count": valid,
            "hit_rate": hits / total if total else 0.0,
            "valid_rate": valid / hits if hits else 0.0,
            "citation_accuracy": valid / total if total else 0.0,
            "grade_distribution": {g: grades[g] for g in GRADES},
            "failure_reasons": {f: reasons[f] for f in FAILURES},
            "ambiguous_count": reasons["ambiguous"],
            "binding_mismatch_count": reasons["binding_mismatch"]}


async def evaluate_citations(
    records: list[dict[str, Any]], *, conn: asyncpg.Connection | None = None,
    tenant_id: int = 1,
) -> dict[str, Any]:
    """评测整批输入，可传独占 schema 连接；不修改输入或数据库。"""
    validate_answers(records)
    if type(tenant_id) is not int or tenant_id <= 0:
        raise ValueError("tenant_id 必须是正整数")
    if conn is None:
        pool = await create_pool()
        try:
            async with pool.acquire() as connection:
                return await evaluate_citations(records, conn=connection, tenant_id=tenant_id)
        finally:
            await pool.close()
    transaction = (conn.transaction() if conn.is_in_transaction() else
                   conn.transaction(isolation="repeatable_read", readonly=True))
    async with transaction:
        answers, cache = [], {}
        for record in records:
            citations = [await _judge_citation(conn, c, tenant_id, cache)
                         for c in record["citations"]]
            answers.append({**record, "citations": citations})
        return {"metric_scope": "current_evidence_availability_not_claim_entailment",
                "tenant_id": tenant_id, "summary": _summarize(answers), "answers": answers}


def render_text(report: dict[str, Any]) -> str:
    """控制台摘要保留机器指标名，便于对账。"""
    s = report["summary"]
    lines = [f"回答 {s['total_answers']} 条；引用 {s['total_citations']} 次；"
             f"命中 {s['hit_count']}；有效 {s['valid_count']}"]
    lines.extend(f"{key}: {s[key]:.2%}" for key in
                 ("hit_rate", "valid_rate", "citation_accuracy"))
    for key in ("grade_distribution", "failure_reasons", "ambiguous_count",
                "binding_mismatch_count"):
        lines.append(f"{key}: {json.dumps(s[key], ensure_ascii=False)}")
    lines.append("口径：当前证据可引用性，不判论断语义支持；需医学顾问审核。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="完整 JSON，新文件路径")
    parser.add_argument("--format", choices=("json", "text"), default="text")
    parser.add_argument("--tenant-id", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        if args.output.exists():
            raise ValueError("output 已存在，请使用新路径以保留旧报告")
        records = load_answers(args.input)
        report = asyncio.run(evaluate_citations(records, tenant_id=args.tenant_id))
        content = json.dumps(report, ensure_ascii=False, indent=2)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(content + "\n")
        print(content if args.format == "json" else render_text(report))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"评测失败（{type(exc).__name__}）：{exc}\n")
    except (asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as exc:
        # DB 异常可能含连接配置，只回显类型及 SQLSTATE；API 调用方仍得到原异常。
        parser.exit(1, f"数据库评测失败（{type(exc).__name__}, "
                       f"SQLSTATE={getattr(exc, 'sqlstate', None)}）。\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
