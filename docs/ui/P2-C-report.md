# P2-C 交付报告 — 球体质感返工（锐利边缘 + ApexOrb 骨架 + 球内粒子 + 零遮挡零越界）

- **分支**：`feat/ui-p2`（基于 `p1.1-baseline` `8f27887` / `2d30660`，未新建分支、未 commit/push）
- **任务书**：[BRIEF-P2-C-20261206.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P2-C-20261206.md)
- **预览地址**：`http://127.0.0.1:3721/?p2=on`（关闭回退：`http://127.0.0.1:3721/?p2=off`）

---

## 一、四项返工改动明细

### 1. 提高球体有效缓冲分辨率、收窄 360° Rim 与去色带
改动文件：[ai-orb.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/ai-orb/ai-orb.js)
- **消除软件渲染器降采样陷阱（`resize()`）**：移除此前 `if (this.isSoftwareRenderer) dpr = 1` 与 `160px` 离屏上限；统一采用 `dpr = Math.min(window.devicePixelRatio || 1, 2)`，并通过 `minBackingPx = 1200` / `maxBackingPx = 1600` 保证在 `1920×1080` 与 `1280×800`（无论 `DPR=1` 还是 `DPR=2`、硬件 GPU 还是 SwiftShader）下 `canvas.width/height` 始终为 **`1200×1200`**。
- **专用高性能极光着色器（`AURORA_FRAGMENT_SHADER`）**：从原 5 材质单片 uber-shader 拆出零死分支的专用 `AURORA_FRAGMENT_SHADER`，用确定性 JS 预烘焙 `256×256` 无缝周期 RGBA 噪声纹理（`buildSeamlessNoiseRGBA` + `uNoiseTex`）替代每像素 64 次噪声循环，并关闭冗余全屏三角形 MSAA（`antialias: false`），在 SwiftShader 下将单帧绘制耗时从 `999.2ms` 降至 `224ms`。
- **3D 光照与 360° 收窄双边 Rim**：加入球面法线光照 `L = normalize(-0.38, 0.52, 0.76)` 与左上角微高光；用 `interiorMask = smoothstep(0.93, 0.52, r)` 收敛内部流场，消除此前 3 点/9 点亮斑与 12 点/6 点断暗；将外缘收窄为连续 360° 双边界 `rimOuter`（`0.942..0.998`）+ `rimInner`（`0.892..0.942`）+ 解析抗锯齿（`0.990..1.000`）。
- **去色带（Dithering）与去金色色板**：在输出前叠加屏幕空间 `±1/255` 三角分布抖动 `((d1 + d2 - 1.0) / 255.0)`；`arkBrainPalettes` 四态色板全部改为深海/钴蓝/天青/薄荷冰白语义层次，彻底去除 `speaking` 态的金色 `#fbbf24`。

### 2. 移植 APEX-UI `ApexOrb.jsx` + `apex-orb.css` 几何骨架
源参考：`/root/third-party-repos/apex-ui/components/ApexOrb.jsx`（222 行纯 SVG）与 `/root/third-party-repos/apex-ui/components/apex-orb.css`，移植为零依赖原生 ESM：[apex-orb.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/apex-orb.js)（`mountApexOrb(containerEl, opts)`），并通过 [p2-living-core.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p2-living-core.js) 叠放于 `#p2-orb-canvas`（`z-index: 3`）之上的 `#p2-apex-orb-host`（`z-index: 4`）。

