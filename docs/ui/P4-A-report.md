# P4-A 交付报告 — Muse 多巴胺粒子球嵌为首页视觉中心（快速版）

- **新增页面**：[p4.html](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p4.html)（预览：`http://127.0.0.1:8900/src/ui/brain-ui/p4.html`）
- **数据源球体（只读未改）**：[muse-ball.html](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/refs/muse-ball.html)（SHA-256：`245ef269dd0589fccd8825fadfe81731890757bf6af495a1e7c2df5649f2c447`）
- **任务书**：[BRIEF-P4-A-20261208.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P4-A-20261208.md)
- **回滚注释与方式**：`p4.html` 第 2 行含 `<!-- ROLLBACK: rm src/ui/brain-ui/p4.html -->`；未修改任何既有文件，亦未启用 `-clean` 副本，回滚直接删除 `src/ui/brain-ui/p4.html` 即可。

---

## 一、实现摘要

1. **球体层（同源 `<iframe>` + 注入裁层）**：
   - 全屏 `<iframe id="ball-frame" src="/src/ui/brain-ui/refs/muse-ball.html">`（`100% × 100%`，`border: 0`，`scrolling="no"`），零降饱和、零缩放、零暗罩，完整保留粒子球、3 道轨道环（青/品红/金）及彗星拖尾、星野星云、自动演示轮播与指针拖拽接管。
   - 在 `iframe` `load` 时同源注入 `<style id="p4-clean-style">`，直接隐藏左上品牌区、右上控制胶囊与状态条、12 张悬浮标志卡（含球心聚焦卡）、操作提示与底部通栏数据台，球心区域完全干净。
2. **判断链玻璃卡层（压在四角/底边，不遮球心）**：
   - 统一玻璃质感：`rgba(10, 12, 18, 0.55)` + `backdrop-filter: blur(14px)` + `1px solid rgba(255, 255, 255, 0.10)` + 圆角 `16px` + 内边距 `20px`。
   - **左上主卡（`#hero-card`）**：`今日值守 · 12-08 15:16` + 衬线大数字 `0`（`92px` / 1280 档 `76px`）`项待拍板` + 青色底线 + 结论行 `无阻塞签发项 · 今日 0 席受阻，12 席值守`；当存在今日受阻席位时显示 40px 红色警示条（经拦截注入模拟验证：`1 席受阻 · 文献检索员连续失败`）。
   - **左下判断链四要素卡（`#chain-card`）**：`依据来源`（`记忆 10 条 · 关联 11`）/ `上次交互`（实时刷新 `2 天前`）/ `周期`（`20 分钟` + 琥珀徽章 `已暂停`）/ `门`（绿点 · `无阻塞`）+ 医学合规提示。
   - **右下 12 席摘要卡（`#seats-card`）**：默认折叠，展示摘要 `1 警告 · 11 待命`；点击展开 12 行席位明细，域标识采用灰阶竖条（无域色），状态点严格语义着色（绿=产出、红=失败、琥珀=警告、灰=待命）。
   - **底部居中指令条（`#input-bar`）**：高度 `56px`，玻璃底座 + `Hold Space to speak` 占位 + `#5eead4` 实心 `Send` 按钮（提交至 `POST /message`）。
3. **真实数据源与动效约束**：
   - 复用 `p3-a.html` 的 `buildFacts()` 聚合 `/status`、`/memories`、`/settings/heartbeat`、`/events/history?path=all&limit=240`、`/conversations`，全部数字带 `data-fact` 标注，静态 HTML `<body>` 预置数字为 `0`。
   - 球体之外仅保留两处 CSS `@keyframes` 动效：`hero-breathe`（4s 透明度 `0.9 ↔ 1`）与 `blocker-pulse`（3s 透明度 `0.96 ↔ 1`）。
4. **性能降级与降噪控制**：
   - 同源接管 `iframe.contentWindow.requestAnimationFrame`：连续统计 1.5s 帧率，低于 `25fps` 时自动点击 `#qualityBtn` 逐档降画质（`炫彩 → 均衡 → 流畅`，不回跳）；`document.hidden` 暂停渲染；`prefers-reduced-motion: reduce` 下完成首帧绘制后定格并停止两处 HUD 动效。

---

## 二、七项实测自检（Playwright + Headless Chrome SwiftShader，`Asia/Shanghai`）

### 1. `iframe` 四类层裁切清单与球心遮挡检查

注入样式 `#p4-clean-style` 隐藏节点实测（`1920×1080` 与 `1280×800` 均全数 `display: none` 且 `0×0`）：

| 裁切目标 | 注入 CSS 选择器 | 匹配节点数 | 全部隐藏 (`display:none` 且 `0×0`) |
|---|---|---|---|
| 左上品牌区 | `header.hud, .hud-top, .brand` | `1` / `1` / `1` | 是 |
| 右上控制按钮与状态条 | `.hud-right, .hud-actions, #statusPill` | `1` / `1` / `1` | 是 |
| 全部悬浮标志卡（含球心卡） | `#cards, #cards .card` | `1` / `12` | 是 |
| 底部提示与通栏数据台 | `#hint, footer.band, #band` | `1` / `1` / `1` | 是 |

- **球心遮挡检查**：`overlapsCenter = []`（球心区域零任何 DOM 卡片遮挡）。

### 2. 判断链四要素、席位卡与输入条两分辨率布局实测

