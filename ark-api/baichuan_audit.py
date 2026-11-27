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
import hashlib
import urllib.error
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


#: 书引/联网引用标记的多种写法（2026-11-24 实测补全）
#:   数字型   ^[1]^  ^[12]^
#:   圈码型   ^[①]^ ^[③雌激素]^   ← 实测漏检的就是这个
#:   括号型   ^[ref-1]^ ^[Ref 3]^
_CITE_RE = re.compile(
    r"\^\[(?:"
    r"\d+"                       # 1
    r"|[①-⑳]"                    # ①-⑳ 圈码
    r"|[①-⑳]?[A-Za-z0-9\u4e00-\u9fff_\-\s]{1,20}"   # ③雌激素 / ref-1 / Ref 3
    r")\]\^"
)


def _count_citations(text: str) -> int:
    """统计回复里的引用标记数 —— 用于判断审核模型是否联网引用了外部材料。

    为什么不能只认 `^[1]^`：实测百川在 T08 的判断理由里写
    `^[③雌激素]^`（圈码 + 标签名），旧正则完全不匹配 → citations=0 →
    污染检测失效 → 「网上找来的结论」被计入方向票，冒充这篇文献自己的结论。
    """
    return len(_CITE_RE.findall(text or ""))


#: 外部来源列表的特征词 —— 判断「这个标记是引用网络材料，还是复述我喂给它的摘要」
_REF_LIST_WORDS = (
    "参考资料", "参考来源", "参考文献", "References", "参考文件",
    "来源：", "出处：", "http://", "https://", "www.",
)


def _has_external_ref_list(raw: str) -> bool:
    """回复末尾是否附了外部来源列表 —— 这才是「联网拿材料」的确凿证据。

    2026-11-25 实测纠正（**别把复述当污染**）：
      百川 M3-Plus 在理由里爱写 `^[2]^` `^[摘要]^` `^[文献摘要]^`
      `^[性激素与心血管疾病]^` 这类标记，看着像引用外部材料，
      但逐条比对发现标记内容**就是我送进去的 title/abstract 本身**，
      归档的原始回复里**没有一条**附「参考资料/网址/期刊卷期」列表。
      按「有标记即污染」判，v6 会报 13 条污染，全是误报——
      而误报的代价是把 13 条合法判定踢出方向计票，等于自己制造证据不足。

    判据：只有出现外部来源列表才算污染；纯标记不足以定性。
    """
    return any(w in (raw or "") for w in _REF_LIST_WORDS)


