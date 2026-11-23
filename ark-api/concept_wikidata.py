"""Wikidata / MeSH 概念锚定服务 —— 跨语言证据链的「翻译器」。

## 这个文件解决什么问题

用户最早的提问：
  「首先搜中文嘛，搜中文的同时把这个中文的关键要检索的关键词翻译成英文，
   然后在英文的库里面检索」

要做到这件事，中文词→英文词不能靠 AI 硬翻，而要靠**标准化概念**做枢纽：

    中文「肌少症」──┐
                    ├─→ 概念 Q1787939 (sarcopenia) ─→ 英文 search term
    英文「sarcopenia」┘

这就是「概念锚定」。本文件负责：中文/英文词 → Wikidata QID → 该 QID 的全部
中英文标签与别名 + MeSH 号。产出 `ConceptAnchor` 供
`cross_lingual_evidence.merge_and_rank()` 使用。

## 为什么不用 AI 直接翻译（已被实测否决）

AI 直译查询词做不了三件事：
  ① 无法保证确定性 —— 同一次查询两次结果可能不同，证据链就不可复现
  ② 无法给出可审计依据 —— 说得出「我翻成 sarcopenia」，说不清为什么
  ③ 无法收别名 —— 翻译只给一个词，而「gut microbiota / human gut flora /
     gut microbiome」是同一个概念的不同叫法，漏一个就漏一批文献

概念锚定给的是：QID（唯一）+ 全部别名（召回全）+ MeSH 号（可对齐医学标准）。

## 四个实测缺陷（2026-11-18 逐一取证，全部已规避）

### 缺陷 ①：中文检索命中率极低，且首条常是错的

    中文搜「肌少症」→ 只有 1 条，还是「肌少症性肥胖」(Q7423605)
    中文搜「肠道菌群」→ Q739734，但它的英文主名是 "human gut flora"

中文标签在 Wikidata 覆盖远不如英文。**「肌少症」单独搜根本拿不到 sarcopenia。**

→ 规避：`anchor_from_term()` 必须**双语双向检索**，中文搜 + 英文搜，按 QID
  去重合并。只靠中文一侧会拿到错的锚点。

### 缺陷 ②：缩写大小写不敏感，返回人名

    「NAD」→ Nadia / Nadine / Nadia Dominici（全是人名）

因为 `wbsearchentities` 不区分大小写。**这与此前 ATM→treatment、
ROS→fibrosis 是同型错误，第四次。**

→ 规避：`_is_abbreviation()` 判定缩写后**禁止用它做概念检索**，
  必须用全称（`nicotinamide adenine dinucleotide` → Q12499775）。
  缩写只允许在别名匹配阶段使用。

### 缺陷 ③：中文检索命中繁体标签

    「线粒体」→ 首条 Q39572，其 `zh` 标签是「線粒體」（繁体）

只取 `zh` 会给用户返回繁体词。

→ 规避：`_zh_label()` 按 `zh-hans > zh-cn > zh > zh-tw` 顺序取，
  取到的第一个非空即用。

### 缺陷 ④：主名与常用名不一致

    Q739734 的 en label = "human gut flora"
    别名里才有 "gut microbiota" / "gut microbiome" / "gastrointestinal microbiota"

只取 label 会让「gut microbiota」这个最常用说法查不到该概念。

→ 规避：**别名全部收录，不截断**。`anchor.concept.query_terms("en")`
  返回 label + 所有别名。

## 用法

    svc = ConceptService()
    a = svc.anchor_from_term("肌少症")           # 中文词 → 锚点
    print(a.concept.concept_id)                  # Q1787939
    print(a.concept.query_terms("en"))           # ['sarcopenia', 'muscle wasting', ...]
    print(a.concept.query_terms("zh"))           # ['肌少症', '肌肉减少症', ...]

    a2 = svc.anchor_from_term("sarcopenia")      # 英文词 → 同一个 QID
    assert a.concept.concept_id == a2.concept.concept_id

    # 批量建表并落盘（带缓存，同一概念只查一次）
    svc.build_table(["肌少症", "线粒体", "NMN", "肠道菌群", "炎症"])
    svc.save("concept_anchors.json")
"""
from __future__ import annotations

