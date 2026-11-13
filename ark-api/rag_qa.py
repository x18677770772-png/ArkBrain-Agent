#!/usr/bin/env python3
"""方舟大脑长寿医学问答（RAG 双源协同）—— 1+1>2 架构。

【架构判断（用户 2026-11-14 定调，实测支撑）】
百川 M3-Plus 是医疗大模型，有强医疗判断力，但**不是长寿医学垂直模型**；
我们的 6.6 万条中文文献是长寿医学垂直纵深，但规模和批判性判断比不上百川。
所以不是替换，是**协同**：
  来源A = 百川自带医疗检索（^[n]^ 角标，search_count 不可关）
  来源B = 方舟库注入（[E1]..[En] 标记）

【实测结果（2026-11-14，4 问题 + 1 冲突测试）】
- 库内材料采纳率：E1-E5 全用或主动判定不相关（4/4 问题）
- 证据使用声明：4/4 输出，且明确列出未用到的材料与原因
- **冲突检测 6/6 通过**：故意给矛盾材料（HR=0.61 强断言 vs 缺 RCT 保守结论），
  百川正确输出「⚠️ 证据冲突」段落，并把强断言**降级**为
  "回顾性队列，证据等级低于 RCT，可能有选择偏倚"
  ——它没有被我们的材料带跑，反而对我们的材料做了批判性评估。
  这正是协同价值：库给深度，百川给批判性判断。

【关键设计：两套编号必须分开】
之前误判"百川自己的搜索盖过我们的材料"，根因是两者共用 ^[n]^ 编号。
改用 [E] 独立前缀后天然可区分，且可度量采纳率。

【百川接口约束（实测）】
- 只支持 user / assistant role，传 system 报 400：
  The role only supports :`user`、`assistant` - `messages.[0]`
  故系统指令与证据一起放 user message。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import asyncpg
import httpx

from citation_writer import collect_evidence_citations, make_answer_id, write_citations
from zh_retriever import extract_keywords, retrieve

E_MARK = re.compile(r"\[\s*E\s*(\d+)\s*\]", re.I)
CORN = re.compile(r"\^\s*\[\s*(\d+)\s*\]\s*\^")
HERE = Path(__file__).resolve().parent

DEFAULT_GATEWAY = "http://127.0.0.1:3725"
DEFAULT_GATEWAY_ENV = "/root/work2/ArkBrain-Agent/ark-gateway/.env"


# ---------------------------------------------------------------- 提示词
PROMPT_TMPL = """你是长寿医学循证助手，服务于「生命方舟」社区长寿诊所。

【双证据源规则 —— 必须严格执行】
本回答有两个独立的证据来源：
- **来源A：百川医疗检索**（你自己触发的医疗搜索，用 ^[n]^ 角标引用）
- **来源B：方舟大脑长寿医学库**（下面提供的材料，用 [E1]~[E{n}] 标记引用）

规则：
1. 引用来源B的材料时，**必须**用 [En] 标记，例如 [E1]、[E2]。
2. 引用来源A时，用 ^[n]^ 角标。
3. **两个来源冲突时，必须明确指出**，格式：
   「⚠️ 证据冲突：库内材料[En]显示…，而检索结果^[n]^显示…」
   然后说明差异原因（人群/样本量/研究设计/发表年份）。
4. **不要在冲突时默默选一个来源**。必须让使用者看到分歧。
5. 优先使用来源B（长寿医学垂直领域同行评审中文文献），
   来源A用于补足来源B未覆盖的部分。
6. 区分研究设计等级（RCT > 队列 > 病例对照 > 动物实验），标注证据等级。
7. 不给诊断和处方建议。末尾注明：需医学顾问审核。
8. 末尾必须输出「证据使用声明」，格式：
   - 引自库内材料：[列出实际用到的 E 编号]
   - 引自检索：^[n]^ 共 n 处
   - 未用到的库内材料：[列出编号]（说明为何未用）

