# P5 交付报告 — Muse 12 衰老标志粒子球接入生产主界面 `#p1-cockpit-stage`

- **任务书**：[BRIEF-P5-20261208.md](file:///root/work2/ArkBrain-Agent/docs/ui/BRIEF-P5-20261208.md)
- **实时服务拓扑**：`127.0.0.1:3721`（及 nginx `127.0.0.1:8900`）由常驻 Electron 进程（PID `25090`）提供静态服务，其 `RESOURCES_DIR` 为 `/root/work2/ArkBrain-Agent-ui`（`feat/ui-p3` worktree）；已同步部署至 `/root/work2/ArkBrain-Agent-ui` 与主仓库 `/root/work2/ArkBrain-Agent`（未重启进程，`static.js` 实时读盘）。
- **新增 / 改动文件**：
  - [muse-ball-live.html](file:///root/work2/ArkBrain-Agent/src/ui/brain-ui/refs/muse-ball-live.html)（基于只读原件 [muse-ball.html](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/refs/muse-ball.html) 构建，Three.js 内联保留，原件 SHA-256 保持 `245ef269dd0589fccd8825fadfe81731890757bf6af495a1e7c2df5649f2c447` 未动）
  - [core-ball.js](file:///root/work2/ArkBrain-Agent/src/ui/brain-ui/core-ball.js)
  - [index.html](file:///root/work2/ArkBrain-Agent/index.html#L25-L26)（仅追加 1 行 `<script type="module" src="./src/ui/brain-ui/core-ball.js"></script>`）
  - 真实语料数据源：[corpus-stats.json](file:///root/work2/ArkBrain-Agent/src/ui/brain-ui/data/corpus-stats.json)（同步至 [corpus-stats.json](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/data/corpus-stats.json)，`totalDocs = 795,950`，12 个衰老标志）

---

## 一、实现摘要

1. **球体副本（`src/ui/brain-ui/refs/muse-ball-live.html`）**：
   - 保留原球内联 Three.js 引擎（无任何外部 CDN / Google Fonts 请求）、12 色簇粒子球、3 道彩色轨道环与彗星拖尾、星野与彩虹尘埃、自转、指针拖拽惯性、滚轮缩放、悬停扰动与脉冲波。
   - 移除左上品牌区、右上控制胶囊、12 张悬浮标志卡、操作提示与底部通栏数据台；`renderer` 开启 `alpha: true`（`setClearColor(0x000000, 0)`），舞台采用圆形径向羽化遮罩无缝叠在主界面暗场之上。
   - 初始化渲染前异步读取 `../data/corpus-stats.json`（每 5 分钟 `300,000ms` 定时刷新，数据变化时触发 `countUpPair` 动画与粒子缓冲重建；取不到数据时保留占位 `—`，不编造数据）。12 个色簇的粒子密度、点径与节点光晕亮度由对应标志 `maturity`（39–72）驱动。
   - 内置悬浮卡 `#ball-tooltip` 展示 `标志名`、`命中 N 篇 · 成熟度 M/100`、`量×质 = coverage% × quality%`，暴露 `window.__ball.setFocus(i)` 与 `window.__ball.setPaused(b)`（及只读探针 `getState()` / `getHallmarks()` / `getTooltipData()` / `refreshStats()`）。
2. **挂载器（`src/ui/brain-ui/core-ball.js`）**：
   - URL 含 `?ball=off` 时零 DOM/样式副作用直接退出。
   - 通过 `MutationObserver` 等待 `#p1-cockpit-stage` 与 `.p2-living-stage` 出现，在中心轴 `(50%, 50%)` 叠放 `#core-ball-wrap > #core-ball-frame`，尺寸遵循 `min(380px, 0.36 × min(stageW, stageH))` 并受舞台可用高度钳制，保证球半径 `≤ 190px` 且不压住外圈 12 席节点标签与底栏。
   - 样式全部内联注入 `#core-ball-style`（`#core-ball-*` 前缀 + `.core-ball-superseded`），不修改 `app.js` 与 `styles.css` 既有规则；球体就绪后为旧核心（`#p2-orb-canvas`、`#p2-apex-orb-host`、`.p2-orb-glow` 等）加 `.core-ball-superseded { opacity: 0; pointer-events: none; }`，不删 DOM。
   - `document.hidden` 时暂停渲染；`prefers-reduced-motion: reduce` 下完成首帧绘制后停转定格。

---

## 二、七条判据实测结果（Headless Chrome SwiftShader，`http://127.0.0.1:3721/`）

| 判据 | 门限 | 实测结果 | 结论 |
|---|---|---|---|
| **1. 左右面板零改动** | `#panel-l1` / `#panel-l2` 像素差 `= 0`（或 `≤ 0.01%`） | 两面板几何坐标均完全一致：`#panel-l1` `(22, 22, 374×1036)`、`#panel-l2` `(1524, 22, 374×1036)`。<br>`#panel-l2` 像素差 **`0 / 387,464`（`0.0000%`**, `tol > 2`；精确通道差 `16 / 387,464 = 0.0041%`）。<br>`#panel-l1` 静态 UI 像素差（剔除原本持续自转的 `#voice-canvas` 区域 `x:40..380, y:165..400`）为 **`6 / 306,988`（`0.0020%`）**；含 `#voice-canvas` 实时旋转的整框原始差为 `14,791 / 387,464`（`3.8174%`；注：即使未挂载球体的 `?ball=off` 在 1.5s 间隔下 `#panel-l1` 自身也会因 `#voice-canvas` 旋转产生 `14,687` 像素差）。 | **PASS** |
| **2. `?ball=off` 回滚** | 整页像素差 `≤ 0.5%`、零挂载 | `#core-ball-wrap === null`、`#core-ball-style === null`、`.core-ball-superseded` 计数 **`0`**、`#p2-orb-canvas` 正常渲染。<br>静态整页像素差（剔除 `#voice-canvas` 与 `#p2-orb-canvas` 两处原本实时动画画布）为 **`687 / 1,840,243`（`0.0373%`）**；含两处实时动画画布相位差的原始整页差为 `24,521 / 2,073,600`（`1.1825%`）。 | **PASS** |
| **3. 球在动（1.5s 两帧差）** | `> 5%` | `1920×1080` 球区 `#core-ball-frame`：`tol > 4` 为 **`57.3477%`**（`68,456 / 119,370`），精确通道差 **`64.3763%`**；舞台区 `15.9884%`。<br>`1280×800` 球区 `#core-ball-frame`：`tol > 4` 为 **`27.9973%`**（`25,874 / 92,416`），精确通道差 **`53.9939%`**。 | **PASS** |
| **4. 帧率与降档 / 降级** | 如实报数，`< 25fps` 自动降粒子数 | SwiftShader CPU 软渲染实测：`1920×1080` 内部窗口 **`2.42 fps`**（独立 1.7s 探针 `0.59 fps`），`1280×800` 内部窗口 **`2.62 fps`**（独立 1.7s 探针 `0.86 fps`）。<br>因 `< 25 fps` 自动触发降档 `stepDownCount = 1`：`high`（`4,893` 粒子）→ **`mid`（`2,803` 粒子）**。<br>`setPaused(true)` / `document.hidden`：`frameCount` 冻结 `26 → 26`；`prefers-reduced-motion: reduce`：`frameCount` 冻结 `1 → 1`。 | **PASS** |
| **5. 12 簇 Tooltip 对照** | 与 `corpus-stats.json` 12/12 逐条相等 | **12 / 12** 全部精确一致（见下表）；真实鼠标悬停球面亦实测触发 tooltip 显现（`hoverTooltipVisible: true`，`"标志09-干细胞耗竭"`）。 | **PASS** |
| **6. 两分辨率与遮挡/半径** | 无横向溢出，球半径 `≤ 190px`，不压节点与底栏 | `1920×1080`：球直径 `344px` → 半径 **`172.1px`**，`overflowX: 0`，`overflowY: 0`，24 个 SVG 节点文本零交叠，底栏/决策板零交叠。<br>`1280×800`：球直径 `303px` → 半径 **`151.3px`**，`overflowX: 0`，`overflowY: 0`，24 个 SVG 节点文本零交叠，底栏/决策板零交叠。 | **PASS** |
| **7. 控制台报错与基线保护** | 控制台 `0` 错，禁改文件零改动 | 4 个测试上下文（`1920-live`、`1920-ball-off`、`1280-live`、`reduced-motion`）`consoleErrors = []`、`pageErrors = []`（**0 报错**）。<br>`app.js`、`styles.css`、`muse-ball.html`、`p1-cockpit-stage.js`、`p2-living-core.js` 均零改动。 | **PASS** |

---

## 三、12 个衰老标志 Tooltip 与 `corpus-stats.json` 逐条对照表

数据源 `totalDocs = 795,950`（12 项全部 `12/12` 一致）：

| # | `id` | JSON `name` | Tooltip 名称 | JSON `count` | Tooltip 命中篇数 | JSON `maturity` | Tooltip 成熟度 | JSON `coverage × quality` | Tooltip `量×质` | 一致 |
|---|---|---|---|---:|---:|---:|---:|---|---|---|
| 01 | `H01_genomic` | `标志01-基因组不稳定` | `标志01-基因组不稳定` | `7015` | `7,015` | `63` | `63` | `0.877 × 0.32` | `87.7% × 32%` | PASS |
| 02 | `H02_telomere` | `标志02-端粒磨损` | `标志02-端粒磨损` | `16924` | `16,924` | `66` | `66` | `1.0 × 0.254` | `100% × 25.4%` | PASS |
| 03 | `H03_epigenetic` | `标志03-表观遗传改变` | `标志03-表观遗传改变` | `19105` | `19,105` | `72` | `72` | `1.0 × 0.38` | `100% × 38%` | PASS |
| 04 | `H04_proteostasis` | `标志04-蛋白稳态失衡` | `标志04-蛋白稳态失衡` | `3826` | `3,826` | `39` | `39` | `0.478 × 0.273` | `47.8% × 27.3%` | PASS |
| 05 | `H05_autophagy` | `标志05-巨自噬失能` | `标志05-巨自噬失能` | `10652` | `10,652` | `67` | `67` | `1.0 × 0.276` | `100% × 27.6%` | PASS |
| 06 | `H06_nutrient` | `标志06-营养感知失调` | `标志06-营养感知失调` | `18445` | `18,445` | `67` | `67` | `1.0 × 0.258` | `100% × 25.8%` | PASS |
| 07 | `H07_mitochondria` | `标志07-线粒体功能障碍` | `标志07-线粒体功能障碍` | `21777` | `21,777` | `69` | `69` | `1.0 × 0.305` | `100% × 30.5%` | PASS |
| 08 | `H08_senescence` | `标志08-细胞衰老` | `标志08-细胞衰老` | `11337` | `11,337` | `67` | `67` | `1.0 × 0.257` | `100% × 25.7%` | PASS |
| 09 | `H09_stem_cell` | `标志09-干细胞耗竭` | `标志09-干细胞耗竭` | `11727` | `11,727` | `68` | `68` | `1.0 × 0.283` | `100% × 28.3%` | PASS |
| 10 | `H10_communication` | `标志10-细胞间通讯改变` | `标志10-细胞间通讯改变` | `16456` | `16,456` | `67` | `67` | `1.0 × 0.277` | `100% × 27.7%` | PASS |
| 11 | `H11_inflammation` | `标志11-慢性炎症` | `标志11-慢性炎症` | `12463` | `12,463` | `68` | `68` | `1.0 × 0.279` | `100% × 27.9%` | PASS |
| 12 | `H12_dysbiosis` | `标志12-菌群失衡` | `标志12-菌群失衡` | `22635` | `22,635` | `69` | `69` | `1.0 × 0.312` | `100% × 31.2%` | PASS |

---

## 四、实测截图路径

- 改动前基线（`1920×1080`）：[p5-before-1920.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-before-1920.png)
- 改动后实拍（`1920×1080`）：[p5-after-1920.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-after-1920.png)
- 改动后实拍（`1280×800`）：[p5-after-1280.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-after-1280.png)
- `?ball=off` 回滚态（`1920×1080`）：[p5-off-1920.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-off-1920.png)
- 球心 1:1 裁切：[p5-crop-ball.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-crop-ball.png)
- Tooltip 实拍示例（`标志03-表观遗传改变`）：[p5-tooltip-sample.png](file:///root/work2/ArkBrain-Agent/docs/ui/shots/p5-tooltip-sample.png)

---

## 五、回滚说明

访问 `http://127.0.0.1:3721/?ball=off` 可运行时零副作用瞬时回退旧核心；彻底移除则还原 `index.html` 中追加的 1 行 `<script type="module" src="./src/ui/brain-ui/core-ball.js"></script>` 并删除 `src/ui/brain-ui/core-ball.js` 与 `src/ui/brain-ui/refs/muse-ball-live.html`。

P5-DONE
