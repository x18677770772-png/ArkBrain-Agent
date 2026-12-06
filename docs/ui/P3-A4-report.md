# P3-A4 数字对齐与单源聚合报告

- **分支**：`feat/ui-p3`（基于 `f1ca99e`，生产文件零修改）
- **任务书**：[BRIEF-P3-A4-20261206.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P3-A4-20261206.md)
- **修改页面（原地更新）**：
  - A 版「值守作战台」：[p3-a.html](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p3-a.html) (`http://127.0.0.1:8900/src/ui/brain-ui/p3-a.html?v=a`)
  - B 版「高管日报」：[p3-b.html](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p3-b.html) (`http://127.0.0.1:8900/src/ui/brain-ui/p3-b.html?v=b`)

---

## 一、核心改造：`buildFacts()` 单一事实源与零手写数字

1. **唯一聚合函数 `buildFacts()`**：
   - 将 `/status`、`/memories`、`/settings/heartbeat`、`/events/history?path=all&limit=240`、`/conversations` 五个接口一次性聚合成不可分裂的 `facts` 对象，所有卡片通过 `renderFromFacts(facts)`（含 `renderTrend`、`renderSeats`、`renderActionGroupsHtml`、`syncLiveClockFacts`）读取 `facts` 字段渲染，禁止任何局部自行计算。
   - 静态 HTML `<body>` 内无任何手写数字（脚本扫描确认 `STATIC_HTML_DIGITS = []`）。
2. **修好「文献检索员三处打脸」**：
   - 根因：P3-A3 将 `todayCount` 按今日（`12-06`，`1` 次 `find_tool ok=true`）统计，却把 `failCount` 按全历史（`10-12` 的 `read_file` 与 `list_dir` 失败 `2` 次）统计，导致同一行、警示条、右栏、日志互相矛盾。
   - 修复：`buildFacts()` 严格按 `dayKey === todayKey` 与 `dayKey !== todayKey` 切分 `today.bySeat` 与 `history.bySeat`。
     - 今日真实口径：`文献检索员` 今日 `1` 次调用（`find_tool`，`12:01`，`ok=true`），今日 `0` 次失败；右栏显式区分 `今日 0 席受阻` 与 `更早记录（10-12）4 次失败 · 查看失败调用`。
     - 今日失败模拟验证（Playwright 拦截 `/events/history` 注入 1 条今日 `read_file ok=false`）：名册显示 `今日 2 次 · 失败 1 次`，非可点警示条显示 `1 席受阻 · 文献检索员连续失败`，右栏显示 `文献检索员 · 失败 1 次` + `查看失败调用`，日志显示 `文献检索员 · 读取文件` 状态 `失败`。
3. **口径与文案对齐**：
   - 事件总账：`今日 45 次事件 · 2 组行动（7 次调用） · 更早记录 35 条`；彻底删除 `"无更早记录"`（全页出现 `0` 次）。
   - 更早记录按钮：`更早记录 35 条 · 最近 10-12 21:37`（由 `buildFacts()` 取 35 条更早行动记录的最大时间戳 `2026-10-12 21:37:25 send_message` 动态计算，不硬编码 `21:02`）。
   - `连线` 改 `关联`：`记忆 10 条 · 关联 11`（`"连线"` 全页出现 `0` 次）。
   - `查看失败调用` 仅留右栏一处（`#gate-fail-toggle`），警示条 `#hero-blocker-bar` 改为纯展示 `<div role="status">` 且去掉右端提示文案。
   - 心跳保留 `522 次`（全页 `1` 次）与 `心跳已停 54 天 · 最近一次 10-12 19:39`；`上次交互` 由 `facts.lastInteraction.tsMs`（`12-06 12:01:26`）实时计算。
4. **版面调整（仅两处）**：
   - 消灭底部 L 形真空：`.left-col` / `.center-col` / `.right-col` 设 `height: 100%; min-height: calc(100vh - 48px);`，`.sessions-card` / `.roster-card` / `.log-card` 设 `flex: 1 1 auto; min-height: 0;`；日志条目 ≤ 4 组且更早记录收起时，日志卡底部显示 12px 弱字 `#log-cutoff-note`：`截至 HH:mm 无更多记录`。
   - 四组指标等分网格：`.chain-grid` 改为 `grid-template-columns: repeat(4, minmax(0, 1fr))`，`.chain-label` 等高 `16px`，`.chain-val-wrap` 统一基线对齐；行动日志右端统一为 `×N` / `1 次` + `最近 HH:mm`。

