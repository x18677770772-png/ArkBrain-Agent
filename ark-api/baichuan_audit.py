"""百川医疗大模型审核 —— 用成熟医疗模型验证语料结构化与检索质量。

## 为什么用百川做审核，而不是让它生成

用户的原话：
  「用百川的医疗大模型来去审核一遍……辅助你完成这件事情，这个数据库的
    结构化的或者检索数据的这些验证」

百川 M3-Plus 是**成熟医疗垂直模型**，它的价值不在「写得多好」，而在
**它知道什么是对的**：概念映射是否符合医学惯例、某篇文献是否真在讲某个
临床问题、标志打标有没有打错。这正是我们自建判据最容易出错的地方。

角色分工（必须清楚）：
  · **我们**（确定性计算）：检索、打分、排序 → 给出可审计的六维分
  · **百川**（医学判断）：复核概念映射、复核证据相关性 → 给出医学意见
  · **冲突** = 真 bug 的线索，必须逐条查，不能「以模型为准」也不能「以算法为准」

## 三类审核任务

### ① 概念锚点审核
提问：「X 和 Y 在医学上是否指同一个概念？」
用途：验证 Wikidata 自动锚定对不对。实测已发现错锚：
    「运动」→ Q349 sport（体育运动）而不是 physical exercise
    「营养感知」→ 未锚定
这类错误会污染整条证据链，必须逐条审。

### ② 证据相关性审核
提问：给定临床问题 + 候选文献标题摘要，「这篇是否真能支撑该问题？」
用途：验证六维打分。打分高的若百川说不相关 = 打分有 bug。

### ③ 标志打标审核
提问：「这篇文献是否真的涉及 X 衰老标志？」
用途：验证 H01–H12 词表。实测 37,000 条里 24,375 条有标志标签，
      但「提到 mitochondria 一词」不等于「研究线粒体功能障碍」。

## 成本纪律

百川 M3-Plus 会自动触发医疗搜索（**不可关闭**），单价 0.03 元/次。
所以：
  · 审核必须**抽样**，不逐条送模型（37,000 条 × 0.03 = 1,110 元，荒唐）
  · 每类审核给定上限（默认 20 条/批）
  · 所有回复落盘归档，同一问题不重复送审
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

#: 百川官方端点（不是方舟，是百川自己的）
BC_URL = (os.environ.get("BAICHUAN_BASE_URL") or
          "https://api.baichuan-ai.com/v1").rstrip("/")
BC_KEY = os.environ.get("BAICHUAN_API_KEY", "")
BC_MODEL = "Baichuan-M3-Plus"

#: 单次生成上限
MAX_TOKENS = 800

#: 审核结果落盘目录（同样的提问不重复花钱）
ARCHIVE_DIR = Path("audit_baichuan")


# ============================================================
# 数据结构
# ============================================================
@dataclass
class AuditResult:
    """一次审核的结果。"""

    task: str                      # concept / relevance / hallmark
    subject: str                   # 被审对象（概念名 / doc_id / 标志）
    verdict: str = ""              # ok / wrong / unsure / error
    reasons: list[str] = field(default_factory=list)
    suggestion: str = ""           # 医学上更准确的说法
    raw: str = ""                  # 原始回复
    citations: int = 0
    search_count: int = 0
    tokens: int = 0
    cached: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("raw", None)         # 原始回复另存，避免结果文件过肥
        return d


# ============================================================
# 调用
# ============================================================
def _headers() -> dict:
    return {"Authorization": f"Bearer {BC_KEY}",
            "Content-Type": "application/json"}


def call_baichuan(prompt: str, *, max_tokens: int = MAX_TOKENS,
                  retries: int = 3) -> dict[str, Any]:
    """直连百川。返回 {content, citations, search_count, tokens, error}。

    ⚠️ 百川只接受 user role（实测：system role 会被忽略或报错）。
    """
    if not BC_KEY:
        return {"content": "", "error": "BAICHUAN_API_KEY 未设置"}
    body = {
        "model": BC_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                f"{BC_URL}/chat/completions",
                data=json.dumps(body).encode(),
                headers=_headers(), method="POST")
            with urllib.request.urlopen(req, timeout=180) as r:
                d = json.loads(r.read())
            ch = (d.get("choices") or [{}])[0]
            content = ((ch.get("message") or {}).get("content") or "")
            usage = d.get("usage") or {}
            return {
                "content": content,
                "finish_reason": ch.get("finish_reason"),
                "citations": len(re.findall(r"\^\[\d+\]\^", content)),
                "search_count": int(usage.get("search_count") or 0),
                "tokens": int(usage.get("total_tokens") or 0),
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            if attempt == retries:
                return {"content": "", "error": f"{type(exc).__name__}: "
                        f"{str(exc)[:160]}"}
            time.sleep(2 ** attempt)
    return {"content": "", "error": "unreachable"}


# ============================================================
# 审核①：概念锚点
# ============================================================
CONCEPT_PROMPT = """你是一位资深医学信息学专家。请审核以下中英文医学术语是否指同一个概念。

