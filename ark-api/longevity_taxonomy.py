"""长寿医学主题词表 —— 语料相关性判据（金字塔五层 + 12 衰老标志）

【为什么需要这个文件】
原 `wfdata_tiering.py` 用「期刊分类号首选是 R 类」做医学门槛，导致 15,428 条
非 R 类期刊上的长寿医学文献被误剔（误判档案见第二大脑 20_项目/方舟大脑/）。

我第一版修正方案想改成「论文自身 class_codes 任一含 R 即可」，**实测无效**：
  A 层已入库 600 条样本：class_codes 含 R = 100%
  rejected   600 条样本：class_codes 含 R = 100%
两组都是 100%，判据区分不出任何东西。根因是查询式本身已带 `AND MachinedClassCode:R*`，
抓回来的必然全含 R —— 原代码注释里的这条警告，我第一版方案没读到。

【最终判据】内容相关性，而非分类号：
  实测 pcc 非 R 类的 15,428 条中，命中本词表的 14,781 条（95.8%），
  不命中 647 条（4.2%，如"深空探测学报-空间温室灯组件"、"食品工业科技-大米肽氨基酸测定"）。
  区分度足够，且这是"内容是否属于长寿医学"的直接判断，不是代理指标。

【词表组织】按 Longevity Pyramid 五层 + 12 项衰老标志分层，
这样命中不仅能"收回来"，还能直接打上"属于金字塔哪一层"的标签，
供后续分层检索与训练配比使用。
"""
from __future__ import annotations

# ============================================================
# 一、金字塔分层关键词（研究依据：Front Aging 2024;5:1495029）
# ============================================================

# 第 1 层基座：诊断与分析
PYRAMID_L1_DIAGNOSTICS = (
    "生物标志物", " biomarkers", "生物年龄", "biological age", "衰老时钟",
    "甲基化年龄", "表观遗传时钟", "端粒长度", "telomere length",
    "可穿戴", "wearable", "连续监测", "生物电阻抗", "体成分",
    "血液标志物", "炎性因子", "hs-CRP", "IL-6", "TNF",
    "糖化血红蛋白", "HbA1c", "胰岛素抵抗指数", "HOMA-IR",
    "维生素D", "同型半胱氨酸", "氧化应激指标", "SOD", "MDA",
    "线粒体功能检测", "肌力", "握力", "步速", "坐立试验",
)

# 第 2 层：生活方式干预（运动学 / 营养学 / 心理学 / 睡眠）
PYRAMID_L2_LIFESTYLE = (
    # 运动学
    "运动", "有氧", "抗阻", "力量训练", "训练", "锻炼", "体育活动",
    "步行", "步行速度", "体力活动", "physical activity", "exercise",
    "运动处方", "平衡训练", "柔韧", "心肺适能",
    # 营养与饮食
    "饮食", "膳食", "营养干预", "营养素", "蛋白质摄入", "热量限制",
    "间歇性禁食", "地中海饮食", "生酮饮食", "膳食模式", "补充",
    "维生素", "微量元素", "氨基酸", "多不饱和脂肪酸", "Omega-3",
    "膳食纤维", "钠摄入", "饮水量",
    # 睡眠
    "睡眠", "失眠", "睡眠质量", "昼夜节律", "睡眠时长", "睡眠障碍",
    "睡眠呼吸暂停", "褪黑素",
    # 心理与压力
    "心理", "抑郁", "焦虑", "压力", "应激", "心理干预", "正念",
    "认知行为", "情绪", "生活质量", "幸福感",
    # 社会与行为
    "社会支持", "社交", "孤独", "健康素养", "依从性", "行为干预",
    "健康管理", "生活方式",
)

# 第 3 层：膳食补充剂
PYRAMID_L3_SUPPLEMENTS = (
    "补充剂", "保健品", "膳食补充", "supplement", "营养补充剂",
    "维生素D补充", "钙剂", "蛋白粉", "乳清蛋白", "肌酸", "谷氨酰胺",
    "益生菌", "益生元", "合生元", "后生元", "菌群移植",
    "辅酶Q10", "NAD前体", "NMN", "NR", "烟酰胺", "白藜芦醇",
    "姜黄素", "槲皮素", "花青素", "多酚", "黄酮", "皂苷", "多糖",
    "胶原蛋白", "透明质酸", "软骨素", "氨糖", "鱼油", "虾青素",
    "人参", "黄芪", "灵芝", "枸杞", "当归", "中药复方",
    "抗氧化剂", "复合维生素", "微量元素补充",
)

