# Design System: 方舟大脑 ArkBrain (ArkBrain Command Cockpit)

**Project ID:** `arkbrain-cockpit-v4` *(local Stitch source-of-truth; bind to Stitch Project ID upon upload)*  
**Visual Benchmark (视觉标杆):** `src/ui/brain-ui/refs/muse-ball.html` (Dopamine Particle Sphere) & `src/ui/brain-ui/p4.html` (P4 HUD Integration)  
**Base Grid:** `4pt` (`4px` unit system)  
**Target Viewports:** `1920×1080` (Standard Desktop), `1280×800` (Compact Desktop), `768–1023px` (Tablet), `<768px` (Mobile Single-Column)

---

## 1. Visual Theme & Atmosphere（视觉主题与氛围）

### 1.1 Atmosphere Description（Stitch 视觉语言描述）
A luminous, high-agency cosmic command observatory where a living 3D dopamine particle sphere commands the center of a deep violet-obsidian starfield (`#030309`), flanked by disciplined, razor-sharp dark frosted-glass HUD panels (`rgba(10, 12, 18, 0.55)`) anchored at the perimeter. Rather than drowning in empty gray space or flat monochromatic darkness, the interface pairs theatrical tri-color optical bloom (cyan, magenta, amber) on the WebGL stage with surgical, AAA-legible operational telemetry on the glass overlay.

### 1.2 Taste Spectrum Calibration（品味光谱校准）
- **Density:** `6 / 10` — *Focused Command Balanced*（四周功能卡信息高密度呈现完整判断链，中心保留无遮挡的星野粒子球主舞台）。
- **Variance:** `8 / 10` — *Orbital Asymmetric Perimeter*（右上角刻意留白给星云呼吸，底部居中停靠指令输入条，四角非等宽等高不对称功能卡；严禁三等分营销卡片栅格）。
- **Motion:** `8 / 10` on Stage Layer（WebGL 实时粒子呼吸、三色轨道彗星拖尾、指针斥力场与脉冲波）；`2 / 10` on HUD Layer（克制收口，球体之外仅允许 2 处极缓环境呼吸动效）。
- **Creativity:** `9 / 10` — 以医学智能体指挥舱的真实运行口径驱动视觉层级，拒绝模板化后台仪表盘。

### 1.3 Strategic Directive（不可推翻的最高设计决议）
- **明确否决方向**：严格禁止「克制极简 / 大留白 / 灰阶冷淡」路线，禁止纯暗色零亮点的沉闷黑盒界面。
- **三大强制支柱**：
  1. **Unobstructed Visual Protagonist（视觉主角无遮挡）**：3D 多巴胺粒子球在桌面视口中占据 `≥ 55%`（目标 `60%–72%`）视口高度，禁止降饱和度、禁止叠加暗色遮罩、禁止用任何悬浮卡片压住球心。
  2. **Generous Bloom on Stage（舞台足量辉光）**：舞台层完整保留粒子叠加发光（`THREE.AdditiveBlending`）、3 层背光晕（紫/品红/青）、3 道倾斜轨道环与彗星拖尾，以及 4 组星云径向光晕。
  3. **Generous Oversized Type Scale（字阶偏大）**：严格执行 `96 / 44 / 28 / 20 / 15 / 12px` 六档字阶，确保信息压在星野背景上仍可一秒读清。

### 1.4 Two-Layer Chromatic & Luminance Separation（双层光谱与发光隔离架构）
为同时满足「舞台层炫彩多巴胺辉光」与「HUD 操作层高对比度、低认知噪声」的双重要求，系统强制拆分为两个严格隔离的渲染层：
- **Layer 0 — Atmospheric Stage Layer（舞台层，`z-index: 1`）**：独占全部多巴胺三色光（青 `#19E3FF`、品红 `#FF4DD8` / `#FF2E7E`、琥珀 `#FFC61A`）、紫黑星云光晕与粒子叠加辉光。
- **Layer 1 — Operational HUD Glass Layer（玻璃指令层，`z-index: 10+`）**：严格执行操作纪律——全界面仅 **1 个交互强调色**（`#5EEAD4`）、**3 个语义状态色**（成功 `#34D399`、警告 `#FBBF24`、错误 `#FB7185`）、**5 个功能域纯灰阶竖条**；按钮与卡片禁止使用霓虹外发光阴影（`box-shadow` glow），卡内所有文本实测对比度必须 `≥ 7:1`。

### 1.5 Core Product Invariant — 4-Element Judgment Chain（核心产品铁律：判断链四要素）
**任何一屏、任何桌面断点（`1920×1080` 与 `1280×800`）均无需滚动即可完整读出以下四要素**，缺一视为功能缺陷：
1. **结论（Verdict）**：当前待拍板数（`96px` 衬线主数字）与阻塞/正常摘要句。
2. **依据来源（Evidence Source）**：当前记忆条目数与关联连线数（例：`记忆 10 条 · 关联 11`）。
3. **等待时长（Wait / Recency）**：上次交互至今的精确时间跨度（例：`2 天前` 或 `00:09`）与心跳周期（例：`20 分钟 · 已暂停`）。
4. **下一步动作 / 门（Next Action / Gate）**：当前门状态（绿点 `无阻塞` 或红色 `40px` 受阻动作条）与底部居中指令输入门。

> **医疗合规底线（不可删除）**：任何包含 AI 结论或健康数据的视图，必须固定呈现 `AI 输出需医学顾问审核 · 诊断与处方由执业医师签发`（`12px`），且所有测试、演示、截图严禁使用真实患者隐私数据（PII）。

---

## 2. Color Palette & Roles（色彩校准与语义体系）