---

## 二、自检清单（Playwright + Headless Chrome 实测）

测试环境：`Asia/Shanghai`，`zh-CN`，`deviceScaleFactor: 1`，测试时刻 `12-06 16:59`。

### 1. 同一员工在三处/四处的数字与状态一致性

| 员工 / 位置 | 名册（12 席） | 主卡状态条（Hero） | 右栏「异常席位」 | 今日行动日志 |
|---|---|---|---|---|
| **文献检索员**（实况 `12-06`） | 绿点 · `今日 1 次` | 隐藏警示条；平静提示 `今日 0 席受阻，12 席值守` | 绿点 · `今日 0 席受阻`（子行：`更早记录（10-12）4 次失败 · 查看失败调用`） | 绿点 · `文献检索员 · 查找工具` · `1 次` · `已完成` · `最近 12:01` |
| **文献检索员**（注入 1 条今日失败） | 红点 · `今日 2 次` · `失败 1 次` | `<div>` 警示条：`1 席受阻 · 文献检索员连续失败` | 红点 · `文献检索员 · 失败 1 次` · `查看失败调用` | 红点 · `文献检索员 · 读取文件` · `1 次` · `失败` |
| **方案起草员**（实况 `12-06`） | 绿点 · `今日 6 次` | — | — | 绿点 · `方案起草员 · 发送消息` · `×6` · `已完成` · `最近 12:01` |
| **前沿追踪员**（实况 `12-06`） | 琥珀点 · `最近 10-12 19:40` | — | — | 归入 `更早记录 35 条`（`10-12 19:40 browser_navigate` 警告） |

### 2. 今日事件数 / 组数 / 更早记录数 三个数及出处

| 指标 | 页面渲染值 | `buildFacts()` 字段 | 真实数据源出处（`/events/history?path=all&limit=240`） |
|---|---|---|---|
| **今日事件数** | `45`（`今日 45 次事件`） | `facts.today.events` | `events` 中 `Asia/Shanghai` 日期为 `2026-12-06` 的全部事件（`message_received: 6`, `stream_start: 12`, `stream_end: 12`, `tool_preparing: 1`, `tool_executing: 1`, `tool_call: 7`, `response: 6`，合计 `45`） |
| **今日行动组数 / 调用次数** | `2 组` / `7 次` | `facts.today.groupCount` / `facts.today.actionCount` | 今日 `7` 条 `tool_call` 按 `role\|action\|level\|dayKey` 聚合为 `2` 组（`方案起草员 · 发送消息 ×6` + `文献检索员 · 查找工具 1 次`） |
| **更早记录数 / 最近时间** | `35 条` / `10-12 21:37` | `facts.history.count` / `facts.history.lastRecordAt` | `195` 条非今日事件中行动类记录共 `35` 条（`tool_call: 29`, `processing_preempted: 3`, `error: 2`, `llm_retry: 1`，聚合 `16` 组）；最晚时间 `2026-10-12 21:37:25` |

### 3. 全页数字 `data-fact` 键名清单

实测 `missingFactDigits = 0`（展开 `4` 条更早失败明细及 `16` 组更早记录后同样为 `0`），静态 HTML `<body>` 预置数字为 `0` 个。当前可见视图 `data-fact` 标注清单：

