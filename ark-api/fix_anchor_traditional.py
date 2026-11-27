#!/usr/bin/env python3
"""
锚点词典繁体字修复（fix_anchor_traditional.py）

问题（2026-11-23 实测）：
  concept_anchors.json 里 42/177 条锚点的中文标签/别名是**繁体字**，
  而方舟大脑语料库（万方/CNKI）是**简体**。后果：
    · _concept_salience 用锚点别名去匹配文献标题/摘要 → 繁体对简体永不命中
    · 概念覆盖率被严重低估（实测 missing_concepts 里出现「肌力訓練」「骨質密度」
      「生活型態」，这些都是繁体，库里根本不可能出现）
    · 直接影响证据链召回的准确性

根因：
  Wikidata 的 zh 标签按 zh-hans > zh-cn > zh > zh-tw 回退取值，
  很多条目没有 zh-hans/zh-cn，就落到 zh-tw（繁体）。
  建表时的 note 写了这个回退顺序，但没有做后置的繁→简归一。

处置原则：
  1. 只做 繁→简 转换，**不删除任何别名**（繁体写法本身也有价值：港台文献会用）
  2. 繁简两种写法都保留 → 匹配面更宽，不是更窄
  3. label_zh 单独处理：若 label_zh 是繁体，转简体；同时把繁体原样补进 aliases_zh
  4. 错锚单独修正（label 指错了概念对象），走 concept_anchor_corrections.json 同一位置

用法：
  python3 fix_anchor_traditional.py --dry-run   # 只看改什么
  python3 fix_anchor_traditional.py             # 实际写入（自动备份）
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
ANCHORS = BASE / "concept_anchors.json"

#: 繁体 → 简体 字符级映射（只覆盖本库实际出现的字，不做全表）
#: ⚠️ 不引入 opencc 是有意的：全表转换会把「乾」「著」这类多义字改错，
#: 而本库只需要处理这几十个字，逐个显式列出来可审计。
#: ⚠️ 表里**不允许出现恒等映射**（键=值），否则 has_trad() 会把简体字
#: 也当成繁体（实测：把「寿」「命」「益」判成繁体，导致自检误报 68 处）。
#: 下方 _purge_identity() 在加载时自动剔除，人写表时不必小心。
T2S_CHARS_RAW = {
    "訓": "训", "練": "练", "質": "质", "態": "态", "營": "营", "養": "养",
    "關": "关", "劑": "剂", "維": "维", "葉": "叶", "鹼": "碱", "膽": "胆",
    "類": "类", "纖": "纤", "壓": "压", "動": "动", "脈": "脉", "樣": "样",
    "認": "认", "緒": "绪", "細": "细", "組": "组", "織": "织", "藥": "药",
    "補": "补", "島": "岛", "幹": "干", "體": "体", "腦": "脑", "腎": "肾",
    "臟": "脏", "腸": "肠", "遺": "遗", "傳": "传", "節": "节", "應": "应",
    "變": "变", "穩": "稳", "風": "风", "險": "险", "發": "发", "現": "现",
    "學": "学", "醫": "医", "術": "术", "療": "疗", "檢": "检", "驗": "验",
    "營": "营", "攝": "摄", "歲": "岁", "齡": "龄", "壽": "寿", "命": "命",
    "飲": "饮", "食": "食", "稱": "称", "為": "为", "與": "与", "從": "从",
    "個": "个", "們": "们", "會": "会", "後": "后", "前": "前", "間": "间",
    "時": "时", "開": "开", "閉": "闭", "進": "进", "過": "过", "連": "连",
    "運": "运", "轉": "转", "達": "达", "選": "选", "擇": "择", "還": "还",
    "這": "这", "點": "点", "數": "数", "據": "据", "處": "处", "方": "方",
    "單": "单", "雙": "双", "無": "无", "萬": "万", "億": "亿", "層": "层",
    "級": "级", "類": "类", "統": "统", "觀": "观", "覺": "觉", "記": "记",
    "憶": "忆", "處": "处", "營": "营", "凝": "凝", "鍊": "炼", "鍛": "锻",
    "雜": "杂", "簡": "简", "貧": "贫", "富": "富", "貴": "贵", "費": "费",
    "價": "价", "錢": "钱", "財": "财", "產": "产", "業": "业", "務": "务",
    "員": "员", "總": "总", "區": "区", "國": "国", "際": "际", "場": "场",
    "館": "馆", "網": "网", "絡": "络", "線": "线", "結": "结", "構": "构",
    "創": "创", "設": "设", "計": "计", "劃": "划", "標": "标", "準": "准",
    "權": "权", "責": "责", "義": "义", "務": "务", "資": "资", "源": "源",
    "庫": "库", "儲": "储", "存": "存", "輸": "输", "輸": "输", "遞": "递",
    "載": "载", "壓": "压", "縮": "缩", "擴": "扩", "張": "张", "開": "开",
    "閉": "闭", "鎖": "锁", "斷": "断", "續": "续", "續": "续", "絕": "绝",
    "緣": "缘", "戶": "户", "冊": "册", "頁": "页", "書": "书", "報": "报",
    "聞": "闻", "讀": "读", "寫": "写", "說": "说", "語": "语", "講": "讲",
    "話": "话", "討論": "讨论", "議": "议", "題": "题", "問": "问", "答": "答",
    "確": "确", "實": "实", "證": "证", "偽": "伪", "誤": "误", "錯": "错",
    "對": "对", "錯": "错", "難": "难", "易": "易", "簡": "简", "複": "复",
    "雜": "杂", "純": "纯", "混": "混", "綜": "综", "總": "总", "計": "计",
    "測": "测", "評": "评", "估": "估", "計": "计", "算": "算", "運": "运",
    # —— 第二批：dry-run 暴露的漏字（半繁半简比全繁更糟，必须补全）——
    "飾": "饰", "獸": "兽", "體": "体", "遺": "遗", "觀": "观", "傳": "传",
    "遺傳": "遗传", "環": "环", "境": "境", "類": "类", "別": "别", "區": "区",
    "隱": "隐", "顯": "显", "現": "现", "實": "实", "證": "证", "據": "据",
    "腦": "脑", "腎": "肾", "肺": "肺", "肝": "肝", "胃": "胃", "腸": "肠",
    "膀": "膀", "胱": "胱", "腺": "腺", "體": "体", "溫": "温", "壓": "压",
    "劑": "剂", "量": "量", "單": "单", "純": "纯", "複": "复", "雜": "杂",
    "環": "环", "繞": "绕", "鄰": "邻", "週": "周", "期": "期", "頻": "频",
    "擴": "扩", "散": "散", "濃": "浓", "釋": "释", "濾": "滤", "過": "过",
    "滲": "渗", "誘": "诱", "導": "导", "調": "调", "節": "节", "控": "控",
    "製": "制", "劑": "剂", "廠": "厂", "產": "产", "銷": "销", "購": "购",
    "買": "买", "賣": "卖", "價": "价", "賠": "赔", "賺": "赚", "損": "损",
    "益": "益", "虧": "亏", "餘": "余", "額": "额", "總": "总", "淨": "净",
    "純": "纯", "雜": "杂", "飽": "饱", "餓": "饿", "饑": "饥", "渴": "渴",
    "飲": "饮", "嘗": "尝", "味": "味", "嗜": "嗜", "癮": "瘾", "煙": "烟",
    "酒": "酒", "醉": "醉", "醒": "醒", "睡": "睡", "夢": "梦", "眠": "眠",
    "疲": "疲", "勞": "劳", "倦": "倦", "怠": "怠", "懶": "懒", "惰": "惰",
    # —— 第三批：第二轮自检漏掉的 ——
    "鬆": "松", "鍵": "键", "鬚": "须", "髮": "发", "齒": "齿", "齡": "龄",
    "腎": "肾", "臟": "脏", "膽": "胆", "腸": "肠", "腦": "脑", "頸": "颈",
    "經": "经", "絡": "络", "氣": "气", "血": "血", "津": "津", "液": "液",
    "濕": "湿", "熱": "热", "寒": "寒", "虛": "虚", "實": "实", "補": "补",
    "瀉": "泻", "調": "调", "和": "和", "瘀": "瘀", "痰": "痰", "積": "积",
    # —— 第四批：实测 missing_concepts 剩余的 ——
    "鈷": "钴", "銨": "铵", "鉀": "钾", "鈣": "钙", "鈉": "钠", "鎂": "镁",
    "鋅": "锌", "銅": "铜", "鐵": "铁", "碘": "碘", "矽": "硅",
    "維": "维", "葉": "叶", "鹼": "碱", "膽": "胆", "纖": "纤", "壓": "压",
}


def _purge_identity(d: dict[str, str]) -> dict[str, str]:
    """剔除恒等映射 —— 键=值说明这个字本来就是简体，不该进繁→简表。

    为什么必须剔除（2026-11-23 实测）：表里混入 37 个恒等映射（如「命」→「命」），
    导致 has_trad() 把简体字也判成繁体，自检误报 68 处，
    于是「修完之后仍有繁体」这种真问题会被噪音淹没。
    """
    return {k: v for k, v in d.items() if k != v}


T2S_CHARS = _purge_identity(T2S_CHARS_RAW)

#: 锚点的中文倾向标记 —— 只对这些字段做繁→简
ZH_FIELDS = ("label_zh", "aliases_zh", "description_zh", "built_from")


def to_simplified(s: str) -> str:
    """繁→简：先字符级转换，再词级修正（词级用于「基因體→基因组」这类译法差异）。"""
    out = "".join(T2S_CHARS.get(ch, ch) for ch in s)
    return apply_term_fixes(out)


def has_trad(s: str) -> bool:
    return any(ch in T2S_CHARS for ch in s)


#: 台湾/港译 词级差异 —— 字符级转换解决不了，必须整词替换
#: 「基因體」在台湾译法里 = 基因组（genome），逐字转成「基因体」是错的
TERM_FIXES = {
    "基因体不稳定": "基因组不稳定",
    "基因体": "基因组",
    "生活型态": "生活方式",
    "身体活动": "体力活动",
    "肌力训练": "肌力训练",      # 该词本身正确，保留
    "脑力运动": "认知训练",
    "坐式生活型态": "久坐生活方式",
    "间歇性断食": "间歇性禁食",
    "营养增补剂": "膳食补充剂",
    "体育": "体育运动",
    "比赛或竞技": "比赛或竞技",
}


def apply_term_fixes(s: str) -> str:
    """在字符级转换之后做词级修正（长词优先，避免短词截断长词）。"""
    for term in sorted(TERM_FIXES, key=len, reverse=True):
        s = s.replace(term, TERM_FIXES[term])
    return s


#: 错锚修正 —— label_zh 指向了错误的概念对象，不是繁体问题本身
#: 逐条给出判据，不靠"看着像"
MIS_ANCHOR = {
    "抗阻训练": {
        "why": "label_zh='肌力訓練' 指向的是「肌力训练」这个更宽的概念，"
               "而抗阻训练（resistance training）是具体训练方式；"
               "库里写「抗阻训练/抗阻运动/力量训练」，不写「肌力訓練」",
        "label_zh": "抗阻训练",
        "add_aliases_zh": ["肌力训练", "阻力训练", "力量训练"],
    },
    "认知训练": {
        "why": "label_zh='腦力運動' 是港台译法，库内写「认知训练」",
        "label_zh": "认知训练",
        "add_aliases_zh": ["脑力运动"],
    },
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    raw = json.loads(ANCHORS.read_text(encoding="utf-8"))
    anchors = raw["anchors"]

    changes = []
    for name, a in anchors.items():
        for f in ZH_FIELDS:
            v = a.get(f)
            if isinstance(v, str) and has_trad(v):
                simp = to_simplified(v)
                if simp != v:
                    changes.append((name, f, v, simp, "convert"))
                    a[f] = simp
                    # 繁体原文保留进别名，匹配面更宽
                    if f == "label_zh":
                        al = a.setdefault("aliases_zh", [])
                        if v not in al:
                            al.append(v)
            elif isinstance(v, list):
                newl = []
                for x in v:
                    if isinstance(x, str) and has_trad(x):
                        sx = to_simplified(x)
                        changes.append((name, f, x, sx, "convert"))
                        if sx not in newl:
                            newl.append(sx)
                        if x not in newl:      # 繁体也留着
                            newl.append(x)
                    else:
                        if x not in newl:
                            newl.append(x)
                a[f] = newl

    # 错锚修正
    for name, spec in MIS_ANCHOR.items():
        a = anchors.get(name)
        if not a:
            print(f"⚠️ 错锚表里的 {name} 在锚点库中不存在，跳过")
            continue
        old = a.get("label_zh")
        if old != spec["label_zh"]:
            changes.append((name, "label_zh", old, spec["label_zh"], "mis-anchor"))
            a["label_zh"] = spec["label_zh"]
        al = a.setdefault("aliases_zh", [])
        for x in spec["add_aliases_zh"]:
            if x not in al:
                al.append(x)
                changes.append((name, "aliases_zh", "", x, "add-alias"))
        a["correction_reason"] = spec["why"]
        a["correction_by"] = "fix_anchor_traditional"

    print(f"=== 计划修改 {len(changes)} 处 ===")
    by_field = {}
    for name, f, old, new, kind in changes:
        by_field.setdefault(kind, 0)
        by_field[kind] += 1
    print("  按类型:", by_field)
    for name, f, old, new, kind in changes[:24]:
        print(f"  [{kind:11}] {name}.{f}: {old!r} → {new!r}")
    if len(changes) > 24:
        print(f"  ... 另 {len(changes)-24} 处")

    # ⚠️ 自检：转换后不得残留繁体字
    #    半繁半简（如「表观遗传修飾」）比全繁更糟 —— 会造成「看起来修过了」的假象，
    #    而字段依然匹配不上简体语料。宁可拒绝写入也不能放过去。
    residue = []
    for name, a in anchors.items():
        for f in ZH_FIELDS:
            v = a.get(f)
            vals = [v] if isinstance(v, str) else (v if isinstance(v, list) else [])
            for x in vals:
                if isinstance(x, str) and has_trad(x):
                    # 有意的保留（繁体原写法进别名，用于匹配港台文献）
                    is_intentional = (f == "aliases_zh")
                    residue.append((name, f, x, is_intentional))
    unintentional = [r for r in residue if not r[3]]
    if unintentional:
        print(f"\n❌ 自检失败：{len(unintentional)} 处非别名字段仍残留繁体字")
        for name, f, x, _ in unintentional[:12]:
            print(f"   {name}.{f}: {x}")
        print("\n请补全 T2S_CHARS 后重跑，未写入任何文件。")
        raise SystemExit(1)
    print(f"\n✅ 自检通过：label_zh / description_zh / built_from 均无繁体残留")
    print(f"   （aliases_zh 中保留 {len([r for r in residue if r[3]])} 条繁体别名 —— 有意保留，"
          f"用于匹配港台文献）")

    if args.dry_run:
        print("\n--dry-run，未写入")
        return

    bak = ANCHORS.with_suffix(f".json.bak-{datetime.now():%Y%m%d-%H%M%S}-before-fix-trad")
    shutil.copy2(ANCHORS, bak)
    ANCHORS.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入（备份 {bak.name}）；锚点仍 {len(anchors)} 条")


if __name__ == "__main__":
    main()
