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

SPEC_DIR = Path(__file__).parent / "specs"


def load_spec(path: Path) -> dict:
    """读取方案规格 YAML，做成引擎能吃的结构。

    为什么规格要外置成 YAML（2026-11-23 重构）：
      原来 12 个议题硬编码在 TOPICS 常量里，换一份方案就得改代码。
      外置后：新方案 = 新 YAML，代码零改动；旧方案可复现（spec_id 进结果文件）。

    规格校验（宁可启动失败，也不要跑到一半才发现）：
      · claim 必须是自然语言判断句，不能是关键词串（否则 direction 模式判不了方向）
      · plan_action 非空（direction 判「反驳」需要知道方案具体做什么）
      · severity 必须是 high/medium/low
    """
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"规格文件结构不对（应为 mapping）：{path}")

    claims = raw.get("claims") or []
    if not claims:
        raise ValueError(f"规格文件没有 claims：{path}")

    problems: list[str] = []
    ids: set[str] = set()
    for c in claims:
        cid = c.get("id")
        if not cid:
            problems.append("有 claim 缺 id")
            continue
        if cid in ids:
            problems.append(f"{cid}: id 重复")
        ids.add(cid)

        q = (c.get("claim") or "").strip()
        if len(q) < 12:
            problems.append(f"{cid}: claim 太短（{len(q)} 字），应为完整判断句")
        if not c.get("plan_action"):
            problems.append(f"{cid}: 缺 plan_action（direction 模式无法判反驳）")
        if not c.get("concepts"):
            problems.append(f"{cid}: 缺 concepts，无法召回")
        if c.get("severity") not in ("high", "medium", "low"):
            problems.append(f"{cid}: severity 必须是 high/medium/low，收到 {c.get('severity')!r}")

    if problems:
        raise SystemExit("规格校验未通过：\n  " + "\n  ".join(problems))

    for c in claims:  # 字段归一，引擎其余部分不必处处 get
        c.setdefault("core_concepts", [])
        c.setdefault("hallmarks", [])
        c.setdefault("layers", [])
        c.setdefault("relevance", ["high", "medium"])
        c.setdefault("severity", "medium")
        # 意图轴：干预方式词，只加分不做门槛（见 merge_and_rank 文档）。
        # 空列表是合法值 —— 没写就表示「这个议题不区分干预方式」。
        c.setdefault("intent_terms", [])
    # 规格用 claim / plan_action，引擎沿用 question / expect；
    # 这里映射一次，避免引擎里出现两套字段名。
    for c in claims:
        c["question"] = c.get("claim", "")
        # expect = 方案给出的结论/做法；规格里叫 plan_action（禁忌项叫 rationale）
        c["expect"] = c.get("expect") or c.get("plan_action") or c.get("rationale") or ""
        c.setdefault("plan_ref", "未标注")

    for c in raw.get("contraindications") or []:
        c.setdefault("core_concepts", [])
        c.setdefault("hallmarks", [])
        c.setdefault("layers", [])
        c.setdefault("relevance", ["high", "medium"])
        c.setdefault("intent_terms", [])

    return {
        "meta": raw.get("meta") or {},
        "claims": claims,
        "contraindications": raw.get("contraindications") or [],
        "unrecoverable": raw.get("unrecoverable") or [],
        "path": str(path),
    }