- `clock.dateLabel`（B 版左栏日期：`2026-12-06`）
- `clock.nowShort`（Hero 顶部时间戳：`12-06 16:59`）
- `clock.nowTime`（右栏更新时间 & 日志底注：`16:59`）
- `pending`（Hero 主指标：`0`）
- `today.failedSeatCount`（平静提示 / 受阻警示条 / 右栏异常席位：`0`）
- `seats.total`（平静提示 & 席位卡标题：`12`）
- `today.events`（事件总账：`45`）
- `today.groupCount`（事件总账 & 日志标题：`2`）
- `today.actionCount`（事件总账 & 日志标题：`7`）
- `history.count`（事件总账 & 更早记录按钮：`35`）
- `history.lastRecordAt`（更早记录按钮：`10-12 21:37`）
- `memory.nodes`（依据来源：`10`）
- `memory.links`（依据来源：`11`）
- `lastInteraction.elapsed`（上次交互：`4 小时 57 分前`）
- `heartbeat.periodMin`（周期：`20`）
- `heartbeat.count`（累计心跳：`522`）
- `heartbeat.gapDays`（心跳停跳天数：`54`）
- `heartbeat.lastAt`（最近一次心跳：`10-12 19:39`）
- `history.failedDate`（右栏更早失败日期：`10-12`）
- `history.failedTotal`（右栏更早失败次数：`4`）
- `seats.counts.ok` / `seats.counts.warn` / `seats.counts.idle`（名册汇总：`2` / `1` / `9`）
- `today.bySeat.plan-drafter.calls`（`6`）、`today.bySeat.lit-retriever.calls`（`1`）
- `history.bySeat.traj-annotator.lastAt`（`10-12 18:03`）、`history.bySeat.frontier-scout.lastAt`（`10-12 19:40`）、`history.bySeat.case-archivist.lastAt`（`10-12 21:02`）、`history.bySeat.recheck-guard.lastAt`（`10-12 19:42`）
- `today.groups[0].title` / `count`（`6`） / `lastAt`（`12:01`） / `entries[0..5].detail|at`
- `today.groups[1].title` / `count`（`1`） / `lastAt`（`12:01`） / `entries[0].detail|at`
- `sessions.count`（A 版：`15`）及 `sessions.items[0..8].ts|content`（A 版最近 9 条业务会话）

### 4. 主列与右栏底部距视口底边距离（目标 ≤ 24px）

| 指标 | A 版 `1920×1080` | A 版 `1280×800` | B 版 `1920×1080` | B 版 `1280×800` |
|---|---|---|---|---|
| **左栏底边距视口底边** | `16px` | `12px` | `16px` | `12px` |
| **主列底边距视口底边** | `16px` | `12px` | `16px` | `12px` |
| **右栏底边距视口底边** | `16px` | `12px` | `16px` | `12px` |
| **日志底部截止弱字** | `截至 16:59 无更多记录` | `截至 16:59 无更多记录` | `截至 16:59 无更多记录` | `截至 16:59 无更多记录` |

### 5. 等分网格、溢出、对比度与双分辨率截图

| 自检项 | A 版 `1920×1080` | A 版 `1280×800` | B 版 `1920×1080` | B 版 `1280×800` |
|---|---|---|---|---|
| **四列等分网格（`.chain-grid`）** | 4 × `303.5px`，`labelH=16px`，`valTop=272px`，截断 `0` | 4 × `156.5px`，`labelH=16px`，`valTop=250px`，截断 `0` | 4 × `293.5px`，`labelH=16px`，`valTop=305px`，截断 `0` | 4 × `148.5px`，`labelH=16px`，`valTop=260px`，截断 `0` |
| **水平 / 垂直溢出 & 裁切席位** | `0` / `0` / `0` | `0` / `0` / `0` | `0` / `0` / `0` | `0` / `0` / `0` |
| **WCAG 对比度 min** | `7.35` | `7.35` | `5.04` | `5.04` |
| **禁用词与入口唯一性** | `无更早记录`: `0` / `连线`: `0` / `522`: `1` / `查看失败调用`: `1`（仅右栏） | 同左 | 同左 | 同左 |
| **控制台报错 / 外部请求** | `0` / `0` | `0` / `0` | `0` / `0` | `0` / `0` |

截图文件：
- [p3-a-1920.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p3-a-1920.png) — A 版 `1920×1080`
- [p3-a-1280.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p3-a-1280.png) — A 版 `1280×800`
- [p3-b-1920.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p3-b-1920.png) — B 版 `1920×1080`
- [p3-b-1280.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p3-b-1280.png) — B 版 `1280×800`

### 6. 生产文件校验

`git diff --name-only` 输出为空（无任何已跟踪生产文件被修改）。

P3A4-DONE