中文术语：{zh}
英文术语：{en}
英文别名：{aliases}

医学上请判断：
1. 这两个词是否指完全同一个医学概念？（不是上下位关系、不是相关但不相同）
2. 如果不是同一个概念，正确的对应英文术语是什么？
3. 这个中文术语在中文临床文献中最常用的说法是什么？

请严格按以下格式回答（不要额外解释）：
判断：同一概念 / 不同概念 / 不确定
正确英文术语：
中文常用说法：
理由："""


def audit_concept_anchor(zh: str, en: str, aliases: list[str] | None = None,
                         *, archive: bool = True) -> AuditResult:
    """审核一条概念锚定的中英对应是否正确。"""
    res = AuditResult(task="concept", subject=f"{zh}→{en}")
    cache_file = ARCHIVE_DIR / f"concept_{_safe(zh)}.json"
    if archive and cache_file.exists():
        try:
            d = json.loads(cache_file.read_text(encoding="utf-8"))
            res.verdict = d.get("verdict", "")
            res.reasons = d.get("reasons") or []
            res.suggestion = d.get("suggestion", "")
            res.raw = d.get("raw", "")
            res.cached = True
            return res
        except Exception:  # noqa: BLE001
            pass

    prompt = CONCEPT_PROMPT.format(
        zh=zh, en=en, aliases="、".join((aliases or [])[:8]) or "（无）")
    r = call_baichuan(prompt)
    if r["error"]:
        res.verdict, res.raw = "error", r["error"]
        return res

    text = r["content"]
    res.raw = text
    res.citations = r["citations"]
    res.search_count = r["search_count"]
    res.tokens = r["tokens"]

    # 解析 —— ⚠️ 必须先剥 Markdown 再匹配
    # 实测百川回复是「判断：**不同概念**」，中间夹着 ** 加粗，
    # 原正则 `判断[:：]\s*(...)` 匹配不到 → 全部落成 unsure，
    # 连明确判「不同概念」的 NR 都被记成「不确定」，白花了钱。
    m = re.search(r"判断[:：]\s*(同一概念|不同概念|不确定)", _strip_md(text))
    if m:
        res.verdict = {"同一概念": "ok", "不同概念": "wrong",
                       "不确定": "unsure"}[m.group(1)]
    else:
        res.verdict = "unsure"
    clean = _strip_md(text)
    m2 = re.search(r"正确英文术语[:：]\s*(.+)", clean)
    if m2 and res.verdict == "wrong":
        res.suggestion = m2.group(1).strip()[:120]
    m3 = re.search(r"中文常用说法[:：]\s*(.+)", clean)
    if m3:
        res.reasons.append(f"中文常用: {m3.group(1).strip()[:80]}")
    m4 = re.search(r"理由[:：]\s*([\s\S]+)", clean)
    if m4:
        res.reasons.append(m4.group(1).strip()[:300])

    if archive:
        ARCHIVE_DIR.mkdir(exist_ok=True)
        cache_file.write_text(json.dumps(
            {"verdict": res.verdict, "reasons": res.reasons,
             "suggestion": res.suggestion, "raw": text},
            ensure_ascii=False, indent=2), encoding="utf-8")
    return res


# ============================================================
# 审核②：证据相关性
# ============================================================
RELEVANCE_PROMPT = """你是一位资深临床医师。请判断下面这篇文献是否真能支撑该临床问题。

【临床问题】{question}

【文献标题】{title}
【期刊年份】{journal} {year}
【文献摘要】{abstract}

