# P2-B 交付报告 — APEX 辐射网 + AI-Orb 活体核心（可回滚）

- **分支**：`feat/ui-p2`（基于 `8f27887` / tag `p1.1-baseline`，未 commit/push/切分支）
- **任务书**：[BRIEF-P2-B-20261206.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P2-B-20261206.md)
- **预览地址**：`http://127.0.0.1:3721/`（关闭开关回退地址：`http://127.0.0.1:3721/?p2=off`）

---

## 一、搬了什么（零构建、零 npm 依赖、零图片素材）

1. **APEX-UI 推理辐射网 `ReasoningWeb`**
   - 源：`/root/third-party-repos/apex-ui/components/ReasoningWeb.jsx`（MIT，`Copyright (c) 2026 Ruben Mouradian (Reznikov Engineering)`）
   - 移植至：[reasoning-web.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/reasoning-web.js)
   - 改造要点：剥离 React/JSX 外壳为纯原生 DOM/SVG + rAF 函数 `mountReasoningWeb(containerEl, opts)`；节点映射为方舟大脑 12 个数字员工（方案起草员/随访调度员/检测解读员/文献检索员/轨迹标注员/模型评测员/前沿追踪员/病例归档员/会员建档员/复检提醒员/配伍拦截员/合规脱敏员），按五色语义域着色（生产 `#34d399`、研发 `#60a5fa`、情报 `#a78bfa`、经营 `#fbbf24`、风险 `#fb7185`）；保留同心虚线轨道、PCB 回路、神经微粒、贝塞尔曲线辐射连线、每节点独立呼吸相位与沿曲线飞行的粒子、`fire(ids)` 协同连线，并支持 `待命` / `工作中` / `失败`（风险色 `#fb7185` + 断线虚线）三态。
   - 保留署名与许可：[CREDITS.md](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/CREDITS.md)、[LICENSE](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/LICENSE)。

2. **AI-Orb 四态球体 Shader**
   - 源：`/root/third-party-repos/ai-orb/src/shader.ts` + `renderer.ts` + `palettes.ts`（MIT，`Copyright (c) 2026 Nick Vyhouski`）
   - 移植至：[ai-orb.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/ai-orb/ai-orb.js)
   - 改造要点：去除 TS 类型合并为单一零依赖 ESM；保留全部 5 种材质（默认暗场 `aurora`）与 4 种运行态（`idle` / `listening` / `thinking` / `speaking`）；新增 `uScale` 缩放控制使球体居中落于 `≥560px` 画布内并留出辐射网轨道环；内置软件渲染器自适应保护（SwiftShader 下自动限制离屏像素上限，硬件 GPU 下跑全分辨率）；内置 WebGL 不可用时的 Canvas2D 平滑回落渲染器。
   - 保留许可：[LICENSE](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/ai-orb/LICENSE)。

3. **背景取舍（任务书 2C）**
   - `ShaderBackground.jsx` 未铺入页面：实测在双核 SwiftShader 环境下叠加第二组全区 WebGL 等离子着色的帧率开销会压低 `≥30fps` 预算且干扰中心节点读数，按任务书“若帧率不够就放弃，不强求”放弃接入；活体核心外层改用纯 CSS 多段径向辉光 `.p2-orb-glow`（无 shader bloom）。

4. **统一编排与真实事件驱动**
   - 新建 [p2-living-core.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p2-living-core.js)：作为唯一入口 `mountP2LivingCore()`，监听 `#action-log`、`#si-l2`、`#ai-activity`、`#voice-btn`、`#voice-status` 与 `document.body.classList` 真实状态变化，驱动球体四态与 12 个员工节点 `fire(ids)` / `failed` 状态，并统一调度 `document.hidden` 停绘、`prefers-reduced-motion: reduce` 静帧以及忙/闲分层频率控制。

---

## 二、文件改动清单与精确追加位置（Append-Only）

### 新增独立文件（可直接删除）
- [p2-living-core.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p2-living-core.js) — P2-B 唯一入口与运行态开关/真实事件桥接
- [ai-orb.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/ai-orb/ai-orb.js) — AI-Orb WebGL1 + Canvas2D 零依赖单文件 ESM
- [LICENSE](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/ai-orb/LICENSE) — AI-Orb MIT 许可副本
- [reasoning-web.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/reasoning-web.js) — APEX-UI ReasoningWeb 纯 SVG+rAF 零依赖 ESM
- [CREDITS.md](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/CREDITS.md) — APEX-UI 21st.dev 组件署名文件
- [LICENSE](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/LICENSE) — APEX-UI MIT 许可副本
- [p2-1920x1080.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1920x1080.png)、[p2-1280x800.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1280x800.png) — 验收实截

