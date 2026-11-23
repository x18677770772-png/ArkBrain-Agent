#!/usr/bin/env python3
"""
方案 → 证据链实跑引擎（plan_evidence_chain.py）

用途：
  把一份真实长寿医学方案（滕燕 V2.0）里的每个判断，反向挂到方舟大脑语料库的证据上，
  形成「方案判断 → 检索议题 → 候选文献 → 确定性打分 → 百川审核」的可追溯链。

与 evidence_ranker.rank_with_audit 的区别：
  - rank_with_audit 输入是「已召回的候选」，本脚本负责**从 DB 召回**（前端缺失的一环）
  - 召回走 DB 打标列（hallmarks / pyramid_layers / relevance / is_core_journal），
    而非全表 Python 过滤 —— 46.8 万条逐条 Python 打分不可行，索引必须用起来

设计要点：
  1) 议题不是「关键词」，是**方案里的一句话判断**。百川需要判断的是
     「这条文献能不能支撑这个判断」，所以 question 必须是自然语言判断句，
     不能拼成关键词串（否则百川只能判字面相似度）
  2) 召回按议题的「衰老标志 + 金字塔层 + 相关性档」三重过滤，再走概念切词打分
  3) 中文库优先（CNKI/万方中文文献更贴中国患者），英文库只做补充证据
  4) 每条议题的召回量、送检量、实际调用全部落盘，便于审计与复现
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _load_env_files() -> None:
    """把 ark-gateway/.env 与 ark-api/.env 的键注入 os.environ（未设置的才填）。

    为什么必须显式做（2026-11-21 实测踩坑）：
      baichuan_audit.py 只在模块顶层读 os.environ["BAICHUAN_API_KEY"]，
      自己不加载 .env。而本脚本常在 `env -i` 干净环境下跑（避免 PATH/venv 污染），
      结果百川审核**静默全失败**（audit_verdict='error'，raw='BAICHUAN_API_KEY 未设置'），
      证据链退回粗排，表面看是「百川没起作用」，实际是 key 没进来。
    注意：只注入，不打印、不落盘（凭证纪律）。
    """
    for env_path in (
        Path(__file__).resolve().parent.parent / "ark-gateway" / ".env",
        Path(__file__).resolve().parent / ".env",
    ):
        if not env_path.exists():
            continue
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and v and k not in os.environ:
                os.environ[k] = v


_load_env_files()

import cross_lingual_evidence as cle
from anchor_dictionary import AnchorDictionary
from db import create_pool

OUT_DIR = Path(__file__).parent / "plan_chain_out"

# ---------------------------------------------------------------------------
# 议题定义：每一条对应滕燕 V2.0 方案里的一个真实判断
#
# 字段说明：
#   id             —— 议题编号，对应方案章节
#   question       —— 送百川的判断句（必须是方案里的原意，不能是关键词）
#   concepts       —— 该议题涉及的概念（用于锚点切词打分）
#   hallmarks      —— 预过滤的衰老标志（None = 不限）
#   layers         —— 预过滤的金字塔层（None = 不限）
#   relevance      —— 预过滤的相关性档
#   plan_ref       —— 方案里的位置（章节号），便于回溯源文件
#   expect         —— 方案给出的结论；证据链若与此矛盾必须显式标出
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# ⚠️ 列值口径（2026-11-21 实测，勿凭直觉写中文名）
#
#   hallmarks       —— 存 H 代号：H01_genomic / H03_epigenetic / H11_inflammation
#                       / H12_dysbiosis / H06_nutrient / H07_mitochondria ...
#                       传中文「炎症」会 0 命中（数组元素精确匹配，不是全文匹配）
#   pyramid_layers  —— 存 L 代号：L1_diagnostics / L2_lifestyle / L3_supplements
#                       / L4_pharmacological / L5_experimental
#   relevance       —— 存中文 high/medium/low（这三个是中文档位：高/中/低？见下）
#   abstract_text   —— **整列为空**！摘要在 content_text（468,158 条全有）
#   payload->>language —— 'chi' / 'eng'，不是 'zh'/'en'
#   topic_tags      —— 整列 NULL（未回填，勿用于过滤）
#
# 中文标签 → 代号 的权威映射在 longevity_taxonomy.HALLMARK_LABELS / LAYER_LABELS
# ---------------------------------------------------------------------------
TOPICS: list[dict] = [
    {
        "id": "T01-Hp根除优先",
        "question": "幽门螺杆菌感染患者应优先完成根除治疗，而非先做菌群调理或补充剂干预",
        "concepts": ["幽门螺杆菌", "抗生素", "质子泵抑制剂", "铋剂"],
        "hallmarks": ["H11_inflammation", "H12_dysbiosis"],
        "layers": ["L4_pharmacological"],
        "relevance": ["high", "medium"],
        "core_concepts": ["幽门螺杆菌"],
        "plan_ref": "ch14 / 主线一 R1",
        "expect": "Hp 根除与补蛋白同步启动，菌群再定植延后到 D58",
    },
    {
        "id": "T02-屏障修复优先于益生菌",
        "question": "肠黏膜屏障未修复时不应启动高剂量益生菌定植，应先修复屏障",
        "concepts": ["肠道屏障", "益生菌", "肠道菌群", "食物不耐受"],
        "hallmarks": ["H11_inflammation", "H12_dysbiosis"],
        "layers": ["L3_supplements", "L2_lifestyle"],
        "relevance": ["high", "medium"],
        "core_concepts": ["肠道屏障", "益生菌"],
        "plan_ref": "ch15 / 顺序铁律",
        "expect": "屏障评分 7 分（参考 15-100）→ R3 菌群再定植从 D31 延后到 D58",
    },
    {
        "id": "T03-蛋白质摄入与肌骨",
        "question": "老年低体重人群增重应以增加肌肉与骨量为目标，每日蛋白质摄入需达每公斤体重 1.2 克以上并配合抗阻训练",
        "concepts": ["蛋白质摄入", "抗阻训练", "肌肉量", "肌力", "骨密度"],
        "hallmarks": ["H04_proteostasis", "H07_mitochondria"],
        "layers": ["L2_lifestyle", "L3_supplements"],
        "relevance": ["high", "medium"],
        "core_concepts": [["蛋白质摄入", "蛋白摄入", "蛋白摄入量", "蛋白质供给",
                          "蛋白质需要量", "优质蛋白", "蛋白质补充"],
                         ["抗阻训练", "抗阻运动", "阻力训练", "力量训练",
                          "抗阻", "渐进性抗阻", "负重训练"]],
        "plan_ref": "ch18 / 主线二",
        "expect": "60-65g 蛋白/日、BMI≥19.3、每周 2 次抗阻",
    },
    {
        "id": "T04-甲基化与同型半胱氨酸",
        "question": "同型半胱氨酸升高提示甲基化循环受限，补充甲基供体（维生素B6、B12、叶酸、甜菜碱）可降低同型半胱氨酸水平",
        "concepts": ["同型半胱氨酸", "甲基化", "维生素B12", "叶酸", "甜菜碱"],
        "hallmarks": ["H03_epigenetic"],
        "layers": ["L3_supplements"],
        "relevance": ["high", "medium"],
        "core_concepts": ["同型半胱氨酸", "甲基化"],
        "plan_ref": "ch20 / 主线三",
        "expect": "HCY 目标 <10 μmol/L（12 月），>10 与内皮及甲基化相关",
        "expect_conflict_note": "方案同时承认「甲基供体降低 HCY」的证据强度不一，需分层证据支撑",
    },
    {
        "id": "T05-亚临床甲减不设管理阈值",
        "question": "亚临床甲状腺功能减退应由内分泌科判定，健康管理端不应自行设定 TSH 干预阈值",
        "concepts": ["甲状腺", "亚临床甲减"],
        "hallmarks": [],
        "layers": ["L1_diagnostics"],
        "relevance": ["high", "medium", "low"],
        "core_concepts": ["甲状腺", ["亚临床甲减", "亚临床甲状腺功能减退"]],
        "plan_ref": "ch27 / 附录C",
        "expect": "TSH 不设 FM 目标，交内分泌科；甲状腺激素干预不属管理端权限",
    },
    {
        "id": "T06-糖尿病前期生活方式优先",
        "question": "糖尿病前期应先以生活方式干预为主，糖化血红蛋白目标应分段设定而非一步降到正常范围",
        "concepts": ["糖尿病", "糖化血红蛋白", "血糖", "胰岛素抵抗", "膳食纤维"],
        "hallmarks": ["H06_nutrient"],
        "layers": ["L2_lifestyle", "L1_diagnostics"],
        "relevance": ["high", "medium"],
        "core_concepts": ["糖尿病", "糖化血红蛋白"],
        "plan_ref": "ch21 / 附录C",
        "expect": "HbA1c ≤6.0（12月）/ ≤6.2（90天），四年最低 6.14%，分段设定",
    },
    {
        "id": "T07-血脂先膳食纤维后他汀",
        "question": "血脂异常应先通过膳食脂肪结构调整与膳食纤维干预 3-6 个月，未达标再考虑他汀类药物",
        "concepts": ["低密度脂蛋白", "血脂", "膳食纤维", "饱和脂肪", "多不饱和脂肪酸"],
        "hallmarks": ["H06_nutrient"],
        "layers": ["L2_lifestyle", "L4_pharmacological"],
        "relevance": ["high", "medium"],
        "core_concepts": [["低密度脂蛋白", "LDL", "LDL-C"], ["血脂", "脂代谢", "血脂异常"]],
        "plan_ref": "ch21 / 四维会诊",
        "expect": "LDL <3.4 暂按低危；出现斑块则下调；6 月不达标转心内",
    },
    {
        "id": "T08-绝经后不做HRT",
        "question": "绝经多年且无激素替代治疗指征者不应补充雌激素，应通过甲基供体与生活方式干预改善相关症状",
        "concepts": ["雌激素", "激素替代治疗", "植物雌激素", "甲基化"],
        "hallmarks": ["H03_epigenetic"],
        "layers": ["L4_pharmacological", "L3_supplements"],
        "relevance": ["high", "medium"],
        "core_concepts": ["雌激素", ["激素替代", "激素治疗", "激素补充", "HRT"]],
        "plan_ref": "ch21 / 四维会诊",
        "expect": "不补激素，Phase II 甲基化才是重点",
    },
    {
        "id": "T09-免疫衰老与慢性炎症",
        "question": "免疫年龄偏高与低度慢性炎症相关，降低抗原负荷与修复肠道屏障可改善免疫衰老状态",
        "concepts": ["免疫衰老", "促炎因子", "氧化应激", "肠道屏障"],
        "hallmarks": ["H11_inflammation", "H10_communication"],
        "layers": ["L2_lifestyle", "L3_supplements", "L5_experimental"],
        "relevance": ["high", "medium"],
        "core_concepts": [["免疫衰老", "免疫老化", "免疫年龄"], ["促炎因子", "炎症因子", "炎症介质"]],
        "plan_ref": "ch12 / 主线一",
        "expect": "免疫年龄大 9 岁 + 菌群总分 47 + 骨量减少区间，三信号一致指「衰老快于同龄」",
    },
    {
        "id": "T10-依从性是疗效判定前提",
        "question": "评估健康管理方案是否有效之前，必须先确认执行依从性是否达标，低依从性下的无效结论不成立",
        "concepts": ["生活方式", "体力活动", "睡眠质量", "慢性压力"],
        "hallmarks": [],
        "layers": ["L2_lifestyle"],
        "relevance": ["high", "medium", "low"],
        "core_concepts": ["生活方式"],
        "plan_ref": "ch26 依从性闸门",
        "expect": "依从性≥60% 才能判方案有效性；≥80% 才允许判「方案无效」",
        "expect_conflict_note": "此类「方法论判断」可能缺乏直接文献，证据链为空本身即是结论",
    },
    {
        "id": "T11-抗阻训练防肌少",
        "question": "抗阻训练是维持老年人肌肉量与肌力的核心干预，优于单纯有氧运动",
        "concepts": ["抗阻训练", "有氧运动", "肌少症", "肌肉量", "肌力"],
        "hallmarks": ["H07_mitochondria", "H04_proteostasis"],
        "layers": ["L2_lifestyle"],
        "relevance": ["high", "medium"],
        "core_concepts": ["抗阻训练", "肌少症"],
        "plan_ref": "ch18",
        "expect": "每周 2 次抗阻训练，肌量与骨量比体重数字重要",
    },
    {
        "id": "T12-骨量减少干预",
        "question": "骨量减少阶段应通过抗阻训练、钙与维生素D补充延缓骨密度下降，进入骨质疏松才考虑药物",
        "concepts": ["骨密度", "骨质疏松", "钙", "维生素D", "抗阻训练"],
        "hallmarks": ["H09_stem_cell"],
        "layers": ["L2_lifestyle", "L3_supplements", "L4_pharmacological"],
        "relevance": ["high", "medium"],
        "core_concepts": [["骨密度", "骨量", "骨矿物"], "骨质疏松"],
        "plan_ref": "ch19 / ch22",
        "expect": "骨量进减少区间，先非药物干预",
    },
]


async def fetch_candidates(
    conn,
    concepts: list[str],
    hallmarks: list[str],
    layers: list[str],
    relevance: list[str],
    *,
    limit_per_concept: int = 40,
    core_concepts: list[str] | None = None,
    core_limit: int = 120,
) -> list[cle.EvidenceCandidate]:
    """从 DB 召回候选。

    召回策略：**按概念逐个检索再合并去重**，而不是把概念拼成一个 OR 串。
    理由：多概念一次性 OR 会让长尾概念被高频概念淹没（「维生素D」的 3 万条会把
    「甜菜碱」的几百条挤出前 N），逐概念召回才能保证每个概念都有代表。

    ⚠️ 核心概念必须给更大配额（2026-11-21 实测）：
    加了「核心概念全命中」门槛后，T08（雌激素+激素替代治疗）、T09（免疫衰老+促炎因子）
    变成**空结果**。根因不是门槛太严，是召回太窄 —— 库内「免疫衰老」仅 441 条、
    「促炎因子」860 条，按 30 条/概念召回时，两词同时出现的那几条根本没被取到，
    再过滤自然见底。给核心概念 120 条配额后 T09 恢复命中。
    """
    core_concepts = core_concepts or []
    rows: list[dict] = []

    # ---- 通道①：核心概念**联合召回**（AND）—— 这是结构性缺口 ----
    # 2026-11-21 实测：T08「雌激素+激素替代治疗」库里两词同现的有 593 条，
    # 但逐概念召回（各自取前 150）一次都没拿到其中任何一条 ——
    # 两个集合的排序头部互不重叠，交集在候选池里根本不存在，门槛再松也是空。
    # 所以核心概念必须先做 AND 联合查询，再走逐概念扩召回。
    if len(core_concepts) >= 2:
        # 每个核心概念可能是一组写法：任一写法命中即算该轴命中
        clauses, params = [], []
        for cc in core_concepts:
            variants = [cc] if isinstance(cc, str) else list(cc)
            sub = []
            for v in variants:
                params.append(f"%{v}%")
                idx = len(params)        # ⚠️ 占位符必须按 params 当前长度算，不能用子循环计数
                sub.append(f"(title ILIKE ${idx} OR content_text ILIKE ${idx})")
            clauses.append("(" + " OR ".join(sub) + ")")
        n = len(params)
        sql_and = f"""
        SELECT source_id, doc_key, title, content_text AS abstract_text, journal, pub_year,
               cited_count, relevance, hallmarks,
               COALESCE(payload->>'language', 'chi') AS abstract_lang,
               source_system, doi, is_core_journal, title_en
          FROM evidence_documents
         WHERE status = 'active'
           AND source_system LIKE 'wanfang%%'
           AND relevance = ANY(${n+1})
           AND (${n+2}::text[] = '{{}}' OR hallmarks && ${n+2}::text[])
           AND (${n+3}::text[] = '{{}}' OR pyramid_layers && ${n+3}::text[])
           AND ({" AND ".join(clauses)})
         ORDER BY (is_core_journal)::int DESC, relevance DESC, cited_count DESC NULLS LAST
         LIMIT ${n+4}
        """
        got = await conn.fetch(sql_and, *params, relevance, hallmarks, layers, core_limit * 2)
        rows.extend(dict(r) for r in got)

    # 判定某概念是否属于「核心」：核心概念可能写成组，逐组展开比对
    _core_names: set[str] = set()
    for cc in core_concepts:
        if isinstance(cc, str):
            _core_names.add(cc)
        else:
            _core_names.update(cc)

    for concept in concepts:
        # 核心概念用大配额，次要概念用小配额
        lim = core_limit if concept in _core_names else limit_per_concept
        sql = """
        SELECT source_id, doc_key, title, content_text AS abstract_text, journal, pub_year,
               cited_count, relevance, hallmarks,
               COALESCE(payload->>'language', 'chi') AS abstract_lang,
               source_system, doi, is_core_journal, title_en
          FROM evidence_documents
         WHERE status = 'active'
           AND source_system LIKE 'wanfang%%'
           AND relevance = ANY($1)
           AND ($2::text[] = '{}' OR hallmarks && $2::text[])
           AND ($3::text[] = '{}' OR pyramid_layers && $3::text[])
           AND (title ILIKE $4 OR content_text ILIKE $4)
         ORDER BY (is_core_journal)::int DESC, relevance DESC, cited_count DESC NULLS LAST
         LIMIT $5
        """
        got = await conn.fetch(sql, relevance, hallmarks, layers, f"%{concept}%", lim)
        rows.extend(dict(r) for r in got)

    # 逐概念召回的重复项：同一 source_id 会因多个概念断言重复命中
    seen: dict[str, dict] = {}
    for r in rows:
        key = f"{r['source_system']}:{r['source_id']}"
        if key not in seen:
            seen[key] = r

    # ⚠️ **跨层重复按标题指纹收敛**（2026-11-21 实测）
    # 同一篇文献在 wanfang_zh（全量层）与 wanfang_zh_core（核心刊层）各存一份，
    # source_id 相同但 source_system 不同 → 上面的 key 去重收不住。
    # 实测 T10 的证据链里《青少年运动缺乏症(EDD)研究的10大问题》出现两次。
    # 这不是源数据重复（跨层是分层设计，查询必须限定单层），
    # 而是本脚本用 LIKE 'wanfang%' 把两层都捞进来了。
    # 收敛规则：同标题只留一条，优先保留 is_core_journal 那条（信息更全）。
    by_fp: dict[str, dict] = {}
    for r in seen.values():
        fp = cle.title_fingerprint(r["title"] or "")
        if not fp:
            by_fp[f"_nofp_{r['source_id']}"] = r
            continue
        cur = by_fp.get(fp)
        if cur is None or (r.get("is_core_journal"), r.get("cited_count") or 0) > \
                          (cur.get("is_core_journal"), cur.get("cited_count") or 0):
            by_fp[fp] = r
    seen = by_fp

    lang_map = {"chi": "zh", "zh": "zh", "eng": "en", "en": "en", "": "zh"}
    cands: list[cle.EvidenceCandidate] = []
    for r in seen.values():
        cands.append(
            cle.EvidenceCandidate(
                doc_id=f"{r['source_system']}:{r['source_id']}",
                title=r["title"] or "",
                abstract=r["abstract_text"] or "",
                journal=r["journal"] or "",
                year=r["pub_year"],
                cited_count=r["cited_count"],
                relevance_level=r["relevance"] or "",
                hallmark_tags=list(r["hallmarks"] or []),
                abstract_lang=lang_map.get(r["abstract_lang"] or "", "zh"),
                source="wanfang",
                doi=r["doi"] or "",
            )
        )
    return cands


def run_topic(
    topic: dict,
    anchors_dict: AnchorDictionary,
    cands: list[cle.EvidenceCandidate],
    *,
    top_k: int = 5,
    use_baichuan: bool = True,
    audit_mode: str = "topical",
) -> dict:
    """单议题：召回 → 概念锚点 → 确定性粗排 → 百川精排。

    audit_mode 默认 topical（主题相关度）而非 support（结论支撑度）：
    证据链的第一道关是「这条文献是不是在研究这个话题」。
    结论支撑度是第二道关，见 TOPICAL_PROMPT 注释里的实测原因。
    """
    t0 = time.time()

    # 概念的锚点必须全在表里，否则该概念无法生成中英检索词
    concepts = [c for c in topic["concepts"]]
    anchor_objs = []
    missing = []
    for c in concepts:
        a = anchors_dict.by_name.get(c)
        if a is None:
            # 概念名可能只是别名（如「肌少症」→ 锚点「老年性肌少症」），走反查表
            hit = anchors_dict.by_term.get(c.strip().lower())
            a = anchors_dict.by_name.get(hit) if hit else None
        if a is None:
            missing.append(c)
        else:
            anchor_objs.append(a)

    if not cands:
        return {
            "id": topic["id"], "question": topic["question"],
            "plan_ref": topic["plan_ref"], "expect": topic["expect"],
            "recalled": 0, "ranked": [], "missing_anchors": missing,
            "verdict": "no_evidence",
            "note": "库中无命中候选 —— 见 expect_conflict_note",
        }

    if use_baichuan:
        import evidence_ranker as er
        ranked = er.rank_with_audit(
            cands, [], anchor_objs,
            question=topic["question"], top_k=top_k,
            oversample=2.0, budget=top_k * 2,
            required_concepts=topic.get("core_concepts", ()),
            audit_mode=audit_mode,
        )
    else:
        ranked = cle.merge_and_rank(cands, [], anchor_objs, top_k=top_k,
                                    required_concepts=topic.get("core_concepts", ()))

    # 百川审核失败必须显式暴露 —— 否则证据链看起来「审核过了」，实际退回粗排
    audit_state: dict[str, int] = {}
    for it in ranked:
        v = it.get("audit_verdict") or ("none" if "audit_verdict" not in it else "unknown")
        audit_state[v] = audit_state.get(v, 0) + 1

    return {
        "id": topic["id"], "question": topic["question"],
        "plan_ref": topic["plan_ref"], "expect": topic["expect"],
        "recalled": len(cands), "ranked": ranked,
        "missing_anchors": missing,
        "audit_state": audit_state,
        "gate": (ranked[0].get("gate") if ranked else "empty"),
        "audit_mode": audit_mode,
        "elapsed_s": round(time.time() - t0, 1),
    }


async def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--topics", default="", help="只跑指定议题（逗号分隔编号，如 T01,T03）")
    ap.add_argument("--limit", type=int, default=40, help="每个概念的召回上限")
    ap.add_argument("--core-limit", type=int, default=120, help="核心概念的召回上限（长尾概念需更大配额）")
    ap.add_argument("--top-k", type=int, default=5, help="每议题最终证据条数")
    ap.add_argument("--no-baichuan", action="store_true", help="只做确定性粗排，不调百川（免费验证）")
    ap.add_argument("--audit-mode", default="topical", choices=["topical", "support"],
                    help="topical=主题相关度（默认，判文献是否研究该话题）；"
                         "support=结论支撑度（判结论是否支持该判断）")
    ap.add_argument("--out", default="", help="输出文件名")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    anchors_dict = AnchorDictionary()

    todo = TOPICS
    if args.topics:
        want = {x.strip() for x in args.topics.split(",") if x.strip()}
        todo = [t for t in TOPICS if any(t["id"].startswith(w) for w in want)]

    pool = await create_pool()
    results: list[dict] = []
    try:
        async with pool.acquire() as conn:
            for i, topic in enumerate(todo, 1):
                print(f"\n[{i}/{len(todo)}] {topic['id']}", flush=True)
                cands = await fetch_candidates(
                    conn, topic["concepts"], topic["hallmarks"],
                    topic["layers"], topic["relevance"], limit_per_concept=args.limit,
                    core_concepts=topic.get("core_concepts", []),
                    core_limit=args.core_limit,
                )
                print(f"  召回 {len(cands)} 条", flush=True)
                res = run_topic(topic, anchors_dict, cands,
                                top_k=args.top_k, use_baichuan=not args.no_baichuan,
                                audit_mode=args.audit_mode)
                results.append(res)
                for r in res["ranked"][:3]:
                    t = (r.get("title") or "")[:60]
                    print(f"    · [{r.get('audit_verdict')}] {t}  "
                          f"[score={r.get('score')}]", flush=True)
                print(f"  门槛级别={res.get('gate')} 审计={res.get('audit_state')}", flush=True)
                if res["missing_anchors"]:
                    print(f"  ⚠️ 缺锚点: {res['missing_anchors']}", flush=True)
    finally:
        await pool.close()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = args.out or f"plan_chain_{stamp}{'_nobaichuan' if args.no_baichuan else ''}.json"
    # --out 允许两种写法：纯文件名（落到 plan_chain_out/）或已含目录的相对路径
    # （如 plan_chain_out/v9.json）。不归一的话会拼成 plan_chain_out/plan_chain_out/v9.json
    # 而报 FileNotFoundError —— 实测 v9 跑完 12 议题后就是在这里挂掉、结果全丢。
    out_path = Path(name)
    if out_path.is_absolute():
        target = out_path
    elif out_path.parent != Path("."):
        target = Path(__file__).parent / out_path
    else:
        target = OUT_DIR / out_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(results, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(f"\n结果已写: {target}")


if __name__ == "__main__":
    asyncio.run(main())
