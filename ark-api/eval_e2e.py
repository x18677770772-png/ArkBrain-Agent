#!/usr/bin/env python3
"""citation-e2e：库内种子 → 网关百川真实回答 → JSONL → 引用评测器。

默认只调用 5 次；--limit 0 遍历三类去重 doc_key。所有输出创建新文件以保护
旧报告。报告中的指标表示当前库内证据可定位性/有效性，不判论断语义支持。
医疗相关 AI 输出需医学顾问审核。仅从网关取回答，不直连供应商。
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

import asyncpg
import httpx

from db import create_pool
from evaluate_citations import evaluate_citations, load_answers

CORNER = re.compile(r"\^\s*\[\s*([0-9]+)\s*\]\s*\^")
HERE = Path(__file__).resolve().parent


def parse_corners(text):
    """按正文出现顺序保留重复角标；重复引用仍参与评测分母。"""
    return [{"raw": m.group(), "ref_num": int(m[1])} for m in CORNER.finditer(text)]


def normalize_reference(value):
    """只识别可靠标识符，不从任意网页 URL 猜测 PMID。"""
    if not isinstance(value, (str, int)):
        return None
    value = str(value).strip()
    parsed = urlparse(value)
    if parsed.hostname == "pubmed.ncbi.nlm.nih.gov":
        match = re.fullmatch(r"/([0-9]+)/?", parsed.path)
        return ("pmid", match[1]) if match else None
    pmid = re.fullmatch(r"(?:(?:pmid|pubmed):\s*)?([0-9]+)", value, re.I)
    if pmid:
        return "pmid", pmid[1]
    if parsed.hostname in ("doi.org", "dx.doi.org"):
        value = parsed.path.lstrip("/")
    value = re.sub(r"^doi:\s*", "", value, flags=re.I)
    if re.fullmatch(r"10\.[0-9]{4,9}/[^\s]+", value):
        return "doi", value.lower()
    return None


def _reference(evidence):
    for key in ("pmid", "doi", "url", "http"):
        ref = normalize_reference(evidence.get(key))
        if ref:
            return ref
    return None


def _unresolved(raw, number, reason):
    return {"raw": raw, "ref_type": "pmid",
            "ref_id": f"unresolved:{reason}:{number}", "alignment_reason": reason}


def _align(corners, groundings, no_grounding):
    by_num = {}
    for item in groundings:
        number = str(item.get("ref_num", ""))
        by_num.setdefault(number, []).append(item)
    citations = []
    for corner in corners:
        number = corner["ref_num"]
        matches = by_num.get(str(number), [])
        ref = _reference(matches[0]) if len(matches) == 1 and not no_grounding else None
        if ref:
            citations.append({"raw": corner["raw"], "ref_type": ref[0],
                              "ref_id": ref[1], "ref_num": number})
        else:
            reason = "no_grounding" if no_grounding else (
                "unresolved_identifier" if len(matches) == 1 else "unmatched_ref_num")
            citations.append(_unresolved(corner["raw"], number, reason))
    return citations, by_num


def _usage(payload):
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return {}
    return {k: v for k, v in usage.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}


def _validate_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("invalid_payload")
    if "usage" in payload and not isinstance(payload["usage"], dict):
        raise ValueError("invalid_usage")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("invalid_choices")
    choice = choices[0]
    if not isinstance(choice.get("message"), dict):
        raise ValueError("invalid_message")
    if choice.get("grounding") is not None and not isinstance(choice["grounding"], dict):
        raise ValueError("invalid_grounding")


def build_answer(answer_id, question, payload, request_id):
    _validate_payload(payload)
    choice = payload["choices"][0]
    text = choice["message"]["content"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty_or_invalid_answer")
    usage = _usage(payload)
    groundings = (choice.get("grounding") or {}).get("evidence") or []
    if not isinstance(groundings, list) or any(not isinstance(g, dict) for g in groundings):
        raise ValueError("invalid_grounding")
    corners = parse_corners(text)
    search_count = usage.get("search_count", payload.get("search_count"))
    no_grounding = not groundings or search_count == 0
    citations, by_num = _align(corners, groundings, no_grounding)
    used = {str(c["ref_num"]) for c in corners}
    mismatch = (len(corners) != len(groundings) or used != set(by_num)
                or any(len(items) != 1 for items in by_num.values()))
    status = "no_grounding" if no_grounding else "citation_mismatch" if mismatch else "ok"
    return {"answer_id": answer_id, "question": question, "answer_text": text,
            "citations": citations, "llm_request_id": request_id,
            "groundings_count": len(groundings), "corner_count": len(corners),
            "status": status, "citation_mismatch": mismatch, "groundings": groundings,
            "unused_groundings": [g for g in groundings if str(g.get("ref_num")) not in used],
            "usage": usage, "search_count": search_count,
            "review_notice": "需医学顾问审核"}


async def select_seeds(limit=5, tenant_id=1):
    """各类轮转、doc_key 排序，可复现且小样本覆盖三类；只读库。"""
    pool = await create_pool()
    try:
        rows = await pool.fetch("""
            WITH keys AS (
              SELECT DISTINCT doc_type, doc_key FROM evidence_documents
              WHERE tenant_id=$1 AND doc_type IN ('gene','drug_evidence','clock')
                AND doc_key IS NOT NULL AND btrim(doc_key) <> ''
            ), ranked AS (
              SELECT *, row_number() OVER (PARTITION BY doc_type ORDER BY doc_key) AS n
              FROM keys
            ) SELECT doc_type, doc_key FROM ranked
            ORDER BY n, CASE doc_type WHEN 'gene' THEN 1 WHEN 'drug_evidence' THEN 2 ELSE 3 END
            LIMIT $2
        """, tenant_id, limit or None)
    finally:
        await pool.close()
    labels = {"gene": "基因", "drug_evidence": "药物相关证据", "clock": "衰老时钟"}
    return [{**dict(row), "question": f"{row['doc_key']}（{labels[row['doc_type']]}）"
             "与寿命或衰老有什么关系？有哪些证据及局限？"} for row in rows]


def load_gateway_token(path):
    token = os.environ.get("ARK_GATEWAY_TOKEN")
    if token:
        return token
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "ARK_GATEWAY_TOKEN":
            token = value.strip().strip("\"'")
            if token:
                return token
    raise ValueError("ARK_GATEWAY_TOKEN 未配置")


async def call_gateway(client, token, question, tenant_id=1):
    response = await client.post("/v1/chat/completions", headers={
        "Authorization": f"Bearer {token}"}, json={
        "provider": "baichuan", "model": "Baichuan-M3-Plus", "tenant_id": tenant_id,
        "actor": "citation-e2e", "max_tokens": 1800, "messages": [
            {"role": "user", "content": "你是循证研究助手。请检索公开文献，简洁回答。"
             "正文引用必须使用 ^[1]^ 角标，数字与检索 grounding 的 ref_num 一致。"
             "末尾列出引用清单（使用普通 [1] 编号），含 PMID 或 DOI 或 URL。"
             "不编造引用，区分动物与人类证据，不给诊断处方。末尾注明：需医学顾问审核。\n问题：" + question}]})
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise httpx.HTTPStatusError("invalid_json", request=response.request,
                                    response=response) from exc
    return payload, response.headers.get("x-request-id")


def _error_answer(answer_id, question, exc, request_id=None, usage=None):
    response = getattr(exc, "response", None)
    if response is not None:
        request_id = response.headers.get("x-request-id", request_id)
    return {"answer_id": answer_id, "question": question, "answer_text": "",
            "citations": [], "llm_request_id": request_id, "groundings_count": 0,
            "corner_count": 0, "status": "llm_error", "usage": usage or {},
            "error": {"type": type(exc).__name__,
                      "http_status": response.status_code if response is not None else None}}


async def run_pipeline(seeds, call, jsonl_path, *, evaluator=evaluate_citations, tenant_id=1):
    answers = []
    with Path(jsonl_path).open("x", encoding="utf-8") as stream:
        for index, seed in enumerate(seeds, 1):
            answer_id, question = f"e2e-{index:04d}", seed["question"]
            request_id, payload = None, {}
            try:
                payload, request_id = await call(question)
                row = build_answer(answer_id, question, payload, request_id)
            except (httpx.HTTPError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
                row = _error_answer(answer_id, question, exc, request_id, _usage(payload))
            row["seed"] = seed
            answers.append(row)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
    evaluated = await evaluator(load_answers(jsonl_path), tenant_id=tenant_id)
    judged = {a["answer_id"]: a for a in evaluated["answers"]}
    answers = [judged.get(a["answer_id"], a) for a in answers]
    counts = Counter(a["status"] for a in answers)
    usage = {key: sum(a["usage"].get(key, 0) or 0 for a in answers)
             for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return {"metric_scope": "current_evidence_availability_not_claim_entailment",
            "review_notice": "需医学顾问审核", "answers": answers,
            "summary": {**evaluated["summary"], "seed_count": len(seeds),
                        "llm_ok": len(answers) - counts["llm_error"],
                        **{k: counts[k] for k in ("llm_error", "no_grounding")},
                        "citation_mismatch": sum(a.get("citation_mismatch", False) for a in answers),
                        "usage": usage, "usage_missing_count": sum(not a["usage"] for a in answers)}}


async def _run(args):
    token = load_gateway_token(args.gateway_env)
    seeds = await select_seeds(args.limit, args.tenant_id)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:3725", timeout=args.timeout,
                                 trust_env=False) as client:
        async def call(question):
            return await call_gateway(client, token, question, args.tenant_id)
        report = await run_pipeline(seeds, call, args.jsonl, tenant_id=args.tenant_id)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=5, help="默认 5；0 为三类全部去重键")
    parser.add_argument("--tenant-id", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--output", type=Path, default=Path("/tmp/eval_e2e_report.json"))
    parser.add_argument("--jsonl", type=Path, default=Path("/tmp/eval_e2e_answers.jsonl"))
    parser.add_argument("--gateway-env", type=Path, default=HERE.parent / "ark-gateway" / ".env")
    args = parser.parse_args(argv)
    if args.limit < 0 or args.tenant_id <= 0 or args.timeout <= 0:
        parser.error("limit 须非负，tenant-id/timeout 须为正")
    if args.output.resolve() == args.jsonl.resolve() or args.output.exists() or args.jsonl.exists():
        parser.error("output/jsonl 必须是不同的新文件路径，请保留或备份旧报告")
    try:
        asyncio.run(_run(args))
    except (OSError, ValueError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as exc:
        parser.exit(1, f"流水线失败：{type(exc).__name__}（未输出成功报告）。\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