def _classify_429(body: str) -> str:
    """把 429/402 的响应体分成「限流」与「欠费」两类 —— 处置完全相反。

    2026-11-23 实测误判：只看到 HTTP 429 就断言「赠额耗尽」，换掉了可用账号。
    查响应体才发现是 `{"code":"rate_limit","message":"Request too frequent,
    please try again later"}` —— 限流而已，那个账号还剩 11 块多。

    这两类混同的代价：
      · 限流当成欠费 → 换账号（多余操作，且把可用额度冻结）
      · 欠费当成限流 → 无限退避重试（永远等不到，白烧时间）

    :returns: rate_limit / quota / auth / unknown
    """
    low = (body or "").lower()
    if "rate_limit" in low or "too frequent" in low or "频率" in low or "太频繁" in low:
        return "rate_limit"
    if ("insufficient" in low or "balance" in low or "quota" in low
            or "欠费" in low or "余额" in low or "额度" in low):
        return "quota"
    if ("unauthorized" in low or "invalid" in low and "key" in low or "401" in low):
        return "auth"
    return "unknown"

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
    #: error 的分类：rate_limit / quota / auth / unknown
    #: 429 必须区分「限流」与「欠费」—— 前者退避重试，后者换账号（2026-11-23 误判过）
    error_kind: str = ""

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
                # ⚠️ 引用标记不止一种形态（2026-11-24 实测）：原正则只认 `^[1]^`，
                #   但百川也会输出 `^[③雌激素]^`（圈码+标签名）—— 实测 T08 的
                #   反驳理由里就有 `^[③雌激素]^`，却因正则不匹配而 citations=0，
                #   污染检测整个失效，联网判定被当成文献自身的结论计入方向票。
                #   citations 有三个用途（污染检测 / 排除计票 / 报告标注），
                #   漏检就等于让「网上找来的结论」冒充「这篇文献的结论」。
                "citations": _count_citations(content),
                "search_count": int(usage.get("search_count") or 0),
                "tokens": int(usage.get("total_tokens") or 0),
                "error": "",
            }
        except urllib.error.HTTPError as exc:
            # ⚠️ 429 必须读响应体再定性，不能只看状态码（2026-11-23 实测误判）：
            #   我当时只看到 HTTP 429 就断言「¥80 赠额耗尽」，据此换回了旧账号。
            #   实际响应体是 {"code":"rate_limit","message":"Request too frequent,
            #   please try again later"} —— **限流，不是欠费**；用户查后台确认
            #   那个账号还剩 11 块多。误判代价：把可用账号换下、把限流当配额问题
            #   写进研发日志，后续排查方向全偏。
            #   429 有两种语义，处置完全相反：
            #     · rate_limit（too frequent）→ 退避重试，钱还在
            #     · quota（insufficient balance / 欠费）→ 换账号
            #   故这里先读 body，按 code/message 分流。
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                body = ""
            reason = _classify_429(body)
            if exc.code == 429 and reason == "rate_limit" and attempt < retries:
                # 限流：指数退避，比普通错误等更久（避免又撞上）
                time.sleep(min(2 ** attempt * 4, 60))
                continue
            if attempt == retries:
                return {"content": "",
                        "error": f"HTTPError: HTTP {exc.code} [{reason}]: {body[:220]}",
                        "error_kind": reason}
            time.sleep(2 ** attempt)
        except Exception as exc:  # noqa: BLE001
            if attempt == retries:
                return {"content": "", "error": f"{type(exc).__name__}: "
                        f"{str(exc)[:160]}", "error_kind": "unknown"}
            time.sleep(2 ** attempt)
    return {"content": "", "error": "unreachable", "error_kind": "unknown"}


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
        res.error_kind = r.get("error_kind", "") or "unknown"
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