# 第 4 层：药物与非药物干预
PYRAMID_L4_PHARM = (
    "药物", "药物治疗", "药理", "临床用药", "剂量", "疗程", "疗效",
    "随机对照", "RCT", "双盲", "安慰剂",
    "二甲双胍", "metformin", "GLP-1", "司美格鲁肽", "雷帕霉素",
    "rapamycin", "阿卡波糖", "他汀", "SGLT2", "激素替代",
    "高压氧", "hyperbaric", "氧疗", "光疗", "激光",
    "物理治疗", "康复训练", "电刺激", "热疗", "针灸",
    "雷射", "射频", "超声治疗", "冲击波",
)

# 第 5 层：实验性策略
PYRAMID_L5_EXPERIMENTAL = (
    "干细胞", "stem cell", "细胞治疗", "CRISPR", "基因编辑", "基因治疗",
    "端粒酶激活", "telomerase", "细胞重编程", "iPSC", "外泌体",
    "exosome", "细胞因子疗法", "免疫细胞", "NK细胞", "CAR-T",
    "器官再生", "组织工程", "3D打印", "类器官", "年轻血浆",
    "parabiosis", "异体移植", "基因递送",
)

# ============================================================
# 二、12 项衰老标志关键词（研究依据：López-Otín et al., Cell 2023;186:243-278）
# ============================================================

