"""构建方舟大脑的概念锚点表 —— 覆盖 15 个主题 + 12 项衰老标志。

## 为什么要这么大的表

跨语言证据链的召回能力直接取决于锚点覆盖度。15 个语料主题 + 12 项衰老标志
对应的核心概念，每个都要有中英双语的规范名和别名，否则：

  · 中文查询「肌少症」→ 拿不到 sarcopenia 锚点 → 英文库召回为零
  · 英文查询「sarcopenia」→ 拿不到中文锚点 → 中文库召回为零

## 建表口径

每组给 (中文词, 英文提示)。**英文提示是必需的，不是可选的** ——
实测中文侧检索命中率极低（「肌少症」单独搜只返回「肌少症性肥胖」），
必须靠英文提示才能锚到正确实体。缩写（NAD/NMN/TCM/CRISPR）更是必须带提示，
否则 Wikidata 会返回人名（NAD → Nadia/Nadine）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from concept_wikidata import ConceptService

# ============================================================
# 锚点清单：15 主题 + 12 衰老标志 + 门店常用干预概念
# ============================================================
TERMS: list[tuple[str, str]] = [
    # —— 衰老本体（4）——
    ("衰老", "aging"),
    ("长寿", "longevity"),
    ("细胞衰老", "cellular senescence"),
    ("老年", "elderly"),
    # —— 学科维度（4）——
    ("慢性病", "chronic disease"),
    ("营养", "nutrition"),
    ("运动", "exercise"),
    ("中医", "traditional chinese medicine"),
    # —— 12 项衰老标志（12）——
    ("基因组不稳定", "genomic instability"),
    ("端粒", "telomere"),
    ("表观遗传", "epigenetics"),
    ("蛋白稳态", "proteostasis"),
    ("自噬", "autophagy"),
    ("营养感知", "nutrient sensing"),
    ("线粒体", "mitochondrion"),
    ("炎症", "inflammation"),
    ("干细胞", "stem cell"),
    ("细胞间通讯", "cell communication"),
    ("肠道菌群", "gut microbiota"),
    # —— 门店/门诊实际会用的干预概念 ——
    ("肌少症", "sarcopenia"),
    ("二甲双胍", "metformin"),
    ("雷帕霉素", "rapamycin"),
    ("热量限制", "caloric restriction"),
    ("间歇性禁食", "intermittent fasting"),
    ("维生素D", "vitamin D"),
    ("Omega-3", "omega-3 fatty acid"),
    ("益生菌", "probiotic"),
    ("辅酶Q10", "coenzyme Q10"),
    ("白藜芦醇", "resveratrol"),
    ("姜黄素", "curcumin"),
    ("槲皮素", "quercetin"),
    ("胶原蛋白", "collagen"),
    ("褪黑素", "melatonin"),
    ("抗阻训练", "resistance training"),
    ("有氧运动", "aerobic exercise"),
    ("抑郁", "depression"),
    ("认知", "cognition"),
    ("睡眠", "sleep"),
    ("骨质疏松", "osteoporosis"),
    ("糖尿病", "diabetes mellitus"),
    ("高血压", "hypertension"),
    ("肥胖", "obesity"),
    ("胰岛素抵抗", "insulin resistance"),
    ("氧化应激", "oxidative stress"),
    ("端粒酶", "telomerase"),
    ("干细胞治疗", "stem cell therapy"),
    # —— 缩写类（必须带全称提示）——
    ("NAD", "nicotinamide adenine dinucleotide"),
    ("NMN", "nicotinamide mononucleotide"),
    ("NR", "nicotinamide riboside"),
    ("mTOR", "mechanistic target of rapamycin"),
    ("AMPK", "AMP-activated protein kinase"),
    ("SIRT1", "sirtuin 1"),
    ("IGF-1", "insulin-like growth factor 1"),
    ("CRISPR", "CRISPR"),
    ("TCM", "traditional chinese medicine"),
    ("HIF", "hypoxia-inducible factor"),

    # ============================================================
    # 【2026-11-20 扩容：长寿医学是多学科集合】
    # 原表 53 条只覆盖「衰老本体 + 12 标志 + 常见干预物」，门诊实际问的
    # 大量问题落在学科维度上，缺锚点就直接召回为零。按肖总强调的
    # 「运动学 / 生活方式 / 成分学 / 心理学」四个维度补齐。
    # ============================================================
    # —— 运动学（运动处方是门诊主力干预，原表只有 2 条）——
    ("运动处方", "exercise prescription"),
    ("体力活动", "physical activity"),
    ("最大摄氧量", "VO2 max"),
    ("肌肉力量", "muscle strength"),
    ("握力", "grip strength"),
    ("平衡训练", "balance training"),
    ("柔韧性", "flexibility"),
    ("久坐", "sedentary behavior"),
    ("步数", "step count"),
    ("运动损伤", "sports injury"),

    # —— 生活方式（睡眠/压力/烟酒/节律都是衰老速度的输入端）——
    ("生活方式", "lifestyle"),
    ("饮食模式", "dietary pattern"),
    ("地中海饮食", "Mediterranean diet"),
    ("吸烟", "smoking"),
    ("饮酒", "alcohol consumption"),
    ("心理压力", "psychological stress"),
    ("社会孤立", "social isolation"),
    ("昼夜节律", "circadian rhythm"),
    ("生物年龄", "biological age"),

    # —— 成分学（门诊配方的核心问题：什么成分、什么剂量、什么证据）——
    ("膳食补充剂", "dietary supplement"),
    ("剂量反应", "dose-response relationship"),
    ("生物利用度", "bioavailability"),
    ("随机对照试验", "randomized controlled trial"),
    ("安慰剂", "placebo"),
    ("不良反应", "adverse effect"),
    ("药物相互作用", "drug interaction"),
    ("肌酸", "creatine"),
    ("谷氨酰胺", "glutamine"),
    ("维生素B12", "vitamin B12"),
    ("叶酸", "folic acid"),
    ("锌", "zinc"),
    ("硒", "selenium"),
    ("钙", "calcium"),
    ("镁", "magnesium"),
    ("蛋白质摄入", "protein intake"),
    ("支链氨基酸", "branched-chain amino acid"),
    ("多酚", "polyphenol"),
    ("花青素", "anthocyanin"),
    ("番茄红素", "lycopene"),
    ("虾青素", "astaxanthin"),
    ("叶黄素", "lutein"),
    ("硫辛酸", "lipoic acid"),
    ("PQQ", "pyrroloquinoline quinone"),
    ("AKG", "alpha-ketoglutarate"),
    ("牛磺酸", "taurine"),
    ("麦角硫因", "ergothioneine"),
    ("亚精胺", "spermidine"),
    ("雷帕霉素靶蛋白抑制剂", "rapamycin analog"),

    # —— 心理学与认知行为 ——
    ("心理健康", "mental health"),
    ("焦虑", "anxiety"),
    ("幸福感", "well-being"),
    ("正念", "mindfulness"),
    ("认知训练", "cognitive training"),
    ("孤独感", "loneliness"),
    ("生活质量", "quality of life"),
    ("依从性", "medication adherence"),
    ("健康素养", "health literacy"),
    ("行为改变", "behavior change"),

    # —— 临床与评估方法（证据链要能指到具体检查/量表）——
    ("生物标志物", "biomarker"),
    ("衰老时钟", "epigenetic clock"),
    ("甲基化年龄", "DNA methylation age"),
    ("炎症因子", "inflammatory cytokine"),
    ("C反应蛋白", "C-reactive protein"),
    ("白细胞介素6", "interleukin-6"),
    ("空腹血糖", "fasting blood glucose"),
    ("糖化血红蛋白", "glycated hemoglobin"),
    ("血脂", "blood lipid"),
    ("体质指数", "body mass index"),
    ("体成分分析", "body composition analysis"),
    ("骨密度", "bone mineral density"),
    ("衰弱指数", "frailty index"),
    ("日常生活能力", "activities of daily living"),
    ("简易精神状态检查", "mini-mental state examination"),
    ("老年综合评估", "comprehensive geriatric assessment"),
    ("多病共存", "multimorbidity"),
    ("多重用药", "polypharmacy"),
    ("跌倒", "fall"),
    ("住院", "hospitalization"),
    ("死亡率", "mortality"),
    ("全因死亡", "all-cause mortality"),
    ("健康寿命", "healthspan"),
    ("生活质量调整寿命年", "quality-adjusted life year"),

    # —— 衰老标志的补充项（原表 12 项只覆盖了部分）——
    ("细胞间通讯", "intercellular communication"),
    ("慢性低度炎症", "inflammaging"),
    ("干细胞耗竭", "stem cell exhaustion"),
    ("大分子损伤", "macromolecular damage"),
    ("表观遗传改变", "epigenetic alteration"),
    ("线粒体功能障碍", "mitochondrial dysfunction"),
    ("细胞外基质", "extracellular matrix"),
    ("肠道通透性", "intestinal permeability"),
    ("脂肪组织", "adipose tissue"),
    ("内脏脂肪", "visceral fat"),
    ("肝脏脂肪变性", "hepatic steatosis"),
    ("肌肉减少性肥胖", "sarcopenic obesity"),

    # —— 心理社会与长寿研究的前沿概念 ——
    ("蓝区", "blue zone"),
    ("健康预期寿命", "healthy life expectancy"),
    ("预防医学", "preventive medicine"),
    ("功能医学", "functional medicine"),
    ("精准医学", "precision medicine"),
    ("个体化治疗", "personalized medicine"),
    ("健康管理", "health management"),
    ("康复", "rehabilitation"),
    ("物理治疗", "physical therapy"),
    ("健康教育", "health education"),
]


def main() -> int:
    svc = ConceptService(cache_path="concept_anchors_cache.json")
    out = "concept_anchors.json"

    print(f"构建 {len(TERMS)} 个概念锚点（中英双语 Wikidata）\n")
    print("-" * 78)

    hints = {zh: en for zh, en in TERMS}
    table = svc.build_table([zh for zh, _ in TERMS], hints=hints)

    missing = [zh for zh, _ in TERMS if zh not in table]
    print("-" * 78)
    print(f"\n✅ 成功锚定 {len(table)} / {len(TERMS)}")
    if missing:
        print(f"⚠️ 未锚定 {len(missing)} 个: {', '.join(missing)}")

    # 质量检查：中英文检索词是否齐备
    print("\n=== 质量检查（中英双侧是否有检索词）===")
    bad = []
    for name, rec in table.items():
        c = rec.to_concept()
        zh_terms = c.query_terms("zh")
        en_terms = c.query_terms("en")
        if not zh_terms or not en_terms:
            bad.append((name, len(zh_terms), len(en_terms)))
    if bad:
        for name, nz, ne in bad:
            print(f"  ⚠️ {name}: 中文{nz}词 / 英文{ne}词")
    else:
        print("  ✅ 全部锚点中英文检索词齐备")

    # MeSH 覆盖
    mesh_cnt = sum(1 for r in table.values() if r.mesh_ids)
    print(f"\n=== MeSH 号覆盖 ===\n  {mesh_cnt}/{len(table)} 条有 MeSH 号"
          f"（{mesh_cnt/max(len(table),1)*100:.0f}%，可与 NLM 医学标准对齐）")

    svc.save(out, table)

    # 落一份摘要供人工核对
    lines = ["# 概念锚点表（Wikidata 自动生成）\n",
             f"共 {len(table)} 条。中文检索词在前，英文在后。\n"]
    for name, rec in table.items():
        c = rec.to_concept()
        lines.append(f"\n## {name}  ({rec.qid})")
        lines.append(f"- 中文: {'、'.join(c.query_terms('zh'))}")
        lines.append(f"- 英文: {' / '.join(c.query_terms('en'))}")
        if rec.mesh_ids:
            lines.append(f"- MeSH: {', '.join(rec.mesh_ids)}")
        if rec.description_zh:
            lines.append(f"- 释义: {rec.description_zh}")
    Path("concept_anchors.md").write_text("\n".join(lines), encoding="utf-8")
    print("📄 已生成 concept_anchors.md（供人工核对）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