#: 结论方向判定（第三个模式，2026-11-23 新增）
#:
#: 为什么必须有第三个模式：
#:   topical 只答「是否同一话题」，于是「方案说先根除、菌群延后」碰上
#:   「益生菌同步联合优于单纯根除」的文献，照样判 ✅ —— 标签不衡量方向。
#:   实测滕燕方案 T01：5 条全 ok，其中至少 3 条的百川理由里自己写着
#:   「可能支持联合干预而非优先根除」，但标签仍是 ✅。
#:
#: support 模式答「能不能支撑」，但它会**联网拿权威指南判万方文献**，
#:   导致「这篇文献没讲指南那条建议」全记 wrong（v7 实测 24 条 wrong）。
#:
#: direction 是两者的交集：只问「这篇文献自己的结论，方向与方案判断一致还是相反」，
#:   并**明令禁止检索外部资料**、允答「无法判断」——
#:   实测无摘要时它如实回「无法判断」而不猜测，这是要的行为。
#:   关闭联网的开关（search/enable_search/web_search/disable_search/tools）实测都无效，
#:   search_count 恒为 1；但明确写「不要检索外部资料」后 citations=0，
#:   说明约束是靠 prompt 生效的，不是靠参数。
DIRECTION_PROMPT = """你是临床证据审核专家。请判断这篇文献的**结论方向**对下面这条方案判断是【支持】还是【反驳】。

【方案判断】{claim}
【方案给出的做法】{plan_action}

【文献标题】{title}
【期刊年份】{journal} {year}
【文献摘要】{abstract}

判断要求（非常重要，逐条都要满足）：
1. **只依据上面这篇文献自己的标题与摘要**，不要检索、不要引用任何外部指南或共识。
2. **区分干预的性质**：方案的判断可能包含多种干预（如「辅助性益生菌」与「高剂量菌群重建」
   是两件不同的事）。只有当文献研究的是**同一个干预**时，才谈得上支持或反驳。
   若文献研究的是「辅助补充」而方案讲的是「高剂量重建」，属于**不同干预**，判「无关」。
3. **证据等级必须匹配**：动物实验、体外细胞实验**不能**用于反驳针对人的临床主张。
   若方案判断针对人类临床应用，而文献只有动物/体外结果，即使方向看似相反，也判「无关」，
   理由里写明「证据等级不匹配」。
4. **人群必须匹配**：文献研究的人群若与方案针对的人群不同（如「代谢综合征患者」vs
   「无指征的绝经后女性」），不得直接判反驳，应判「无法判断」并说明人群差异。
5. **「有效」不等于「可替代」**（2026-11-23 实测误判）：
   方案说「不以 A 替代 B」，文献说「A 本身也有效」—— 这是**协同/并列**，不是反驳。
   只有当文献明确主张「A 可以取代 B」或「B 不必要」时，才算反驳。
   实测反例：《植物甾醇酯奶粉对高胆固醇血症患者血脂水平的影响》证明植物甾醇能降 LDL-C
   （4.18→3.35 mmol/L, 6 周），被判「反驳不让替代他汀」—— 文献根本没谈替代，
   只是证明它有效。**「有独立效果」推不出「能替代」。**
6. **分期/阶段必须匹配**（2026-11-23 实测误判）：
   方案若按阶段给不同干预（如「骨量减少阶段先非药物，骨质疏松才上药物」），
   而文献研究的是**另一个阶段**的人群（已进入骨质疏松 vs 骨量减少），
   即使结论方向看似相反，也判「无关」并写明阶段不匹配。
   实测反例：《温针灸对绝经后骨质疏松症患者骨密度的影响》证明钙+维生素D效果有限，
   被判「反驳骨量减少阶段先补钙与维生素D」—— 文献讲的是**已骨质疏松**阶段的药物指征，
   不是骨量减少阶段的基础干预。
7. 三种方向要分清：
   - **支持**：同一干预、同一阶段、证据等级与人群都匹配，结论与方案判断方向一致
   - **反驳**：同一干预、同一阶段、证据等级与人群都匹配，结论与方案判断方向相反
   - **无关**：不同干预 / 不同阶段 / 证据等级不匹配 / 纯机制综述无结论
8. **「机制相似」不等于「同一干预」**（2026-11-24 实测误判）：
   方案禁止的是**某类干预手段**（如「不应补充外源性雌激素」），
   文献研究的是**另一种手段**（如「补肾中药通过提升内源性雌激素起效」），
   即使文献的**作用机制**与方案所禁的手段有交集，也是**不同干预**，判「无关」。
   判「反驳」要求干预手段本身相同 —— 外源性补充 ≠ 内源性提升。
   实测反例：《补肾方药对绝经后妇女卵巢功能和骨密度的影响》被判反驳
   「不应补充雌激素」，而理由里自己写着「该文献未直接使用外源性雌激素」——
   写着「不同」还是判了「相反」，自相矛盾。
   - **无法判断**：只有标题无摘要，或人群差异导致不能直接比对
9. **限定词属于「干预是否相同」的判定范围**（2026-11-24 实测误判，禁忌项尤易错）：
   很多方案判断带限定词 —— **时长**（长期）、**强度/剂量**（大重量、高剂量）、
   **条件**（无指征、未修复时）。限定词与干预类型同等重要，缺一即判「无关」。
   - 方案讲「**长期**低 FODMAP」，文献干预 6 周 / 28 天 → 时长不匹配，判「无关」
   - 方案讲「**大重量**轴向负荷」，文献讲「**渐进**抗阻训练」→ 负荷性质不同，判「无关」
   - 方案讲「**高剂量**碘补充」，文献讲「放射性碘治疗」→ 剂量与用途都不同，判「无关」
   实测反例：一条文献的判定理由里自己写着「干预时长为 6 周（未达「长期」标准）」，
   紧接着仍判「反驳」—— 写出了 disqualifier 却忽略它。这是必须避免的自相矛盾。
10. 只有标题无摘要时回答「无法判断」，**不要猜测**。

请严格按以下格式回答（不要额外解释）：
方向：支持 / 反驳 / 无关 / 无法判断
强度：强 / 中 / 弱
理由："""