def load_spec_or_topics(spec_path: str | None) -> dict:
    """有 --spec 走规格；没有就回落到内置 TOPICS（保持旧行为可复现）。"""
    if spec_path:
        p = Path(spec_path) if Path(spec_path).is_absolute() else Path(__file__).parent / spec_path
        return load_spec(p)
    return {"meta": {"spec_id": "builtin-tengyan-v2", "title": "内置 12 议题（旧版）"},
            "claims": TOPICS, "contraindications": [], "unrecoverable": [],
            "path": "(builtin)"}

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
           AND (${n+2}::text[] = '{{}}' OR hallmarks && ${n+2}::text[]
                OR coalesce(cardinality(hallmarks), 0) = 0)
           AND (${n+3}::text[] = '{{}}' OR pyramid_layers && ${n+3}::text[]
                OR coalesce(cardinality(pyramid_layers), 0) = 0)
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
           AND ($2::text[] = '{}' OR hallmarks && $2::text[]
                OR coalesce(cardinality(hallmarks), 0) = 0)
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
            intent_terms=topic.get("intent_terms", ()),
            audit_mode=audit_mode,
            plan_action=topic.get("plan_action", ""),
        )
    else:
        ranked = cle.merge_and_rank(cands, [], anchor_objs, top_k=top_k,
                                    required_concepts=topic.get("core_concepts", ()),
                                    intent_terms=topic.get("intent_terms", ()))

    # 百川审核失败必须显式暴露 —— 否则证据链看起来「审核过了」，实际退回粗排
    audit_state: dict[str, int] = {}
    for it in ranked:
        v = it.get("audit_verdict") or ("none" if "audit_verdict" not in it else "unknown")
        audit_state[v] = audit_state.get(v, 0) + 1

    # 方案结论 × 证据方向 的一致性判定（direction 模式才有意义）
    consistency = _judge_consistency(topic, ranked, audit_mode)

    return {
        "id": topic["id"], "question": topic["question"],
        "plan_ref": topic["plan_ref"], "expect": topic["expect"],
        "plan_action": topic.get("plan_action", ""),
        "recalled": len(cands), "ranked": ranked,
        "missing_anchors": missing,
        "audit_state": audit_state,
        "gate": (ranked[0].get("gate") if ranked else "empty"),
        "audit_mode": audit_mode,
        "consistency": consistency,
        "elapsed_s": round(time.time() - t0, 1),
    }


#: 一致性判定口径 —— 这是「核验」与「检索」的分界线
#:
#: 一条议题的结论由三件事共同决定，缺一个都不算核验过：
#:   ① 有没有证据（recalled/ranked）
#:   ② 证据是否在谈这件事（topical）
#:   ③ 证据的结论是否与方案一致（direction）
#: 只做①②就是「素材清单」，必须做③才叫「核验」。
CONSISTENCY_LABELS = {
    "converge":   "证据与方案一致",
    "diverge":    "证据与方案相反",
    "mixed":      "证据方向混杂",
    "insufficient": "证据不足以判方向",
    "no_evidence": "库内无相关证据",
    "not_applicable": "此类判断不适用方向核验",
    "audit_failed": "审核通道失败，核验未完成（不得当证据不足）",
}

#: 判断类型 → 核验口径（2026-11-23 实测新增）
#:
#: 为什么必须分型：T05「亚临床甲减不设管理阈值」被判 refute，复查发现是误读 ——
#: 文献给 TSH 截断点 8.76 mIU/L 是**风险分层标志物**，方案讲的是**权限归属**
#: （该由内分泌科判定，不是管理端自设阈值）。文献不讲权限，所以无法「反驳」权限主张。
#:
#: 按方向计票会得到两类假结论：
#:   ① 权限/方法论判断被判 diverge → 报告说「必须修订」，但实际没有相反证据
#:   ② 这类判断通常无直接文献 → 被判 no_evidence → 报告说「方案缺证据」
#: 两者都是口径错，不是方案错。
#:
#: 处置：非 medical 类型不走方向计票，只报「有无相关文献」。
CLAIM_TYPES = {
    "medical":   {"directional": True,  "note": "医学事实判断，按支持/反驳计票"},
    "authority": {"directional": False, "note": "权限归属判断，文献不讲权限，不判方向"},
    "method":    {"directional": False, "note": "方法论判断，文献通常不涉及"},
    "process":   {"directional": False, "note": "流程判断，只核验有无支持该路径的文献"},
}