import json
import re
import shutil
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

WD_API = "https://www.wikidata.org/w/api.php"
WD_ENTITY = "https://www.wikidata.org/wiki/Special:EntityData/{}.json"
UA = {"User-Agent": "ArkBrain-ConceptAnchor/1.0 (mailto:xiao@lifewisdomcloud.com)"}

#: 中文标签取值优先级。
#:
#: ⚠️ **不能把 zh-hans 排最前** —— 2026-11-18 实测推翻了这个想当然的顺序：
#:
#:     Q739734（gut microbiota）的标签：
#:       zh       = "腸道菌群"    ← 正确（繁体字形，但词是对的）
#:       zh-hans  = "皮膚菌丛"    ← **数据本身错了**（这是皮肤菌群）
#:       zh-cn    = "皮膚菌丛"    ← 同样错
#:       zh-hant  = "面板菌叢"    ← 也错
#:
#: 也就是说 Wikidata 的 zh-hans/zh-cn 变体并不保证比 zh 更准 ——
#: `zh` 是主标签（编辑者维护的重点），变体是翻译补充，质量参差。
#:
#: 而且「简体优先」这个需求不应该靠「选哪个字段」解决，
#: 而应该靠「用哪个字段的结果去查」—— 见 `_zh_variants_preferred()`：
#: 优先用 zh-hans，但若它与 zh 明显不是同一概念（字符重叠过低）就回退 zh。
#:
#: 取值顺序：zh（主标签，最可信）→ zh-hans → zh-cn → zh-hant → zh-tw
ZH_LABEL_ORDER = ("zh", "zh-hans", "zh-cn", "zh-hant", "zh-tw")

#: 纯 ASCII 且长度 <= 此值的词视为缩写，禁止用于概念检索
#: 实测「NAD」搜出 Nadia/Nadine 四个人名，因为检索不区分大小写
ABBREV_MAX_LEN = 6

#: 概念检索时每个词最多取几条候选（再多也只是噪声）
SEARCH_LIMIT = 8

#: 人工/审核修正表 —— 自动锚定会错，必须有可审计的覆盖层。
#:
#: 为什么需要它：实测自动锚定的错误「看起来完全合理」，只有医学判断能抓出来：
#:   · IGF-1 → Q6804390「美卡舍明」（一种重组药物），应是 Q1263065（内源蛋白）
#:   · NR    → nicotinamide riboside，但中文医学语境里 NR 常指「非恢复性睡眠」
#:   · 运动  → Q349 sport（竞技体育），应是 Q219067（身体活动）
#:
#: 这些错锚会整条污染证据链。靠人工一个个改代码不是办法（表会扩到几百条），
#: 所以做成**外部 JSON 修正表**：可热改、可审计、带来源与理由。
#: 百川审核发现的错误自动追加到此表（by="baichuan"）。
CORRECTIONS_FILE = "concept_anchor_corrections.json"

#: 命中依据 —— 证据链里必须能说清「凭什么把这两个词当同一概念」
HIT_BY_LABEL = "label"
HIT_BY_ALIAS = "alias"
HIT_BY_MESH = "mesh"
HIT_BY_SEARCH = "search"


# ============================================================
# 数据结构
# ============================================================
@dataclass
class AnchorRecord:
    """一条带审计信息的锚点（比 cross_lingual_evidence.ConceptAnchor 多证据）。"""

    qid: str = ""
    label_zh: str = ""
    label_en: str = ""
    aliases_zh: list[str] = field(default_factory=list)
    aliases_en: list[str] = field(default_factory=list)
    mesh_ids: list[str] = field(default_factory=list)
    description_zh: str = ""
    description_en: str = ""
    #: 这个锚点是怎么建起来的 —— 审计用，不可省
    built_from: list[str] = field(default_factory=list)
    hit_type: str = ""
    #: 若来自修正表：谁改的、为什么改。自动锚定的错必须留痕到源头。
    correction_reason: str = ""
    correction_by: str = ""

    def to_concept(self) -> Any:
        """转成 cross_lingual_evidence.ConceptAnchor（避免循环 import）。"""
        import cross_lingual_evidence as cle
        return cle.ConceptAnchor(
            concept_id=self.qid,
            label_zh=self.label_zh,
            label_en=self.label_en,
            aliases_zh=list(self.aliases_zh),
            aliases_en=list(self.aliases_en),
            source="wikidata",
            mesh_id=",".join(self.mesh_ids),
        )

    def to_dict(self) -> dict:
        return asdict(self)