### 2.1 Layer 0 — Stage & Nebula Canvas（仅限球体与星野舞台层）

| Descriptive Name | Exact Value (Hex / RGBA) | Functional Role |
|---|---|---|
| **Deep Violet-Obsidian Void** | `#030309` | 全屏舞台主底色与页面基准画布（严禁使用纯黑 `#000000`） |
| **Sphere Occlusion Core** | `#05060F` | 3D 球体内部遮挡核（半径 `R * 0.982`），用于遮蔽球背侧粒子以保持前景立体感 |
| **Violet Nebula Core** | `#6D28D9` (`rgba(109, 40, 217, 0.22)`) | 舞台主星云径向渐变：`radial-gradient(90% 70% at 50% 38%, ... 0%, rgba(3,3,9,0) 58%)` |
| **Upper-Right Magenta Mist** | `#FF2F7E` (`rgba(255, 47, 126, 0.13)`) | 右上星云呼吸光雾：`radial-gradient(55% 45% at 82% 12%, ... 0%, rgba(3,3,9,0) 60%)` |
| **Lower-Left Cyan Mist** | `#19E3FF` (`rgba(25, 227, 255, 0.11)`) | 左下青色星云光雾：`radial-gradient(50% 42% at 12% 84%, ... 0%, rgba(3,3,9,0) 60%)` |
| **Lower-Right Amber Mist** | `#FFC61A` (`rgba(255, 198, 26, 0.07)`) | 右下琥珀星云光雾：`radial-gradient(46% 38% at 88% 88%, ... 0%, rgba(3,3,9,0) 60%)` |
| **Orbital Cyan** | `#19E3FF` | 内层轨道环（`r=3.85`）、彗星拖尾及前层光晕（`opacity: 0.20, scale: 9.5`） |
| **Orbital Magenta** | `#FF4DD8` | 中层轨道环（`r=4.45`）与动态彗星轨迹 |
| **Halo Crimson-Pink** | `#FF2E7E` | 球体中层背光晕（`opacity: 0.22, scale: 11.5`）与粒子节点光谱端色 |
| **Orbital Amber** | `#FFC61A` | 外层轨道环（`r=5.05`）与黄金彗星光点 |
| **Deep Violet Back-Halo** | `#9D5CFF` | 球体最外层背光晕（`opacity: 0.34, scale: 15.5`） |
| **Faint Wireframe Mesh** | `#8F7BFF` (`opacity: 0.05`) | 球壳正二十面体细线框（`IcosahedronGeometry(R * 0.995, 2)`） |
| **Peripheral Edge Vignette** | `rgba(0, 0, 0, 0)` → `rgba(0, 0, 0, 0.55)` | 仅作用于 `55%` 至 `100%` 边缘收边（`radial-gradient(115% 100% at 50% 46%, ...)`），严禁覆盖球心 |

### 2.2 Layer 1 — Frosted Glass & Structural Neutrals（HUD 玻璃与中性层）

| Descriptive Name | Exact Value (Hex / RGBA) | Functional Role |
|---|---|---|
| **Frosted Obsidian Glass** | `rgba(10, 12, 18, 0.55)` | 全部 HUD 玻璃卡片与底部指令条唯一标准底色（强制配合 `backdrop-filter: blur(14px)`） |
| **Elevated Scrim Glass** | `rgba(10, 12, 18, 0.78)` | 底部指令反馈浮泡、二级抽屉与确认弹窗背景 |
| **Whisper Glass Border** | `rgba(255, 255, 255, 0.10)` | 玻璃卡片默认 `1px solid` 外描边 |
| **Focused Glass Border** | `rgba(255, 255, 255, 0.18)` | 卡片悬停或激活态外描边 |
| **Internal Hairline Divider** | `rgba(255, 255, 255, 0.08)` | 卡内合规提示区与折叠列表顶部的 `1px` 分隔线 |
| **Subtle List Row Fill / Border** | `rgba(255, 255, 255, 0.04)` / `rgba(255, 255, 255, 0.06)` | 12 席列表单行静息态背景与 `1px` 边框 |
| **Pure Luminous White** | `#FFFFFF` | `96px` Hero 主待拍板大数字（对卡底对比度 `> 16:1`） |
| **Crisp Starlight Ink** | `#F8FAFC` | 主标题、核心数值、席位名称、输入正文（对卡底对比度 `> 15:1`） |
| **Cool Slate Secondary Ink** | `#CBD5E1` | 标签、时间、结论副文本、合规声明、输入占位符（经星野 95 分位亮斑实测对比度 `≥ 8.51:1–12.71:1`，满足 `≥ 7:1` 硬约束） |
| **Accent Button Ink** | `#030309` | `#5EEAD4` 实心主按钮上的深色文字（对比度 `14.3:1`） |

### 2.3 Fixed Semantic & Accent Colors（固定语义色 — 严禁新增或混用）

| Semantic Role | Descriptive Name | Primary Hex | Surface / Border / High-Contrast Text Tokens | Strict Scope |
|---|---|---|---|---|
| **唯一 UI 强调色** | **Electric Mint Cyan** | `#5EEAD4` | Hover `#7AF0DF` · Active `#45D9C3` · Focus Ring `rgba(94, 234, 212, 0.25)` · Ink `#030309` | 主 CTA（`Send`）、Hero 数字 `2px` 底线、聚焦框、折叠切换字与焦点指示；**全站唯一交互强调色** |
| **成功（Success）** | **Vital Emerald** | `#34D399` | Dot `#34D399` | 门无阻塞状态点、已完成/已产出（`产出`）席位状态点 |
| **警告（Warning）** | **Signal Amber** | `#FBBF24` | Fill `rgba(251, 191, 36, 0.12)` · Border `rgba(251, 191, 36, 0.40)` · Text `#FEF3C7`（实测 `≥ 8.51:1`） | 周期已暂停徽章（`已暂停`）、待机超时或警告席位状态点 |
| **错误（Error / Blocker）** | **Critical Coral Rose** | `#FB7185` | Fill `rgba(251, 113, 133, 0.14)` · Border `rgba(251, 113, 133, 0.30)` · Left Bar `3px solid #FB7185` · Text `#FFE4E6` | 阻塞签发警示条（`40px`）、失败席位行与错误状态点 |
| **待命（Idle）** | **Neutral Standby Slate** | `#94A3B8` | Dot `#94A3B8` | 仅用于 `待命` 席位中性状态点 |

