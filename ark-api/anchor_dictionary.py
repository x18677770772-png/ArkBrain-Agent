"""锚点词典 —— 把 Wikidata 锚点表接进跨语言证据转换器的查询解析层。

## 这个文件解决最后一公里

之前 `cross_lingual_evidence.merge_and_rank()` 需要调用方**手工传入
ConceptAnchor 列表**（demo 里手写 7 个）。真实使用场景是：

    医生输入：「肌少症的运动干预」

需要自动把它拆成概念 → 查锚点 → 得到中英双语的检索词 → 双库检索。

本文件把这条链打通：

    resolve_query("肌少症的运动干预")
        → 分词/概念识别 → 查锚点表 → [ConceptAnchor(肌少症), ConceptAnchor(运动)]
        → 各自带中英检索词

## 分词策略（不做 NLP，靠锚点表最长匹配）

不引入 jieba 之类的分词器，因为：
  ① 医学概念是**术语**，通用分词器会把「肌少症」切成「肌少/症」
  ② 锚点表本身就是词典，最长匹配比通用分词更准
  ③ 少一个依赖，少一处不确定性

做法：对输入串逐位置尝试**最长匹配**已知锚点名（含别名），
命中即切出，未命中的片段丢弃（它是修饰语，不是检索概念）。

## 与旧路径的区别

旧路径（`demo_converter.py`）：手写 anchor dict。
新路径（本文件）：从 `concept_anchors.json` 自动加载 53+ 条，
带修正表、带别名、带 MeSH 号。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ANCHOR_FILE = Path("concept_anchors.json")
CORRECTIONS_FILE = Path("concept_anchor_corrections.json")

#: 检索词最大长度 —— 超过即丢弃。
#:
#: ⚠️ 实测 Wikidata 别名里混着 IUPAC 化学全名，长度达 178 字符：
#:   "2-[(2E,6E,10E,14E,18E,22E,26E,30E,34E)-3,7,11,15,19,23,27,31,35,39-"
#:   "Decamethyl-2,..." （辅酶Q10 的一条别名）
#: 它们有两个害处：①最长匹配循环每个位置都要试 178 个长度，慢
#: ②医学查询里绝不会出现完整 IUPAC 名，纯属噪声。
#: 30 足够覆盖最长的中文医学概念（「衰老相关分泌表型」9 字、
#: 「胰岛素样生长因子-1」10 字、「nicotinamide adenine dinucleotide」32 字符取不全）。
MAX_TERM_LEN = 32


class AnchorDictionary:
    """锚点词典：中文/英文词 → ConceptAnchor，支持最长匹配切词。"""

    def __init__(self, anchor_file: str | Path = ANCHOR_FILE):
        self.by_name: dict[str, Any] = {}       # 锚点名 → ConceptAnchor
        self.by_term: dict[str, str] = {}       # 任意检索词/别名 → 锚点名
        self.max_term_len = 0
        self._load(Path(anchor_file))

    def _load(self, path: Path) -> None:
        if not path.exists():
            raise SystemExit(f"锚点表不存在: {path}，先跑 build_concept_anchors.py")
        data = json.loads(path.read_text(encoding="utf-8"))
        anchors = data.get("anchors") or {}

        # 引入 cross_lingual_evidence 的 ConceptAnchor（避免重复定义结构）
        import cross_lingual_evidence as cle

        for name, rec in anchors.items():
            concept = cle.ConceptAnchor(
                concept_id=rec.get("qid") or "",
                label_zh=rec.get("label_zh") or "",
                label_en=rec.get("label_en") or "",
                aliases_zh=list(rec.get("aliases_zh") or []),
                aliases_en=list(rec.get("aliases_en") or []),
                source="wikidata",
                mesh_id=",".join(rec.get("mesh_ids") or []),
            )
            self.by_name[name] = concept
            # 建反查表：所有检索词（名称本身 + 中英标签 + 别名）都指向该锚点
            for t in [name, concept.label_zh, concept.label_en,
                      *concept.aliases_zh, *concept.aliases_en]:
                if not t:
                    continue
                key = t.strip().lower()
                if len(key) > MAX_TERM_LEN:
                    continue      # IUPAC 化学全名等噪声，见 MAX_TERM_LEN 注释
                # 先到先得：后加入的不覆盖已有条目（避免宽泛词抢注）
                if key and key not in self.by_term:
                    self.by_term[key] = name
                self.max_term_len = max(self.max_term_len, len(key))

        # 修正表：把 drop 的锚点摘掉，把改锚的补上
        if CORRECTIONS_FILE.exists():
            try:
                corr = json.loads(CORRECTIONS_FILE.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                corr = {}
            for term, fix in (corr.get("corrections") or {}).items():
                qid = (fix.get("qid") or "").strip()
                if qid.lower() == "drop":
                    self._drop(term)
                elif qid and term in anchors:
                    concept = self.by_name.get(term)
                    if concept:
                        # ⚠️ 先把旧别名清出反查表，再改 qid ——
                        # 实测「运动」原锚到 Q349 时收录了 體育/体育运动 等别名，
                        # 改指 Q219067 后这些旧别名仍指向该条目，
                        # 导致查「运动」拿到的还是 sport 的语义。
                        for a in (concept.aliases_zh + concept.aliases_en
                                  + [concept.label_zh, concept.label_en]):
                            if a:
                                self.by_term.pop(a.strip().lower(), None)
                        concept.concept_id = qid
                        concept.aliases_zh = list(fix.get("aliases_zh") or [])
                        concept.aliases_en = list(fix.get("aliases_en") or [])
                        # 标签也要换 —— 只改 qid 不改标签，证据链里仍显示旧语义
                        # （实测「运动」改指 Q219067 后仍显示 zh=体育/en=sport，
                        #   因为 label 没跟着换，展示与检索实际不一致）
                        if concept.aliases_zh:
                            concept.label_zh = concept.aliases_zh[0]
                        if concept.aliases_en:
                            concept.label_en = concept.aliases_en[0]
                        for t in [term, concept.label_zh, concept.label_en,
                                  *concept.aliases_zh, *concept.aliases_en]:
                            if t:
                                key = t.strip().lower()
                                if len(key) <= MAX_TERM_LEN:
                                    self.by_term[key] = term

    def _drop(self, term: str) -> None:
        """移除一个锚点及其全部反查条目（如 NR 歧义过大被 drop）。"""
        name = self.by_term.pop(term.strip().lower(), None)
        if not name:
            name = term if term in self.by_name else None
        if not name:
            return
        concept = self.by_name.pop(name, None)
        if not concept:
            return
        for t in [name, concept.label_zh, concept.label_en,
                  *concept.aliases_zh, *concept.aliases_en]:
            if t:
                self.by_term.pop(t.strip().lower(), None)

    # -------------------------------------------------- 切词
    def resolve(self, text: str) -> list[tuple[str, Any]]:
        """把一句话切成 (命中词, anchor) —— 最长匹配优先。

        返回按出现顺序排列的去重锚点列表。

        ⚠️ 最长匹配是必须的：「肌少症」和「肌肉」都可能是锚点词，
        短匹配会先切出「肌肉」，剩下的「减少症」就丢了。
        """
        text = (text or "").strip()
        if not text:
            return []

        lower = text.lower()
        found: list[tuple[int, str, str]] = []   # (位置, 命中词, 锚点名)
        i = 0
        n = len(lower)
        while i < n:
            hit = None
            # 从当前点尝试最长匹配
            for length in range(min(self.max_term_len, n - i), 0, -1):
                cand = lower[i:i + length]
                if cand in self.by_term:
                    hit = (i, cand, self.by_term[cand])
                    break
            if hit:
                found.append(hit)
                i += len(hit[1])
            else:
                i += 1            # 未命中，跳过一字（它是修饰语）

        # 去重（同一锚点只留第一次出现）
        out: list[tuple[str, Any]] = []
        seen: set[str] = set()
        for _, matched, name in found:
            if name in seen:
                continue
            seen.add(name)
            out.append((matched, self.by_name[name]))
        return out

    def resolve_concepts(self, text: str) -> list[Any]:
        """直接返回 ConceptAnchor 列表（喂给 merge_and_rank）。"""
        return [a for _, a in self.resolve(text)]

    # -------------------------------------------------- 诊断
    def stats(self) -> dict:
        return {"anchors": len(self.by_name),
                "term_keys": len(self.by_term),
                "max_term_len": self.max_term_len}