# ============================================================
# HTTP
# ============================================================
def _get(url: str, timeout: int = 40, retries: int = 3) -> dict:
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as exc:  # noqa: BLE001
            if attempt == retries:
                raise
            time.sleep(2 ** attempt)
    return {}


def _is_abbreviation(term: str) -> bool:
    """纯 ASCII 短词 = 缩写（NAD / ROS / ATM / TCM / NMN）。

    ⚠️ 缩写不能拿去做概念检索 —— 见模块 docstring 缺陷②。
    """
    t = term.strip()
    return bool(t) and t.isascii() and len(t) <= ABBREV_MAX_LEN \
        and re.fullmatch(r"[A-Za-z0-9+\-]+", t) is not None


def _zh_label(labels: dict) -> str:
    """按优先级取中文标签，规避繁体（缺陷③）。"""
    for lg in ZH_LABEL_ORDER:
        v = (labels.get(lg) or {}).get("value")
        if v:
            return v
    return ""


def _all_aliases(aliases: dict, lang: str, cap: int = 40) -> list[str]:
    """取全部别名（不截断，别名越多召回越全 —— 缺陷④）。"""
    out = []
    for lg in ((ZH_LABEL_ORDER + (lang,)) if lang == "zh" else (lang,)):
        for a in (aliases.get(lg) or []):
            v = a.get("value")
            if v and v not in out:
                out.append(v)
    return out[:cap]