### 2.4 Functional Domain Grayscale Bars（功能域标识 — 灰阶竖条 + 中文，严禁占用色相）
5 个功能域禁止使用任何彩色色相，统一在席位行左侧放置 **`4px` 宽 × `24px` 高、圆角 `2px` 的灰阶竖条** + 右侧 `12px` 中文域名：

| 功能域（中文全称） | Grayscale Bar Hex | Visual Step |
|---|---|---|
| **生产** | `#F1F5F9` | 最高明度银白灰 |
| **研发** | `#CBD5E1` | 浅冷板岩灰 |
| **情报** | `#94A3B8` | 中度板岩灰 |
| **经营** | `#64748B` | 深板岩灰 |
| **风险** | `#475569` | 炭黑板岩灰 |

### 2.5 Banned Color Patterns（被禁色彩模式）
- **禁止**在任何 CSS 属性中使用纯黑 `#000000`（`background`、`border`、文字均需使用 `#030309` 或 `#05060F`）。
- **禁止**为 `生产 / 研发 / 情报 / 经营 / 风险` 五个功能域分配红、黄、蓝、紫、绿等彩色色相。
- **禁止**在同一个 UI 组件内混用两种语义状态色（如同一徽章同时用绿点与黄字）。
- **禁止**引入第二个与 `#5EEAD4` 竞争的 UI 交互强调色（如紫色/蓝色渐变按钮）。
- **禁止**在 HUD 按钮或玻璃卡片上添加霓虹外发光阴影（如 `box-shadow: 0 0 24px #5eead4`）。
- **禁止**在玻璃卡内使用对比度低于 `7:1` 的暗弱灰字（例如 `#5F6B7C`、`#6D7398` 或 `opacity < 0.75` 的文本）。
- **禁止**纯暗色零亮点的平庸黑灰页面，或用白底/不透明色块遮挡星野与粒子球。

---

## 3. Typography Rules（字阶与排版架构）

### 3.1 Strict 6-Step Type Scale（严格六档字阶 — 禁止私造中间字号）

| Tier | Size (`px` / `rem`) | Font Stack | Weight | Line-Height | Letter-Spacing | Color | Exact Functional Role |
|---|---|---|---|---|---|---|---|
| **T1 · Hero Numeral** | `96px` (`6rem`) *(≤1440px 视口 `clamp(72px, 5vw, 96px)`)* | `--font-display-num` | `700` | `0.92` | `-0.02em` | `#FFFFFF` | 仅用于左上角核心待拍板大数字（强制 `tabular-nums`） |
| **T2 · Section Headline** | `44px` (`2.75rem`) | `--font-sans` | `700` | `1.20` | `-0.015em` | `#F8FAFC` | 次级页主标题、签发抽屉一级大标题 |
| **T3 · Card Title / Unit** | `28px` (`1.75rem`) | `--font-sans` | `600` | `1.25` | `-0.01em` | `#F8FAFC` | `项待拍板` 单位词、核心视图卡片主标题 |
| **T4 · Emphasized Lead** | `20px` (`1.25rem`) | `--font-sans` | `600` | `1.45` | `0` | `#F8FAFC` | 关键结论句、折叠卡标题（`数字员工 · 12 席`） |
| **T5 · Standard Body** | `15px` (`0.9375rem`) | `--font-sans` / `--font-mono` | `400–600` | **`1.65`** *(硬底线 `≥ 1.6`)* | `0` | `#F8FAFC` (值/席位名) · `#CBD5E1` (结论正文) | 所有正文、判断链值、席位名称、按钮标签、输入框文本；正文行宽 `max-width: 65ch` |
| **T6 · Metadata & Stamp** | `12px` (`0.75rem`) | `--font-sans` / `--font-mono` | `500–600` | **`1.60`** *(硬底线 `≥ 1.6`)* | `0.02em` | `#CBD5E1` (语义徽章 `#FEF3C7` / `#FFE4E6`) | Kicker 眉标、判断链字段名、功能域中文标签、状态徽章、合规声明、mono 时间戳 |

### 3.2 Font Stacks（无外部阻塞依赖）
- `--font-sans`: `"PingFang SC", "Noto Sans SC", "Source Han Sans SC", "Geist", "Satoshi", system-ui, -apple-system, sans-serif`
- `--font-display-num`: `"Noto Serif SC", "Instrument Serif", "Songti SC", serif` *(严格限定仅用于 `96px` Hero 关键数字，禁止用于正文、表格、标签或表单)*
- `--font-mono`: `"Geist Mono", "JetBrains Mono", "SF Mono", ui-monospace, Menlo, Consolas, monospace` *(所有动态数字、计数、时长、时间戳、ID 强制开启 `font-variant-numeric: tabular-nums`)*