| `ApexOrb.jsx` 原段落 | 移植至 `vendor/apex/apex-orb.js` 内容与改造 |
|---|---|
| `OUTER = [178, 194, 212, 230, 250]` + `crosshair ticks`（`L65, L108–L124`） | 改为按球半径 `R=204`（`orbScale=0.68`，`viewBox 0 0 600 600`）适配的 4 圈同心细环 `[216, 228, 242, 256]`（实/虚交替），补充 4 条正交十字准星与 24 根每 15° 精密刻度线，全部落于 `r <= 264 < 300` 不越界。 |
| `OrbitDot`（`L29–L38`） | 移植 5 颗双层同心轨道点，按方舟大脑五色域取色（生产 `#34d399`、研发 `#60a5fa`、情报 `#a78bfa`、经营 `#fbbf24`、风险 `#fb7185`），在 `step()` 中以不同角速度公转；**主环与骨架零金色**。 |
| `<defs>` 滤镜 + 主环描边 + `inner swirl` + `thinking` 虚线轨道（`L76–L153`） | 拆分为静态缓存层 `svgStatic` 与零滤镜动态层 `svgAnim`；将原 `stdDeviation="7"` 降为 **`stdDeviation="2.0"`**（`<= 2.4`），删去 `stdDeviation="20"` 地板光晕 `gndF` 与 `txtF`；主环采用 `#60a5fa` + `#e0f2fe` 细描边，中心 `0%..76%` 全透明不遮挡球体。 |
| `SoundWaves`（`L41–L55, L126`） | 移植 4 圈声波扩散环（rAF 驱动，`r = R .. R+60`），待命态极轻、活跃态增强。 |
| `Waveform`（`L6–L27, L165`） | 移植 28 根圆角竖条（`barW=3, width=196`），配色改为青白/天青/薄荷绿；**严格仅在 `state === "speaking"` 时显示**（`data-visible="true"`），其余态（`idle`/`listening`/`thinking`）`display: none`。 |

### 3. 球体内部 48 颗粒子点阵
在 [apex-orb.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/apex-orb.js) 中复用 `mk("circle")` + rAF 驱动机制，于 `<clipPath>`（`r = R - 8`）内按黄金角种子生成 **48 颗**（30–60 区间）`1.05–2.00` viewBox px 青白色系粒子（`#e0f2fe` / `#bae6fd` / `#7dd3fc` / `#60a5fa` / `#a7f3d0`）及 10 条极淡邻近微连线；`step()` 中随球体缓慢角漂移并带独立相位呼吸透明度。

