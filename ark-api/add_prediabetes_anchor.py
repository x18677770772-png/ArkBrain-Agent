#!/usr/bin/env python3
"""
补锚点：糖尿病前期（prediabetes）

为什么需要手工补：
  concept_anchors.json 来自 Wikidata 搜索，177 条里没有「糖尿病前期」——
  Wikidata 的 prediabetes 条目在中文里叫「前驱糖尿病」，用「糖尿病前期」搜不到。
  而方舟大脑语料库里「糖尿病前期」有 340 条，是真实的高频病名。
  缺这个锚点 → 概念无法切词 → 证据链召回退化成「糖尿病」这个大概念。

做法：
  1. 先试 Wikidata / MeSH 拿正式 ID（拿得到就填，拿不到留空，不编造）
  2. 别名手工列，覆盖库内真实写法（前期/受损/减低 三套说法）
"""
from __future__ import annotations

import json
import shutil
import urllib.request
import urllib.parse
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ANCHORS = BASE / "concept_anchors.json"


def mesh_search(term: str) -> list[dict]:
    """NCBI MeSH 检索（无速率限制，可直连）。"""
    url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
           + urllib.parse.urlencode({"db": "mesh", "term": term, "retmode": "json"}))
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            d = json.loads(r.read())
        return d.get("esearchresult", {}).get("idlist", []) or []
    except Exception as exc:  # noqa: BLE001
        print(f"  MeSH 检索失败 {term}: {type(exc).__name__}")
        return []


def mesh_detail(uid: str) -> dict | None:
    url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?"
           + urllib.parse.urlencode({"db": "mesh", "id": uid, "retmode": "json"}))
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            d = json.loads(r.read())
        res = d.get("result", {})
        item = res.get(uid) or {}
        return {"uid": uid,
                "label": item.get("ds_meshterms", [""])[0] if item.get("ds_meshterms") else "",
                "aliases": item.get("ds_meshterms", []) or []}
    except Exception:  # noqa: BLE001
        return None


NEW = {
    "糖尿病前期": {
        "label_zh": "糖尿病前期",
        "label_en": "prediabetes",
        "aliases_zh": ["糖尿病前期", "糖尿病前期人群", "空腹血糖受损", "糖耐量减低",
                      "糖耐量受损", "糖调节受损", "前驱糖尿病", "impaired glucose tolerance",
                      "impaired fasting glucose"],
        "aliases_en": ["prediabetes", "pre-diabetes", "impaired glucose tolerance",
                       "impaired fasting glucose", "intermediate hyperglycaemia"],
        "description_zh": "血糖高于正常但未达糖尿病诊断标准的中间状态",
        "description_en": "blood glucose higher than normal but below diabetes thresholds",
        "mesh_query": "Prediabetic State",
    },
}


def main() -> None:
    raw = json.loads(ANCHORS.read_text(encoding="utf-8"))
    anchors = raw["anchors"]
    added = 0

    for name, spec in NEW.items():
        if name in anchors:
            print(f"已存在，跳过: {name}")
            continue
        mesh_ids = []
        q = spec.pop("mesh_query")
        uids = mesh_search(q)
        print(f"MeSH '{q}' → {len(uids)} 个 UID")
        if uids:
            det = mesh_detail(uids[0])
            if det:
                mesh_ids.append(f"MeSH-desc:{det['label'] or q}")
                for al in det["aliases"][:6]:
                    if al and al not in spec["aliases_zh"] and al.isascii():
                        spec["aliases_en"].append(al)
                print(f"  采用 MeSH: {mesh_ids[0]}")
        anchors[name] = {
            "qid": "",                      # Wikidata 未取到，留空不编造
            "label_zh": spec["label_zh"],
            "label_en": spec["label_en"],
            "aliases_zh": spec["aliases_zh"],
            "aliases_en": spec["aliases_en"],
            "mesh_ids": mesh_ids,
            "description_zh": spec["description_zh"],
            "description_en": spec["description_en"],
            "built_from": [name],
            "hit_type": "manual",
            "correction_reason": "库内高频病名（340 条），Wikidata 中文名对不上，手工补",
            "correction_by": "add_prediabetes_anchor",
        }
        added += 1
        print(f"✅ 新增锚点: {name}")

    if not added:
        print("无新增")
        return

    bak = ANCHORS.with_suffix(f".json.bak-{datetime.now():%Y%m%d-%H%M%S}-before-add-prediabetes")
    shutil.copy2(ANCHORS, bak)
    ANCHORS.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入（备份 {bak.name}）；锚点 {len(anchors)} 条")


if __name__ == "__main__":
    main()
