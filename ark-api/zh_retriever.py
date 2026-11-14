#!/usr/bin/env python3
"""中文 RAG 检索器 —— 绕开 bigram-AND 的过度严格。

【问题（2026-11-14 实测）】
`evidence_search_query()` 内部是 `plainto_tsquery('simple', evidence_cjk_bigrams(q))`，
plainto_tsquery 用 **AND** 连接所有 token。中文长句切成重叠 bigram 后会出现
「老与」「与长」这类无意义二元组，它们必须**同时命中**才返回结果：
  「衰老与长寿」→ '衰老' & '老与' & '与长' & '长寿'  → 4 万文献里仅 5 条
  「衰老」单独 → 6,124 条 ｜ 「长寿」单独 → 197 条 ｜ 「衰老 长寿」→ 169 条
自然语言问题直接丢给 SQL 几乎检不到东西。

【解法：关键词多路召回 + 路数打分】
把问题拆成有意义的关键词，每个关键词各生成一个 tsquery 作为一路召回，
用 `route_hits`（命中几路）作主排序，ts_rank 作次排序。
这是 OR 召回 + 路数加权，而不是要求全部命中。

【为什么不用向量检索】
万方 vectorSearch 实测 404（ROUTE_NOT_FOUND），库里也没有 embedding 列。
在拿到可用向量通道前，关键词多路召回是唯一能实际工作的方案。
"""
from __future__ import annotations

import re
from typing import Any, Sequence

# 中文停用词（查询改写时剔除）
ZH_STOPWORDS = frozenset({
    "的", "了", "是", "在", "与", "和", "及", "或", "对", "从", "为", "有", "无",
    "这", "那", "什么", "哪些", "如何", "怎么", "怎样", "为什么", "是否", "可以",
    "能", "会", "要", "请", "帮我", "我", "你", "他", "她", "它", "们",
    "关系", "作用", "影响", "研究", "证据", "局限", "问题", "情况", "进行",
    "以及", "而且", "但是", "因为", "所以", "如果", "虽然", "然后", "还有",
    "一下", "一些", "有关", "关于", "通过", "根据", "目前", "现在",
})

# 领域核心词（优先保留）
DOMAIN_TERMS = frozenset({
    "表观遗传", "甲基化", "端粒", "线粒体", "细胞衰老", "衰老时钟", "生物年龄",
    "衰老", "抗衰", "长寿", "增龄", "老化", "自噬", "氧化应激", "自由基",
    "NAD", "烟酰胺", "白藜芦醇", "二甲双胍", "雷帕霉素", "senolytic",
    "肌少症", "肌肉衰减", "衰弱", "骨质疏松", "骨密度",
    "糖尿病", "胰岛素", "血糖", "代谢综合征", "肥胖", "血脂",
    "肠道菌群", "微生物组", "益生菌", "菌群移植",
    "营养", "蛋白质", "膳食", "维生素", "omega-3",
    "睡眠", "认知", "阿尔茨海默", "记忆", "痴呆", "神经退行",
    "炎症", "免疫", "心血管", "动脉", "血压", "肿瘤", "癌症",
    "干细胞", "外泌体", "基因治疗",
})

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_EN = re.compile(r"[A-Za-z][A-Za-z0-9\-]*|\d+(?:\.\d+)?")


def extract_keywords(question: str, max_terms: int = 6) -> list[str]:
    """把自然语言问题切成有意义的关键词（用于多路召回）。"""
    if not question:
        return []
    text = str(question).strip()
    picked: list[str] = []
    seen: set[str] = set()

    def add(word: str) -> None:
        w = word.strip()
        if w and w not in seen and len(picked) < max_terms:
            seen.add(w)
            picked.append(w)

    # 1) 领域词优先：长词先匹配，避免「遗传」盖过「表观遗传」
    for term in sorted(DOMAIN_TERMS, key=len, reverse=True):
        if term in text:
            add(term)

    # 2) 英数 token
    for tok in _EN.findall(text):
        if len(tok) >= 2:
            add(tok)

    # 3) 中文滑窗（4→3→2），跳过含停用字的片段
    #    注意：单字停用词检查过严会把「长寿干预」这类好词也滤掉（"干"不在停用表，
    #    但"什么关系"会被整体判废）。故改为：仅当 gram 含疑问词/虚词组合时剔除。
    if len(picked) < max_terms:
        bad_frag = ("什么", "哪些", "如何", "怎么", "怎样", "为什么", "是否", "可以",
                    "关系", "作用", "影响", "研究", "证据", "局限", "问题")
        for run in _CJK.findall(text):
            for n in (4, 3, 2):
                for i in range(len(run) - n + 1):
                    gram = run[i:i + n]
                    if gram in ZH_STOPWORDS:
                        continue
                    # 剔除含疑问/空泛词的片段（"什么关""么关系""证据等"）
                    if any(b in gram for b in bad_frag):
                        continue
                    # 剔除首尾是虚词的单字拼接（"老与""与长""寿干"这类跨界产物）
                    if n == 2 and (gram[0] in "与和及或对从为有无这那的吗了" or
                                   gram[1] in "与和及或对从为有无这那的吗了"):
                        continue
                    add(gram)
                    if len(picked) >= max_terms:
                        break
                if len(picked) >= max_terms:
                    break
            if len(picked) >= max_terms:
                break

    return picked