def audit_evidence_relevance(question: str, doc_id: str, title: str,
                             abstract: str, *, journal: str = "",
                             year: Any = None,
                             archive: bool = True,
                             mode: str = "support",
                             plan_action: str = "") -> AuditResult:
    """审核一条证据。

    mode:
      · "support"   —— 结论支撑度：这条文献的结论是否支持该判断（会联网拿指南，慎用）
      · "topical"   —— 主题相关度：这条文献是否在研究该话题（不判结论对错）
      · "direction" —— 结论方向：文献结论与方案判断是支持、反驳还是无关
    见 TOPICAL_PROMPT / DIRECTION_PROMPT 的注释：三种判据混用会让结论无法追溯。
    """
    if mode not in ("support", "topical", "direction"):
        raise ValueError(f"mode 只能是 support / topical / direction，收到 {mode!r}")
    res = AuditResult(task=f"relevance_{mode}", subject=doc_id)
    # ⚠️ 缓存键必须带 mode —— 否则 topical 判定会命中 support 的旧缓存，
    # 22 条 support 缓存会让 topical 全部「命中缓存」而返回错误结论。
    # direction 同理：它的输入含 plan_action，缓存键还要带上判断句的指纹，
    # 否则同一篇文献在不同议题下会错误命中彼此的判定。
    #
    # ⚠️ **还要带 prompt 指纹**（2026-11-23 踩坑后补）：
    #   改了 DIRECTION_PROMPT（加「证据等级必须匹配」「人群必须匹配」三条约束）后，
    #   190 条旧缓存仍然命中 —— 用旧 prompt 判出的结论被当成新判据的结果复用，
    #   修了 prompt 却看不出任何变化。凡是「prompt 是判据的一部分」的场景，
    #   prompt 变了缓存就必须失效，指纹进键是最小的可靠做法。
    _PROMPT_OF = {"support": RELEVANCE_PROMPT, "topical": TOPICAL_PROMPT,
                  "direction": DIRECTION_PROMPT}
    _ph = hashlib.md5(_PROMPT_OF[mode].encode()).hexdigest()[:8]
    cache_file = ARCHIVE_DIR / f"relevance_{mode}_{_ph}_{_safe(doc_id)}.json"
    if mode == "direction":
        cache_file = ARCHIVE_DIR / (
            f"relevance_{mode}_{_ph}_{_safe(doc_id)}_{_safe(question)[:24]}.json")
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

    if mode == "direction":
        prompt = DIRECTION_PROMPT.format(
            claim=question, plan_action=plan_action or "（方案未明示具体做法）",
            title=title or "（无标题）",
            journal=journal or "（无期刊）", year=year or "（无年份）",
            abstract=(abstract or "（无摘要）")[:1200])
    else:
        tpl = RELEVANCE_PROMPT if mode == "support" else TOPICAL_PROMPT
        prompt = tpl.format(
            question=question, title=title or "（无标题）",
            journal=journal or "（无期刊）", year=year or "（无年份）",
            abstract=(abstract or "（无摘要）")[:1200])
    r = call_baichuan(prompt)
    if r["error"]:
        res.verdict, res.raw = "error", r["error"]
        res.error_kind = r.get("error_kind", "") or "unknown"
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
    elif mode == "topical":
        m = re.search(r"判断[:：]\s*(主题相关|主题无关|部分相关)", clean)
        res.verdict = ({"主题相关": "ok", "主题无关": "wrong",
                        "部分相关": "partial"}.get(m.group(1), "unsure")
                       if m else "unsure")
    else:  # direction
        m = re.search(r"方向[:：]\s*(支持|反驳|无关|无法判断)", clean)
        res.verdict = ({"支持": "support", "反驳": "refute",
                        "无关": "irrelevant", "无法判断": "unsure"}.get(m.group(1), "unsure")
                       if m else "unsure")
        ms = re.search(r"强度[:：]\s*(强|中|弱)", clean)
        if ms:
            res.reasons.append(f"强度: {ms.group(1)}")
    if mode != "direction":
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
        res.error_kind = r.get("error_kind", "") or "unknown"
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