#: 审核失败原因 → 处置建议。429 有两种语义，处置完全相反（2026-11-23 误判过）
_AUDIT_ADVICE = {
    "rate_limit": "限流（额度还在）：退避重试，**不要换账号**。"
                  "实测只看到 429 就断言「赠额耗尽」，实际请求太频繁。",
    "quota": "欠费/额度耗尽：换账号或充值，重试无用。",
    "auth": "密钥无效：核对 BAICHUAN_API_KEY（长度/尾号/是否多一字符）。",
    "unknown": "原因不明：先查密钥与网络，再重试。",
}


def _audit_failure_advice(error_ids: list[str], ranked: list[dict]) -> str:
    """按 error_kind 给出处置建议 —— 限流与欠费不能混成同一句话。"""
    kinds = {it.get("audit_error_kind") or "" for it in ranked
             if (it.get("audit_verdict") == "error")}
    kinds.discard("")
    if not kinds:
        kinds = {"unknown"}
    advice = "；".join(_AUDIT_ADVICE.get(k, _AUDIT_ADVICE["unknown"]) for k in sorted(kinds))
    return (f"不得下结论：审核通道失败（{len(error_ids)} 条）—— {advice} "
            f"修好后清缓存重跑；在此之前本议题结论无效，不得当成「证据不足」。")