| 元素 | `1920×1080` 坐标与尺寸 | `1280×800` 坐标与尺寸 | 可见性 / 卡片重叠 |
|---|---|---|---|
| **左上主卡 (`#hero-card`)** | `(24, 24) → (388, 214)` · `364×190` | `(16, 16) → (316, 182)` · `300×166` | 完整可见 / `0` 重叠 |
| **左下四要素 (`#chain-card`)** | `(24, 852) → (388, 1056)` · `364×204` | `(16, 574) → (316, 784)` · `300×210` | 完整可见 / `0` 重叠 |
| **右下 12 席 (`#seats-card`)** | `(1532, 962) → (1896, 1056)` · `364×94` | `(964, 700) → (1264, 784)` · `300×84` | 完整可见 / `0` 重叠 |
| **底部输入条 (`#input-bar`)** | `(700, 1000) → (1220, 1056)` · `520×56` | `(400, 728) → (880, 784)` · `480×56` | 完整可见 / `0` 重叠 |

- 四要素真实渲染值：`依据来源: 记忆 10 条 · 关联 11`、`上次交互: 2 天前`、`周期: 20 分钟 已暂停`、`门: 无阻塞`。
- 12 席展开测试：点击展开后显示 `12` 行，`seatsTopOk: true`、`seatsBottomOk: true`，视口零溢出。

### 3. 玻璃卡内文字实测对比度（WCAG 2.1，基于截图真实像素）

| 分辨率 | 检测文本元素数 | 实测最低对比度 (`min`) | 最弱元素与实测前景 / 卡底 95 分位背景 RGB | 结论 |
|---|---|---|---|---|
| **`1920×1080`** | `28` | **`8.51 : 1`** | `badge-warn (已暂停)` · `fg=(254,243,199)` / `bg_95=(81,69,27)`（中位背景 `(37,39,26)` 达 `12.97:1`） | **PASS (`≥ 7:1`)** |
| **`1280×800`** | `28` | **`10.16 : 1`** | `chain-label (依据来源)` · `fg=(203,213,225)` / `bg_95=(40,39,23)`（中位背景 `(13,17,27)` 达 `12.71:1`） | **PASS (`≥ 7:1`)** |

### 4. 真实帧率（SwiftShader 软渲染如实报告）与自动降档

| 分辨率 | 1.5s+ 窗口 `rAF` 回调数 / 耗时 | 实测 `fps` | 初始 → 降档后画质 | 降档次数 |
|---|---|---|---|---|
| **`1920×1080`** | `7` 帧 / `1682.1 ms` | **`4.16 fps`** | `high` → `eco`（`画质 · 流畅`） | `2`（因 `< 25fps` 自动触发） |
| **`1280×800`** | `9` 帧 / `1918.1 ms` | **`4.69 fps`** | `high` → `eco`（`画质 · 流畅`） | `2`（因 `< 25fps` 自动触发） |

> 注：本机无头 Chrome 使用 SwiftShader CPU 软渲染，帧率实测为 `4.16–4.69 fps`（绝非 60fps），`p4.html` 性能守卫检测到 `< 25fps` 后已按预期自动将球体切换至 `eco` 档。

### 5. 两帧 1.5s 像素差实测（证明球体连续运动）

| 分辨率 | 全屏像素差（Euclidean RGB > 6 / max > 4 / max > 2） | 球心 600×600 裁切像素差（max > 8 / Euclidean > 6） | 结论 |
|---|---|---|---|
| **`1920×1080`** | **`13.46%`** / **`14.43%`** / **`27.38%`**（`max > 8`: `4.49%`） | **`9.92%`** / **`12.30%`** | **PASS (`> 5%`)** |
| **`1280×800`** | **`29.57%`** / **`30.01%`** / **`43.01%`**（`max > 8`: **`14.42%`**） | **`21.92%`** / **`29.82%`** | **PASS (`> 5%`)** |

### 6. 溢出、`data-fact`、动效、降级与基线完整性

- **横向 / 垂直溢出**：`1920×1080` 与 `1280×800`（含 12 席折叠与展开态）均为 **`0` / `0`**。
- **静态 HTML 数字 / 缺 `data-fact` 数字**：静态 `<body>` 数字 **`0`**；运行态缺 `data-fact` 数字（折叠态 & 12 席展开态）均为 **`0`**。
- **动效限制**：仅定义 `hero-breathe` 与 `blocker-pulse` **2** 处 `@keyframes`；注入模拟今日失败测试时 `#hero-blocker-bar`（`40px`）与 `.seat-row.is-failed` 正常触发 `blocker-pulse`。
- **`prefers-reduced-motion: reduce`**：实测 `heroAnim: "none"`，`reducedMotion: true`，完成初始渲染后 `frameCount` 冻结在 `6 -> 6`（保留静止帧）。
- **`document.hidden`**：模拟切入后台后 `paused: true`，`frameCount` 停止在 `11 -> 11`。
- **外部请求与控制台报错**：`p4.html` 自身外部请求 **`0`**（iframe 内 `muse-ball.html` 原件自带 Google Fonts 请求除外），`consoleErrors: []`、`pageErrors: []`。
- **既有文件零改动**：`git diff --name-only` 输出为空；`refs/muse-ball.html` SHA-256 保持 `245ef269dd0589fccd8825fadfe81731890757bf6af495a1e7c2df5649f2c447` 未变。

### 7. 实测截图

- `1920×1080` 全屏：[p4-1920.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p4-1920.png)
- `1280×800` 全屏：[p4-1280.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p4-1280.png)
- 球心 1:1 裁切（`600×600`）：[p4-crop-ball.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p4-crop-ball.png)

P4A-DONE