### 3.3 Typography & Data Formatting Rules
1. **统一时间格式**：全站仅允许 `MM-DD HH:mm`（当日可简写为 `HH:mm`），禁止混用斜杠、英文月份或秒级冗余后缀。
2. **真实数据绑定铁律**：所有运行态数字必须携带 `data-fact="<key>"` 属性；静态 HTML 占位符与取数失败降级统一渲染中文全角破折号 `—`（禁止写死 `0` 冒充真实值，禁止写 `N/A` / `TBD`）。
3. **禁止字体与排版反模式**：
   - 严禁使用 `Inter`、`Times New Roman`、`Georgia`、`Garamond`、`Palatino`。
   - 严禁在正文或注释中使用 `< 1.6` 的紧凑行高。
   - 严禁全大写英文装饰词组（如 `COGNITIVE SURFACE`、`LIVE COGNITION`、`SYSTEM // 2026`）。

---

## 4. Component Stylings & Interaction States（组件行为与交互态）

### 4.1 Standard Glass Card（基础玻璃卡 — 锁定物理规格）
- **Physical Spec**: Frosted dark obsidian surface `rgba(10, 12, 18, 0.55)` with `backdrop-filter: blur(14px)` (`-webkit-backdrop-filter: blur(14px)`), crisp `1px solid rgba(255, 255, 255, 0.10)` hairline outline, gently curved `border-radius: 16px`, uniform `padding: 20px` (Compact `≤1440px`: `16px 20px`), internal vertical `gap: 12px`.
- **Contrast Floor**: All foreground text rendered inside a glass card MUST measure `≥ 7:1` against the worst-case 95th-percentile bright starfield pixel behind the `rgba(10, 12, 18, 0.55)` glass.
- **States**:
  - `Default`: `border-color: rgba(255, 255, 255, 0.10)`, zero drop-shadow.
  - `Hover` (interactive cards only): `border-color: rgba(255, 255, 255, 0.18)`, transition `180ms cubic-bezier(0.22, 1, 0.36, 1)`.

### 4.2 Hero Decision Card & 40px Blocker Alert Bar（左上主判断卡 — 结论载体）
- **Anchor & Dimensions**: Fixed top-left (`top: 24px; left: 24px; width: 364px`; Compact `≤1440px`: `top: 16px; left: 16px; width: 300px`).
- **Structure**:
  1. **Kicker (`12px`, `#CBD5E1`)**: `今日值守 · MM-DD HH:mm`（时间带 `mono` + `data-fact`）。
  2. **Metric Row**: `96px` (`#FFFFFF`) serif numeral carrying a `2px` solid `#5EEAD4` bottom accent underline (`bottom: -6px; border-radius: 1px`) + baseline-aligned `28px` `#F8FAFC` unit `项待拍板`（`gap: 12px`）。
  3. **Calm Verdict (`15px`, `line-height: 1.65`, `#CBD5E1`)**: Shown when `blockedCount === 0`（例：`无阻塞签发项 · 今日 0 席受阻，12 席值守`）。
  4. **40px Blocker Alert Bar（受阻态触发）**: Fixed `height: 40px` (`min-height: 40px`), `width: 100%`, `padding: 0 12px`, `border-radius: 12px`, background `rgba(251, 113, 133, 0.14)`, border `1px solid rgba(251, 113, 133, 0.30)`, `border-left: 3px solid #FB7185`, `16×16px` `1.5px`-stroke SVG warning icon (`#FB7185`) + single-line `15px` `#FFE4E6` text (`text-overflow: ellipsis`). Triggers `blocker-pulse` animation.

### 4.3 4-Element Judgment Chain Card（左下判断链四要素卡）
- **Anchor & Dimensions**: Fixed bottom-left (`bottom: 24px; left: 24px; width: 364px`; Compact `≤1440px`: `bottom: 16px; left: 16px; width: 300px`).
- **Grid Structure**: 4 fixed rows using CSS Grid `grid-template-columns: 76px minmax(0, 1fr); gap: 12px` (Compact: `68px minmax(0, 1fr); gap: 8px`):
  1. **依据来源**: `12px` `#CBD5E1` label + `15px` `#F8FAFC` value (`记忆 [N] 条 · 关联 [M]`).
  2. **上次交互**: `12px` `#CBD5E1` label + `15px` `mono` `#F8FAFC` elapsed time.
  3. **周期**: `12px` `#CBD5E1` label + `15px` `#F8FAFC` cycle interval + optional status badge (`padding: 4px 8px; border-radius: 8px; font-size: 12px; font-weight: 600`; amber `已暂停` uses `#FEF3C7` on `rgba(251,191,36,0.12)` + `1px solid rgba(251,191,36,0.40)`). **Strict cap: maximum 3 pill/status badges per screen.**
  4. **门**: `12px` `#CBD5E1` label + `8×8px` circular semantic dot (`#34D399` / `#FB7185`) + `15px` `#F8FAFC` gate verdict (`无阻塞` or explicit next action).
- **Mandatory Compliance Footer**: Separated by `1px solid rgba(255, 255, 255, 0.08)`, `padding-top: 12px`, `12px` `line-height: 1.60` `#CBD5E1`: `AI 输出需医学顾问审核 · 诊断与处方由执业医师签发`。