HALLMARK_GENOMIC_INSTABILITY = (
    "基因组不稳定", "DNA损伤", "DNA修复", "双链断裂", "突变累积",
    "基因组稳定性", "8-OHdG", "微核",
    # ⚠️ 英文关键词必须补（2026-11-16 实测）：原表纯中文，
    # 在 PMC 英文语料上该标志命中率只有 0.3% ——
    # 「DNA damage response as a driver of PD-L1 expression in cellular senescence」
    # 「Preserving genome integrity to combat cardiac aging」
    # 这类文章的核心词全是英文，一个都没打上。
    "genomic instability", "DNA damage", "DNA repair", "double-strand break",
    "double strand break", "DSB", "mutation accumulation", "genome integrity",
    "genome stability", "micrometastasis", "micronucleus", "8-oxodG",
    "somatic mutation", "mutational burden", "DNA lesion", "base excision repair",
    "nucleotide excision repair", "mismatch repair", "homologous recombination",
    "non-homologous end joining", "NHEJ", "PARP", "ATM", "ATR", "BRCA",
    "cGAS-STING", "complementary", "mutagenesis", "genotoxicity", "clastogen",
)
HALLMARK_TELOMERE = (
    "端粒", "telomere", "端粒酶", "telomerase", "TERT", "TERC",
    "端粒缩短", "端粒磨损",
)
HALLMARK_EPIGENETIC = (
    "表观遗传", "epigenetic", "DNA甲基化", "组蛋白", "histone",
    "染色质重塑", "乙酰化", "甲基化修饰", "表观遗传时钟",
    "非编码RNA", "microRNA", "miRNA", "lncRNA",
)
HALLMARK_PROTEOSTASIS = (
    "蛋白稳态", "proteostasis", "蛋白质折叠", "分子伴侣", "chaperone",
    "蛋白酶体", "proteasome", "泛素化", "ubiquitin", "热休克蛋白",
    "HSP", "蛋白聚集", "淀粉样",
)
HALLMARK_AUTOPHAGY = (
    "自噬", "autophagy", "巨自噬", "macroautophagy", "线粒体自噬",
    "mitophagy", "LC3", "Beclin", "ATG",
)
HALLMARK_NUTRIENT_SENSING = (
    "营养感知", "mTOR", "AMPK", "sirtuin", "SIRT1", "SIRT6",
    "胰岛素样生长因子", "IGF-1", "胰岛素信号", "热量限制",
    "caloric restriction", "代谢重编程",
)
HALLMARK_MITOCHONDRIA = (
    "线粒体", "mitochondria", "线粒体功能障碍", "ROS", "活性氧",
    "线粒体生物合成", "PGC-1α", "氧化磷酸化", "ATP合成",
    "线粒体膜电位", "电子传递链",
)
HALLMARK_SENESCENCE = (
    "细胞衰老", "cellular senescence", "衰老细胞", "p16", "p21",
    "SASP", "衰老相关分泌表型", "senolytic", "衰老细胞清除",
    "达沙替尼", "槲皮素",
    # ⚠️ 英文词形补充（2026-11-16 实测）：原表只有 "cellular senescence" 一个英文词，
    # 导致 senescence 主题 3,000 篇里 H08 覆盖率仅 15.7% —— 大量真综述打不上。
    # 反例《Hallmarks of Aging: An Autophagic Perspective》是标准衰老综述，
    # 只因摘要写 "decrease with age" / "aging" 就漏标，而 "cellular senescence"
    # 这类完整短语在摘要里出现率低得多。
    # 注意：'aging'/'ageing' 本身太泛（任何领域都有），只在**带衰老机制线索**时才算，
    # 所以这里用 senescence 词族而非裸 aging —— 裸 aging 交给 RELEVANCE_HIGH 管。
    "senescence", "senescent", "senescing",
    "senescence-associated", "senescence associated",
    "replicative senescence", "oncogene-induced senescence",
    "senotherapeutic", "senomorphics", "senolysis",
    "p16INK4a", "p16ink4a", "p21Cip1", "p16INK4A",
    "senescence marker", "senescent cell", "senescent cells",
    "premature senescence", "stress-induced premature senescence",
    "SIPS", "growth arrest", "irreversible growth arrest",
)
HALLMARK_STEM_CELL = (
    "干细胞耗竭", "干细胞", "组织再生", "再生能力", "骨髓",
    "造血干细胞", "HSC", "卫星细胞", "肌肉干细胞",
    # ⚠️ 英文补充（2026-11-16 实测：原表纯中文，PMC 英文语料命中率仅 0.9%）
    "stem cell exhaustion", "stem cell", "stem-cell", "tissue regeneration",
    "regenerative capacity", "regeneration", "bone marrow", "hematopoietic stem",
    "HSC", "satellite cell", "muscle stem cell", "mesenchymal stem", "MSC",
    "progenitor cell", "self-renewal", "stemness", "niche",
    "reprogramming", "iPSC", "induced pluripotent", "quiescence",
)
HALLMARK_COMMUNICATION = (
    "细胞间通讯", "细胞因子", "旁分泌", "内分泌", "神经内分泌",
    "信号通路", "细胞外囊泡", "间隙连接", "炎症因子网络",
    # ⚠️ 英文补充（同上，英文语料上原表命中率极低）
    "cell-cell communication", "intercellular communication", "cytokine",
    "paracrine", "endocrine", "neuroendocrine", "signaling pathway",
    "signalling pathway", "extracellular vesicle", "exosome", "gap junction",
    "inflammatory network", "secretome", "SASP", "senescence-associated secretory",
)
HALLMARK_INFLAMMATION = (
    "慢性炎症", "inflammation", "炎性衰老", "inflammaging",
    "炎症", "促炎", "抗炎", "IL-6", "TNF-α", "CRP",
    "巨噬细胞", "中性粒细胞", "免疫衰老", "免疫老化",
)
HALLMARK_DYSBIOSIS = (
    "菌群失衡", "dysbiosis", "肠道菌群", "微生物组", "microbiome",
    "微生物多样性", "肠脑轴", "肠屏障", "内毒素", "LPS",
    "短链脂肪酸", "SCFA", "粪菌移植", "FMT",
)

# ============================================================
# 三、核心领域词（判断"是否属于长寿医学大领域"的第一道筛）
# ============================================================
CORE_DOMAIN = (
    # 衰老与长寿本体
    "衰老", "老化", "增龄", "年龄相关", "长寿", "抗衰老", "抗老化",
    "延缓衰老", "健康衰老", "健康寿命", "寿限", "生命期",
    "aging", "ageing", "longevity", "senescence", "healthspan", "lifespan",
    # 老年医学与老年综合征
    "老年", "老年人", "老龄", "高龄", "老年医学", "老年病",
    "肌少症", "肌肉衰减", "sarcopenia", "衰弱", "frailty",
    "跌倒", "失能", "共病", "多病共存", "吞咽困难", "老年综合征",
    # 骨与肌肉
    "骨质疏松", "骨密度", "骨折风险", "骨代谢", "成骨", "破骨",
    "肌力", "肌肉质量", "肌肉功能", "身体成分", "体脂",
    # 代谢与内分泌
    "糖尿病", "胰岛素抵抗", "代谢综合征", "肥胖", "糖代谢",
    "脂代谢", "甲状腺", "性激素", "更年期", "围绝经期",
    # 认知与神经
    "认知功能", "认知障碍", "阿尔茨海默", "痴呆", "帕金森",
    "神经退行", "记忆力", "脑健康", "脑老化",
    # 心血管与免疫
    "心血管", "动脉硬化", "血管老化", "免疫", "免疫功能",
    "炎症", "感染",
    # 皮肤与外观老化
    "皮肤老化", "光老化", "皱纹", "皮肤屏障", "胶原",
    # 肿瘤与年龄
    "肿瘤", "癌症", "发生机制",
)