def _judge_consistency(topic: dict, ranked: list[dict], audit_mode: str) -> dict:
    """把逐条 direction 判定汇总成议题级一致性结论。

    ⚠️ 不能只看 Top1。实测 T01 的 Top1-Top3 全是「益生菌同步联合」方向，
    但其中 2 条在百川理由里自己写着「可能支持联合干预而非优先根除」——
    单看标签会漏掉方向冲突。所以这里：
      · 统计每条的方向标签
      · 同时扫描理由文本里的反向信号词（标签不可靠时的第二道检查）

    ⚠️ 非 medical 类型不判方向（见 CLAIM_TYPES）：权限/方法论/流程判断
    讲的是「谁来做」，文献不讲权限，按方向计票会产出假 diverge。
    """
    ctype = topic.get("claim_type", "medical")
    directional = CLAIM_TYPES.get(ctype, CLAIM_TYPES["medical"])["directional"]

    if not ranked:
        # ⚠️ 空召回也必须给出 action（2026-11-23 测试抓出）：
        #   原来直接 return 不含 action，而汇总层按 action 分类 ——
        #   「无证据」的议题会静默漏出所有处置档，报告里凭空少一条。
        #   非 medical 类型「无证据」不算缺陷（文献本就不讲权限/方法论）。
        if not directional:
            return {"verdict": "not_applicable",
                    "label": CONSISTENCY_LABELS["not_applicable"],
                    "support": 0, "refute": 0, "irrelevant": 0, "unsure": 0,
                    "reason_tension": 0, "contaminated": 0, "audited": 0,
                    "claim_type": ctype, "directional": False,
                    "action": "不判方向：核验「该由谁做」不属文献能回答的问题；"
                              "只需注明是否找到相关文献",
                    "note": "召回为空"}
        return {"verdict": "no_evidence", "label": CONSISTENCY_LABELS["no_evidence"],
                "support": 0, "refute": 0, "irrelevant": 0, "unsure": 0,
                "reason_tension": 0, "contaminated": 0, "audited": 0,
                "claim_type": ctype, "directional": True,
                "action": "标「无直接证据」：不得当作已被证据支持",
                "note": "召回为空"}

    tally = {"support": 0, "refute": 0, "irrelevant": 0, "unsure": 0, "error": 0}
    tension = 0
    tension_ids: list[str] = []
    contaminated = 0
    contaminated_ids: list[str] = []
    error_ids: list[str] = []
    # 理由文本里的方向信号（标签为支持但理由说了反向话）
    _NEG = ("而非", "相反", "不支持", "与方案相反", "优于单纯", "并非", "不宜延后")

    for it in ranked:
        v = it.get("audit_verdict") or "unsure"
        # ⚠️ 审核接口失败（429/401/超时）必须单独计，不能并进「证据不足」
        #   （2026-11-23 实测）：百川额度耗尽时 12 议题全部 verdict='error'，
        #   汇总成 insufficient → 报告写「证据不足」。技术故障伪装成医学结论，
        #   用户会拿着「该方案缺乏文献支持」去做决策。
        if v == "error":
            tally["error"] += 1
            error_ids.append(it.get("doc_id") or (it.get("title") or "")[:20])
            continue
        # ⚠️ 受外部材料污染的判定不计入方向计票（2026-11-23 实测）
        #   百川会拿网上荟萃分析判这篇万方文献，理由里带 ^[n]^。
        #   这种判定不属于「文献 X 说了什么」，计票会让核验结论失真。
        #   但它必须被单独统计并显式暴露 —— 静默丢弃等于假装没发生。
        if it.get("audit_contaminated"):
            contaminated += 1
            contaminated_ids.append(it.get("doc_id") or (it.get("title") or "")[:20])
            continue
        tally[v] = tally.get(v, 0) + 1
        if audit_mode == "direction" and v == "support":
            blob = " ".join(it.get("audit_reasons") or [])
            if any(p in blob for p in _NEG):
                tension += 1
                tension_ids.append(it.get("doc_id") or it.get("title", "")[:20])

    n = sum(tally[k] for k in ("support", "refute", "irrelevant", "unsure"))

    # ⚠️ 审核通道故障优先于一切方向结论（2026-11-23 实测）
    #   只要有审核失败且有效判定不足以支撑方向，结论就是「核验未完成」，
    #   不是「证据不足」。这个 verdict 不进处置清单，要单独暴露。
    if tally["error"] > 0 and (n == 0 or tally["error"] >= max(2, n)):
        out = {
            "verdict": "audit_failed",
            "label": CONSISTENCY_LABELS["audit_failed"],
            "support": tally["support"], "refute": tally["refute"],
            "irrelevant": tally["irrelevant"], "unsure": tally["unsure"],
            "error": tally["error"], "error_ids": error_ids,
            "reason_tension": tension, "reason_tension_ids": tension_ids,
            "contaminated": contaminated, "contaminated_ids": contaminated_ids,
            "audited": n, "claim_type": ctype, "directional": directional,
            # 429 有两种语义，处置完全相反（2026-11-23 实测误判）：
            #   限流 → 退避重试，钱还在；欠费 → 换账号。
            # 所以失败建议要按 error_kind 分开写，不能笼统写「额度/密钥/网络」。
            "action": _audit_failure_advice(error_ids, ranked),
        }
        return out

    if tally["refute"] > tally["support"]:
        verdict = "diverge"
    elif tally["support"] > 0 and tally["refute"] == 0:
        verdict = "converge"
    elif tally["support"] > 0 and tally["refute"] > 0:
        verdict = "mixed"
    else:
        verdict = "insufficient"

    out = {
        "verdict": verdict, "label": CONSISTENCY_LABELS[verdict],
        "support": tally["support"], "refute": tally["refute"],
        "irrelevant": tally["irrelevant"], "unsure": tally["unsure"],
        "reason_tension": tension, "reason_tension_ids": tension_ids,
        "contaminated": contaminated, "contaminated_ids": contaminated_ids,
        # 少量审核失败仍按有效判定出结论，但失败数必须随结论一起暴露，
        # 否则报告读不出「这个结论只建立在 5 条里的 4 条上」
        "error": tally["error"], "error_ids": error_ids,
        "audited": n, "claim_type": ctype, "directional": directional,
    }

    # 非 medical 类型：只报「有没有相关文献」，不判方向
    if not directional:
        have = sum(1 for v in ("support", "refute") if tally[v] > 0)
        out["verdict"] = "not_applicable"
        out["label"] = CONSISTENCY_LABELS["not_applicable"]
        out["action"] = (
            f"不判方向（{ctype} 类）：文献讲的是医学事实，不涉及该主张；"
            f"{'有相关文献可参考' if have else '未见直接相关文献（属正常）'}"
        )
        return out

    # 严重度决定处置口径：high 冲突必须改，medium 可留观察
    sev = topic.get("severity", "medium")
    if verdict in ("diverge", "mixed") and sev == "high":
        out["action"] = "必须修订：证据与方案方向冲突且后果严重"
    elif verdict in ("diverge", "mixed"):
        out["action"] = "需人工复核：方向冲突但后果非最重"
    elif verdict == "converge":
        out["action"] = "可保留"
    elif verdict == "no_evidence":
        out["action"] = "标「无直接证据」：不得当作已被证据支持"
    else:
        out["action"] = "证据不足：补检索或如实标注"

    # 只剩被污染的判定 + 0 条干净判定时，不能判 diverge/converge —— 那是无根据的结论
    if n == 0 and contaminated > 0:
        out["verdict"] = "insufficient"
        out["label"] = "全部判定受外部材料污染，无法核验"
        out["action"] = "重跑：需关闭联网或换不联网的审核通道"
    return out