### 4.4 12-Seat Digital Staff Card（右下 12 席值守卡 — 默认折叠）
- **Anchor & Dimensions**: Fixed bottom-right (`bottom: 24px; right: 24px; width: 364px; max-height: calc(100dvh - 48px)`; Compact: `16px` margin, `width: 300px`).
- **Header Toggle Button**: Full-width transparent button, `min-height: 44px`, left `20px` `#F8FAFC` title `数字员工 · 12 席`, right `#5EEAD4` `12px` action label（`展开` / `收起`）+ `14×14px` SVG chevron rotating `180deg` (`180ms cubic-bezier(0.22, 1, 0.36, 1)`).
- **Collapsed Summary**: `15px` `mono` `#CBD5E1` single-line tally（例：`2 产出 · 1 警告 · 9 待命`）.
- **Expanded Roster Drawer**: `border-top: 1px solid rgba(255, 255, 255, 0.08)`, `padding-top: 12px`, `max-height: calc(100dvh - 200px)`, `overflow-y: auto`, `gap: 8px`, `4px` scrollbar thumb `rgba(203, 213, 225, 0.28)`.
- **Seat Row**: `min-height: 44px`, `padding: 8px 12px`, `border-radius: 12px`, fill `rgba(255, 255, 255, 0.04)`, border `1px solid rgba(255, 255, 255, 0.06)`.
  - Left: `4px × 24px` grayscale domain bar + `15px` `#F8FAFC` seat name + `12px` `#CBD5E1` Chinese domain label.
  - Right: optional `12px` `#FFE4E6` fail label + `8×8px` semantic status dot（`#34D399` 产出 / `#FB7185` 失败 / `#FBBF24` 警告 / `#94A3B8` 待命）.
  - `Hover`: `border-color: rgba(255, 255, 255, 0.16)`, background `rgba(255, 255, 255, 0.07)`.
  - `Failed State`: Background `rgba(251, 113, 133, 0.14)`, border `1px solid rgba(251, 113, 133, 0.30)`, `border-left: 3px solid #FB7185`, triggers `blocker-pulse`.

### 4.5 Command Input Dock（底部居中 56px 指令条）
- **Anchor & Geometry**: Fixed bottom-center (`bottom: 24px; left: 50%; transform: translateX(-50%); height: 56px; width: min(520px, calc(100vw - 820px)); min-width: 300px`; Compact `≤1440px`: `bottom: 16px; width: min(480px, calc(100vw - 664px))`). Glass fill `rgba(10, 12, 18, 0.55)`, `blur(14px)`, `border: 1px solid rgba(255, 255, 255, 0.10)`, `border-radius: 16px`, `padding: 8px 8px 8px 20px`.
- **States**:
  - `Focus-Within`: `border-color: #5EEAD4`, outer crisp ring `box-shadow: 0 0 0 2px rgba(94, 234, 212, 0.25)` (no soft neon spread).
  - `Input Field`: `15px` `#F8FAFC`, `line-height: 1.6`, placeholder `Hold Space to speak` in `#CBD5E1` (`opacity: 1`).
  - `Feedback Pill` (`8px` above bar): `rgba(10, 12, 18, 0.78)`, `border: 1px solid rgba(255, 255, 255, 0.18)`, pill-shaped (`border-radius: 999px`), `padding: 8px 16px`, `12px` `#F8FAFC`.

### 4.6 Buttons（按钮族 — 完整五态规范）
每个功能区块最多 **1 个**实心主按钮，禁止在按钮上添加霓虹外发光。

| Variant | Geometry | Default | Hover | Active | Focus-Visible | Disabled |
|---|---|---|---|---|---|---|
| **Primary CTA**（例：`Send` / `签发`） | `height: 40px`（指令条内）/ `44px`（独立按钮）, `padding: 0 20px`, `border-radius: 12px`, `15px` `font-weight: 700` | Fill `#5EEAD4`, Ink `#030309`, `border: 0` | Fill `#7AF0DF`, `transform: translateY(-1px)` | Fill `#45D9C3`, `transform: translateY(1px)` | `outline: 2px solid #5EEAD4; outline-offset: 2px` | `opacity: 0.45; cursor: not-allowed; transform: none` |
| **Secondary / Ghost** | `height: 44px`, `padding: 0 20px`, `border-radius: 12px`, `15px` `font-weight: 600` | Fill `rgba(10, 12, 18, 0.55)`, Border `1px solid rgba(255, 255, 255, 0.18)`, Ink `#F8FAFC` | Border `#5EEAD4`, Ink `#5EEAD4` | `transform: translateY(1px)`, Fill `rgba(94, 234, 212, 0.10)` | `outline: 2px solid #5EEAD4; outline-offset: 2px` | `opacity: 0.45; cursor: not-allowed` |
| **Destructive / Blocker** | `height: 44px`, `padding: 0 20px`, `border-radius: 12px`, `15px` `font-weight: 600` | Fill `rgba(251, 113, 133, 0.16)`, Border `1px solid #FB7185`, Ink `#FFE4E6` | Fill `rgba(251, 113, 133, 0.26)` | `transform: translateY(1px)` | `outline: 2px solid #FB7185; outline-offset: 2px` | `opacity: 0.45; cursor: not-allowed` |

### 4.7 Form Inputs（次级视图与签发弹窗表单）
- **Label Placement**: 标签必须位于输入框**正上方**（`12px` `#CBD5E1`, `margin-bottom: 8px`）；**严禁浮动标签（floating labels）**。
- **Control Geometry**: `height: 44px`, `padding: 0 16px`, `border-radius: 12px`, fill `rgba(10, 12, 18, 0.65)`, border `1px solid rgba(255, 255, 255, 0.14)`, `15px` `#F8FAFC`.
- **Focus State**: `border-color: #5EEAD4; box-shadow: 0 0 0 2px rgba(94, 234, 212, 0.25); outline: none`.
- **Helper & Error Text**: 辅助提示与校验错误固定在输入框下方 `4px` 处（`12px`, `line-height: 1.6`）；错误态边框切换 `#FB7185`，错误文本 `#FFE4E6` 并前置 `14×14px` SVG 警示图标。