def build_multi_route_sql(keyword_count: int, doc_type: str | None = None) -> str:
    """生成 N 路召回 SQL。

    占位符：$1=tenant_id, $2=limit, $3..=$(2+n)=各关键词
    （doc_type 用字面量嵌入，避免多一个占位符造成调用侧错位）
    """
    if keyword_count < 1:
        raise ValueError("keyword_count 必须 >= 1")
    kw_placeholders = [f"${3 + i}" for i in range(keyword_count)]

    route_expr = " + ".join(
        f"CAST((d.content_tsv @@ evidence_search_query({p}) ) AS int)"
        for p in kw_placeholders
    )
    rank_expr = f"ts_rank(d.content_tsv, evidence_search_query({kw_placeholders[0]}))"
    any_route = " OR ".join(
        f"d.content_tsv @@ evidence_search_query({p})" for p in kw_placeholders
    )
    type_filter = f"AND d.doc_type = '{doc_type}'" if doc_type else ""

    # 【排序口径（2026-11-14 实测修正）】
    # 原实现只按 route_hits 排序，导致《当代护士》《护理实践与研究》与
    # 《中华老年医学杂志》并列第一梯队 —— 护理刊的核心结论不能等同于专科证据。
    # 医疗问答里"证据质量"比"关键词命中数"更重要，故改为四段排序：
    #   1. 有结构化元数据的优先（未回填的旧行摘要常为空，注入等于浪费上下文）
    #   2. 核心期刊优先（PBU/CSCD/SCI 标记）
    #   3. 命中路数多的优先（相关性）
    #   4. 被引次数高的优先（影响力）
    return f"""
SELECT d.id, d.title, d.content_text, d.source_system, d.doc_type,
       d.evidence_grade, d.doi_pmid, d.payload,
       d.journal, d.abstract_text, d.is_core_journal, d.core_tags,
       d.periodical_class_code, d.pub_year, d.cited_count,
       ({route_expr}) AS route_hits,
       {rank_expr} AS rank_score
FROM evidence_documents d
WHERE d.tenant_id = $1
  AND d.status = 'active'
  {type_filter}
  AND ({any_route})
ORDER BY
  (d.abstract_text IS NOT NULL AND length(d.abstract_text) > 100) DESC,
  (d.is_core_journal IS TRUE) DESC,
  route_hits DESC,
  COALESCE(d.cited_count, 0) DESC,
  rank_score DESC,
  length(d.content_text) DESC
LIMIT $2
"""


async def retrieve(pool: Any, question: str, tenant_id: int = 1,
                   limit: int = 8, doc_type: str | None = None,
                   max_terms: int = 5) -> list[dict[str, Any]]:
    """多路召回。pool 是 asyncpg pool（或兼容的有 .fetch 的对象）。"""
    keywords = extract_keywords(question, max_terms=max_terms)
    if not keywords:
        return []
    sql = build_multi_route_sql(len(keywords), doc_type)
    rows = await pool.fetch(sql, tenant_id, limit, *keywords)
    out: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for r in rows:
        d = dict(r)
        # 按标题去重（万方同一文献可能在 A/B 两层各存一份，或中英标题各一条）
        key = (d.get("title") or "").strip()
        if key and key in seen_titles:
            continue
        if key:
            seen_titles.add(key)
        d["_keywords"] = keywords
        out.append(d)
    return out


def format_context(hits: Sequence[dict[str, Any]], max_chars: int = 6000,
                   per_doc: int = 700) -> str:
    """把召回结果拼成可注入 LLM 的中文证据块，带编号供 ^[n]^ 引用。"""
    if not hits:
        return ""
    blocks: list[str] = []
    used = 0
    for i, h in enumerate(hits, start=1):
        title = (h.get("title") or "").strip()
        # 优先用 abstract_text（0008 独立列），回落到 content_text
        body = (h.get("abstract_text") or h.get("content_text") or "").strip()
        body = re.sub(r"\s+", " ", body)[:per_doc]
        src = h.get("source_system") or ""
        # journal / pub_year 已是独立列（0008），不再从 payload 取
        journal = h.get("journal") or ""
        year = h.get("pub_year") or ""
        core = "核心期刊" if h.get("is_core_journal") else ""
        head = f"[{i}] {title}"
        meta = "｜".join(x for x in (str(journal), str(year), core, src)
                        if x and x != "None")
        block = f"{head}\n{meta}\n{body}"
        if used + len(block) > max_chars:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)
