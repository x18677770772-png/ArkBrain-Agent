# P1 前端升级交付报告 · 方舟大脑主界面地基与首屏升级

- 执行：Antigravity（agy） ｜ 日期：2026-12-06 ｜ 任务书：[BRIEF-P1-20261206.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P1-20261206.md)
- 预览地址：`http://127.0.0.1:8901/index.html`

---

## 一、改动文件清单

| 文件路径 | 变更类型 | 说明 |
|---|---|---|
| [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) | 修改 | 在既有 `:root` 变量上扩展 P1 亮度/字号/间距/五色语义/四级发光/动效 token；修复首屏小于 12px 字号、发送按钮对比度、右栏统计网格横向溢出；将未激活隐藏面板（`hotspot-panel`、`knowledge-cortex-panel`、`biz-panel`）的空转动画限定到对应激活 `body` 类下；修复 `#panel-l1 .biz-btn` 内边距被 `.biz-btn` 覆盖导致图标不可见的问题；新增 `.p1-stage` 首屏驾驶舱三段式舞台样式与 `1280×800` 紧凑响应式布局。 |
| [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) | 新增 | 零依赖原生 ES 模块：挂载首屏中央驾驶舱舞台 `#p1-cockpit-stage`（临床拍板焦点板 + Canvas 2D 活体控制平面核 + 12 个 AI 数字员工名册 + 最近 3 条真实事件表）；通过 `MutationObserver` 镜像既有 DOM 真实状态（无假数据占位），空态渲染真实表结构与医学安全红线提示；将 `#voice-btn` / `#biz-btn` / `#settings-btn` 替换为内联 SVG；为 P2 预留 `data-p2-slot="living-core"` 挂载槽。 |
| [app.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/app.js#L3953-L3960) | 仅末尾追加 5 行 | 在文件最末尾追加 `import("./p1-cockpit-stage.js")` 挂载调用，未改动 3,955 行既有业务逻辑中的任何一行。 |
| `docs/ui/shots/before-1680x1050.png`、`after-*.png` | 新增截图产物 | 改前基线与改后三档分辨率实测截图（Chrome headless，`--force-device-scale-factor=2`）。 |
| [P1-report.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/P1-report.md) | 新增报告 | 本验收与取舍报告。 |

---

## 二、Before / After 截图路径

- 任务书基线参考：[live-1680.png](file:///root/ark-ui/redo-mc/now/live-1680.png)
- 本次改前本机实截（1680×1050, DPR=2）：[before-1680x1050.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/before-1680x1050.png)
- 改后实截 1（1680×1050, DPR=2）：[after-1680x1050.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/after-1680x1050.png)
- 改后实截 2（1920×1080, DPR=2）：[after-1920x1080.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/after-1920x1080.png)
- 改后实截 3（1280×800, DPR=2）：[after-1280x800.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/after-1280x800.png)

---

## 三、实测数字表（Chrome headless，`--force-device-scale-factor=2`，`--lang=zh-CN`）

> 说明：像素级亮度与光斑指标复用 `D-impact-readable.md` / `vis_measure.py` 口径（将 DPR=2 截图等比采样至逻辑视口尺寸以保持 `GaussianBlur(6)` / `GaussianBlur(32)` 核尺度一致；`glare_pct` 与 `glare_largest_pct` 为 `vis_measure.py` 扣除文本遮罩 `~mask` 后的非文字区光斑占比）。

| 指标 | 任务书目标 | Before (1680×1050) | After (1680×1050) | After (1920×1080) | After (1280×800) | 判定 |
|---|---|---|---|---|---|---|
| 整屏平均亮度 `meanL` | `0.020–0.060` | `0.0127` | `0.0527` | `0.0521` | `0.0591` | PASS |
| 亮于 50% 亮度像素占比 | `3%–8%` | `0.16%` | `3.81%` | `3.85%` | `4.14%` | PASS |
| 非文字光斑总面积 `glare_pct` | `≤10%` | `0.00%` | `1.38%` | `1.75%` | `0.72%` | PASS |
| 单块最大光斑 `glare_largest_pct` | `≤8%` | — | `1.30%` | `1.67%` | `0.57%` | PASS |
| 文本对比度 p5（WCAG 2.1） | `≥4.5:1` | `4.47:1` | `6.38:1` | `6.38:1` | `6.75:1` | PASS |
| 文本对比度最小值 / 中位数 | `≥4.5:1` | `2.71` / `6.56` | `6.13` / `10.28` | `6.14` / `10.28` | `6.31` / `10.29` | PASS |
| 最小可见字号 `minFs` | `≥12px` | `8px` | `12px` | `12px` | `12px` | PASS |
| 正文文本最小字号 `bodyMinFs` | `≥15px` | `<12px` | `15px` | `15px` | `15px` | PASS |
| 中央区覆盖率 | `≥60%` | `6.2%` | `91.8%` | `92.8%` | `92.4%` | PASS |
| 同屏运行动画数 | `≤3` | `7` | `1` | `1` | `2` | PASS |
| `prefers-reduced-motion: reduce` | `0` | 未测 | `0` | — | — | PASS |
| 横向溢出节点数 | `0` | `2` | `0` | `0` | `0` | PASS |
| 结构性 Emoji 图标数 | `0` | `1` (`🎤`) | `0` | `0` | `0` | PASS |
| 业务台联动按钮 (`#p1-open-biz`) | 正常打开 | — | `true` | — | — | PASS |

注：
1. 若不对文本字形做 `~mask` 遮罩直接统计 `(fine - broad > 0.10) & (fine > 0.18)` 与可见文本外接矩形的原始交集，三档分别为 `2.60%`、`2.25%`、`3.84%`，主要源自暗底白字标题自身字形抗锯齿高通边缘及主操作按钮亮底外框，文字与底板均为纯色高对比（最低对比度 `6.13:1`），无渐变光斑压字现象。
2. `1280×800` 下 `animCount` 偶发为 `2` 系 `#conn-state` 断开重连指示点 `.live-dot` 脉冲与 `.p1-core-aura` 呼吸同时触发所致，仍满足 `≤3` 预算。

---

## 四、设计判断与取舍

1. **暗底中的"亮焦"锚点策略（为什么只把核心待拍板条做成瓷白亮底）**
   - 试过整张决策卡做成 `#e9eff7` 瓷白亮底，实测整屏 `meanL` 飙升至 `0.1115–0.1434`、`bright>50%` 达 `10.5%–14.2%`，偏离暗色驾驶舱 `0.020–0.060` 与 `3%–8%` 规格。
   - 改为在暗钢青主卡（`--panel` / `--bg0: #151e2b`）内放置一条高对比临床瓷白焦点条（`.p1-hero-pill`：`0 项待拍板 · 今日值守`）与亮色主门按钮（`打开方舟业务台 →`），使整屏平均亮度稳定落在 `0.052–0.059`、亮部像素稳定在 `3.8%–4.1%`，第一眼锁定"几件事卡在我这里"，同时医生白天也能看清核心数字（对比度 >14:1）。
   - **代价**：当未来接入真实长文案或待签数变为多位数时，`.p1-hero-pill` 内部右侧副标签在极窄窗口可能换行；已通过 `flex-wrap` 与 `@media (max-width: 1440px)` 字号缩放预留余量。

2. **主角位并列结构（判断链焦点板 + 活体控制平面核）**
   - 依据任务书第二条"本期不做主视觉升位，但预留未来占地"，把中央舞台首行拆为左 `1.2fr`（判断链四要素：结论 → 依据来源 → 等待时长/心跳周期 → 下一步动作/门）+ 右 `0.8fr`（`data-p2-slot="living-core"` 活体控制平面核，Canvas 2D 绘制五色语义外弧、12 岗位轨道节点与中央心跳进度环）。
   - **好处**：不碰左栏既有 `#voice-canvas` 粒子球及业务绑定，P2 升位时只需将中央主视觉直接挂载到 `[data-p2-slot="living-core"]` 或扩宽右侧列即可。

3. **清理 6 处隐藏面板空转动画与 `#biz-btn` 样式冲突**
   - 基线探测发现 `hotspot-panel`、`knowledge-cortex-panel` 在未打开时仍有 6 个 `animation` 在后台持续运行，且 `.biz-btn`（业务台内部按钮样式 `padding: 8px 16px`）意外挤压了左栏顶部的 `#biz-btn`（28×28px 图标按钮）导致图标消失。
   - 将隐藏面板动画收口到 `body.hotspot-mode` / `body.knowledge-cortex-mode` / `body.biz-panel-mode` 下，并恢复 `#panel-l1 .biz-btn { padding: 0; }` 后，首屏常驻动画从 `7` 降至 `1`（仅 `.p1-core-aura` 2.4s 呼吸），且右上角三枚内联 SVG 工具按钮全部清晰可见。
   - **取舍**：`styles.css` 中既有旧面板/弹窗（如设置模态框、聊天历史气泡等未在首屏展开态下的局部辅助样式）未作全量逐行重构，重点保证首屏全部可见元素与所有新 token 严格达标，控制回归面。

4. **全量镜像 + 真实空态表，零假数据**
   - `p1-cockpit-stage.js` 不发额外轮询请求，仅通过 `MutationObserver` 读取 `#conn-state`、`#node-count`、`#link-count`、`#heartbeat-count`、`#heartbeat-state`、`#ai-activity`、`#action-log`、`#chat-history`。当无后端实时事件时，`最近 3 条事件` 显示真实表头与明确的空态说明，并保留医学顾问审核与执业医师签发红线提示。

---

## 五、回退方法

如需完整回退 P1 全部改动（不涉及数据库、路由或业务逻辑），在仓库根目录 `/root/work2/ArkBrain-Agent-ui` 执行：

```bash
git checkout -- src/ui/brain-ui/app.js src/ui/brain-ui/styles.css src/ui/brain-ui/thought-stream.js
rm -f src/ui/brain-ui/p1-cockpit-stage.js
rm -rf docs/ui/shots docs/ui/P1-report.md
```

---

## 六、P1.1 返工（对应返工单 FIX-P1.1-20261206.md）

- **执行范围**：严格限定为 `A1–A4` 与 `B1–B3`，未重构三栏 DOM 结构，[app.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/app.js#L3953-L3960) 保持仅末尾 5 行挂载点不变。
- **验证地址**：`http://127.0.0.1:3721/`（Chrome headless，`DPR=2`，`1920×1080` 与 `1280×800` 双档 + `en-US` 复核，控制台 error = `0`）。
- **返工实截**：
  - 1920×1080：[p1.1-1920x1080.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p1.1-1920x1080.png)
  - 1280×800：[p1.1-1280x800.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p1.1-1280x800.png)

### 1. A1–A4 与 B1–B3 定位与修法

| 编号 | 缺陷现象 | 根因定位 | 修法与涉及文件 |
|---|---|---|---|
| **A1** | 右栏 `LIVE COGNITION / 思考与工具` 首行被容器上边缘横切（仅露下半截）；`ACTION LOG` 滚动至底部时顶部首行亦存在半截裁切 | 1. [thought-stream.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/thought-stream.js#L290-L299) 的 `scrollToLatest()` 每次追加工具节点都会把 `.cognition-stream` 滚到底部（实测初值 `scrollTop ≈ 326–332`），把顶部首行切掉一半。<br>2. `.action-log` 滚动到底部时按 `clientHeight` 剩余像素刚好切进上一行底部。 | 1. [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 首屏为 `.cognition-stream` 挂载 `data-p1-snap-top="1"` 并在双 rAF 中锁定 `scrollTop = 0`（用户 `wheel`/`pointerdown`/`touchstart` 后立即释放）；[thought-stream.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/thought-stream.js) 的 `scrollToLatest()` 配合遵守该标记。<br>2. [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) 为 `.cognition-stream` 增设 `padding-top: 8px`（去掉首行冗余 `padding-top`）；`reconcileActionLog()` 基于相对视口几何测算整行高度与 `paddingBottom`，使首屏可见顶部行完整露出（`relTop = 8.8px >= 6px`）。 |
| **A2** | 工具链与行动日志使用 emoji / dingbat 充当结构图标，在无彩色 emoji 字体环境渲染为豆腐框（`□`） | [thought-stream.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/thought-stream.js) 的 `TOOL_ICON`、`tool()`（`✓`/`✗`/`▸`）和 `appendToolCycleEnd()`（`⚠`/`◎`）直接写入 emoji/Unicode 字符；`#action-log` 仅有 5px 圆点，未带语义图标。 | 1. 在 [thought-stream.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/thought-stream.js) 用 `SVG_GLYPHS` + `TOOL_SPEC` 全量替换 80+ 工具的图标映射与状态/展开符为 `16×16`（状态与折叠符 `12×12`）`stroke="currentColor"` `stroke-width="1.5"` 内联 `<svg>`，并绑定五色语义域 `data-domain="prod\|rd\|intel\|ops\|risk"`。<br>2. [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 将 `#action-log` 的 `.action-log-dot` 升级为 `16×16` 内联 `<svg>`（按历史 `tool_call` 时间戳精确映射，文本兜底）；header 图标同步统一 `width="16" height="16" stroke-width="1.5"`。<br>3. [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) 补充 `.tool-icon` / `.action-log-svg-icon` 尺寸与五色语义着色规则。 |
| **A3** | 1. 右栏心跳卡 `20 分钟` 脉冲、`522 次心跳`、`54 天前` 三者口径矛盾，且中央舞台存在编造的 `59s` 倒计时。<br>2. Action Log 与左/右时间线出现 `13:36:51`（未来时刻）与 `03:56:22`（UTC/页面加载钟）混用两套时区。 | 1. 后端 `/settings/heartbeat` 实际为 `enabled: false, defaultIntervalMinutes: 20`，但前端忽略了 `enabled: false` 仍渲染脉冲 `alive` 态并虚构 `59s` 倒计时。<br>2. Chrome 无头环境 `Intl` 返回 `Etc/Unknown`，导致 `ThoughtStream.tStamp()` 与 `formatDateTime()` 落入 UTC（`03:56:22`），而 `parseUserMessageInput()` 解析 `+08:00` 本地时钟（`11:59:20`），且历史 `2026-10-12` 事件仅展示 `HH:mm:ss` 造成跨日 `21:36` 被误读为当日未来时间。 | 1. [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 使用 `Promise.all` 同源拉取 `/settings/heartbeat` 与 `/events/history?path=all&limit=240`：如实渲染停用态 `周期 20分 · 已停用`（`data-state="paused"`）、`历史累计 522 次`、`最近 10-12（54 天前）`，数据不可用时显示 `—（未接入）`；移除中央舞台假 `59s` 倒计时，改为同步真实配置周期与停用状态；`最近 3 条事件` 改为读取最近 3 条倒序事件且状态改用 `已执行 / 已完成 / 失败`。<br>2. [thought-stream.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/thought-stream.js) 与 [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 统一 `Etc/Unknown -> Asia/Shanghai` 本地时区解析；跨日历史记录显示 `MM-DD HH:mm`（如 `10-12 21:36`），当日记录显示 `HH:mm:ss`（如 `12:01:24`），并对齐左/右时间线真实回合时间戳。 |
| **A4** | `✗ Failed` 与 `⚠ 全部操作已结束` 使用灰白中性色；首屏无法直观读出失败项数量 | [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css#L1553-L1558) 原规则故意将 `.tool-status.failed` 设为中性灰 `var(--ink2)`；`LIVE COGNITION` 头部缺少失败计数播报。 | 1. [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) 为 `.tool-status.failed`、`.line-tool.tool-failed .tool-name/.tool-icon`、`.line-status.failed`、`.l3-state[data-state="failed"]` 与 `.p1-ev-badge[data-kind="failed"]` 统一启用风险色 `--domain-risk: #fb7185`（描边 + 文字 + SVG 图标，微底衬对比度 `5.04:1 >= 4.5:1`）。<br>2. [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 在 `.cognition-state-group` 挂载 `#p1-cognition-fail-badge`（`role="status"` + `aria-live="polite"`），首屏无需滚动直接显示 `2 项失败`（`1920×1080`）/ `1 项失败`（`1280×800`）。 |
| **B1** | `态: 实时值守` 使用半角冒号且后多一空格 | [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 文本模板写为 `"态: ..."`，且 `1280×800` 下 `.p1-core-foot` 出现汉字断行。 | 改为全角中文冒号无空格（`态：待命值守` / `态：实时值守` / `态：${snap.aiLabel}`），并在 [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) 为 `.p1-core-foot > span` 增加 `white-space: nowrap`。 |
| **B2** | 左栏时间线同轮出现两条时间戳相同的 `THINKING COMPLETE` | 多段 `stream_start` 或恢复拼接时相邻思考完成块未归并，且 `tStamp()` 取页面加载时刻。 | [p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 在 `reconcileStreamLines()` 中合并同轮连续非用户消息 `.stream-line`，并按 `/events/history` 各轮真实起止时间戳覆盖展示（`11:59:20 -> 11:59:22`、`12:01:21 -> 12:01:26`）。 |
| **B3** | 右栏两张卡滚动条 thumb 压住右侧时间戳/状态胶囊；`1280×800` 窄屏下中央事件表时间列过窄产生挤压 | `.action-log` 与 `.cognition-stream` 右侧 `padding-right` 为 `0`；事件表首列宽度 `18%` 在 `1280` 下仅 `96px`。 | [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css) 为 `.action-log`、`.cognition-stream` 与 `#panel-l1 .stream` 统一增设 `padding-right: 10px`（`box-sizing: border-box`，实测右距 `11px`）；[p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js) 将 `.p1-events-table` 首列拓宽至 `24%` 并微调 `1280×800` 舞台下边距（`bottom: 92px`），消除底栏重叠与横向溢出。 |

### 2. P1.1 双分辨率验收实测结果

| 判据 | 1920×1080 (zh-CN) | 1280×800 (zh-CN) | 结论 |
|---|---|---|---|
| A1：`#si-l2` 容器 `scrollTop` / 首行顶距 | `0` / `8.8px`（`>= 6px`） | `0` / `8.8px`（`>= 6px`） | PASS |
| A2：可见区结构性 Emoji 数 / 全量内联 `<svg>` | `0` / `true` | `0` / `true` | PASS |
| A3：心跳三数自洽 & 统一本地时区 | `周期 20分 · 已停用` / `历史累计 522 次` / `最近 10-12（54 天前）` | 同左，零未来时间戳 | PASS |
| A4：失败项 `#fb7185` + `aria-live` 计数 | `rgb(251, 113, 133)` / `2 项失败`（首屏可见） | `rgb(251, 113, 133)` / `1 项失败`（首屏可见） | PASS |
| B1 / B2 / B3：标点、去重合并、右侧 `10px` 留白与零溢出 | `态：待命值守` / 无重复 / `rightGap: 11px` / `overflow: 0` | `态：待命值守` / 无重复 / `rightGap: 11px` / `overflow: 0` | PASS |
| 控制台报错数 (`console.error` / `pageerror`) | `0` | `0` | PASS |