### 4.8 System States（加载态 / 空态 / 错误态）
- **Loading State**: 使用与真实卡内条目等尺寸的骨架微光条（`rgba(255, 255, 255, 0.06)` → `rgba(255, 255, 255, 0.12)`，仅平移渐变遮罩 `1600ms`），所有 `data-fact` 槽位先显示 `—`。**严禁通用圆形旋转 Spinner。**
- **Empty State**: 必须以中文真实交代业务状态与下一步路径（例：`暂无待拍板事项 · 12 席自动值守中`），严禁空洞的 `"No data"`，严禁将「待补」写成英文占位词。
- **Error State**: 在受损卡片内联展示 `3px` 左侧 `#FB7185` 珊瑚红警示条 + 明确故障原因 + `44px` 次级重试按钮；接口未达的数值位一律渲染 `—`。

---

## 5. Layout Principles & Grid System（布局栅格与响应式策略）

### 5.1 4pt Spacing Scale（4pt 基准栅格）
全系统外边距、内边距、元素间距严格取 `4px` 的整数倍：
- `4px`（微间距：图标与文本、错误文案上边距）
- `8px`（紧凑列表行间距、徽章内边距）
- `12px`（玻璃卡内区块间距、判断链行间距）
- `16px`（紧凑桌面端边缘安全距、平板/移动端栅格间距）
- `20px`（标准玻璃卡内边距 `padding: 20px`、按钮左右内边距）
- `24px`（标准桌面端边缘安全距）
- `40px`（阻塞警示条高度、Docked CTA 高度）
- `44px`（全部独立交互元素最小可点击热区）
- `56px`（底部指令条总高）

### 5.2 Z-Index Stratification & Safe Zone（Z 轴分层与球心安全区）
1. **`z-index: 1` — 3D 球体舞台层**：`position: fixed; inset: 0; width: 100%; height: 100dvh`，支持直接指针拖拽旋转与滚轮缩放。
2. **`z-index: 10` — HUD 玻璃容器层**：`position: fixed; inset: 0; pointer-events: none`，内部 `.glass-card` 与 `.input-bar` 设置 `pointer-events: auto`，确保屏幕中间星野区域鼠标可直接穿透操控球体。
3. **`z-index: 20` — 展开态抽屉与反馈浮泡**：12 席展开列表或输入反馈条。
4. **`z-index: 40` — 签发确认模态门**：需医师/指挥官拍板的阻断式确认窗。
- **中心安全区铁律**：视口正中 `≥ 55%`（目标 `60%–72%`）高度 × 中央 `42%` 宽度范围内**严禁出现任何常驻 HUD 卡片、文字或遮罩**。

### 5.3 Viewport & Responsive Breakpoints（视口与多端响应式规则）
- 使用 `min-height: 100dvh` / `height: 100dvh`（**严禁单独使用 `h-screen` / `100vh`**，防止移动端地址栏跳变）。
- 全部布局使用 CSS Grid 与绝对角落锚点，**严禁 `calc()` 百分比 Flex Hack**；`overflow-x: hidden`，任何断点横向溢出必须为 **`0px`**。

| Breakpoint | Edge Gap | Card Width | Hero Size | Layout Behavior |
|---|---|---|---|---|
| **Standard Desktop (`≥ 1441px`, e.g. `1920×1080`)** | `24px` | `364px` | `96px` | 四角锚点 + 底部居中指令条（`min(520px, calc(100vw - 820px))`），右上角开放留白给星云与粒子球 |
| **Compact Desktop (`1024px–1440px`, e.g. `1280×800`)** | `16px` | `300px` | `76px` (`clamp(72px, 5vw, 96px)`) | 四角锚点 + 底部居中指令条（`min(480px, calc(100vw - 664px))`），不滚动即可读完四要素且与球心 `0` 重叠 |
| **Tablet (`768px–1023px`)** | `16px` | `1fr` (2-col) | `72px` | 上半屏 `48dvh` 完整展示无遮挡粒子球，下半屏切换为 2 列 CSS Grid（`grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px`），底部吸底 `56px` 指令条 |
| **Mobile (`< 768px`)** | `16px` | `100%` (1-col) | `72px` | **强制折叠为单列流**（`grid-template-columns: 1fr; gap: 12px`）：顶部 `44dvh` 粒子球舞台 → Hero 结论卡 → 四要素判断链卡 → 12 席手风琴卡 → 吸底 `56px` 指令条（预留 `env(safe-area-inset-bottom)`）；所有交互热区 `≥ 44×44px` |

### 5.4 Secondary Page Grid Rules（次级子页布局）
当从驾驶舱进入全屏详情页或管理页时（容器 `max-width: 1440px; margin: 0 auto`）：
- 采用非对称双栏（`grid-template-columns: 7fr 5fr` 或 `280px minmax(0, 1fr)`）或 `3 列 × 4 行` 12 席密集矩阵。
- **严禁**「3 张等宽卡片横向并排」的通用营销网格。

---

## 6. Motion & Interaction Philosophy（动效哲学与精确参数）

### 6.1 Dual-Track Motion Architecture（双轨动效隔离）

#### Track A — Stage Layer（WebGL 粒子球体层，源自 `muse-ball.html` 基准参数）
- **球面粒子呼吸位移**：`sin(uTime * 1.35 + aPhase * 6.2831 + pos.y * 1.6) * 0.05`
- **粒子亮度微闪**：`0.5 + 0.5 * sin(uTime * 2.1 + aPhase * 12.0)`
- **三色轨道环转速与倾角漂移**：
  - 青色内环（`#19E3FF`, `r=3.85`）：角速度 `+0.55 rad/s`，倾角漂移 `+0.05 rad/s`
  - 品红中环（`#FF4DD8`, `r=4.45`）：角速度 `-0.38 rad/s`，倾角漂移 `-0.035 rad/s`
  - 琥珀外环（`#FFC61A`, `r=5.05`）：角速度 `+0.24 rad/s`，倾角漂移 `+0.028 rad/s`
  - 彗星拖尾：`26` 段相加混合线段，张角 `0.85 rad`，亮度衰减指数 `pow(1 - i / 26, 1.6)`
