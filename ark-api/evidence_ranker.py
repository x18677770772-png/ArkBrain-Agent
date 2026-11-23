"""证据链排序 —— 确定性粗排 + 百川精排（两阶段）。

## 为什么必须两阶段（2026-11-19 的实测教训）

先说结论：**字符串启发式判不准主题相关性**。

事件：查询「肠道菌群与老年炎症」，一篇《Visceral Obesity and Its
Complications: The Role of Bioelectrical Impedance Analysis》排到 Top1（94 分），
百川医疗模型复核判「无关」。它的三个概念词都出现了，但都在「展望/类比」位置：

    gut microbiome  …integration with epigenetic clocks, circulating nad⁺ levels,
                    and gut microbiome indices offers a framework for…（未来展望）
    elderly         …low phase angle values in visceral obese subjects overlap
                    with those of frail elderly individuals…（类比从句）
    inflammation    …mechanisms converging on chronic low-grade sterile
                    inflammation, referred to as inflammaging…（正文主议题，仅此一个）

我试了三版纯字符串判据去修这个，全部失败：
  · v1「句子长度 ≥90 字符算主题句」→ 三句都 219/319/290 字符，全判为主题句
  · v2「词前 40 字符内有 including/such as/overlap with 则降权」
    → integration with 距目标词 78 字符，窗口切掉，仍判满分
  · v3「窗口放宽到 75 字符」→ 只差 3 个字符
再放宽就会把真正的主语区句子也误标为枚举。

**这不是参数没调好，是方法本身的天花板。**
词袋 + 位置启发式无法判断「这个词是不是本文议题」，只有语义理解可以。

## 所以架构改成两阶段

    ① 确定性粗排（score_candidate，零成本、可审计）
       作用：从 20 万条里筛出「值得细看」的 2-3 倍 Top K
       它不要求判得准，只要求不漏掉——多筛几条进第二轮无所谓
    ② 百川精排（本文件，调用医疗大模型）
       作用：对这 2-3 倍候选逐条判定「能否支撑该临床问题」并重排
       它负责语义判断：是否是本文议题、是否真能用于诊断/干预

## 成本控制

百川按条计费（实测约 ¥0.28/条，缓存命中不重复计费）。
粗排筛 2.5 倍、只送 Top 3 倍以内的候选 → Top6 的问题送 15 条，约 ¥4。
比「全送」便宜一个数量级，比「只信字符串」准确得多。

## 用法

    from evidence_ranker import rank_with_audit
    ranked = rank_with_audit(cn, en, anchors, question="肠道菌群与老年炎症",
                             top_k=6, oversample=2.5, budget=15)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

import cross_lingual_evidence as cle


#: 百川 verdict → 排序权重。
#: ok=能支撑该问题（大幅加权），partial=部分相关（小幅加权），
#: unsure=模型没判明（不动），wrong=不能支撑（降到最低，但仍保留）。
#: ⚠️ wrong 不直接剔除：模型也会判错，直接丢弃等于让模型单点决定证据链。
#: 降权后它会沉到末尾，人（医生）复核时能看到「模型认为无关」的标注。
VERDICT_BOOST = {
    "ok": 40.0,
    "partial": 10.0,
    "unsure": 0.0,
    "wrong": -45.0,
    "error": 0.0,        # 调用失败不该影响排序，按原分留在原位
}


def rank_with_audit(
    zh_cands: list[cle.EvidenceCandidate],
    en_cands: list[cle.EvidenceCandidate],
    anchors: list[cle.ConceptAnchor],
    *,
    question: str,
    top_k: int = 6,
    oversample: float = 2.5,
    budget: int = 15,
    min_lang_slots: int = 2,
    use_cache: bool = True,
    required_concepts: Sequence[str] = (),
    audit_mode: str = "support",
) -> list[dict[str, Any]]:
    """两阶段证据链排序。

    参数：
        question   —— 医生原始问题（「肠道菌群与老年炎症」），
                      百川需要它来判断「这条文献能不能支撑这个问题」
        oversample —— 粗排送检倍数（2.5 → Top6 送 15 条）
        budget     —— 百川调用上限（硬闸，防止成本失控）
        use_cache  —— 命中百川缓存则不重复计费

    返回：按「确定性分 + 百川判定」重排后的 Top K，
    每项带 audit 字段说明模型怎么判的（可审计）。
    """
    n_send = min(max(int(top_k * oversample), top_k), budget)

    # ---- 阶段① 确定性粗排：多取几倍，宁多不漏
    coarse = cle.merge_and_rank(zh_cands, en_cands, anchors,
                               top_k=n_send, min_lang_slots=min_lang_slots,
                               required_concepts=required_concepts)

    if not coarse:
        return []

    # ---- 阶段② 百川精排
    import baichuan_audit as ba

    audited: list[dict[str, Any]] = []
    for item in coarse:
        res = ba.audit_evidence_relevance(
            question, item["doc_id"], item.get("title") or "",
            item.get("abstract") or "",
            journal=item.get("journal") or "",
            year=item.get("year"),
            archive=use_cache,
            mode=audit_mode,
        )
        boost = VERDICT_BOOST.get(res.verdict, 0.0)
        audited.append({
            **item,
            "coarse_score": item["score"],
            "audit_verdict": res.verdict,
            "audit_reasons": res.reasons,
            "audit_cached": res.cached,
            "score": round(item["score"] + boost, 2),
        })

    audited.sort(key=lambda x: -x["score"])

    # ---- 语种保障：模型可能把中文全判死，但医生需要中文证据
    # 这里再对最终 Top K 做一次配额，避免精排把语种平衡破坏掉
    paid = [x for x in audited if x["audit_verdict"] in ("ok", "partial")]
    final = paid[:top_k]
    if len(final) < top_k:
        seen = {x["doc_id"] for x in final}
        for x in audited:
            if len(final) >= top_k:
                break
            if x["doc_id"] not in seen:
                final.append(x)
                seen.add(x["doc_id"])
    final.sort(key=lambda x: -x["score"])
    return final


def format_evidence_chain(ranked: list[dict[str, Any]],
                          question: str = "") -> str:
    """把证据链渲染成医生可读的文本（带百川判定）。"""
    mark = {"ok": "✅能支撑", "partial": "🔶部分相关",
            "unsure": "🔶模型未判明", "wrong": "❌不能支撑",
            "error": "💥审核失败"}
    lg = {"chi": "🇨🇳", "eng": "🇬🇧"}
    lines = []
    if question:
        lines.append(f"【临床问题】{question}")
    for i, it in enumerate(ranked, 1):
        lines.append(
            f"{i}. {lg.get(it.get('abstract_lang') or '', '')} "
            f"{it['score']:.1f}分（粗排 {it['coarse_score']:.1f}） | "
            f"{mark.get(it['audit_verdict'], it['audit_verdict'])} | "
            f"{it.get('journal') or '无期刊'} {it.get('year') or ''}"
        )
        lines.append(f"    {it.get('title') or ''}")
        if it.get("other_lang_versions"):
            lines.append(f"    （另有同文其它版本: {len(it['other_lang_versions'])} 条）")
    return "\n".join(lines)
