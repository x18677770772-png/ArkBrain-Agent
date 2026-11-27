#!/usr/bin/env python3
"""
方案核验报告生成器（render_verification_report.py）

输入：plan_evidence_chain.py 产出的 JSON（含 summary / claims / contraindications）
输出：一份人可读的核验报告（Markdown + HTML→PDF）

为什么单独一个渲染器（2026-11-23）：
  引擎的职责是「算」，报告的职责是「说」。混在一起会让引擎被排版细节绑住，
  换一份方案就要改代码。分开后：引擎输出 JSON（机器可读、可回归比对），
  渲染器吃 JSON（换模板/换语言/换排版都不用碰引擎）。

报告的价值在于**列处置而不是列证据**：
  证据清单谁都能生成，核验报告必须回答「哪一条要改、为什么、改成什么」。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

# 处置口径 → 视觉标记与颜色
ACTION_STYLE = {
    "converge":   ("✅", "可保留", "#1a7f37"),
    "diverge":    ("❌", "证据与方案相反", "#cf222e"),
    "mixed":      ("🔶", "证据方向混杂", "#9a6700"),
    "insufficient": ("⚠️", "证据不足以判方向", "#6e7781"),
    "no_evidence": ("⬜", "库内无相关证据", "#8c959f"),
    # 权限/方法论类判断：文献不讲「谁来做」，不产出假 diverge
    "not_applicable": ("ℹ️", "此类判断不适用方向核验", "#57606a"),
    # 审核通道失败：技术故障，不得当成「证据不足」（429 限流/欠费/密钥）
    "audit_failed": ("🛑", "审核通道失败，核验未完成（结论无效）", "#a40e26"),
}
VERDICT_STYLE = {
    "support": ("✅ 支持", "#1a7f37"),
    "refute": ("❌ 反驳", "#cf222e"),
    "irrelevant": ("⬜ 无关", "#8c959f"),
    "unsure": ("❓ 无法判断", "#9a6700"),
    "error": ("💥 审核失败", "#cf222e"),
    "ok": ("✅ 主题相关", "#1a7f37"),
    "partial": ("🔶 部分相关", "#9a6700"),
    "wrong": ("❌ 主题无关", "#cf222e"),
}


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_markdown(data: dict) -> str:
    spec = data.get("spec") or {}
    meta = spec.get("meta") or {}
    s = data.get("summary") or {}
    claims = data.get("claims") or []
    contras = data.get("contraindications") or []
    # 待临床裁定项：{议题编号: 说明}。来自 spec 的 pending_rulings，
    # 表达的是「引擎判了，但结论取决于方案本意，需人定口径」。
    # 两处都读：引擎写进 meta.pending_rulings，旧结果文件可能挂在 spec 顶层
    pending = (spec.get("pending_rulings")
               or (spec.get("meta") or {}).get("pending_rulings") or {})
    L: list[str] = []

    L.append(f"# 方案证据链核验报告 · {meta.get('title') or s.get('spec_id')}")
    L.append("")
    L.append(f"> 规格 `{s.get('spec_id')}`｜审核模式 `{s.get('audit_mode')}`"
             f"｜生成 `{data.get('generated_at')}`")
    L.append("")
    if meta.get("source_note"):
        L.append("> " + " ".join(meta["source_note"].split()))
        L.append("")

    # ---------- 一、结论摘要 ----------
    L.append("## 一、结论摘要")
    L.append("")
    # ⚠️ 通道失败必须打在摘要最前面：此时任何方向结论都不可信，
    #   排在处置表后面会被读者当成普通「证据不足」略过（2026-11-23 实测踩过）。
    if s.get("audit_failed"):
        L.append(f"> 🛑 **核验未完成**：{len(s['audit_failed'])} 条议题的审核通道失败"
                 f"（{', '.join(s['audit_failed'])}）。")
        L.append("> 这不是「证据不足」，是判定根本没做出来。"
                 "先修通道（限流需退避重试、欠费需换账号），清缓存重跑后再看结论。")
        L.append("")
    L.append("| 处置 | 议题数 | 议题 |")
    L.append("|---|---|---|")
    for act_key in ("must_fix", "needs_review", "keep", "weak_or_no_evidence",
                    "audit_failed", "not_applicable"):
        ids = s.get(act_key) or []
        label = {"must_fix": "⚠️ 必须修订", "needs_review": "🔍 需人工复核",
                 "keep": "✅ 可保留", "weak_or_no_evidence": "⬜ 证据不足/无证据",
                 "audit_failed": "🛑 核验未完成（审核通道失败，结论无效）",
                 "not_applicable": "ℹ️ 不适用方向核验（权限/方法论类）"}[act_key]
        # 待裁定的议题要单独标出来 —— 否则「必须修订 2 条」看起来像 2 条已确认，
        # 而它们其实都取决于方案本意（2026-11-24）
        pend_ids = [x for x in ids if x in pending or x.split("-")[0] in pending]
        if pend_ids:
            rest = [x for x in ids if x not in pend_ids]
            cell = "；".join(filter(None, [
                f"🟡 {'、'.join(pend_ids)}（待裁定，见一节末）" if pend_ids else "",
                ", ".join(rest) if rest else "",
            ]))
            L.append(f"| {label} | {len(rest)}（+{len(pend_ids)} 待裁定） | {cell} |")
        else:
            L.append(f"| {label} | {len(ids)} | {', '.join(ids) if ids else '—'} |")
    L.append("")
    ev = s.get("evidence_verdicts") or {}
    L.append(f"**证据方向分布**：" + "；".join(
        f"{VERDICT_STYLE.get(k, (k, ''))[0]} {v} 条" for k, v in ev.items()))
    if pending:
        L.append("")
        L.append(f"> 🟡 **{len(pending)} 条结论待临床裁定**："
                 f"{', '.join(pending)}。")
        L.append("> 这些议题的「支持/反驳」已按现有证据算完，"
                 "但最终定论取决于**方案本意**（人群界定、干预手段边界），"
                 "属医学判断，不由引擎决定。**定论前不要据此修改方案。**")
    if s.get("contaminated_judgments"):
        L.append("")
        L.append(f"**⚠️ 受外部材料污染的判定**：{s['contaminated_judgments']} 条"
                 f"（∈ {', '.join(s.get('contaminated_claims') or [])}）"
                 "—— 这些判定依据来自网络而非该文献本身，已排除出方向计票。")
    L.append("")

    # ---------- 二、逐条核验 ----------
    L.append("## 二、逐条核验")
    L.append("")
    for c in claims:
        con = c.get("consistency") or {}
        mark, label, _color = ACTION_STYLE.get(con.get("verdict"), ("?", "未知", "#000"))
        L.append(f"### {mark} {c['id']}")
        L.append("")
        L.append(f"- **方案判断**：{c.get('question') or ''}")
        L.append(f"- **方案做法**：{c.get('plan_action') or c.get('expect') or ''}")
        L.append(f"- **方案位置**：{c.get('plan_ref') or ''}"
                 f"｜**严重度**：{c.get('severity') or '-'}")
        L.append(f"- **核验结论**：**{label}** → {con.get('action') or ''}")
        # ⚠️ 「待裁定」必须显式标出（2026-11-24 新增）：
        #   核验引擎给的是「按现有证据和判据算出来的结论」，但有些结论取决于
        #   **方案本意**（医学口径），引擎无权替人决定。这类议题若不加标注，
        #   报告读者会把「❌ 必须修订」当成已确认结论，去改一份其实没错的方案。
        pend = pending.get(c["id"]) or pending.get(c["id"].split("-")[0])
        if pend:
            L.append(f"- **待临床裁定**：{pend}")
        L.append(f"- **证据分布**：支持 {con.get('support', 0)}｜反驳 {con.get('refute', 0)}"
                 f"｜无关 {con.get('irrelevant', 0)}｜无法判断 {con.get('unsure', 0)}"
                 f"｜污染 {con.get('contaminated', 0)}")
        if c.get("known_tension"):
            L.append(f"- **已知张力**：{' '.join(c['known_tension'].split())}")
        L.append("")
        if not c.get("ranked"):
            L.append("> 库内无召回证据。**这不等于方案错**，也不等于方案对 —— "
                     "只是这个判断在现有语料里没有直接支撑，报告里必须如实标注。")
            L.append("")
            continue
        L.append("| # | 文献 | 期刊/年 | 分 | 方向 |")
        L.append("|---|---|---|---|---|")
        for i, it in enumerate(c["ranked"], 1):
            vmark = VERDICT_STYLE.get(it.get("audit_verdict"), ("?", ""))[0]
            t = _esc((it.get("title") or "")[:62])
            jr = _esc(it.get("journal") or "—")
            yr = it.get("year") or ""
            sc = it.get("score")
            tag = " 🧪" if it.get("audit_contaminated") else ""
            L.append(f"| {i} | {t} | {jr} {yr} | {sc} | {vmark}{tag} |")
        L.append("")
        # 只要反驳/无法判断的，把理由原文贴出来 —— 这两类是必须看的
        interesting = [it for it in c["ranked"]
                       if it.get("audit_verdict") in ("refute", "unsure", "wrong")]
        if interesting:
            L.append("<details><summary>反驳 / 无法判断的证据理由（点开）</summary>")
            L.append("")
            for it in interesting:
                L.append(f"**{_esc((it.get('title') or '')[:70])}**"
                         f"（{VERDICT_STYLE.get(it.get('audit_verdict'), ('?',))[0]}）")
                for r in (it.get("audit_reasons") or []):
                    L.append(f"> {' '.join(r.split())[:400]}")
                L.append("")
            L.append("</details>")
            L.append("")

    # ---------- 三、禁忌项 ----------
    if contras:
        L.append("## 三、禁忌项核验（方案的「不许做」站不站得住）")
        L.append("")
        L.append("| 禁忌 | 级别 | 结论 | 支持/反驳 |")
        L.append("|---|---|---|---|")
        for c in contras:
            con = c.get("consistency") or {}
            mark = ACTION_STYLE.get(con.get("verdict"), ("?",))[0]
            L.append(f"| {_esc(c.get('statement') or c['id'])} | {c.get('level')} | "
                     f"{mark} {con.get('label') or '-'} | "
                     f"{con.get('support', 0)}/{con.get('refute', 0)} |")
        L.append("")

    # ---------- 四、未复原 ----------
    unrec = spec.get("unrecoverable") or []
    if unrec:
        L.append("## 四、未能核验的部分（必须显式列出）")
        L.append("")
        L.append("这些是原方案里有、但本轮拿不到原文的判断。**没核验 ≠ 核验通过**——"
                 "不列出来，报告就会虚报覆盖率。")
        L.append("")
        for u in unrec:
            L.append(f"- **{u.get('item')}**")
            if u.get("known"):
                L.append(f"  - 已知：{' '.join(str(u['known']).split())}")
            if u.get("missing"):
                L.append(f"  - 缺失：{' '.join(str(u['missing']).split())}")
            if u.get("needs"):
                L.append(f"  - 补齐方式：{u['needs']}")
        L.append("")

    # ---------- 五、方法说明 ----------
    L.append("## 五、方法与判据（这一节决定上面结论有多少可信度）")
    L.append("")
    L.append("| 环节 | 口径 |")
    L.append("|---|---|")
    L.append("| 判据分离 | 主题相关度（topical）/ 结论支撑度（support）/ **结论方向（direction）** 三者互不替代 |")
    L.append("| 核验用哪个 | `direction`：只问「这篇文献自己的结论，与方案判断方向一致还是相反」 |")
    L.append("| 为什么不用 support | 它会联网拿指南判万方文献，「文献没讲指南那条」全被记 wrong（v7 实测 24 条） |")
    L.append("| 为什么不用 topical | 它只判同不同话题，「方案说先根除」遇上「联合使用更好」的文献照样判 ok——标签不衡量方向 |")
    L.append("| 污染检测 | 理由里出现 `^[n]^` 引用标记 ⇒ 判定依据来自网络而非该文献，单独统计并排除出计票 |")
    L.append("| 汇总口径 | 议题级按「反驳 > 支持 ⇒ diverge」判，而非只看 Top1 |")
    L.append("| 严重度闸门 | `severity=high` 且方向冲突 ⇒ 必须修订；否则 ⇒ 需人工复核 |")
    L.append("| 无证据 | 召回为空 ⇒ 标「库内无相关证据」，不得当作「已被证据支持」 |")
    L.append("")

    return "\n".join(L)


HTML_TPL = """<!doctype html><html><head><meta charset="utf-8">
<style>
@page {{ size: A4; margin: 16mm 14mm; }}
body {{ font-family: "Noto Sans CJK SC","Noto Sans SC",sans-serif; font-size: 12pt;
       line-height: 1.75; color:#1f2328; }}
h1 {{ font-size: 20pt; border-bottom: 3px solid #cf222e; padding-bottom:8px; }}
h2 {{ font-size: 15pt; margin-top: 26px; border-left: 5px solid #0969da; padding-left:10px; }}
h3 {{ font-size: 13pt; margin-top: 20px; }}
table {{ border-collapse: collapse; width:100%; margin: 10px 0; font-size:10.5pt; }}
th {{ background:#f6f8fa; text-align:left; }}
th,td {{ border:1px solid #d0d7de; padding:6px 9px; vertical-align:top; }}
/* 摘要表首列「处置」给足宽度，第二列「议题数」窄而不断行（2026-11-24 排版修正） */
td:first-child {{ min-width: 22%; }}
td:nth-child(2) {{ white-space: nowrap; min-width: 9%; }}
/* 证据表：标题列吃满剩余宽度，避免期刊/分数列被挤窄 */
table tr td:nth-child(2) {{ width: auto; }}
blockquote {{ background:#f6f8fa; border-left:4px solid #9a6700; margin:8px 0;
             padding:8px 12px; font-size:10.5pt; color:#57606a; }}
details {{ margin: 8px 0; }}
code {{ background:#f6f8fa; padding:1px 4px; border-radius:3px; }}
</style></head><body>{body}</body></html>"""


def md_to_html(md: str) -> str:
    """极简 Markdown→HTML（只支持本报告用到的语法，不引第三方库）。"""
    import re
    lines = md.split("\n")
    out: list[str] = []
    in_table = False
    in_code = False
    in_details = False
    for ln in lines:
        if ln.strip().startswith("```"):
            in_code = not in_code
            out.append("<pre><code>" if in_code else "</code></pre>")
            continue
        if in_code:
            out.append(_esc(ln))
            continue
        if ln.strip().startswith("<details>"):
            in_details = True
            out.append(ln)
            continue
        if ln.strip().startswith("</details>"):
            in_details = False
            out.append(ln)
            continue
        if in_details:
            ln = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(ln).replace("&amp;", "&"))
            out.append(ln if ln.strip() else "<br>")
            continue
        if ln.startswith("|"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if set("".join(cells)) <= set("-: "):
                continue
            if not in_table:
                out.append("<table>")
                in_table = True
                out.append("<tr>" + "".join(f"<th>{c}</th>" for c in cells) + "</tr>")
            else:
                out.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        if ln.startswith("### "):
            out.append(f"<h3>{_esc(ln[4:])}</h3>")
        elif ln.startswith("## "):
            out.append(f"<h2>{_esc(ln[3:])}</h2>")
        elif ln.startswith("# "):
            out.append(f"<h1>{_esc(ln[2:])}</h1>")
        elif ln.startswith("> "):
            out.append(f"<blockquote>{_esc(ln[2:])}</blockquote>")
        elif ln.startswith("- "):
            out.append(f"<li>{_esc(ln[2:])}</li>")
        elif ln.strip():
            out.append(f"<p>{_esc(ln)}</p>")
    if in_table:
        out.append("</table>")
    body = "\n".join(out)
    body = body.replace("<li>", "<ul><li>", 1) if "<li>" in body else body
    return HTML_TPL.format(body=body)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("用法: render_verification_report.py <核验JSON> [输出前缀]")
    src = Path(sys.argv[1])
    data = json.loads(src.read_text(encoding="utf-8"))
    stem = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_suffix("")

    md = render_markdown(data)
    md_path = Path(f"{stem}.md")
    md_path.write_text(md, encoding="utf-8")
    html_path = Path(f"{stem}.html")
    html_path.write_text(md_to_html(md), encoding="utf-8")
    print(f"报告已写:\n  {md_path}\n  {html_path}")


if __name__ == "__main__":
    main()