- **指针斥力场与脉冲波**：斥力半径 `1.2` 单位，法向位移 `+0.6`，强度平滑 `1 - exp(-7 * dt)`，位置跟随 `1 - exp(-10 * dt)`；聚焦脉冲持续 `2.4s`，波前速度 `2.7 units/s`，高斯波宽 `exp(-pow((d - front) * 3.0, 2.0))`。
- **拖拽阻尼与惯性**：惯性衰减 `exp(-2.4 * dt)`，四元数球面插值阻尼 `1 - exp(-6.5 * dt)`；星野双层自转 `+0.0045 rad/s`，彩虹星尘反向 `-0.011 rad/s`。

#### Track B — HUD Glass Layer（严格锁定仅 2 处循环动效）
球体之外的 HUD 玻璃层**仅允许以下 2 处 `@keyframes` 循环动画**，禁止新增第 3 处：
1. **`hero-breathe`**：仅作用于 Hero `96px` 核心数字，`opacity: 0.90 → 1.00 → 0.90`，周期 `4000ms`，`ease-in-out infinite`。
2. **`blocker-pulse`**：仅作用于激活态 `40px` 红色阻塞警示条与失败席位行，`opacity: 0.96 → 1.00 → 0.96`，周期 `3000ms`，`ease-in-out infinite`。

### 6.2 Interactive Transitions & Spring Physics（交互弹簧与性能纪律）
- **抽屉 / 弹窗 / 卡片展开**：弹簧参数 `stiffness: 100, damping: 20, mass: 1`（CSS 等效曲线：`260ms cubic-bezier(0.22, 1, 0.36, 1)`）。
- **微交互反馈**（按钮悬停/按压、折叠箭头 `180deg` 翻转、聚焦边框）：`160ms–180ms cubic-bezier(0.22, 1, 0.36, 1)`，禁止线性 `linear` 缓动。
- **列表瀑布入场**（12 席清单展开时）：逐项延迟 `30ms`（总跨度封顶 `240ms`），仅动画 `transform: translateY(6px) → 0` 与 `opacity: 0 → 1`。
- **GPU-Only 铁律**：所有 CSS 动画与过渡**仅允许操作 `transform` 与 `opacity`**（颜色边框静态切换除外）；**严禁动画 `top`、`left`、`width`、`height`、`margin` 或 `backdrop-filter`**。

### 6.3 Performance Guard & Accessibility Fallbacks（性能降级与无障碍降噪）
- **自动画质阶梯降级**：硬件目标 `≥ 40 fps`；每 `1.5s` 统计一次 `requestAnimationFrame` 窗口帧率，若持续 `< 25 fps`，按单调阶梯自动切换球体档位：
  - `high`（炫彩）：`4200` 球面粒子 / `950` 恒星 / `260` 星尘 / `dpr ≤ 1.75`
  - `mid`（均衡）：`2600` 球面粒子 / `600` 恒星 / `180` 星尘 / `dpr ≤ 1.50`
  - `eco`（流畅）：`1400` 球面粒子 / `350` 恒星 / `110` 星尘 / `dpr ≤ 1.25`
- **`prefers-reduced-motion: reduce`**：WebGL 渲染完成首帧清晰静止画面后立即冻结帧循环；强制关闭 `hero-breathe`、`blocker-pulse` 及全部 CSS 过渡动画。
- **`document.hidden === true`**：标签页切入后台时立即暂停 `requestAnimationFrame` 主循环，恢复可见后无缝续帧。

---

## 7. Anti-Patterns Checklist（反模式清单 — 违反即返工）

| # | Banned Pattern（禁止项） | Concrete Detection Rule（判定标准） |
|---|---|---|
| 1 | **使用 emoji 当结构图标或装饰** | 界面任何位置（标题、按钮、状态点、列表前缀）出现 Unicode emoji 字符即 FAIL；全部图标使用 `1.5px` 描边 inline SVG |
| 2 | **假数据占位、编造指标与 `lorem ipsum`** | 出现 `lorem ipsum`、`99.98% SLA`、`124ms`、`18.5k`、`John Doe`、`Acme`、`Nexus` 或硬编码非接口数字即 FAIL；真实数据未就绪统一渲染 `—` 并标注 `data-fact` |
| 3 | **把「待补」写成英文装饰词** | 出现 `TBD`、`TO BE ADDED`、`COMING SOON`、`COGNITIVE SURFACE`、`SYSTEM // 2026`、`LABEL // YEAR` 等英文装饰词组即 FAIL；待补或空态一律使用真实中文口径 |
| 4 | **纯暗色零亮点或克制极简路线** | 出现灰阶冷淡大留白、无星野背景、无三色辉光，或把球体缩小至 `< 55%` 视口高度 / 降饱和 / 加暗罩即 FAIL |
| 5 | **使用纯黑 `#000000`** | 任意背景、阴影基色或边框出现 `#000000` / `rgb(0,0,0)` 不透明色即 FAIL |
| 6 | **使用被禁字体或正文衬线** | 出现 `Inter`、`Times New Roman`、`Georgia`、`Garamond`、`Palatino`，或在正文/表格/标签中使用衬线字体即 FAIL |
| 7 | **功能域占用色相** | 为 `生产 / 研发 / 情报 / 经营 / 风险` 分配任何非灰阶颜色即 FAIL |
| 8 | **语义混用与霓虹外发光** | 单组件出现 ≥2 种语义色、引入 `#5EEAD4` 之外的第二个 UI 强调色，或在 HUD 按钮/卡片上使用霓虹 `box-shadow` glow 即 FAIL |
| 9 | **玻璃卡内文本对比度不足** | 玻璃卡内任意可见文字实测对比度 `< 7:1`（对星野背景穿透后的卡底）即 FAIL |
| 10 | **字阶越界或正文行高过密** | 使用 `96/44/28/20/15/12` 之外的字号，或正文 `line-height < 1.6` 即 FAIL |
| 11 | **遮挡球心、三等分网格或横向溢出** | HUD 卡片压住中心球体安全区、出现三等分等高卡片列、使用 `h-screen` 或任何断点横向滚动 `> 0px` 即 FAIL |
| 12 | **陈旧 AI 表单与动效套路** | 使用浮动输入框标签、圆形加载 Spinner、自定义鼠标光标、`Scroll to explore` 提示、AI 空洞营销词（赋能/颠覆/无缝/`Elevate`/`Seamless`/`Unleash`/`Next-Gen`）即 FAIL |
| 13 | **缺失医学合规提示或泄漏患者隐私** | 移除 `AI 输出需医学顾问审核 · 诊断与处方由执业医师签发`，或在测试/截图/演示中出现真实患者信息即 FAIL |
| 14 | **HUD 新增第 3 处循环动效** | 除 `hero-breathe` 与 `blocker-pulse` 外增加任何 HUD 常驻 CSS 循环动画即 FAIL |