# ============================================================
# 四、必须排除的（非学术内容 / 明确无关）
# ============================================================
EXCLUDE_TITLE = (
    "通知", "稿约", "启事", "征订", "会议纪要", "勘误", "更正",
    "索引", "目录", "贺词", "简讯", "广告", "消息", "征稿", "简则",
    "鸣谢", "致读者", "致作者", "来稿", "稿酬",
)

EXCLUDE_JOURNAL = (
    # 农学林学（*注：畜牧兽医类需保留——动物衰老模型是重要研究载体*）
    "园艺", "作物", "油料", "水产", "林业", "土壤", "农业", "农学",
    "植保", "农药", "烟草", "茶叶", "蚕业", "林副特产",
    # 明确与长寿无关的工学
    "测绘", "建筑", "冶金", "纺织", "煤炭", "公路", "水利",
    "机械", "电力", "深空", "航天", "空间", "光学", "精密",
    # 经管法教
    "财会", "商业", "经济", "管理", "法律", "法学", "教育",
    "教学参考", "统计", "金融", "会计", "审计",
    # 科普生活（注意："养生"要看内容，此处只排纯科普刊）
    "健康之友", "家庭医学", "大众健康", "健康博览",
)

# ============================================================
# 五、分层标签定义（供数据集打标）
# ============================================================
LAYER_LABELS = {
    "L1_diagnostics": "金字塔1层-诊断分析",
    "L2_lifestyle": "金字塔2层-生活方式",
    "L3_supplements": "金字塔3层-膳食补充",
    "L4_pharmacological": "金字塔4层-药物非药物",
    "L5_experimental": "金字塔5层-实验性策略",
}

HALLMARK_LABELS = {
    "H01_genomic": "标志01-基因组不稳定",
    "H02_telomere": "标志02-端粒磨损",
    "H03_epigenetic": "标志03-表观遗传改变",
    "H04_proteostasis": "标志04-蛋白稳态失衡",
    "H05_autophagy": "标志05-巨自噬失能",
    "H06_nutrient": "标志06-营养感知失调",
    "H07_mitochondria": "标志07-线粒体功能障碍",
    "H08_senescence": "标志08-细胞衰老",
    "H09_stem_cell": "标志09-干细胞耗竭",
    "H10_communication": "标志10-细胞间通讯改变",
    "H11_inflammation": "标志11-慢性炎症",
    "H12_dysbiosis": "标志12-菌群失衡",
}

#: 聚合表：标签键 -> 关键词元组
PYRAMID_LAYERS = {
    "L1_diagnostics": PYRAMID_L1_DIAGNOSTICS,
    "L2_lifestyle": PYRAMID_L2_LIFESTYLE,
    "L3_supplements": PYRAMID_L3_SUPPLEMENTS,
    "L4_pharmacological": PYRAMID_L4_PHARM,
    "L5_experimental": PYRAMID_L5_EXPERIMENTAL,
}

HALLMARKS = {
    "H01_genomic": HALLMARK_GENOMIC_INSTABILITY,
    "H02_telomere": HALLMARK_TELOMERE,
    "H03_epigenetic": HALLMARK_EPIGENETIC,
    "H04_proteostasis": HALLMARK_PROTEOSTASIS,
    "H05_autophagy": HALLMARK_AUTOPHAGY,
    "H06_nutrient": HALLMARK_NUTRIENT_SENSING,
    "H07_mitochondria": HALLMARK_MITOCHONDRIA,
    "H08_senescence": HALLMARK_SENESCENCE,
    "H09_stem_cell": HALLMARK_STEM_CELL,
    "H10_communication": HALLMARK_COMMUNICATION,
    "H11_inflammation": HALLMARK_INFLAMMATION,
    "H12_dysbiosis": HALLMARK_DYSBIOSIS,
}

#: 判断内容相关时考察的文本字段（顺序无关，全部拼接后小写匹配）
CONTENT_FIELDS = ("title", "title_en", "abstract", "keywords")
