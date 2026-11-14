"""规模评测执行器 —— 批量跑题，输出指标与失败分布。

与 rag_qa.answer_one 的差别：
- 强制 archive=False（评测不写 answer_citations，避免污染生产归档表）
- 记录每题的检索条数、采纳率、冲突声明、耗时
- 按题型/主题汇总，暴露「哪些主题检索不到东西」
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import asyncpg
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rag_qa  # noqa: E402


async def run(questions: list[dict], k: int, out: Path, concurrency: int = 2,
              pace: float = 1.5) -> dict:
    """批量跑题。

    【限流（2026-11-14 实测坑）】
    网关默认 ARK_GATEWAY_RATE_LIMIT_PER_MIN=60，并发跑题会触发 429。
    首轮 80 题并发 2 路，47 题 429 失败（占 59%），与检索/模型质量无关。
    故这里加两道防护：
      1. pace：每题之间强制间隔（默认 1.5s，即最多 40 题/分钟）
      2. 429 退避重试：命中限流时睡 12s 再试，最多 2 次
    """
    dsn = os.environ["DATABASE_URL"]
    token = rag_qa.load_gateway_token(rag_qa.DEFAULT_GATEWAY_ENV)
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    results: list[dict] = []
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()
    done = [0]
    rl_lock = asyncio.Lock()          # 限流退避用，串行化睡眠避免雪崩
    rl_state = {"hits": 0, "retried": 0}

    async with httpx.AsyncClient(base_url=rag_qa.DEFAULT_GATEWAY, timeout=300.0) as client:
        async def one(q: dict) -> None:
            async with sem:
                t0 = time.time()
                a = None
                for attempt in range(3):
                    a = await rag_qa.answer_one(
                        pool, client, token, q["question"], k=k,
                        doc_type="literature", archive=False)
                    if a.status == "ok":
                        break
                    if "429" in a.status and attempt < 2:
                        async with rl_lock:
                            rl_state["hits"] += 1
                            rl_state["retried"] += 1
                            await asyncio.sleep(12.0)
                        continue
                    break
                dt = time.time() - t0
                async with lock:
                    done[0] += 1
                    n = done[0]
                rec = {
                    "topic": q.get("topic"), "type": q.get("type"),
                    "question": q["question"], "status": a.status,
                    "evidence_injected": a.evidence_injected,
                    "evidence_used": a.evidence_used,
                    "adoption_rate": round(a.evidence_adoption_rate, 4),
                    "baichuan_citations": a.baichuan_citations,
                    "conflict": a.has_conflict_declaration,
                    "statement": a.has_evidence_statement,
                    "design": a.distinguishes_study_design,
                    "disclaimer_appended": a.disclaimer_appended,
                    "qtype": a.question_type,
                    "seconds": round(dt, 1),
                    "tokens": a.prompt_tokens + a.completion_tokens,
                    "titles": [s.get("title") for s in (a.sources or [])[:3]],
                }
                results.append(rec)
                flag = "" if a.status == "ok" else f"  ⚠️ {a.status[:60]}"
                print(f"[{n}/{len(questions)}] {a.status[:22]:>22}  inj={a.evidence_injected:2d}"
                      f" adopt={a.evidence_adoption_rate*100:3.0f}%"
                      f" {dt:5.1f}s  {q['question'][:28]}{flag}", flush=True)
                if pace:
                    await asyncio.sleep(pace)

        await asyncio.gather(*[one(q) for q in questions])
    await pool.close()

    ok = [r for r in results if r["status"] == "ok"]
    failed = [r for r in results if r["status"] != "ok"]

    def rate(sub, key):
        return (sum(1 for r in sub if r[key]) / len(sub), len(sub)) if sub else (0.0, 0)

    ev = [r for r in ok if r["qtype"] == "evidence"]
    conflict_rate, conflict_n = rate(ev, "conflict")
    design_rate, design_n = rate(ev, "design")

    by_type = defaultdict(list)
    for r in results:
        by_type[r["type"]].append(r)

    summary = {
        "total": len(results),
        "ok": len(ok),
        "failed": len(failed),
        "fail_statuses": dict(Counter(r["status"] for r in failed)),
        "fail_topics": dict(Counter(r["topic"] for r in failed).most_common(10)),
        "avg_adoption": round(sum(r["adoption_rate"] for r in ok) / len(ok), 4) if ok else 0,
        "zero_evidence_count": sum(1 for r in results if r["evidence_injected"] == 0),
        "rate_limit_hits": rl_state["hits"],
        "rate_limit_retried": rl_state["retried"],
        "evidence_statement_rate": rate(ok, "statement")[0],
        "conflict_rate_on_evidence": conflict_rate,
        "conflict_denominator": conflict_n,
        "design_rate_on_evidence": design_rate,
        "design_denominator": design_n,
        "total_ark_citations": sum(len(r["evidence_used"]) for r in ok),
        "total_bc_citations": sum(r["baichuan_citations"] for r in ok),
        "total_tokens": sum(r["tokens"] for r in ok),
        "total_seconds": round(sum(r["seconds"] for r in ok), 1),
        "per_type": {t: {"n": len(v),
                         "ok": sum(1 for r in v if r["status"] == "ok"),
                         "avg_adoption": round(sum(r["adoption_rate"] for r in v if r["status"] == "ok")
                                               / max(1, sum(1 for r in v if r["status"] == "ok")), 4)}
                     for t, v in by_type.items()},
    }
    out.write_text(json.dumps({"summary": summary, "results": results},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + "=" * 72)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"\n明细: {out}")
    return summary


def main() -> int:
    qpath = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rag_questions_200.json")
    out = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/rag_eval_scale.json")
    k = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    qs = json.loads(qpath.read_text(encoding="utf-8"))
    asyncio.run(run(qs, k, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