---

## 8. Stitch Screen Prompt Blueprint & Frontend Self-Check（Stitch 提示词蓝图与前端自检门）

### 8.1 Stitch Ready-to-Use Prompt Seed（供 Stitch 生成新屏直接引用）
> Design a dark cosmic command cockpit screen for **方舟大脑 ArkBrain** governed strictly by `docs/ui/DESIGN.md`. Anchor the full-bleed viewport (`100dvh`) around an unobstructed, high-bloom 3D dopamine particle sphere centered over a deep violet-obsidian starfield (`#030309`) with violet (`#6D28D9`), cyan (`#19E3FF`), magenta (`#FF4DD8`), and amber (`#FFC61A`) orbital trails. Float perimeter frosted-glass HUD panels (`rgba(10, 12, 18, 0.55)`, `backdrop-filter: blur(14px)`, `1px solid rgba(255, 255, 255, 0.10)`, `16px` radius, `20px` padding) around the edges while leaving the central `≥ 55%` sphere zone and upper-right nebula completely open. Display all four judgment-chain elements above the fold (`结论 → 依据来源 → 等待时长 → 下一步动作/门`) plus the medical compliance footer (`AI 输出需医学顾问审核 · 诊断与处方由执业医师签发`). Enforce the exact `96/44/28/20/15/12px` type scale (`line-height ≥ 1.6` for body), `4pt` spacing grid, `#5EEAD4` as the sole UI accent, `#34D399`/`#FBBF24`/`#FB7185` strictly for status, grayscale vertical bars (`#F1F5F9`→`#475569`) with Chinese labels for the 5 functional domains, `≥ 7:1` text contrast inside glass cards, zero emojis, zero English placeholder tags, and `—` for any unpopulated real-data slots.

### 8.2 Frontend Engineer Executability Self-Check（前端工程师落地 12 项 PASS/FAIL 门禁）
1. **视觉主角**：球体舞台占桌面视口高度 `≥ 55%`（目标 `60%–72%`），零降饱和、零暗罩、球心零卡片遮挡。
2. **双层隔离**：舞台层保留全量三色星云与粒子辉光；HUD 层零霓虹 `box-shadow` 外发光，仅 `#5EEAD4` 一个交互强调色。
3. **语义与域色**：`#5EEAD4` / `#34D399` / `#FBBF24` / `#FB7185` 严格各司其职；5 个功能域仅用 `4×24px` 灰阶竖条 + 中文。
4. **字阶与行高**：全站只出现 `96 / 44 / 28 / 20 / 15 / 12px` 六档（`≤1440px` Hero `clamp(72px, 5vw, 96px)`），正文 `line-height ≥ 1.6`。
5. **4pt 栅格**：所有间距/尺寸/圆角（卡片 `16px`、内边距 `20px`、输入条 `56px`、热区 `≥ 44px`）均为 `4px` 整数倍。
6. **玻璃卡与对比度**：`rgba(10, 12, 18, 0.55)` + `blur(14px)` + `1px rgba(255, 255, 255, 0.10)`，卡内全部文本实测对比度 `≥ 7:1`。
7. **判断链四要素**：`1920×1080` 与 `1280×800` 不滚动同时读出 `结论 → 依据来源 → 等待时长 → 下一步动作/门`。
8. **合规底线**：医学顾问审核与医师签发声明固定可见；无真实患者隐私。
9. **双轨动效**：HUD 仅含 `hero-breathe`（4s）与 `blocker-pulse`（3s）两处循环；交互动画仅改 `transform`/`opacity`。
10. **降级与降噪**：`< 25 fps` 自动降画质；`prefers-reduced-motion: reduce` 定格首帧且停全部动效；`document.hidden` 停渲染。
11. **响应式收口**：`< 768px` 单列折叠、横向溢出 `0px`、使用 `100dvh`。
12. **零禁用项**：无 emoji、无假数据/`lorem ipsum`、无英文「待补」装饰、无 `Inter`/纯黑 `#000000`、所有动态值带 `data-fact` 或显示 `—`。