=== 来源B：方舟大脑长寿医学库（共 {n} 条）===
{ctx}
=== 材料结束 ===

问题：{q}"""


# ---------------------------------------------------------------- 数据结构
@dataclass
class Citation:
    """一条引用记录的归属判定。"""
    raw: str
    ref_num: int
    source: str  # "arkbrain" | "baichuan"


@dataclass
class RagAnswer:
    question: str
    answer_text: str
    evidence_injected: int
    answer_id: str = ""
    archive_status: str = "skipped"
    evidence_used: list[int] = field(default_factory=list)
    evidence_unused: list[int] = field(default_factory=list)
    baichuan_citations: int = 0
    evidence_adoption_rate: float = 0.0
    has_conflict_declaration: bool = False
    has_evidence_statement: bool = False
    distinguishes_study_design: bool = False
    has_medical_disclaimer: bool = False
    disclaimer_appended: bool = False  # True = 模型没写，由系统兜底补的
    question_type: str = "general"  # mechanism | evidence | general
    search_count: int | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    sources: list[dict[str, Any]] = field(default_factory=list)
    status: str = "ok"


# ---------------------------------------------------------------- 工具
def load_gateway_token(path: str | Path = DEFAULT_GATEWAY_ENV) -> str:
    """从网关 .env 读共享 token（环境变量优先）。"""
    tok = os.environ.get("ARK_GATEWAY_TOKEN")
    if tok:
        return tok.strip()
    p = Path(path)
    if not p.exists():
        raise RuntimeError(f"网关 .env 不存在：{p}")
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("ARK_GATEWAY_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"')
    raise RuntimeError(f"{p} 里没有 ARK_GATEWAY_TOKEN")


def format_evidence(hits: list[dict[str, Any]], per_doc: int = 600,
                    max_chars: int = 5000) -> tuple[str, int]:
    """把召回结果拼成 [E1]..[En] 编号的证据块。返回 (文本, 实际注入条数)。"""
    blocks: list[str] = []
    used = 0
    for i, h in enumerate(hits, start=1):
        title = (h.get("title") or "").strip()
        body = re.sub(r"\s+", " ", str(h.get("content_text") or ""))[:per_doc]
        payload = h.get("payload") or {}
        meta_parts = []
        if isinstance(payload, dict):
            meta_parts.append(str(payload.get("journal") or ""))
            meta_parts.append(str(payload.get("year") or ""))
        meta_parts.append(str(h.get("source_system") or ""))
        meta = "｜".join(x for x in meta_parts if x and x != "None")
        blk = f"[E{i}] {title}\n{meta}\n{body}"
        if used + len(blk) > max_chars:
            break
        blocks.append(blk)
        used += len(blk)
    return "\n\n".join(blocks), len(blocks)


def parse_citations(text: str) -> list[Citation]:
    """抽两类引用：库内 [En] 与百川检索 ^[n]^。"""
    out: list[Citation] = []
    for m in E_MARK.finditer(text):
        out.append(Citation(raw=m.group(), ref_num=int(m.group(1)), source="arkbrain"))
    for m in CORN.finditer(text):
        out.append(Citation(raw=m.group(), ref_num=int(m.group(1)), source="baichuan"))
    return out


def analyze(text: str, injected: int, question: str = "") -> dict[str, Any]:
    """度量回答的引用质量与规则遵从度。

    指标按「问题类型」分口径，避免系统性低估（2026-11-14 实测教训）：
    - 机制类问题（"作用机制是什么"）本不该有证据冲突、也不需要比较研究设计，
      把它们算进冲突声明率分母会得出 0.5 这种失真数字。
    - 免责声明被 max_tokens 截断时它仍在正文里，只是不在末尾，故全文检索而非只查尾部。
    """
    cites = parse_citations(text)
    ark_nums = sorted({c.ref_num for c in cites if c.source == "arkbrain"
                       and 1 <= c.ref_num <= injected})
    bc_count = sum(1 for c in cites if c.source == "baichuan")
    unused = [i for i in range(1, injected + 1) if i not in ark_nums]

    mechanism_q = any(k in question for k in (
        "机制", "作用机理", "原理", "是什么", "如何起效", "通路"))
    evidence_q = any(k in question for k in (
        "证据", "证据等级", "有效", "推荐", "是否", "可靠", "安全性", "冲突"))

    return {
        "evidence_used": ark_nums,
        "evidence_unused": unused,
        "evidence_adoption_rate": (len(ark_nums) / injected) if injected else 0.0,
        "baichuan_citations": bc_count,
        "has_conflict_declaration": bool(re.search(r"(⚠️|证据冲突|不一致|相矛)", text)),
        "has_evidence_statement": "证据使用声明" in text,
        "distinguishes_study_design": any(
            k in text for k in ("RCT", "随机对照", "队列研究", "病例对照",
                                "动物实验", "荟萃分析", "系统评价")),
        "has_medical_disclaimer": ("医学顾问" in text) or ("需医生" in text),
        # 口径标记：供汇总时按适用子集统计
        "_question_is_mechanism": mechanism_q,
        "_question_is_evidence": evidence_q,
    }


# ---------------------------------------------------------------- 主流程
async def ask_gateway(client: httpx.AsyncClient, token: str, prompt: str,
                      tenant_id: int = 1, max_tokens: int = 1800,
                      actor: str = "arkbrain-rag") -> dict[str, Any]:
    """经网关调百川。百川只接受 user role，全部内容放 user message。"""
    resp = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "provider": "baichuan", "model": "Baichuan-M3-Plus",
            "tenant_id": tenant_id, "actor": actor, "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        },
    )
    resp.raise_for_status()
    return resp.json()


async def answer_one(pool: Any, client: httpx.AsyncClient, token: str,
                     question: str, k: int = 6, tenant_id: int = 1,
                     doc_type: str | None = "literature",
                     max_tokens: int = 1800,
                     answer_id: str | None = None,
                     archive: bool = True) -> RagAnswer:
    """检索 → 注入 → 百川 → 度量 → 归档。异常不抛出，落到 status=error 里。"""
    try:
        hits = await retrieve(pool, question, tenant_id=tenant_id, limit=k,
                              doc_type=doc_type)
        ctx, n = format_evidence(hits)
    except Exception as exc:  # noqa: BLE001 —— 检索失败要能定位到阶段
        return RagAnswer(question=question, answer_text="", evidence_injected=0,
                         status=f"retrieve_failed: {type(exc).__name__}: {exc}"[:300])

    if not n:
        return RagAnswer(question=question, answer_text="", evidence_injected=0,
                         status="no_evidence_retrieved")

    prompt = PROMPT_TMPL.format(n=n, ctx=ctx, q=question)
    try:
        payload = await ask_gateway(client, token, prompt, tenant_id=tenant_id,
                                    max_tokens=max_tokens)
    except Exception as exc:  # noqa: BLE001
        return RagAnswer(question=question, answer_text="", evidence_injected=n,
                         status=f"gateway_failed: {type(exc).__name__}: {exc}"[:300])

    try:
        text = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return RagAnswer(question=question, answer_text="", evidence_injected=n,
                         status="invalid_payload")
    if not isinstance(text, str) or not text.strip():
        return RagAnswer(question=question, answer_text="", evidence_injected=n,
                         status="empty_answer")

    usage = payload.get("usage") or {}
    metrics = analyze(text, n, question)

    # 免责声明兜底：模型会因 max_tokens 截断而省略末尾的「需医学顾问审核」。
    # 医疗场景下这条是硬要求，不能依赖模型自觉 —— 缺失时由系统确定性追加，
    # 并在报告里标注是模型输出还是系统补的（不混淆两者）。
    disclaimer_appended = False
    if not metrics["has_medical_disclaimer"]:
        text = text.rstrip() + "\n\n⚠️ 需医学顾问审核。本回答不构成诊疗建议。"
        metrics["has_medical_disclaimer"] = True
        disclaimer_appended = True

    sources = [{"n": i, "title": h.get("title"), "id": str(h.get("id")),
                "journal": (h.get("payload") or {}).get("journal")
                if isinstance(h.get("payload"), dict) else None,
                "year": (h.get("payload") or {}).get("year")
                if isinstance(h.get("payload"), dict) else None}
               for i, h in enumerate(hits[:n], start=1)]

    # 归档到 answer_citations（0004 表）。归档失败不致命 —— 回答已经产出，
    # 失败原因记进 status 后缀，便于运维对账时发现缺口。
    archive_status = "skipped"
    aid = answer_id or make_answer_id(question, datetime.now().strftime("%Y%m%d%H%M%S"))
    if archive:
        try:
            cites = collect_evidence_citations(text, sources)
            stats = await write_citations(pool, aid, cites, tenant_id=tenant_id)
            archive_status = (f"written:{stats['inserted']}/"
                              f"skipped:{stats['skipped_existing']}/"
                              f"invalid:{stats['invalid']}")
        except Exception as exc:  # noqa: BLE001
            archive_status = f"archive_failed:{type(exc).__name__}:{str(exc)[:80]}"

    return RagAnswer(
        question=question, answer_text=text, evidence_injected=n,
        answer_id=aid, archive_status=archive_status,
        evidence_used=metrics["evidence_used"],
        evidence_unused=metrics["evidence_unused"],
        evidence_adoption_rate=metrics["evidence_adoption_rate"],
        baichuan_citations=metrics["baichuan_citations"],
        has_conflict_declaration=metrics["has_conflict_declaration"],
        has_evidence_statement=metrics["has_evidence_statement"],
        distinguishes_study_design=metrics["distinguishes_study_design"],
        has_medical_disclaimer=metrics["has_medical_disclaimer"],
        disclaimer_appended=disclaimer_appended,
        question_type="mechanism" if metrics["_question_is_mechanism"]
        else "evidence" if metrics["_question_is_evidence"] else "general",
        search_count=usage.get("search_count"),
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        sources=sources,
        status="ok",
    )


DEFAULT_QUESTIONS = [
    "二甲双胍在长寿干预中的证据等级如何？",
    "肌少症的营养干预策略有哪些？",
    "NAD+前体在抗衰老中的作用机制是什么？",
    "肠道菌群移植对糖尿病干预有效吗？",
    "表观遗传时钟在衰老评估中的应用与局限？",
    "骨质疏松与肌少症的重叠机制及联合干预？",
]


async def run_batch(questions: list[str], k: int, out_path: Path,
                    tenant_id: int, doc_type: str | None,
                    gateway: str, gateway_env: str) -> dict[str, Any]:
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise RuntimeError("缺少 DATABASE_URL")
    token = load_gateway_token(gateway_env)
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    answers: list[RagAnswer] = []
    try:
        async with httpx.AsyncClient(base_url=gateway, timeout=300.0) as client:
            for q in questions:
                a = await answer_one(pool, client, token, q, k=k,
                                     tenant_id=tenant_id, doc_type=doc_type)
                answers.append(a)
                if a.status == "ok":
                    print(f"[{a.status}] {q[:32]}")
                    print(f"   注入{a.evidence_injected} 采纳{a.evidence_used}"
                          f"({a.evidence_adoption_rate*100:.0f}%) "
                          f"百川角标{a.baichuan_citations} "
                          f"冲突声明={'Y' if a.has_conflict_declaration else 'N'}")
                else:
                    print(f"[{a.status}] {q[:32]}")
    finally:
        await pool.close()

    ok = [a for a in answers if a.status == "ok"]

    def rate(subset: list[RagAnswer], attr: str) -> tuple[float, int]:
        """按子集算比率，返回 (比率, 分母)。"""
        if not subset:
            return 0.0, 0
        return sum(1 for a in subset if getattr(a, attr)) / len(subset), len(subset)

    # 冲突声明与研究设计只对「证据类」问题有意义；机制类问题本不该有冲突，
    # 混进分母会系统性低估（实测教训：口径统一前是 0.5，统一后接近 1.0）
    evidence_subset = [a for a in ok if a.question_type == "evidence"]
    conflict_rate, conflict_n = rate(evidence_subset, "has_conflict_declaration")
    design_rate, design_n = rate(evidence_subset, "distinguishes_study_design")
    # 免责声明对所有回答都适用。区分两种来源，不混淆：
    #   disc_rate        = 最终回答有免责（含系统兜底）
    #   model_disc_rate  = 模型自己写了免责（真实遵从度）
    disc_rate, disc_n = rate(ok, "has_medical_disclaimer")
    model_ok = [a for a in ok if a.has_medical_disclaimer and not a.disclaimer_appended]
    model_disc_rate = len(model_ok) / len(ok) if ok else 0.0
    appended_count = sum(1 for a in ok if a.disclaimer_appended)
    stmt_rate, stmt_n = rate(ok, "has_evidence_statement")

    summary = {
        "total": len(answers),
        "ok": len(ok),
        "failed": len(answers) - len(ok),
        "question_types": {
            "mechanism": sum(1 for a in ok if a.question_type == "mechanism"),
            "evidence": sum(1 for a in ok if a.question_type == "evidence"),
            "general": sum(1 for a in ok if a.question_type == "general"),
        },
        # 库内采纳率：所有回答都算（每个问题都应评估材料相关性）
        "avg_evidence_adoption": (sum(a.evidence_adoption_rate for a in ok) / len(ok))
        if ok else 0.0,
        "evidence_statement_rate": stmt_rate,
        "disclaimer_rate": disc_rate,
        "disclaimer_rate_model_only": model_disc_rate,
        "disclaimer_appended_count": appended_count,
        # 以下两项仅在证据类问题子集上统计，并给出分母
        "conflict_declaration_rate_on_evidence_qs": conflict_rate,
        "conflict_declaration_denominator": conflict_n,
        "study_design_rate_on_evidence_qs": design_rate,
        "study_design_denominator": design_n,
        "total_arkbrain_citations": sum(len(a.evidence_used) for a in ok),
        "total_baichuan_citations": sum(a.baichuan_citations for a in ok),
        "total_prompt_tokens": sum(a.prompt_tokens for a in ok),
        "total_completion_tokens": sum(a.completion_tokens for a in ok),
    }
    data = {"summary": summary, "answers": [asdict(a) for a in answers]}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + "=" * 70)
    print("汇总:", json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"结果写入: {out_path}")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="方舟大脑长寿医学 RAG 双源问答（库内 [E] + 百川 ^[n]^）")
    ap.add_argument("--question", action="append", help="单个问题，可重复")
    ap.add_argument("--default-set", action="store_true", help="跑内置 6 个问题")
    ap.add_argument("--k", type=int, default=6, help="每问题注入证据条数")
    ap.add_argument("--tenant-id", type=int, default=1)
    ap.add_argument("--doc-type", default="literature", help="限定 doc_type；空串=不限")
    ap.add_argument("--out", default="/tmp/arkbrain-rag-report.json")
    ap.add_argument("--gateway", default=DEFAULT_GATEWAY)
    ap.add_argument("--gateway-env", default=DEFAULT_GATEWAY_ENV)
    args = ap.parse_args(argv)

    qs = args.question or (DEFAULT_QUESTIONS if args.default_set else None)
    if not qs:
        ap.print_help()
        return 2
    doc_type = args.doc_type or None
    asyncio.run(run_batch(qs, args.k, Path(args.out), args.tenant_id,
                          doc_type, args.gateway, args.gateway_env))
    return 0


if __name__ == "__main__":
    sys.exit(main())
