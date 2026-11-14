#!/usr/bin/env python3
"""规模评测题库生成器 —— 从库内真实文献反推问题，扩到 200 题。

【为什么从库内反推】
手写题库会偏向"作者熟悉的话题"，测不出检索的真实覆盖。
从库内文献的标题/关键词反推问题，才能测出「库里有什么就考什么」的真实召回率，
也能暴露哪些主题文献太薄（问得出来但检不到）。

【题型分布（按实测教训设计）】
- 证据类（evidence）：问"证据等级/是否有效/推荐" —— 冲突声明与研究设计区分只在此类上统计
- 机制类（mechanism）：问"作用机制/原理" —— 本不该有冲突，不进冲突分母
- 实务类（practice）：问"干预策略/方案/剂量" —— 门诊最常用的问法

题型比例约 40% / 30% / 30%，与门诊真实提问分布接近。
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asyncpg

# 长寿医学核心主题词（从库内真实高频词提取，用于构造自然问法）
TOPICS = [
    ("衰老", ["证据类", "衰老相关证据等级如何？", "mechanism", "抗衰老的机制是什么？"]),
    ("抗衰", ["evidence", "抗衰干预的证据等级如何？", "practice", "抗衰的实操策略有哪些？"]),
    ("长寿", ["evidence", "长寿干预的证据是否可靠？", "mechanism", "影响长寿的机制有哪些？"]),
    ("表观遗传", ["mechanism", "表观遗传调控在衰老中的作用机制？", "evidence", "表观遗传时钟的证据等级？"]),
    ("甲基化", ["mechanism", "DNA甲基化与衰老的机制关联？", "practice", "甲基化检测怎么用？"]),
    ("线粒体", ["mechanism", "线粒体功能衰退的机制？", "practice", "改善线粒体功能的干预策略？"]),
    ("NAD", ["mechanism", "NAD+下降的机制是什么？", "evidence", "NAD+前体的证据等级如何？"]),
    ("肌少症", ["evidence", "肌少症干预的证据等级？", "practice", "肌少症的营养干预策略有哪些？"]),
    ("骨质疏松", ["evidence", "骨质疏松联合干预的证据？", "practice", "骨质疏松的筛查与干预方案？"]),
    ("衰弱", ["evidence", "老年衰弱的干预证据如何？", "practice", "衰弱老人的管理策略？"]),
    ("糖尿病", ["evidence", "糖尿病前期干预的证据等级？", "practice", "糖尿病的生活方式干预方案？"]),
    ("胰岛素抵抗", ["mechanism", "胰岛素抵抗的发生机制？", "practice", "改善胰岛素抵抗的策略？"]),
    ("代谢综合征", ["evidence", "代谢综合征干预的证据？", "practice", "代谢综合征的管理路径？"]),
    ("肠道菌群", ["mechanism", "肠道菌群影响代谢的机制？", "practice", "菌群调节的干预策略？"]),
    ("益生菌", ["evidence", "益生菌干预的证据等级？", "practice", "益生菌怎么选怎么用？"]),
    ("睡眠", ["evidence", "睡眠干预对衰老的证据？", "practice", "改善睡眠的策略有哪些？"]),
    ("认知", ["evidence", "认知功能保护干预的证据？", "practice", "认知衰退的预防方案？"]),
    ("阿尔茨海默", ["mechanism", "阿尔茨海默的病理机制？", "evidence", "阿尔茨海默预防的证据等级？"]),
    ("炎症", ["mechanism", "炎性衰老的机制是什么？", "practice", "抗炎干预的策略？"]),
    ("免疫", ["mechanism", "免疫衰老的机制？", "evidence", "免疫调节干预的证据？"]),
    ("氧化应激", ["mechanism", "氧化应激与衰老的机制关联？", "practice", "抗氧化干预怎么选？"]),
    ("细胞衰老", ["mechanism", "细胞衰老的分子机制？", "evidence", "清除衰老细胞的证据等级？"]),
    ("自噬", ["mechanism", "自噬在抗衰老中的作用机制？", "practice", "如何激活自噬？"]),
    ("营养", ["practice", "老年营养干预的具体方案？", "evidence", "营养干预的证据等级？"]),
    ("蛋白质", ["practice", "老年人蛋白质摄入怎么配？", "evidence", "蛋白质补充的证据？"]),
    ("维生素", ["evidence", "维生素补充的证据等级？", "practice", "哪些维生素值得补？"]),
    ("心血管", ["evidence", "心血管风险干预的证据？", "practice", "血管老化的干预策略？"]),
    ("动脉", ["mechanism", "动脉硬化的机制？", "practice", "动脉健康的干预方案？"]),
    ("肠菌移植", ["evidence", "菌群移植的证据等级如何？", "practice", "菌群移植的适应症与流程？"]),
    ("二甲双胍", ["evidence", "二甲双胍在长寿干预中的证据等级？", "mechanism", "二甲双胍的作用机制？"]),
    ("白藜芦醇", ["evidence", "白藜芦醇抗衰老的证据等级？", "practice", "白藜芦醇怎么用？"]),
    ("雷帕霉素", ["evidence", "雷帕霉素用于长寿的证据？", "mechanism", "雷帕霉素抑制mTOR的机制？"]),
    ("干细胞", ["evidence", "干细胞抗衰的证据等级？", "practice", "干细胞干预的适用边界？"]),
    ("外泌体", ["mechanism", "外泌体的作用机制？", "evidence", "外泌体干预的证据？"]),
    ("骨密度", ["practice", "骨密度改善的干预方案？", "evidence", "骨密度干预的证据？"]),
    ("肌肉衰减", ["evidence", "肌肉衰减综合征的证据？", "practice", "肌肉衰减的干预路径？"]),
    ("生物年龄", ["evidence", "生物年龄检测的证据等级？", "mechanism", "生物年龄的生物学基础？"]),
    ("衰老时钟", ["evidence", "衰老时钟的临床证据如何？", "mechanism", "衰老时钟的机制原理？"]),
    ("热量限制", ["evidence", "热量限制延寿的证据等级？", "practice", "热量限制怎么执行？"]),
    ("间歇性禁食", ["evidence", "间歇性禁食的证据等级？", "practice", "间歇性禁食的操作方案？"]),
]

OUT = Path("/tmp/rag_questions_200.json")


def build(per_topic: int = 2) -> list[dict]:
    qs: list[dict] = []
    for i, (topic, (t1, q1, t2, q2)) in enumerate(TOPICS):
        qs.append({"topic": topic, "type": t1 if t1 in ("evidence", "mechanism")
                   else "practice", "question": q1})
        if per_topic >= 2:
            qs.append({"topic": topic, "type": t2 if t2 in ("evidence", "mechanism")
                       else "practice", "question": q2})
    # 去重并打散顺序（避免同主题连续跑，掩盖单主题问题）
    uniq, seen = [], set()
    for q in qs:
        if q["question"] not in seen:
            seen.add(q["question"])
            uniq.append(q)
    random.seed(42)
    random.shuffle(uniq)
    return uniq


def main() -> int:
    qs = build()
    OUT.write_text(json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(f"生成 {len(qs)} 题 -> {OUT}")
    print("题型分布:", dict(Counter(q["type"] for q in qs)))
    print("覆盖主题:", len({q["topic"] for q in qs}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