### 4. 修复底栏压球与面板下缘褐色游离点越界
- **独立底栏（≥44px）与球心居中**（[styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css#L7702-L7963)）：
  - 原 `.p1-core-foot` 绝对定位浮在舞台底部，且 `.p2-living-stage` 用 CSS Grid 居中 `560×560` canvas 导致溢出偏下压住「累计 522 次」。现改为 `.p1-core-card` 纵向 flex，`.p1-core-visual` 占据上方舞台，`.p1-core-foot` 独立占据 **`48.4px`**（CSS 44px × 1.1 缩放，`>= 44px`）底栏；`.p2-orb-canvas` 与 `.p2-apex-orb-host` 绝对居中于舞台中心（`344×344px` / 1280 档 `264×264px`），`.p2-orb-glow` 收敛为克制微光晕（严禁 `filter: blur()`）。
- **消除下缘淡褐色小点与 SVG 越界**（[styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css#L7706-L7710)、[reasoning-web.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/apex/reasoning-web.js#L95-L318)）：
  - 实测确认下缘淡褐色小圆点来自背景 D3 记忆图谱 `#graph` 节点穿透卡片缝隙，在 `body.p2-living-core-on:not(.p1-chat-open):not(.knowledge-cortex-mode)` 下隐藏 `#graph`（`visibility: hidden; opacity: 0; pointer-events: none`）。
  - 将 `reasoning-web.js` 的 SVG `overflow` 设为 `hidden`，将背景同心环半径夹紧在容器半短边内，并微调安全纵带 `yMin`/`yMax` 避免顶部首节点贴近标题栏（12 席节点逻辑、状态映射与点击回调零改动）。

---

## 二、七项实测数字（Chrome Headless `1920×1080` & `1280×800`，`zh-CN`）

| 实测指标 | 任务书门限 | `1920×1080` | `1280×800` | 结论 |
|---|---|---|---|---|
| **1. `canvas.width / height`（device pixel）** | `≥ 1200` | **`1200 × 1200`**（DPR=2 与 DPR=1 均为 1200×1200） | **`1200 × 1200`**（DPR=2 与 DPR=1 均为 1200×1200） | **PASS** |
| **2. 中心区 1:1 原始像素裁切图** | `600×600` 无缩放 | [p2c-crop-orb.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2c-crop-orb.png)（`600×600`，裁自 `3840×2160` 中心 `(1920, 453)`） | 同中心 1:1 核验 | **PASS** |
| **3. 两帧（间隔 1.5s）像素差** | `> 0.5%` | 待命 **`2.0299%`** ｜ 忙碌 **`3.5276%`** | 待命 **`2.5409%`** ｜ 忙碌 **`3.9354%`** | **PASS** |
| **4. 1.5s `rAF` 回调数与估算 fps** | 忙碌 `≥ 30 fps` | 忙碌 **`68` 次（`45.0 fps`**）<br>待命 `31` 次（`20.6 fps`） | 忙碌 **`58` 次（`38.1 fps`**）<br>待命 `67` 次（`44.6 fps`） | **PASS** |
| **5. 球体下缘与底栏文字垂直间距** | 底栏 `≥ 44px`<br>间距 `≥ 16px` | 底栏高 **`48.4px`**<br>球缘→文字 **`89.8px`**（球缘→底栏顶 `75.0px`；外环→文字 `57.0px`） | 底栏高 **`48.4px`**<br>球缘→文字 **`75.7px`**（球缘→底栏顶 `60.9px`；外环→文字 `50.5px`） | **PASS** |
| **6. 越界元素数（SVG/DOM/横向/#graph漏出）** | `0` | **`0`**（Web `0` + ApexOrb `0` + 横向 `0` + `#graph` 隐藏） | **`0`**（Web `0` + ApexOrb `0` + 横向 `0` + `#graph` 隐藏） | **PASS** |
| **7. `?p2=off` 与 P1.1 基线像素差** | `< 1%` | 全屏 **`0.2348%`**（中心舞台 **`0.0322%`**） | 全屏 **`0.3836%`**（中心舞台 **`0.0900%`**） | **PASS** |

补充校验：
- **Waveform 仅 `speaking` 态显示**：实测 `idle: false` / `listening: false` / `thinking: false` / `speaking: true`。
- **球内粒子与元素统计**：球内粒子 `48` 颗、`ApexOrb` 图形元素 `144` 个、`ReasoningWeb` SVG 元素 `135–141` 个、`pageErrors: []`。
- **`prefers-reduced-motion: reduce`**：实测 `rafActive: false`（静帧渲染）。

---

## 三、实测图片路径

- **中心球体 600×600 原始像素 1:1 裁切图**：[p2c-crop-orb.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2c-crop-orb.png)
- **1920×1080 全屏实拍**：[p2-1920x1080.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1920x1080.png)
- **1280×800 全屏实拍**：[p2-1280x800.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/shots/p2-1280x800.png)

---

## 四、回滚说明（Append-Only，删除追加块即可完全回退 P1.1）

相对基线 `p1.1-baseline`（`8f27887`），既有文件仍保持零删行追加：
- [app.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/app.js#L3961-L3965)：删除 `L3961–L3965`（+5 行）即可移除 P2 入口挂载。
- [styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css#L7701-L7963)：删除 `L7701–L7963`（+263 行，严格限定于 `body.p2-living-core-on` 作用域）即可完全恢复 P1.1 样式。
- 运行时即时回退：`http://127.0.0.1:3721/?p2=off` 或 `localStorage.setItem("arkbrain-p2", "off")`。
- 仓库基线回退：`git -C /root/work2/ArkBrain-Agent-ui checkout feat/ui-p1 && git reset --hard p1.1-baseline`。

P2C-DONE