请严格按以下格式回答（不要额外解释）：
判断：能支撑 / 不能支撑 / 部分相关
相关程度：直接相关 / 间接相关 / 无关
理由："""

#: 主题相关度判定（与「支撑度」是两件事，2026-11-21 实测必须分开）
#:
#: 为什么必须分开：原 RELEVANCE_PROMPT 问的是「能否支撑该临床问题」，
#: 百川会**联网检索到权威指南**再拿指南来判这篇万方文献 ——
#: 于是「这篇文献没讲指南那条建议」全被记为 wrong。
#: 实测滕燕方案 12 议题 40 条候选：只有 8 条 ok，大量 wrong，
#: 但其中有明显主题对得上的（如《亚临床甲状腺功能减退症对糖代谢的影响》放在
#: 「TSH 该不该设管理阈值」议题下被判 wrong —— 它确实没讲阈值权责，
#: 但它确实是**在讲亚临床甲减**）。
#:
#: 两个判据各有用处，不能混：
#:   · topical（主题相关）—— 这条文献是不是在研究这个话题 → 决定证据链能不能收它
#:   · support（支撑度）  —— 这条文献的结论是否支持这个判断 → 决定证据的分量
#: 混在一起的后果：检索质量无法评估（全被结论差异掩盖），
#: 也无法区分「库里没有这个主题」和「库里有但结论不支持」这两种完全不同的情况。
TOPICAL_PROMPT = """你是文献分类专家。请只判断下面这篇文献的**研究主题**是否与该临床问题属于同一话题。

【临床问题】{question}

【文献标题】{title}
【期刊年份】{journal} {year}
【文献摘要】{abstract}

判断要求（非常重要）：
1. **只判断主题是否属于同一话题**，不判断它的结论是否与问题一致。
   即使这篇文献的结论与你所知的最新指南相冲突，只要它研究的是这个话题，就算「主题相关」。
2. **不要检索或引用任何外部资料**，只依据上面给出的标题与摘要做判断。
3. 摘要是文献自身的文字，不是权威指南，不要拿指南标准去评判它。

请严格按以下格式回答（不要额外解释）：
判断：主题相关 / 主题无关 / 部分相关
相关程度：直接相关 / 间接相关 / 无关
理由："""


def audit_evidence_relevance(question: str, doc_id: str, title: str,
                             abstract: str, *, journal: str = "",
                             year: Any = None,
                             archive: bool = True,
                             mode: str = "support") -> AuditResult:
    """审核一条证据。

    mode:
      · "support"  —— 结论支撑度（默认，旧行为）：这条文献的结论是否支持该判断
      · "topical"  —— 主题相关度：这条文献是否在研究该话题（不判结论对错）
    见 TOPICAL_PROMPT 的注释：两者混用会让检索质量无法评估。
    """
    if mode not in ("support", "topical"):
        raise ValueError(f"mode 只能是 support / topical，收到 {mode!r}")
    res = AuditResult(task=f"relevance_{mode}", subject=doc_id)
    # ⚠️ 缓存键必须带 mode —— 否则 topical 判定会命中 support 的旧缓存，
    # 22 条 support 缓存会让 topical 全部「命中缓存」而返回错误结论。
    cache_file = ARCHIVE_DIR / f"relevance_{mode}_{_safe(doc_id)}.json"
    if archive and cache_file.exists():
        try:
            d = json.loads(cache_file.read_text(encoding="utf-8"))
            res.verdict = d.get("verdict", "")
            res.reasons = d.get("reasons") or []
            res.suggestion = d.get("suggestion", "")
            res.raw = d.get("raw", "")
            res.cached = True
            return res
        except Exception:  # noqa: BLE001
            pass

    tpl = RELEVANCE_PROMPT if mode == "support" else TOPICAL_PROMPT
    prompt = tpl.format(
        question=question, title=title or "（无标题）",
        journal=journal or "（无期刊）", year=year or "（无年份）",
        abstract=(abstract or "（无摘要）")[:1200])
    r = call_baichuan(prompt)
    if r["error"]:
        res.verdict, res.raw = "error", r["error"]
        return res

    text = r["content"]
    res.raw, res.citations = text, r["citations"]
    res.search_count, res.tokens = r["search_count"], r["tokens"]

    clean = _strip_md(text)
    if mode == "support":
        m = re.search(r"判断[:：]\s*(能支撑|不能支撑|部分相关)", clean)
        res.verdict = ({"能支撑": "ok", "不能支撑": "wrong",
                        "部分相关": "partial"}.get(m.group(1), "unsure")
                       if m else "unsure")
    else:
        m = re.search(r"判断[:：]\s*(主题相关|主题无关|部分相关)", clean)
        res.verdict = ({"主题相关": "ok", "主题无关": "wrong",
                        "部分相关": "partial"}.get(m.group(1), "unsure")
                       if m else "unsure")
    m2 = re.search(r"相关程度[:：]\s*(直接相关|间接相关|无关)", clean)
    if m2:
        res.reasons.append(f"相关程度: {m2.group(1)}")
    m3 = re.search(r"理由[:：]\s*([\s\S]+)", clean)
    if m3:
        res.reasons.append(m3.group(1).strip()[:300])

    if archive:
        ARCHIVE_DIR.mkdir(exist_ok=True)
        cache_file.write_text(json.dumps(
            {"verdict": res.verdict, "reasons": res.reasons, "mode": mode,
             "suggestion": res.suggestion, "raw": text},
            ensure_ascii=False, indent=2), encoding="utf-8")
    return res


# ============================================================
# 审核③：衰老标志打标
# ============================================================
HALLMARK_PROMPT = """你是衰老生物学专家。请判断这篇文献是否真的在研究下列衰老标志。

