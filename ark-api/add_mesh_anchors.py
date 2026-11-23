#!/usr/bin/env python3
"""
补锚点脚本 v2 —— 用 NCBI MeSH 作为权威来源（Wikidata 仍在限流）

背景：
  build_concept_anchors.py 依赖 Wikidata wbsearchentities，11-20 连续 160 次查询后 403。
  但锚点的实际用途是「生成中英双语检索词 + 拿 MeSH 号给方舟大脑做术语归一」，
  并不需要 Wikidata QID。MeSH 是医学领域更权威的术语表，且 eutils 无限流。

设计：
  - 不编造 Wikidata QID（concept_id 留空，AnchorDictionary 允许）
  - aliases_en 取自 MeSH entry terms（官方同义词，去掉倒装噪声）
  - aliases_zh 手工给出（MeSH 无中文，不编造）
  - mesh_ids 记录 MeSH-desc:Dxxxxxx（真实可查）
  - 已存在的锚点不覆盖（先到先得，避免宽泛词抢注）
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

ANCHOR_FILE = Path(__file__).parent / "concept_anchors.json"

# 方案里出现但库里缺锚点的概念：锚点名 → (MeSH 检索词, 中文别名)
NEED: dict[str, tuple[str, list[str]]] = {
    "幽门螺杆菌": ("Helicobacter pylori", ["幽门螺旋菌", "Hp感染", "幽门螺杆菌感染"]),
    "肠道屏障": ("Intestinal Mucosa", ["肠黏膜屏障", "肠屏障", "黏膜屏障", "肠道通透性"]),
    "蛋白质摄入": ("Dietary Proteins", ["蛋白质供给", "蛋白摄入量", "蛋白质需要量"]),
    "甲基化": ("DNA Methylation", ["DNA甲基化", "甲基化修饰"]),
    "同型半胱氨酸": ("Homocysteine", ["高同型半胱氨酸", "血同型半胱氨酸"]),
    "甲状腺": ("Thyroid Gland", ["甲状腺功能", "甲状腺疾病"]),
    "亚临床甲减": ("Asymptomatic Diseases", ["亚临床甲状腺功能减退", "亚临床甲状腺减退"]),
    "免疫衰老": ("Immunosenescence", ["免疫老化", "免疫衰老"]),
    "雌激素": ("Estrogens", ["雌激素水平", "雌二醇"]),
    "铁": ("Iron", ["铁元素", "血清铁", "铁蛋白"]),
    "膳食纤维": ("Dietary Fiber", ["食物纤维", "纤维摄入"]),
    "肠道菌群": ("Gastrointestinal Microbiome", ["肠道微生物", "肠道微生态", "菌群"]),
    "益生元": ("Prebiotics", ["益生元补充"]),
    "肌肉量": ("Body Composition", ["骨骼肌量", "体成分", "肌肉质量"]),
    "肌力": ("Muscle Strength", ["握力", "肌力下降"]),
    "骨密度": ("Bone Density", ["骨矿物密度", "骨量"]),
    "维生素B12": ("Vitamin B12", ["钴胺素", "B12"]),
    "叶酸": ("Folic Acid", [" folate", "维生素B9"]),
    "甜菜碱": ("Betaine", ["三甲基甘氨酸"]),
    "谷胱甘肽": ("Glutathione", ["还原型谷胱甘肽"]),
    "多不饱和脂肪酸": ("Fatty Acids, Omega-3", ["PUFA", "n-3脂肪酸"]),
    "饱和脂肪": ("Dietary Fats", ["膳食脂肪", "脂肪摄入"]),
    "体力活动": ("Exercise", ["体育锻炼", "运动干预"]),
    "有氧运动": ("Exercise, Aerobic", ["有氧训练"]),
    "睡眠质量": ("Sleep Quality", ["睡眠"]),
    "慢性压力": ("Stress, Psychological", ["心理压力", "精神压力"]),
    "正念": ("Mindfulness", ["正念减压"]),
    "环境毒素": ("Environmental Pollutants", ["环境污染物", "环境荷尔蒙"]),
    "胰岛素": ("Insulin", ["胰岛素水平", "空腹胰岛素"]),
    "血糖": ("Blood Glucose", ["血糖水平", "空腹血糖"]),
    "糖化血红蛋白": ("Glycated Hemoglobin", ["HbA1c", "糖化血红蛋白A1c"]),
    "低密度脂蛋白": ("Lipoproteins, LDL", ["LDL", "LDL-C", "低密度脂蛋白胆固醇"]),
    "颈动脉斑块": ("Carotid Artery Diseases", ["颈动脉粥样硬化", "颈动脉内中膜厚度"]),
    "肺结节": ("Solitary Pulmonary Nodule", ["肺部结节", "磨玻璃结节"]),
    "肾囊肿": ("Kidney Cysts", ["肾囊肿"]),
    "血管瘤": ("Hemangioma", ["血管肿瘤"]),
    "白蛋白": ("Serum Albumin", ["血清白蛋白"]),
    "前白蛋白": ("Prealbumin", ["运甲状腺素蛋白"]),
    "转氨酶": ("Transaminases", ["ALT", "AST", "谷丙转氨酶"]),
    "肌酐": ("Creatinine", ["血清肌酐"]),
    "尿酸的": ("Uric Acid", ["血尿酸", "高尿酸血症"]),
    "促炎因子": ("Inflammation Mediators", ["炎症介质", "炎症因子"]),
    "氧化应激": ("Oxidative Stress", ["氧化压力"]),
    "线粒体功能": ("Mitochondria", ["线粒体"]),
    "细胞衰老": ("Cellular Senescence", ["衰老细胞", "细胞老化"]),
    "端粒": ("Telomere", ["端粒长度"]),
    "自噬": ("Autophagy", ["细胞自噬"]),
    "干细胞": ("Stem Cells", ["干细胞治疗"]),
    "肠道通透性": ("Intestinal Absorption", ["肠道吸收"]),
    "食物不耐受": ("Food Intolerance", ["食物过敏", "食物敏感"]),
    "小肠细菌过度生长": ("Small Intestinal Bacterial Overgrowth", ["SIBO"]),
    "低FODMAP": ("FODMAP", ["低发漫饮食"]),
    "质子泵抑制剂": ("Proton Pump Inhibitors", ["PPI", "抑酸药"]),
    "铋剂": ("Bismuth", ["胶体铋", "枸橼酸铋钾"]),
    "抗生素": ("Anti-Bacterial Agents", ["抗菌药物", "杀菌药"]),
    "激素替代治疗": ("Hormone Replacement Therapy", ["HRT", "激素补充治疗"]),
    "植物雌激素": ("Phytoestrogens", ["大豆异黄酮"]),
}


def mesh_search(term: str) -> list[str]:
    p = {"db": "mesh", "term": f"{term}[MeSH Terms]", "retmode": "json", "retmax": 5}
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urllib.parse.urlencode(p)
    req = urllib.request.Request(url, headers={"User-Agent": "ArkBrain/1.0 (research)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)["esearchresult"].get("idlist", [])


def mesh_summary(ids: list[str]) -> dict:
    p = {"db": "mesh", "id": ",".join(ids), "retmode": "json"}
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urllib.parse.urlencode(p)
    req = urllib.request.Request(url, headers={"User-Agent": "ArkBrain/1.0 (research)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r).get("result", {})


def clean_terms(raw: list[str], official: str) -> list[str]:
    """MeSH entry terms 里有大量倒装噪声（'Mucosa, Intestinal'），去掉逗号倒装形式。"""
    out: list[str] = []
    for t in raw:
        t = (t or "").strip()
        if not t or "," in t:
            continue          # 倒装形式不收录，避免反查表被垃圾串占满
        if t.lower() == official.lower():
            continue
        if len(t) > 30:       # MAX_TERM_LEN
            continue
        out.append(t)
    return out


def main() -> None:
    data = json.loads(ANCHOR_FILE.read_text(encoding="utf-8"))
    anchors: dict = data["anchors"]

    added, skipped, failed = 0, 0, []
    for i, (name, (mesh_term, zh_aliases)) in enumerate(NEED.items(), 1):
        if name in anchors:
            skipped += 1
            continue
        try:
            ids = mesh_search(mesh_term)
            if not ids:
                failed.append((name, "MeSH 无命中"))
                print(f"[{i}/{len(NEED)}] ✗ {name} — MeSH 无命中")
                continue
            s = mesh_summary(ids[:1])
            rec = s.get(ids[0], {})
            descriptor = rec.get("ds_meshui") or ""
            title = (rec.get("title") or mesh_term).strip()
            terms = clean_terms(rec.get("ds_meshterms") or [], title)

            anchors[name] = {
                "qid": "",          # 不编造 Wikidata QID
                "label_zh": name,
                "label_en": title,
                "aliases_zh": zh_aliases,
                "aliases_en": terms,
                "mesh_ids": [f"MeSH-desc:{descriptor}"] if descriptor else [],
                "description_zh": "",
                "description_en": (rec.get("scopeNote") or "")[:180],
                "built_from": [name, mesh_term],
                "hit_type": "mesh",
                "correction_reason": "",
                "correction_by": "",
            }
            added += 1
            print(f"[{i}/{len(NEED)}] ✓ {name} → {title} | {descriptor} | 别名 {len(terms)}")
        except Exception as e:      # noqa: BLE001
            failed.append((name, str(e)[:80]))
            print(f"[{i}/{len(NEED)}] ✗ {name} — {e}")
        time.sleep(0.4)             # eutils 无 key 限 3 req/s，0.4s 安全

    data["anchors"] = anchors
    ANCHOR_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    with_mesh = sum(1 for v in anchors.values() if v.get("mesh_ids"))
    print(f"\n新增 {added} / 跳过 {skipped} / 失败 {len(failed)}")
    print(f"锚点总数 {len(anchors)}，其中有 MeSH 号 {with_mesh} ({with_mesh*100//max(len(anchors),1)}%)")
    if failed:
        print("失败清单:", failed)


if __name__ == "__main__":
    main()