### 既有文件追加位置（`git diff` 零删行，`+235 -0`）
| 既有文件 | 原基线末尾行 | 追加起止行 | 追加内容与回退说明 |
|---|---|---|---|
| [app.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/app.js#L3961-L3965) | `L3960` | **`L3961–L3965`**（+5 行） | 在文件最末尾追加 `import("./p2-living-core.js").then(({ mountP2LivingCore }) => mountP2LivingCore())`；**删掉 `L3961–L3965` 这 5 行即可完全回退**。 |
| [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css#L7701-L7930) | `L7700` | **`L7701–L7930`**（+230 行） | 在文件最末尾追加严格限定于 `body.p2-living-core-on` 作用域下的布局与光晕样式；**删掉 `L7701–L7930` 这 230 行即可完全回退**。 |

---

## 三、运行时开关说明

开关判定函数 `isP2Enabled()` 位于 [p2-living-core.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p2-living-core.js) 最顶部，在任何 DOM 注入、`body.classList.add("p2-living-core-on")`、Observer 或 WebGL 上下文创建之前执行：

- **默认开启**：直接访问 `http://127.0.0.1:3721/`
- **URL 临时关闭（立即回退 P1.1）**：`http://127.0.0.1:3721/?p2=off`（也支持 `?p2=0` / `?p2=false`）
- **持久化关闭（刷新保持回退 P1.1）**：在控制台或初始化脚本执行 `localStorage.setItem("arkbrain-p2", "off")`
- **URL 强制开启（覆盖 localStorage）**：`http://127.0.0.1:3721/?p2=on`

---

## 四、双分辨率实测数字（Chrome Headless，`http://127.0.0.1:3721/`）

> 测试环境：Linux（Node `v22.22.0`、Google Chrome `145` headless、ANGLE SwiftShader Vulkan、`DPR=2` 截图与 `DPR=1` 纯帧率测试，`zh-CN`）。注：页面根元素既有 `DEFAULT_UI_ZOOM = 1.1`（`app.js:140`），故 `560px` CSS 盒渲染后 `getBoundingClientRect()` 为 `616px`。

| 实测指标 | 任务书门限 | `1920×1080` | `1280×800` | 结论 |
|---|---|---|---|---|
| **1. 中心 canvas 实际 CSS 尺寸** (`#p2-orb-canvas`) | 1920 档 `≥560px` | 计算样式 `560×560`（渲染 `616×616`） | 计算样式 `340×340`（渲染 `374×374`） | **PASS** |
| **2. 两帧（间隔 1.5s）像素差百分比** | `>0.5%` | 待命 `3.5877%` ｜ 忙碌 `4.4887%` | 待命 `7.1458%` ｜ 忙碌 `7.7192%` | **PASS** |
| **3. 1.5s `rAF` 回调数与估算 fps** | 忙碌 `≥30fps` | 待命 `76` 次（`50.5 fps`）<br>忙碌 `73` 次（**`48.4 fps`**） | 待命 `83` 次（`54.8 fps`）<br>忙碌 `81` 次（**`53.1 fps`**） | **PASS** |
| **4. 每帧 draw call / SVG 绘制元素数** | 实测报告 | WebGL `1` draw call/帧 ｜ SVG `138–150` 元素 | WebGL `1` draw call/帧 ｜ SVG `139–147` 元素 | **PASS** |
| **5. `document.getAnimations().length`** | 实测报告（`≤3`） | `2` | `2` | **PASS** |
| **6. 横向溢出节点数** | `0` | `0` | `0` | **PASS** |
| **7. `?p2=off` / `localStorage='off'` 与 P1.1 像素差** | `≈0` | `?p2=off`：全屏 `0.3783%`（中心舞台 `0.1210%`）<br>`ls=off`：全屏 `0.0579%`（中心舞台 `0.1072%`） | `?p2=off`：全屏 `0.7446%`（中心舞台 `0.3763%`）<br>`ls=off`：全屏 `0.5909%`（中心舞台 `0.3546%`） | **PASS** |
| 布局与可读性约束（呼吸间距 / 12 岗位 / 字号 / 报错） | `≥16px` / 全可读 / `≥15px`&`≥12px` / `0` 报错 | 间距 `17.6px`、12 名全见无遮挡、正文 `15px` / 注释 `12px`、错误 `0`、三段及红线全露出 | 间距 `17.6px`、12 名全见无遮挡、正文 `15px` / 注释 `12px`、错误 `0` | **PASS** |

补充说明与降级实测：
- `?p2=off` 与同会话纯 P1.1 基线的极微差异（中心区 `0.10%–0.38%`）仅来自左栏 D3 力导向图初始随机布局及实走“等待 `00:0X`”秒表数字，`body.p2-living-core-on` 类名、`#p2-orb-canvas` 与 `window.arkbrainP2Core` 均为 `false`。
- **`prefers-reduced-motion: reduce` 实测**：`rafActive: false`、`animations: 0`、1.5s 内 `drawsDelta: 0`、`rafDelta: 0`（仅绘制 1 帧静帧）。
- **WebGL 不可用回落实测**（屏蔽 `webgl` / `webgl2` 上下文）：自动切入 `mode: "canvas2d"`，中心 `20×20` 采样区 `400/400` 像素非空、`pageErrors: []`。

---

## 五、实测截图路径

- **1920×1080**：[p2-1920x1080.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1920x1080.png)
- **1280×800**：[p2-1280x800.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1280x800.png)

---

## 六、回滚命令（三选一，直接可执行）

```bash
# ① 运行时回退（不动代码）
open 'http://127.0.0.1:3721/?p2=off'
# ② 分支回退
git -C /root/work2/ArkBrain-Agent-ui checkout feat/ui-p1 && git reset --hard p1.1-baseline
# ③ 文件回退
tar xzf /root/backups/arkbrain-ui-20261206/p1.1-src-ui-1356.tgz -C /root/work2/ArkBrain-Agent-ui
```

P2B-DONE