【文献标题】{title}
【文献摘要】{abstract}

【待核实的标志】{hallmark}（{hallmark_zh}）

判断标准：该标志必须是这篇文献的**研究对象或核心机制**，
仅在其他段落被提及、或只是背景铺陈，不算。

请严格按以下格式回答（不要额外解释）：
判断：是核心内容 / 仅提及 / 完全无关
理由："""

HALLMARK_ZH = {
    "H01_genomic": "基因组不稳定", "H02_telomere": "端粒磨损",
    "H03_epigenetic": "表观遗传改变", "H04_proteostasis": "蛋白稳态丧失",
    "H05_autophagy": "巨自噬失能", "H06_nutrient": "营养感知失调",
    "H07_mitochondria": "线粒体功能障碍", "H08_senescence": "细胞衰老",
    "H09_stem_cell": "干细胞耗竭", "H10_communication": "细胞间通讯改变",
    "H11_inflammation": "慢性炎症", "H12_dysbiosis": "菌群失衡",
}


def audit_hallmark(doc_id: str, title: str, abstract: str, hallmark: str,
                   *, archive: bool = True) -> AuditResult:
    """审核一个衰老标志标签是否打对。"""
    res = AuditResult(task="hallmark", subject=f"{doc_id}:{hallmark}")
    cache_file = ARCHIVE_DIR / f"hall_{_safe(doc_id)}_{hallmark}.json"
    if archive and cache_file.exists():
        try:
            d = json.loads(cache_file.read_text(encoding="utf-8"))
            res.verdict = d.get("verdict", "")
            res.reasons = d.get("reasons") or []
            res.raw = d.get("raw", "")
            res.cached = True
            return res
        except Exception:  # noqa: BLE001
            pass

    prompt = HALLMARK_PROMPT.format(
        title=title or "（无）", abstract=(abstract or "（无）")[:1200],
        hallmark=hallmark, hallmark_zh=HALLMARK_ZH.get(hallmark, ""))
    r = call_baichuan(prompt)
    if r["error"]:
        res.verdict, res.raw = "error", r["error"]
        return res

    text = r["content"]
    res.raw, res.citations = text, r["citations"]
    res.search_count, res.tokens = r["search_count"], r["tokens"]

    clean = _strip_md(text)
    m = re.search(r"判断[:：]\s*(是核心内容|仅提及|完全无关)", clean)
    res.verdict = ({"是核心内容": "ok", "仅提及": "partial",
                    "完全无关": "wrong"}.get(m.group(1), "unsure")
                   if m else "unsure")
    m2 = re.search(r"理由[:：]\s*([\s\S]+)", clean)
    if m2:
        res.reasons.append(m2.group(1).strip()[:300])

    if archive:
        ARCHIVE_DIR.mkdir(exist_ok=True)
        cache_file.write_text(json.dumps(
            {"verdict": res.verdict, "reasons": res.reasons, "raw": text},
            ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def _safe(s: str, maxlen: int = 40) -> str:
    """文件名安全化（doc_id 里可能有 doi 斜杠等）。"""
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_\-]", "_", s)[:maxlen]


def _strip_md(text: str) -> str:
    """剥掉 Markdown 标记，让正则能匹配。

    ⚠️ 百川 M3-Plus 的回复是 Markdown 格式：`判断：**不同概念**`。
    不剥 `**` 时 `判断[:：]\\s*(...)` 匹配不到任何东西。
    实测代价：第一轮审 6 条，其中 NR 明确被判「不同概念」，
    却因为解析失败被记成 `unsure` —— **花了钱没拿到结论**。

    这是「格式假设错误」的典型：我按 `判断：不同概念` 写正则，
    而模型按 Markdown 输出。**凡是解析模型自由文本，先规范化再匹配。**
    """
    if not text:
        return ""
    t = text.replace("**", "").replace("__", "")
    t = re.sub(r"[`*#>]", "", t)          # 剩余 markdown 符号
    t = re.sub(r"\s{2,}", " ", t)          # 压缩空白
    return t