async def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default="", help="方案规格 YAML（如 specs/tengyan-v2.yaml）；"
                                              "不传则用内置 12 议题")
    ap.add_argument("--topics", default="", help="只跑指定议题（逗号分隔编号，如 T01,T03）")
    ap.add_argument("--limit", type=int, default=40, help="每个概念的召回上限")
    ap.add_argument("--core-limit", type=int, default=120, help="核心概念的召回上限（长尾概念需更大配额）")
    ap.add_argument("--top-k", type=int, default=5, help="每议题最终证据条数")
    ap.add_argument("--no-baichuan", action="store_true", help="只做确定性粗排，不调百川（免费验证）")
    ap.add_argument("--audit-mode", default="topical",
                    choices=["topical", "support", "direction"],
                    help="topical=主题相关度（判是否研究该话题）；"
                         "support=结论支撑度（会联网拿指南）；"
                         "direction=结论方向（支持/反驳/无关，只依据文献本身）——核验必用此模式")
    ap.add_argument("--with-contraindications", action="store_true",
                    help="同时核验规格里的 contraindications（方案的「不许做」有多少证据支撑）")
    ap.add_argument("--out", default="", help="输出文件名")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    anchors_dict = AnchorDictionary()

    spec = load_spec_or_topics(args.spec or None)
    meta = spec["meta"]
    claims = spec["claims"]
    print(f"规格: {meta.get('spec_id')} — {meta.get('title') or ''}", flush=True)
    print(f"议题 {len(claims)} 条；禁忌 {len(spec['contraindications'])} 条；"
          f"未复原项 {len(spec['unrecoverable'])} 条", flush=True)

    todo = claims
    if args.topics:
        want = {x.strip() for x in args.topics.split(",") if x.strip()}
        todo = [t for t in claims if any(t["id"].startswith(w) for w in want)]

    pool = await create_pool()
    results: list[dict] = []
    contra_results: list[dict] = []
    try:
        async with pool.acquire() as conn:
            for i, topic in enumerate(todo, 1):
                print(f"\n[{i}/{len(todo)}] {topic['id']}", flush=True)
                cands = await fetch_candidates(
                    conn, topic["concepts"], topic.get("hallmarks", []),
                    topic.get("layers", []), topic["relevance"],
                    limit_per_concept=args.limit,
                    core_concepts=topic.get("core_concepts", []),
                    core_limit=args.core_limit,
                )
                print(f"  召回 {len(cands)} 条", flush=True)
                res = run_topic(topic, anchors_dict, cands,
                                top_k=args.top_k, use_baichuan=not args.no_baichuan,
                                audit_mode=args.audit_mode)
                res["severity"] = topic.get("severity", "medium")
                res["recoverable"] = topic.get("recoverable", True)
                res["known_tension"] = topic.get("known_tension", "")
                res["claim_type"] = topic.get("claim_type", "medical")
                results.append(res)
                for r in res["ranked"][:3]:
                    t = (r.get("title") or "")[:55]
                    print(f"    · [{r.get('audit_verdict')}] {t}  [score={r.get('score')}]",
                          flush=True)
                c = res.get("consistency") or {}
                print(f"  一致性={c.get('verdict')}({c.get('label')}) → {c.get('action')}",
                      flush=True)

            # ---- 禁忌项核验：反向核验「方案不许做的事」有没有证据支撑禁令
            if args.with_contraindications and spec["contraindications"]:
                contras = spec["contraindications"]
                print(f"\n=== 禁忌项核验（{len(contras)} 条）===", flush=True)
                for j, c in enumerate(contras, 1):
                    print(f"\n[禁忌 {j}/{len(contras)}] {c['id']}（{c.get('level')}）", flush=True)
                    cands = await fetch_candidates(
                        conn, c["concepts"], c.get("hallmarks", []),
                        c.get("layers", []), c["relevance"],
                        limit_per_concept=args.limit,
                        core_concepts=c.get("core_concepts", []),
                        core_limit=args.core_limit,
                    )
                    print(f"  召回 {len(cands)} 条", flush=True)
                    # 禁忌的核验问句是「这个禁令本身有没有依据」，
                    # 不是「做了会不会有害」—— 后者是另一件事（要查风险文献）。
                    q = (f"{c['statement']}：长期这么做是否有明确风险，"
                         f"以至于应当作为{c.get('level')}禁忌？理由：{c.get('rationale','')}")
                    res = run_topic({**c, "question": q, "plan_ref": c.get("level", ""),
                                     "expect": c.get("rationale", "")},
                                    anchors_dict, cands,
                                    top_k=args.top_k, use_baichuan=not args.no_baichuan,
                                    audit_mode=args.audit_mode)
                    res["level"] = c.get("level")
                    res["statement"] = c.get("statement")
                    contra_results.append(res)
    finally:
        await pool.close()

    # ---- 汇总（核验报告的第一层）
    summary = summarise(results, contra_results, spec, args.audit_mode)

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
    payload = {
        "spec": {k: v for k, v in spec.items() if k != "claims"},
        "audit_mode": args.audit_mode,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "summary": summary,
        "claims": results,
        "contraindications": contra_results,
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    print(f"\n结果已写: {target}")
    print_summary(summary)


def summarise(results: list[dict], contra_results: list[dict], spec: dict,
              audit_mode: str) -> dict:
    """把逐议题结果压成一份可读的核验结论。

    这是「核验」的产出物形态：不是列证据，而是列**处置**。
    每条议题最终落到五种处置之一：
      可保留 / 必须修订 / 需人工复核 / 证据不足 / 无直接证据
    """
    from collections import Counter

    cnt = Counter((r.get("consistency") or {}).get("verdict") for r in results)
    actions = Counter((r.get("consistency") or {}).get("action") for r in results)
    direc = Counter()
    for r in results:
        for it in r.get("ranked") or []:
            direc[it.get("audit_verdict") or "none"] += 1

    need_fix = [r["id"] for r in results
                if (r.get("consistency") or {}).get("action", "").startswith("必须修订")]
    review = [r["id"] for r in results
              if (r.get("consistency") or {}).get("action", "").startswith("需人工复核")]
    ok_list = [r["id"] for r in results
               if (r.get("consistency") or {}).get("action") == "可保留"]
    weak = [r["id"] for r in results
            if (r.get("consistency") or {}).get("action") in
            ("证据不足：补检索或如实标注", "标「无直接证据」：不得当作已被证据支持")]
    not_applicable = [r["id"] for r in results
                      if (r.get("consistency") or {}).get("verdict") == "not_applicable"]
    # ⚠️ 审核通道失败必须单独成档（2026-11-23 实测）
    #   额度耗尽/密钥过期时 12 议题全落 insufficient，报告会写成「证据不足」。
    #   这类议题当前结论无效，必须显式挡住，不能混进处置清单。
    audit_failed = [r["id"] for r in results
                    if (r.get("consistency") or {}).get("verdict") == "audit_failed"]

    return {
        "spec_id": spec["meta"].get("spec_id"),
        "audit_mode": audit_mode,
        "claims_total": len(results),
        "claims_by_verdict": dict(cnt),
        "claims_by_action": dict(actions),
        "evidence_verdicts": dict(direc),
        "must_fix": need_fix,
        "needs_review": review,
        "keep": ok_list,
        "weak_or_no_evidence": weak,
        "not_applicable": not_applicable,
        "audit_failed": audit_failed,
        "audit_failed_count": len(audit_failed),
        "tension_in_reason_text": sum(
            (r.get("consistency") or {}).get("reason_tension", 0) for r in results),
        "contaminated_judgments": sum(
            (r.get("consistency") or {}).get("contaminated", 0) for r in results),
        "contaminated_claims": [r["id"] for r in results
                                if (r.get("consistency") or {}).get("contaminated", 0) > 0],
        "contraindications": {
            "total": len(contra_results),
            "by_verdict": dict(Counter((c.get("consistency") or {}).get("verdict")
                                       for c in contra_results)) if contra_results else {},
        },
        "unrecoverable_count": len(spec.get("unrecoverable") or []),
    }


def print_summary(s: dict) -> None:
    print("\n" + "=" * 68)
    print(f"核验汇总 · {s['spec_id']} · 模式 {s['audit_mode']}")
    print("=" * 68)
    print(f"议题 {s['claims_total']} 条 → {s['claims_by_action']}")
    print(f"证据方向分布: {s['evidence_verdicts']}")
    if s["must_fix"]:
        print(f"\n⚠️ 必须修订（{len(s['must_fix'])}）: {', '.join(s['must_fix'])}")
    # 审核通道失败要打在处置清单之前，且用最重的措辞 —— 因为此时所有结论都无效
    if s.get("audit_failed"):
        print(f"\n🛑 核验未完成（{len(s['audit_failed'])} 条审核通道失败，结论无效）: "
              f"{', '.join(s['audit_failed'])}")
        print("   先修通道（密钥/额度/网络），清缓存重跑；"
              "在此之前不得把这几条读成「证据不足」。")
    if s["needs_review"]:
        print(f"🔍 需人工复核（{len(s['needs_review'])}）: {', '.join(s['needs_review'])}")
    if s["keep"]:
        print(f"✅ 可保留（{len(s['keep'])}）: {', '.join(s['keep'])}")
    if s["weak_or_no_evidence"]:
        print(f"⚠️ 证据不足/无证据（{len(s['weak_or_no_evidence'])}）: "
              f"{', '.join(s['weak_or_no_evidence'])}")
    if s.get("not_applicable"):
        print(f"ℹ️ 不适用方向核验（{len(s['not_applicable'])}，权限/方法论类）: "
              f"{', '.join(s['not_applicable'])}")
    if s["tension_in_reason_text"]:
        print(f"\n❗ 标签为支持但理由里有反向信号: {s['tension_in_reason_text']} 条")
    if s.get("contaminated_judgments"):
        print(f"🧪 判定受外部材料污染（未计入方向）: {s['contaminated_judgments']} 条 "
              f"∈ {', '.join(s['contaminated_claims'])}")
    if s["contraindications"]["total"]:
        print(f"\n禁忌项 {s['contraindications']['total']} 条 → "
              f"{s['contraindications']['by_verdict']}")
    if s["unrecoverable_count"]:
        print(f"\n未复原（无法核验）: {s['unrecoverable_count']} 项 —— 见规格 unrecoverable 段")


if __name__ == "__main__":
    asyncio.run(main())