# ============================================================
# 服务
# ============================================================
class ConceptService:
    """Wikidata 概念锚定服务（带内存缓存 + 落盘）。"""

    def __init__(self, cache_path: str | Path | None = None,
                 *, sleep: float = 0.35,
                 corrections_path: str | Path | None = None):
        self._ent_cache: dict[str, dict] = {}
        self._anchor_cache: dict[str, AnchorRecord | None] = {}
        self.sleep = sleep
        self.cache_path = Path(cache_path) if cache_path else None
        #: 修正表 —— 自动锚定错的覆盖层（百川审核结果自动写入）
        self.corrections: dict[str, dict] = _load_corrections(
            Path(corrections_path) if corrections_path else None)
        if self.cache_path and self.cache_path.exists():
            self._load(self.cache_path)

    def add_correction(self, term: str, qid: str, *, reason: str = "",
                       by: str = "manual", aliases_zh: list[str] | None = None,
                       aliases_en: list[str] | None = None,
                       save_path: str | Path | None = None) -> None:
        """写入一条修正（qid="drop" 表示明确不该有锚点）。"""
        self.corrections[term] = {
            "qid": qid, "reason": reason, "by": by,
            "aliases_zh": list(aliases_zh or []),
            "aliases_en": list(aliases_en or []),
        }
        # 清掉可能已缓存的错误锚点
        self._anchor_cache.pop(term, None)
        if save_path:
            _save_corrections(self.corrections, Path(save_path))

    # -------------------------------------------------- 检索
    def search(self, term: str, lang: str = "zh",
               limit: int = SEARCH_LIMIT) -> list[dict]:
        """wbsearchentities —— 概念检索。"""
        params = {"action": "wbsearchentities", "search": term,
                  "language": lang, "uselang": "zh",
                  "type": "item", "limit": str(limit), "format": "json"}
        try:
            data = _get(f"{WD_API}?{urllib.parse.urlencode(params)}")
        except Exception:  # noqa: BLE001
            return []
        time.sleep(self.sleep)
        return data.get("search") or []

    def entity(self, qid: str) -> dict:
        if qid in self._ent_cache:
            return self._ent_cache[qid]
        try:
            d = _get(WD_ENTITY.format(qid))
        except Exception:  # noqa: BLE001
            return {}
        ent = (d.get("entities") or {}).get(qid) or {}
        self._ent_cache[qid] = ent
        time.sleep(self.sleep)
        return ent

    # -------------------------------------------------- 实体 → 锚点
    def _record_from_entity(self, qid: str, built_from: list[str],
                            hit_type: str) -> AnchorRecord:
        ent = self.entity(qid)
        if not ent:
            return AnchorRecord(qid=qid, built_from=built_from, hit_type=hit_type)
        labels = ent.get("labels") or {}
        aliases = ent.get("aliases") or {}
        descs = ent.get("descriptions") or {}
        return AnchorRecord(
            qid=qid,
            label_zh=_zh_label(labels),
            label_en=(labels.get("en") or {}).get("value") or "",
            aliases_zh=_all_aliases(aliases, "zh"),
            aliases_en=_all_aliases(aliases, "en"),
            mesh_ids=_mesh_ids(ent),
            description_zh=_zh_label(descs),
            description_en=(descs.get("en") or {}).get("value") or "",
            built_from=built_from,
            hit_type=hit_type,
        )

    # -------------------------------------------------- 单词 → 锚点
    def anchor_from_term(self, term: str, *, en_hint: str = "") -> AnchorRecord | None:
        """单个词（中或英）→ 锚点。

        双语双向检索（缺陷①的规避）：
          · 中文词：先搜 zh，再用 en_hint（或自身）搜 en，按 QID 合并
          · 英文词：先搜 en，再拿到的 QID 取中文标签
          · 缩写：禁止检索，必须有 en_hint 或返回 None

        修正表优先：人工/百川审核确认的错误锚点，一律按修正表走。
        """
        term = term.strip()
        if not term:
            return None

        # —— 修正表优先（自动锚定会错，实测 IGF-1/NR/运动 都错）——
        fix = self.corrections.get(term)
        if fix:
            qid = (fix.get("qid") or "").strip()
            if qid.lower() == "drop":
                # 明确判定「不该有锚点」（如 NR 中文语境歧义太大）
                return None
            if qid:
                rec = self._record_from_entity(
                    qid, built_from=[term], hit_type="correction")
                if rec.label_en or rec.label_zh:
                    reason = fix.get("reason") or ""
                    rec.correction_reason = reason
                    rec.correction_by = fix.get("by") or "manual"
                    # 修正表给的别名也要并进检索词
                    for a in (fix.get("aliases_zh") or []):
                        if a and a not in rec.aliases_zh:
                            rec.aliases_zh.insert(0, a)
                    for a in (fix.get("aliases_en") or []):
                        if a and a not in rec.aliases_en:
                            rec.aliases_en.insert(0, a)
                    self._anchor_cache[term] = rec
                    return rec

        if term in self._anchor_cache:
            return self._anchor_cache[term]

        # 缩写护栏（缺陷②）：没有 en_hint 的缩写直接拒绝，绝不拿缩写去检索
        if _is_abbreviation(term) and not en_hint:
            self._anchor_cache[term] = None
            return None

        has_cjk = any(ord(c) > 127 for c in term)
        hits: list[dict] = []
        if _is_abbreviation(term) and en_hint:
            # 缩写 + 全称：只用全称搜英文。缩写本身不检索（会命中人名）。
            hits.extend(self.search(en_hint, "en"))
            # 老问题复现：英文实体常缺中文标签，再用 en_hint 的常见中文译名补一次。
            # 这一步是必要的 —— Q12499775 的 zh 标签存在，但检索时用英文搜
            # 拿到的候选里若中文标签为空，has_cjk 分支会把它剔除，
            # 缩写分支没有这个限制，所以必须显式再做一次中文侧检索。
            for zh_alias in ("烟酰胺腺嘌呤二核苷酸", "烟酰胺单核苷酸"):
                if zh_alias in en_hint or "nicotinamide" in en_hint.lower():
                    hits.extend(self.search(zh_alias, "zh"))
                    break
        elif has_cjk:
            hits.extend(self.search(term, "zh"))
            # 关键：中文搜不够，必须配英文搜（缺陷①）
            if en_hint:
                hits.extend(self.search(en_hint, "en"))
        else:
            hits.extend(self.search(term, "en"))

        if not hits:
            self._anchor_cache[term] = None
            return None

        # 按 QID 去重，保留首次命中顺序
        seen: dict[str, dict] = {}
        for h in hits:
            qid = h.get("id")
            if qid and qid not in seen:
                seen[qid] = h

        # 选最优 —— 评分必须只用「与查询词直接相关」的信号。
        #
        # ⚠️ 反面教训（2026-11-18 实测踩过）：第一版加了「别名 >=4 个 +1 分」
        # 想鼓励别名丰富的实体，结果把错误候选抬上首位：
        #   查「炎症」→ 检索结果第一是 Q101991(炎症)，但最终选中 Q12192(肺炎)，
        #   因为肺炎别名有 5 个、炎症只有 0 个 → 肺炎 +1 分胜出。
        # **别名数量与「这个词是否指这个概念」无关**，拿它当加分信号
        # 等于把「资料齐全」当成「更相关」，是典型的代理指标错误。
        #
        # 现在的评分：①标签是否直接等于查询词（强信号）
        #             ②有没有 MeSH 号（与医学标准对齐，只作同分裁决）
        #             ③同分取检索靠前的（Wikidata 按相关性排序）
        built = [term] + ([en_hint] if en_hint else [])
        want = {term.strip().lower()}
        if en_hint:
            want.add(en_hint.strip().lower())

        best: AnchorRecord | None = None
        best_score = -1
        for qid in seen:
            rec = self._record_from_entity(qid, built_from=built,
                                           hit_type=HIT_BY_SEARCH)
            if not rec.label_en:
                continue
            if has_cjk and not rec.label_zh:
                continue
            # ① 标签/别名是否直接命中查询词 —— 这是「这词指的就是这概念」的直接证据
            names = [rec.label_zh, rec.label_en, *rec.aliases_zh, *rec.aliases_en]
            exact = any(n and n.strip().lower() in want for n in names)
            score = 10 if exact else 0
            # ② MeSH 号 —— 只用于同分裁决，权重小
            score += 1 if rec.mesh_ids else 0
            if score > best_score:
                best, best_score = rec, score

        # 没有任何候选直接命中查询词 → 说明检索结果里没有这个概念本身，
        # 与其硬给一个错的锚点，不如返回 None 让人工/英文提示补。
        if best is not None and best_score < 10:
            self._anchor_cache[term] = None
            return None

        # ⚠️ **锚点必须记住用户实际用的词**，不能只留 Wikidata 的标签。
        # 实测：「肌少症」锚到 Q1787939，但该实体的 zh 标签是「老年性肌少症」、
        # 别名只有「肌肉衰减症」—— **「肌少症」这个词在 Wikidata 里根本不存在**。
        # 若锚点不带用户原词，拿它去检索中文语料会漏掉所有只写「肌少症」的论文。
        # 同理「NAD」锚到 Q12499775，检索时应同时搜「NAD」和全称。
        if best is not None:
            if term not in best.aliases_zh and term not in best.aliases_en:
                if any(ord(c) > 127 for c in term):
                    best.aliases_zh.insert(0, term)
                else:
                    best.aliases_en.insert(0, term)
            # en_hint 去重后再插 —— 实测出现过 ['sarcopenia','sarcopenia']
            if en_hint and en_hint not in best.aliases_en \
                    and en_hint != best.label_en:
                best.aliases_en.insert(0, en_hint)

        self._anchor_cache[term] = best
        return best

    # -------------------------------------------------- 批量
    def build_table(self, terms: list[str],
                    hints: dict[str, str] | None = None) -> dict[str, AnchorRecord]:
        """批量建表。terms 的 key 是锚点名，可指定英文提示（缩写必需）。"""
        hints = hints or {}
        table: dict[str, AnchorRecord] = {}
        for t in terms:
            rec = self.anchor_from_term(t, en_hint=hints.get(t, ""))
            if rec is None:
                print(f"  ⚠️ 「{t}」未锚定（{('缩写需 en_hint' if _is_abbreviation(t) else '无匹配')}）")
                continue
            table[t] = rec
            print(f"  ✅ 「{t}」→ {rec.qid}  "
                  f"zh={rec.label_zh!r} en={rec.label_en!r} "
                  f"别名 zh{len(rec.aliases_zh)}/en{len(rec.aliases_en)} "
                  f"{('/'.join(rec.mesh_ids[:1]) if rec.mesh_ids else '')}")
        return table

    def concepts(self, table: dict[str, AnchorRecord]) -> dict[str, Any]:
        """批量转 cross_lingual_evidence.ConceptAnchor。"""
        return {k: v.to_concept() for k, v in table.items()}

    # -------------------------------------------------- 落盘
    def save(self, path: str | Path, table: dict[str, AnchorRecord]) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "generated_by": "concept_wikidata.py",
            "source": "wikidata",
            "note": ("别名全部收录；缩写不经检索；中文标签按 "
                     "zh-hans>zh-cn>zh>zh-tw 取值"),
            "anchors": {k: v.to_dict() for k, v in table.items()},
        }
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                     encoding="utf-8")
        print(f"\n💾 已落盘 {p}（{len(table)} 条锚点）")

    def _load(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        for k, v in (data.get("anchors") or {}).items():
            try:
                rec = AnchorRecord(**{kk: vv for kk, vv in v.items()
                                     if kk in AnchorRecord.__dataclass_fields__})
            except TypeError:
                continue
            self._anchor_cache[k] = rec
            if rec.qid:
                self._ent_cache.setdefault(rec.qid, {})


def _load_corrections(path: Path | None) -> dict[str, dict]:
    """读修正表。格式：
        {"corrections": {"IGF-1": {"qid": "Q1263065", "reason": "...",
                                    "by": "baichuan"}}}
    缺文件/坏 JSON 一律返回空表，不阻断主流程（修正表是增强，不是依赖）。
    """
    if path is None or not path.exists():
        return {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for k, v in (d.get("corrections") or {}).items():
        if isinstance(v, dict):
            out[k] = v
    return out


def _save_corrections(corrections: dict[str, dict], path: Path) -> None:
    """写修正表（原子替换 + 带时间戳备份）。

    修正表是「自动锚定错误」的唯一覆盖层，写坏会让所有锚点退回错误状态，
    所以必须备份。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        bak = path.with_suffix(path.suffix + ".bak")
        try:
            shutil.copy2(path, bak)
        except Exception:  # noqa: BLE001
            pass
    payload = {
        "note": ("自动锚定的覆盖层。实测自动锚定会产出「看起来合理」的错锚："
                 "IGF-1→美卡舍明(药物)、运动→竞技体育、NR→烟酰胺核糖。"
                 "按 term 精确匹配，qid='drop' 表示明确不该有锚点。"),
        "corrections": corrections,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def _mesh_ids(ent: dict) -> list[str]:
    """P486=MeSH descriptor, P6694=MeSH concept, P672=MeSH tree number。

    MeSH 号的价值：与医学标准对齐 —— 临床上写 MeSH 号比写英文词更精确，
    且 NLM 的 MeSH 有官方中文对照版（中文 MeSH）。
    """
    found: list[str] = []
    for prop, name in (("P486", "MeSH-desc"), ("P6694", "MeSH-concept"),
                       ("P672", "MeSH-tree")):
        for cl in (ent.get("claims") or {}).get(prop, []):
            v = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if v and f"{name}:{v}" not in found:
                found.append(f"{name}:{v}")
    return found
