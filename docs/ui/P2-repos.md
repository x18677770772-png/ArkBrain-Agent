# P2 外部成熟动效仓库调研与移植方案（不自己造）

- 任务书：[BRIEF-P2-R-20261206.md](file:///root/work2/ArkBrain-Agent-ui/docs/ui/BRIEF-P2-R-20261206.md)
- 日期：2026-12-06 ｜ 分支：`feat/ui-p1`（本轮零源码修改、零依赖写入、零 commit/push）
- 第三方克隆目录：`/root/third-party-repos/`（共 9 个仓库，全部 `--depth 1` 实测克隆、本机运行、双帧对比）

---

## 一、调研方法与评分口径

1. **本机实测环境**：Linux（`Node v22.22.0`、`Google Chrome 145.0.7632.109` headless + SwiftShader WebGL2、`Playwright`、`Pillow`）。
2. **动效真伪判定标准**：每个仓库均在本机实际起服务（`127.0.0.1:4101–4109`），待首屏渲染稳定后于 `t0` 截第一帧存至 `docs/ui/refs/repo-<name>.png`，严格等待 `1500ms` 后截第二帧并统计：
   - 窗口内 `window.requestAnimationFrame` 调用次数与估算帧率（`rafFps`）；
   - 页面 `<canvas>` 实际像素尺寸（`width×height`）与 CSS 尺寸（`cssWidth×cssHeight`）；
   - `document.getAnimations().length`；
   - 两帧 SHA-256 变化与逐像素绝对差大于 2 的像素占比（`diff_pct`）；
   - 外部请求域名列表（`externalHosts`，用于核验 Electron 离线可用性）。
3. **五项评分口径（每项 1–5 分，均按“越利于直接移植越接近 5 分”打分）**：
   - `动效质量`：5 = 连续丝滑、具备状态响应（idle/thinking/speaking 等）与强视觉质感；1 = 需强依赖数据或几乎静态。
   - `布局成熟度`：5 = 界面/交互/组件契约完整；1 = 仅裸渲染器无面板或半成品。
   - `接入成本`：按任务书约定**“无构建可得 5，必须打包的接入成本记 5（即极低友好度/高接入阻力）”**——为避免总表歧义，表内统一用 **接入友好度（1–5，无构建=5，必须重打包=1）**，并在括号内注明对应任务书原始构建成本档位。
   - `离线可用性`：5 = 零外链 CDN/字体/远程接口；1 = 强依赖外链 API 或在线授权/CDN。
   - `许可风险`：5 = 纯 MIT / Apache-2.0 无附带条款；1 = 美术素材禁商用或核心能力锁在付费 Pro 仓库。

---

## 二、9 个候选仓库总表

| # | 仓库与 URL | Stars | 最后提交 | LICENSE 文件与首行 | 体积（克隆/含依赖） | 依赖数 / 构建 | 动效栈 | 五项分（动/布/接/离/许） | 双帧像素差 / Canvas / rAF | 实测截图 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | [`RubenM1990/APEX-UI`](https://github.com/RubenM1990/APEX-UI) | 190 | `2026-09-11` (`a8732fa`) | `LICENSE`：`MIT License` | `600K` / `564M` | `7` 依赖 / `7` dev；**必须 Next.js 打包**（但 `ReasoningWeb` 与 `ShaderBackground` 可单文件剥离） | WebGL1 Shader + SVG rAF + R3F/Bloom | `5 / 5 / 2(成本5) / 5 / 4`（需保留 `CREDITS.md` 21st.dev 署名） | `10.0962%` / `1280×800` + `833×833` / `10` rAF (`6.7fps` SwiftShader) | [repo-apex-ui.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-apex-ui.png) |
| 2 | [`23blocks-OS/ai-maestro`](https://github.com/23blocks-OS/ai-maestro) | 868 | `2026-12-05` (`41d6438`) | `LICENSE`：`MIT License` | `638M` / `2.3G` | `52` 依赖 / `19` dev（含 `node-pty`/`onnxruntime-node`）；**必须 Next.js+tsx 打包** | R3F + Three.js + Framer Motion + XR | `2 / 4 / 1(成本5) / 3 / 5`（无真实 agent 时 3D 场景不挂载） | `0.0300%` / `0` canvas（仅加载旋转 SVG） / `0` rAF | [repo-ai-maestro.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-ai-maestro.png) |
| 3 | [`ds-spec/detent-ui`](https://github.com/ds-spec/detent-ui) | 130 | `2026-12-05` (`9c5a767`) | `LICENSE`：`MIT License` | `41M` / `1.4G` | `29` 依赖 / `14` dev；**必须 Next.js 16 + React 19 + Tailwind 4** | Motion (`motion/react`) + `@paper-design/shaders-react` | `3 / 4 / 1(成本5) / 3 / 2`（Agent 关键 block 在付费 Pro 锁源注册表） | `0.0455%` / `1232×232` / `11` rAF (`7.3fps`) + 7 CSS 动画 | [repo-detent-ui.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-detent-ui.png) |
| 4 | [`pixel-agents-hq/pixel-agents`](https://github.com/pixel-agents-hq/pixel-agents) | 10,568 | `2026-11-09` (`4dd14d6`) | `LICENSE`：`MIT License` | `11M` / `457M` | 根 `4` 依赖 + `webview-ui` `4` 依赖 / `20` dev；**必须 Vite 8 + React 19 打包** | Canvas 2D 像素游戏循环 + 人物状态机 | `3 / 4 / 1(成本5) / 5 / 5`（独立网页态无扩展消息时仅空房间） | `0.0066%` / `1280×800` / `62` rAF (`41.3fps`) | [repo-pixel-agents.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-pixel-agents.png) |
| 5 | [`ringhyacinth/Star-Office-UI`](https://github.com/ringhyacinth/Star-Office-UI) | 7,604 | `2026-03-11` (`f29c107`) | `LICENSE`：`# Star Office UI — License & Usage Notice` | `65M` / `65M` | Flask + 静态 `frontend/`（已 vendor `phaser-3.80.1.min.js`）；**无需前端构建** | Phaser 3.80.1（WebGL/Canvas2D 精灵帧动画） | `4 / 4 / 4(成本2) / 4 / 1`（**高风险：美术素材严格非商用**） | `1.8621%` / `1280×720` / `10` rAF (`6.7fps`) | [repo-star-office-ui.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-star-office-ui.png) |
| 6 | [`vasturiano/3d-force-graph`](https://github.com/vasturiano/3d-force-graph) | 6,629 | `2026-11-27` (`73c58f4`) | `LICENSE`：`MIT License` | `2.7M` / `173M` | `5` 依赖 / `13` dev；**build 后产出单文件 UMD `1.5M`，接入无需构建** | Three.js + `d3-force-3d` + `three-forcegraph`（连线方向粒子） | `4 / 3 / 4(成本1–2) / 4 / 5`（原生示例用 unpkg/jsDelivr，vendor `dist/` 后全离线） | `3.6282%` / `1280×800` / `13` rAF (`8.7fps`) | [repo-3d-force-graph.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-3d-force-graph.png) |
| 7 | [`krispuckett/murmur-web`](https://github.com/krispuckett/murmur-web) | 33 | `2026-11-04` (`501edfb`) | `LICENSE`：`MIT License` | `4.8M` / `178M` | `1` 依赖 (`vgpu`) / `11` dev；**必须 Vite+WGSL 转译打包** | WebGPU / WebGL2 双后端 + 单全页时钟 + 24 种玻璃球体着色器 | `5 / 4 / 2(成本4) / 4 / 5`（demo 页加载 Google Fonts，库本身依赖 `vgpu`） | `3.2315%` / `304×304` + 26 个辅助 canvas / `7` rAF (`4.7fps`) | [repo-murmur-web.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-murmur-web.png) |
| 8 | [`weeeha/AI-Orb`](https://github.com/weeeha/AI-Orb) | 10 | `2026-11-01` (`22ce1d0`) | `LICENSE`：`MIT License` | `936K` / `69M` | **0 运行时依赖** / `7` dev；`src/renderer.ts`+`shader.ts` **去 TS 类型即可无构建直接 vendor** | 纯原生 WebGL1（单 Fragment Shader，5 材质 × 4 状态 × 音频响应） | `5 / 4 / 5(成本1) / 5 / 5`（零运行依赖、内置暗色模式/离屏停绘/上下文恢复） | `3.5787%` / `240×240` + 13 个尺寸示例 / `315` rAF (`210fps`) | [repo-ai-orb.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-ai-orb.png) |
| 9 | [`abektes/lumaform-orb`](https://github.com/abektes/lumaform-orb) | 8 | `2026-11-21` (`14b6669`) | `LICENSE`：`MIT License` | `12M` / `95M` | `@lumaform/orb` **仅 peerDep `three >=0.160 <1`**（原生 ESM `.js` 无需构建） | Three.js + UnrealBloomPass + 45 种 GLSL/3D 几何引擎 | `5 / 4 / 4(成本2) / 5 / 5`（匹配本项目已 vendor 的 Three r160，需补 `three/addons/*`） | `32.1321%` / `1536×960` (`1280×800`) / `8` rAF (`5.3fps`) | [repo-lumaform-orb.png](file:///root/work2/ArkBrain-Agent-ui/docs/ui/refs/repo-lumaform-orb.png) |

---

## 三、逐个仓库深度拆解与源码定位

### 1. `RubenM1990/APEX-UI`（主候选种子 · 推理网结构参考）
- **URL**：https://github.com/RubenM1990/APEX-UI ｜ **克隆路径**：`/root/third-party-repos/apex-ui`
- **许可证与附带声明**：
  - `LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Ruben Mouradian (Reznikov Engineering)`）。
  - **关键发现（`README` 与 [CREDITS.md](file:///root/third-party-repos/apex-ui/CREDITS.md#L1-L20)）**：仓库**不包含**宣传图中的粒子人偶（Apex Humanoid 在私有仓库）；`ShaderBackground.jsx` 与 `ApexOverviewPanel.tsx` 源自 21st.dev 的 MIT 社区组件，复用必须保留 `CREDITS.md` 署名。
- **依赖与构建**：`package.json` 含 7 个运行依赖（`next`、`react`、`react-dom`、`lucide-react`、`three`、`@react-three/fiber`、`@react-three/postprocessing`）与 7 个 dev 依赖；整站必须 `next build` 打包，**但其中的核心推理网与背景着色器并非 R3F**：
- **本机运行与实测数据**：
  - 启动：`npm run dev -- -p 4101 -H 127.0.0.1` → `http://127.0.0.1:4101/`
  - 双帧比对（1.5s）：`size1=756,498B` → `size2=764,943B`，`sha_changed=true`，`diff_pixels=103,385`（**`10.0962%`**），`externalHosts=[]`，`pageErrorCount=0`（1 个非阻塞 404）。
  - Canvas 与动画：页面同时运行 2 个 Canvas（全屏背景 `1280×800` + 中心环内 `833×833`），`svgCount=3`，`getAnimations()=24`（CSS 波纹与光晕脉冲），1.5s 内 `rafCalls=10`。
- **它在动什么**：全屏暗色背景上是 WebGL1 流动等离子波纹（`ShaderBackground.jsx`），中央发光金环（`ApexOrb.jsx`）伴随 24 个 CSS 声波/呼吸动画，周围辐射 18 个分角色节点（`Chief of staff`、`Memory`、`Researcher` 等），沿二次贝塞尔连线持续向各节点发射青色脉冲微粒（`ReasoningWeb.jsx`）。
- **核心动效源码定位**：
  - [ReasoningWeb.jsx](file:///root/third-party-repos/apex-ui/components/ReasoningWeb.jsx#L58-L302)：`ReasoningWeb()` 内部用纯命令式 SVG DOM + `requestAnimationFrame(loop)`（第 262–300 行）驱动所有节点呼吸相位与沿 `path.getPointAtLength()` 飞行的粒子 `spawn()`（第 103–106 行），含 `fire(ids)` 触发多智能体协同点亮与连线（第 189–222 行）。
  - [ShaderBackground.jsx](file:///root/third-party-repos/apex-ui/components/ShaderBackground.jsx#L21-L120)：纯原生 WebGL1 `fsSource` 等离子波纹片元着色器，支持 `iVoiceIntensity`（语音强度联动）与 `iGold`（青/金主题切换）。
  - [ApexCore3D.jsx](file:///root/third-party-repos/apex-ui/components/ApexCore3D.jsx#L119-L250)：R3F `Core()` 与 `useFrame()`（第 169 行）驱动 1,200 粒子球 + 陀螺仪环 + `EffectComposer`/`Bloom`。
- **如果复用搬哪段**：**千万别搬 `ApexCore3D.jsx`（重依赖 R3F+Postprocessing）**；若要升级全局推理拓扑网，只需把 `ReasoningWeb.jsx` 第 65–302 行去掉 React `useEffect` 外壳改成纯函数 `mountReasoningWeb(svgEl, options)`（零构建、约 220 行原生 JS）。

---

### 2. `23blocks-OS/ai-maestro`（全量多 Agent 编排系统）
- **URL**：https://github.com/23blocks-OS/ai-maestro ｜ **克隆路径**：`/root/third-party-repos/ai-maestro`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2025 Juan Peláez / 23blocks`）。
- **依赖与构建**：极重型单体全栈项目——`package.json` 含 **52 个运行依赖**（含 `node-pty`、`cozo-node`、`onnxruntime-node`、`pg`、`@huggingface/transformers`、`@react-three/fiber`、`@react-three/xr`、`cytoscape`、`framer-motion`）与 19 个 dev 依赖；`npm install --ignore-scripts` 后体积达 **2.3GB**；必须通过 `next build` + `tsx server.mjs` 运行。
- **本机运行与实测数据**：
  - 启动：`npx next dev -p 4102 -H 127.0.0.1` → `http://127.0.0.1:4102/world`
  - **实测发现**：首次访问 `/world` 会被实验开关拦截（[app/world/page.tsx](file:///root/third-party-repos/ai-maestro/app/world/page.tsx#L880-L905) 显示 `"World view is a beta"`）；通过 `initJs` 注入 `localStorage.setItem('aim-experiment-world-view','true')` 后成功进入 World 顶栏，但因本机未挂载运行态 tmux/agent 数据，显示 `0 agents · 0 islands` 与居中加载旋转圈。
  - 双帧比对（1.5s）：`size1=27,148B` → `size2=26,929B`，`diff_pixels=307`（`0.0300%`，主要来自 Tailwind `animate-spin` 加载圈），`canvases=[]`，`getAnimations()=1`，`externalHosts=["raw.githubusercontent.com"]`（`VersionChecker` 请求远端版本）。
- **源码定位（即使有后端数据时的真实渲染机制）**：
  - [components/world/WorldScene.tsx](file:///root/third-party-repos/ai-maestro/components/world/WorldScene.tsx#L584-L664)：`WorldScene()` 使用 `<Canvas frameloop={drawing ? 'always' : 'demand'}>`（第 609 行）——**即 3D 群岛总览平时为按需渲染（静止），仅在点进某栋建筑内部或触发消息 `Pulse`（第 486–510 行 `useFrame`）时才连续重绘**。
  - [components/world/Character.tsx](file:///root/third-party-repos/ai-maestro/components/world/Character.tsx#L69-L90)：`Character()` 用原生 Three.js 几何体拼出低模小人，在 `useFrame` 第 82–88 行做呼吸与打字/挥手动作。
- **搬运判定**：体量与业务耦合度极高，不适合前端直接拿来改。

---

### 3. `ds-spec/detent-ui`（AI 产品组件库与落地页）
- **URL**：https://github.com/ds-spec/detent-ui ｜ **克隆路径**：`/root/third-party-repos/detent-ui`
- **许可证与 Pro 锁源实测**：
  - `LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Detent`）。
  - **关键发现（[src/catalog/pro.ts](file:///root/third-party-repos/detent-ui/src/catalog/pro.ts#L4-L50)）**：虽然仓库标 MIT，但仓库内只含 5 个免费区块（`FREE_BLOCKS = ['faq', 'testimonials', 'sign-in', 'cta', 'integrations']`，第 43 行），而真正的 AI 核心组件与驾驶舱屏幕（`agent-canvas`、`agent-chat`、`voice-mode`、`trace`、`approval`、`dotlight`、`radar` 等 32 个组件与 12 个区块）均属于 `PRO_COMPONENTS`/`isProBlock`，构建时由 `scripts/fetch-pro.mjs` 从私有/付费源拉取，**公开克隆中并不包含这些高价值 Agent 屏幕源码**。
- **依赖与构建**：29 个运行依赖（`next` 16、`react` 19、`motion`、`@paper-design/shaders-react`、`@ai-sdk/react`、`better-auth`、`vinext`）+ 14 dev 依赖，安装后 `1.4GB`；`next dev` 触发 Next.js 16 升级阻断提示需二次启动，强依赖 React 19 + Tailwind 4 + 构建管线。
- **本机运行与实测数据**：
  - 启动：`npx next dev -p 4103 -H 127.0.0.1` → `http://127.0.0.1:4103/`
  - 双帧比对（1.5s）：`size1=137,894B` → `size2=137,858B`，`diff_pixels=466`（`0.0455%`），Canvas `1232×232`（`DitherWord` / shader 文字画布），`rafCalls=11`（`7.3fps`），`getAnimations()=7`，`externalHosts=["api.github.com"]`。
- **核心动效源码定位**：
  - [src/site/home/HomeHero.tsx](file:///root/third-party-repos/detent-ui/src/site/home/HomeHero.tsx#L35-L95)：`HomeHero()` 与 `Bridge()` 使用 `motion/react`（`AnimatePresence`、`spring`）与 `DitherWord` 像素抖动特效。
  - [src/site/home/Gallery.tsx](file:///root/third-party-repos/detent-ui/src/site/home/Gallery.tsx#L275-L427)：`motion.span layoutId` 弹簧切换与指针波纹动画。
- **搬运判定**：核心 Agent 组件未开源在仓内 + 浅色营销风 + 强绑 React19/Next16 构建，不适合作为 ArkBrain 核心。

---

### 4. `pixel-agents-hq/pixel-agents`（像素虚拟办公室）
- **URL**：https://github.com/pixel-agents-hq/pixel-agents ｜ **克隆路径**：`/root/third-party-repos/pixel-agents`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Pablo De Lucca`）。
- **依赖与构建**：VS Code 扩展 + Fastify 独立服务 + `webview-ui/`（React 19 + Tailwind 4 + Vite 8 + xterm）。含依赖总计 `457M`，必须通过 Vite 构建 `webview-ui`。
- **本机运行与实测数据**：
  - 启动：`cd webview-ui && npm run dev -- --port 4104 --host 127.0.0.1` → `http://127.0.0.1:4104/`（依赖 `browserMock.ts` 自动在浏览器端解码办公室贴图）。
  - 双帧比对（1.5s）：`size1=66,524B` → `size2=66,526B`，`diff_pixels=68`（`0.0066%`），Canvas `1280×800`（`class="block touch-none"`），`rafCalls=62`（**`41.3fps`**），`getAnimations()=1`（顶部 `Connecting…` 指示灯），`externalHosts=[]`，`consoleErrorCount=0`。
  - **实测观感**：Canvas 与游戏主循环正常跑在 41+ fps，但因为没有真实 VS Code 扩展或 Fastify 后端下发 `agentCreated` 事件，办公室里当前**没有角色走动**，画面仅显示空工位与沙发区。
- **核心动效源码定位**：
  - [webview-ui/src/office/engine/gameLoop.ts](file:///root/third-party-repos/pixel-agents/webview-ui/src/office/engine/gameLoop.ts#L17-L51)：`startGameLoop()`（第 17 行）在关闭抗锯齿（`imageSmoothingEnabled = false`）下以 `requestAnimationFrame(frame)`（第 35 行）驱动 `update(dt)` 与 `render(ctx)`。
  - [webview-ui/src/office/engine/officeState.ts](file:///root/third-party-repos/pixel-agents/webview-ui/src/office/engine/officeState.ts#L1196-L1268)：`OfficeState.update(dt)`（第 1196 行）推进家具动画计时、角色矩阵生成特效、寻路状态机（`updateCharacter` / `updateHelper`）及宠物状态机（`updatePet`）。
  - [webview-ui/src/office/components/OfficeCanvas.tsx](file:///root/third-party-repos/pixel-agents/webview-ui/src/office/components/OfficeCanvas.tsx#L65-L120) 与 [renderer.ts](file:///root/third-party-repos/pixel-agents/webview-ui/src/office/engine/renderer.ts#L842)：画布挂载与 `renderFrame()` 渲染管线。
- **搬运判定**：虽游戏引擎与代码质量极高，但为纯 React 19+Vite 构建且像素办公室风格与 ArkBrain 临床暗色驾驶舱格格不入。

---

### 5. `ringhyacinth/Star-Office-UI`（许可风险对照样本）
- **URL**：https://github.com/ringhyacinth/Star-Office-UI ｜ **克隆路径**：`/root/third-party-repos/star-office-ui`
- **许可证（重要风险核验）**：
  - [LICENSE](file:///root/third-party-repos/star-office-ui/LICENSE#L1-L54) 首行：`# Star Office UI — License & Usage Notice`。
  - 第 5–29 行声明代码逻辑为 MIT，但**第 33–45 行明确警告**：*“All art assets (including but not limited to character sprites, scene backgrounds, posters, furniture, plants, coffee machine, server room, animations, button skins...) are **non-commercial only**. You may NOT use any art assets from this repository for commercial purposes.”*（且 GitHub API 返回 `NOASSERTION`）。
- **依赖与构建**：Python Flask 后端（`pyproject.toml` 仅依赖 `flask>=3.0.0`）直接托管静态 `frontend/`；已内置本地 [phaser-3.80.1.min.js](file:///root/third-party-repos/star-office-ui/frontend/vendor/phaser-3.80.1.min.js)（1.18MB），**前端无需打包工具**。
- **本机运行与实测数据**：
  - 启动：`STAR_BACKEND_PORT=4105 /usr/bin/python3 backend/app.py` → `http://127.0.0.1:4105/`
  - 双帧比对（1.5s）：`size1=1,379,988B` → `size2=1,380,196B`，`diff_pixels=19,068`（`1.8621%`，壁炉火焰、龙虾猫闲置动作、警示灯与咖啡机动态），Canvas `1280×720`，`rafCalls=10`，`externalHosts=[]`；**存在 1 个 404**，且在无本地中文字体补充的 Linux 环境下底部标题栏中文字形渲染为豆腐框（`□`）。
- **核心动效源码定位**：
  - [frontend/game.js](file:///root/third-party-repos/star-office-ui/frontend/game.js#L42-L50)：Phaser 游戏实例配置（`Phaser.AUTO`、`pixelArt: true`）。
  - [frontend/game.js](file:///root/third-party-repos/star-office-ui/frontend/game.js#L325-L450)：`create()` 创建精灵表动画（`sofa_busy`、`star_working`、`serverroom_on` 等）。
  - [frontend/game.js](file:///root/third-party-repos/star-office-ui/frontend/game.js#L621-L674)：`update(time)` 轮询 `/status` 与 `/agents` 并驱动精灵状态切换、报错虫子 `errorBug` 来回移动。
- **搬运判定**：商业产品严禁直接搬运其任何像素素材，直接一票否决。

---

### 6. `vasturiano/3d-force-graph`（3D 力导向神经/记忆图谱）
- **URL**：https://github.com/vasturiano/3d-force-graph ｜ **克隆路径**：`/root/third-party-repos/3d-force-graph`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2017 Vasco Asturiano`）。
- **依赖与构建**：`package.json` 含 5 个核心依赖（`accessor-fn`、`kapsule`、`three`、`three-forcegraph`、`three-render-objects`）+ 13 dev 依赖；在本机实测 `npm install --legacy-peer-deps && npm run build` 成功生成：
  - `dist/3d-force-graph.min.js`（**1.5MB** 自包含 UMD 单文件，直接 `<script src>` 引入即可零构建运行）
  - `dist/3d-force-graph.mjs`（17KB ESM）
- **本机运行与实测数据**：
  - 启动：`python3 -m http.server 4106 --bind 127.0.0.1` → `http://127.0.0.1:4106/example/directional-links-particles/`
  - 双帧比对（1.5s）：`size1=60,228B` → `size2=60,518B`，`diff_pixels=37,153`（**`3.6282%`**），Canvas `1280×800`，`rafCalls=13`（`8.7fps` SwiftShader）。
  - **离线注意**：仓库自带的 [example/directional-links-particles/index.html](file:///root/third-party-repos/3d-force-graph/example/directional-links-particles/index.html#L4-L5) 第 4 行默认请求 `//cdn.jsdelivr.net/npm/3d-force-graph`（`externalHosts=["cdn.jsdelivr.net"]`），第 5 行注释掉了本地 `../../dist/3d-force-graph.js`——移植到 ArkBrain 时必须 vendor 本地 `dist/3d-force-graph.min.js` 而禁止用 CDN。
- **它在动什么**：三维空间中的多簇彩色节点按 `d3-force-3d` 物理斥力/引力实时收敛与微震，边连线上持续有发光光子粒子（directional particles）沿有向路径高速流动，支持鼠标左键旋转、滚轮缩放、拖拽节点与点击触发 `emitParticle(link)`。
- **核心动效源码定位**：
  - [src/3d-force-graph.js](file:///root/third-party-repos/3d-force-graph/src/3d-force-graph.js#L176-L177)：`_animationCycle` 每帧调用 `state.renderObjs.tick()` 并 `requestAnimationFrame(this._animationCycle)`；第 62–86 行转发 `linkDirectionalParticles` 与 `emitParticle` 接口。
  - [three-forcegraph.mjs](file:///root/third-party-repos/3d-force-graph/node_modules/three-forcegraph/dist/three-forcegraph.mjs#L332-L465) 与 [L727](file:///root/third-party-repos/3d-force-graph/node_modules/three-forcegraph/dist/three-forcegraph.mjs#L727)：`tickFrame()` 推进物理步进与沿连线运动的光子粒子，`emitParticle()` 支持由真实工具调用事件即时发射脉冲粒子！
- **如果复用搬哪段**：可直接 vendor `dist/3d-force-graph.min.js`（或拆 `three-forcegraph` 复用本项目已有 Three.js r160），适合做“记忆图谱 / 知识皮层”或未来全屏推理拓扑模式，但作为左/中栏小尺寸主角核心不如流体球体精致。

---

### 7. `krispuckett/murmur-web`（高精度玻璃流体 AI 核心）
- **URL**：https://github.com/krispuckett/murmur-web ｜ **克隆路径**：`/root/third-party-repos/murmur-web`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Kris Puckett`）。
- **依赖与构建**：仅 1 个运行依赖（`vgpu`）+ 11 个 dev 依赖（含 `@vgpu/wgsl`、`svelte`、`vite`）；通过 `npm run build` 可生成 `dist/murmur.js`（**551KB**，但 `vite.config.ts` 第 26 行将 `vgpu` 设为了 external，且开发期依靠 `@vgpu/wgsl/loader-vite` 把 WGSL/GLSL 转译打包），无法直接跳过构建从 `src/` 单文件抄走。
- **本机运行与实测数据**：
  - 启动：`npm run dev -- --port 4107 --host 127.0.0.1` → `http://127.0.0.1:4107/demo/`
  - 双帧比对（1.5s）：`size1=147,645B` → `size2=147,996B`，`diff_pixels=33,091`（**`3.2315%`**），页面同时渲染 27 个 Canvas（含 `304×304` `#featured` 主球与 24 个 `96×96` 物种缩略球），`rafCalls=7`（`4.7fps`，其内置 DialKit 面板默认将 `Fps` 设为 `30`，SwiftShader 下稳定降步），`consoleErrorCount=0`。
  - **离线注意**：demo 页加载了 `fonts.googleapis.com` 与 `fonts.gstatic.com`。
- **它在动什么**：在暗黑玻璃质感球体内部进行 3D 光丝/光带体积步进渲染（如 `aura` 丝带相互遮挡穿行、`droplet`、`nebula`、`prism` 等 24 种形态），支持 `idle / listening / thinking / responding / success / error` 6 态平滑插值、双色调、鼠标视差倾斜（Tilt）与音频电平/活跃度联动；全部球体共享同一 WebGL2 上下文并 blit 到各自 2D Canvas，防止多实例耗尽浏览器 16 个 WebGL 上下文上限。
- **核心动效源码定位**：
  - [src/clock.ts](file:///root/third-party-repos/murmur-web/src/clock.ts#L62-L97)：`schedule()` / `onTimeout()` / `onFrame()` 全局单时钟与 `requestAnimationFrame` 调度器，支持不同实例按各自 `clockFps` 运行且切后台不积压补帧。
  - [src/murmur.ts](file:///root/third-party-repos/murmur-web/src/murmur.ts#L373-L430) 与 [L699-L704](file:///root/third-party-repos/murmur-web/src/murmur.ts#L699-L704)：`tick()` 状态平滑插值、`sync()` 在离屏/页面隐藏时自动停表省电。
  - [src/renderer.ts](file:///root/third-party-repos/murmur-web/src/renderer.ts#L116-L130) 与 [src/shaders/aura.ts](file:///root/third-party-repos/murmur-web/src/shaders/aura.ts#L40-L80)：单 WebGL2 离屏上下文 + Uniform 缓存 + `AURA` 丝带着色器。
- **如果复用搬哪段**：若未来需要多球体同屏（如 12 个岗位各带一个微缩活体球），其 `SharedRenderer`（单 WebGL2 上下文 + 2D blit）与 `clock.ts` 单时钟节流架构极其值得借鉴；但因绑定 `vgpu`/WGSL 管线且体积较大（551KB），作为单主核首选不如 `weeeha/AI-Orb` 轻量直接。

---

### 8. `weeeha/AI-Orb`（主选 · 零依赖原生 WebGL1 活体核心）
- **URL**：https://github.com/weeeha/AI-Orb ｜ **克隆路径**：`/root/third-party-repos/ai-orb`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Nick Vyhouski`）。纯 MIT，无附带美术资产或商业限制（全部视觉均为 GLSL 数学过程生成）。
- **依赖与构建**：
  - `package.json` **`dependencies` 为 0**（零运行时依赖！），仅 7 个 dev 依赖（React 仅在可选封装 `src/orb.tsx` 与 `playground/` 中使用）。
  - **无构建兼容性极佳**：核心文件仅 [src/shader.ts](file:///root/third-party-repos/ai-orb/src/shader.ts)（9.6KB）、[src/renderer.ts](file:///root/third-party-repos/ai-orb/src/renderer.ts)（11KB）、[src/palettes.ts](file:///root/third-party-repos/ai-orb/src/palettes.ts)（2.3KB）、[src/types.ts](file:///root/third-party-repos/ai-orb/src/types.ts)（1.8KB）——**零第三方库、零 React 耦合**，去掉 TypeScript 类型标注后就是约 **18KB** 的纯原生 ES Module，可直接放进 `src/ui/brain-ui/vendor/ai-orb/` 被 ArkBrain 直接 `import`，不需要在 ArkBrain 引入任何构建步骤或 npm 依赖！
- **本机运行与实测数据**：
  - 启动：`npm run dev -- --port 4108 --host 127.0.0.1` → `http://127.0.0.1:4108/`
  - 双帧比对（1.5s）：`size1=110,729B` → `size2=110,736B`，`sha_changed=true`，`diff_pixels=36,646`（**`3.5787%`**），Canvas `240×240` + 13 个不同尺寸（24px–140px）同屏实跑，`rafCalls=315`（**`210fps` 高帧率流畅度，单全屏三角形仅 1 个 draw call**），`externalHosts=[]`（100% 离线），`pageErrorCount=0`。
- **它在动什么**：单个 WebGL1 Fragment Shader 通过 FBM 域扭曲（domain-warped FBM）、赤道流光带、三叶融合液滴（metaball）及 9 根动态电离丝实现 5 种材质（`ink` 墨染 / `pearl` 珍珠 / `vessel` 容器液滴 / `aurora` 极光 / `plasma` 等离子），同时原生支持：
  - 4 种 Agent 状态：`idle`（柔和涌动）、`listening`（边界脉冲收缩）、`thinking`（高光轨道扫频，第 236–240 行）、`speaking`（`uOut` 驱动流速惯性与 ±2% 呼吸膨胀，第 78、286 行）；
  - 明/暗双场色板（[palettes.ts](file:///root/third-party-repos/ai-orb/src/palettes.ts#L17-L82) 自带暗色模式 `moss` 翡翠绿、`iris` 蓝紫、`ember` 琥珀、`discharge` 深蓝电弧，正好无缝对齐 ArkBrain 五色语义域）；
  - 工程防护拉满：`ResizeObserver` 自适应与 `uDetail` 细节降噪、`IntersectionObserver` 离屏停绘（第 187–195、290 行）、`webglcontextlost`/`webglcontextrestored` 自动恢复（第 117–130 行）、`renderStill()` 静态减动效兜底（第 259–264 行）。
- **核心动效源码定位**：
  - [src/shader.ts](file:///root/third-party-repos/ai-orb/src/shader.ts#L20-L258)：`FRAGMENT_SHADER`（5 种 `uFinish` 着色分支 + `uState == 2` 思考扫频 + `uIn` 边缘脉冲 + `uGrain` 消带噪点）。
  - [src/renderer.ts](file:///root/third-party-repos/ai-orb/src/renderer.ts#L60-L344)：`OrbRenderer` 类，含 `start()`（第 236–251 行 `requestAnimationFrame(tick)`）、`frame()` 惯性平滑积分（第 266–293 行）、`draw()` 单个 `gl.drawArrays(gl.TRIANGLES, 0, 3)`（第 295–326 行）。
- **搬哪一段**：完整搬走 `shader.ts` + `renderer.ts` + `palettes.ts`（去 TS 类型为单一原生 ESM），加上 1 个约 110 行的 ArkBrain 状态适配层即可直接点亮 `#p1-core-canvas`。

---

### 9. `abektes/lumaform-orb`（Three.js r160 兼容 45 引擎库）
- **URL**：https://github.com/abektes/lumaform-orb ｜ **克隆路径**：`/root/third-party-repos/lumaform-orb`
- **许可证**：`LICENSE` 首行：`MIT License`（`Copyright (c) 2026 Ahmet Bektes`）。
- **依赖与构建**：Monorepo 包含 `@lumaform/orb`（**纯原生 JS `.js` 模块，无 TS 编译**，唯一的 peerDependency 是 `"three": ">=0.160 <1"`，与本项目已 vendor 的 [three.module.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/vendor/three/three.module.js#L1-L6) **`REVISION = '160'` 完全同代匹配**！）和 `@lumaform/studio`（探索工作室）。但注意其 `core/runtime.js` 使用了 `EffectComposer`、`RenderPass`、`UnrealBloomPass`、`OutputPass`、`OrbitControls` 及 `Line2` 等 `three/addons/*` 扩展模块（本项目当前只 vendor 了 `three.module.js` 核心包，未含 addons）。
- **本机运行与实测数据**：
  - 启动：`npx vite packages/studio --port 4109 --host 127.0.0.1` → `http://127.0.0.1:4109/`
  - 双帧比对（1.5s）：`size1=417,513B` → `size2=322,252B`，`sha_changed=true`，`diff_pixels=329,033`（**`32.1321%`**），Canvas `1536×960`（CSS `1280×800`），`rafCalls=8`（`5.3fps` SwiftShader 下渲染 4D 超立方体投影 + 全屏 UnrealBloom 后处理），`consoleErrorCount=0`，`externalHosts=["fonts.googleapis.com","fonts.gstatic.com"]`（仅 studio 外壳字体）。
- **它在动什么**：内置 45 种 3D/Shader 引擎（含 `Tesseract` 4D 超立方体、`Regard` 虹膜视线追踪、`Gyroid Nebula`、`Corona Veil` 等），带 LFO/Noise/Envelope/Audio 调制机架、状态过渡播放器（`state-player.js`）与 ACESFilmic ToneMapping + Bloom 泛光。
- **核心动效源码定位**：
  - [packages/orb/src/create-orb.js](file:///root/third-party-repos/lumaform-orb/packages/orb/src/create-orb.js#L26-L153)：`createOrb(container, options)`（第 26 行）与 `frame()` `requestAnimationFrame` 循环（第 63–66 行）。
  - [packages/orb/src/core/runtime.js](file:///root/third-party-repos/lumaform-orb/packages/orb/src/core/runtime.js#L33-L165)：`OrbRuntime` 封装 `WebGLRenderer`、`EffectComposer` + `UnrealBloomPass`（第 143–160 行）与 `tick(delta)`（第 585 行）。
  - [packages/orb/src/engines/tesseract-engine.js](file:///root/third-party-repos/lumaform-orb/packages/orb/src/engines/tesseract-engine.js#L14-L468)：代表性引擎实现（32 条 `Line2` 粗线边 + 4D 旋转投影）。
- **如果复用搬哪段**：如明确追求 3D 线框几何/后处理 Bloom 质感，可挑其中 1–2 个引擎（如 `regard-engine.js` 或 `nebula-engine.js`）+ `core/runtime.js` + 补齐 5 个 Three r160 addons 文件至 `vendor/three/addons/`。缺点是 `UnrealBloomPass` 在集显/软渲染（SwiftShader）下仅 ~5fps，功耗明显高于 `AI-Orb`。

---

## 四、最终选型决策与具体移植路径

### 1. 主选（直接拿来改）：`weeeha/AI-Orb`
**为什么它能“直接拿来改”**：
1. **零构建、零依赖、零兼容风险**：核心代码无 React、无 Vite 插件、无 WGSL 转译、无外部资产。把 `src/shader.ts`、`src/renderer.ts`、`src/palettes.ts` 转为原生 JS 仅 **~18KB**（1 个文件即可放入 `src/ui/brain-ui/vendor/`），**完全契合 ArkBrain 无构建直引 ES Module 架构**。
2. **最高效的性能与稳定度**：单次全屏三角形绘制（**1 draw call/帧**），实测在无 GPU 的 SwiftShader 软渲染下仍能跑出远超重型 3D/Bloom 方案的帧率（且 WebGL1 兼容性覆盖老旧 Electron/显卡），自带 `webglcontextlost` 保护与 `IntersectionObserver` 离屏暂停。
3. **语义与视觉高度匹配医疗暗色驾驶舱**：它不是玩具像素风，也不是强亮色营销组件；其 `aurora`（极光）与 `plasma`（电离丝）+ 暗色 `moss`/`iris` 色板，在暗钢青底色（`--bg0: #151e2b`）下自带高雅临床科技质感，不会产生大面积光斑抢占文字对比度；内置 `idle / listening / thinking / speaking` 四态可直接对接 ArkBrain 的值守、语音唤醒、工具思考、TTS 播报与风险告警。

#### 具体移植路径（供下一轮执行参考）
1. **Vendor 哪些文件**（从 `/root/third-party-repos/ai-orb/src/` 剥离 React 外壳）：
   - 新建 **`src/ui/brain-ui/vendor/ai-orb/ai-orb.js`**（约 480–520 行 / ~18KB）：由 `ai-orb/src/shader.ts`（VERTEX/FRAGMENT_SHADER, `FINISH_INDEX`, `STATE_INDEX`）+ `ai-orb/src/palettes.ts`（`orbPalettes`）+ `ai-orb/src/renderer.ts`（`OrbRenderer`）剥离 TS 类型后合并为单个零依赖 ESM 模块，**保留完整 MIT 版权头**。
   - **不需要**新增任何 npm 依赖，也**不需要**打包工具。
2. **修改 ArkBrain 哪几个文件**：
   - **新增 `src/ui/brain-ui/p2-living-orb.js`**（预计 **110–140 行**）：
     - 导出 `mountLivingOrb(canvas, options)`：实例化 `OrbRenderer`（默认 `finish: "aurora"` 或 `"plasma"`、`field: "dark"`、`palette: "moss"`）；
     - 映射 ArkBrain 运行态到着色器参数：
       - 待命值守（idle）：`state: "idle"`，`speed: 0.45`（低频呼吸，省电）；
       - 实时思考/工具调用（thinking/busy）：`state: "thinking"`，`palette: "iris"`（#60a5fa/#a78bfa），`speed: 1.0`；
       - 语音聆听/说话（listening/speaking）：`state: "listening" | "speaking"`，注入 `getInputLevel`/`getOutputLevel` 驱动 `uIn`/`uOut`；
       - 风险告警（failedCount > 0）：切换高亮停顿色为 `ember` / `#fb7185`（风险语义色 `--domain-risk`）提示需人工核查；
     - 生命周期与降级防护：监听 `document.visibilitychange`（`document.hidden` 时调用 `orb.stop()`，恢复时 `orb.start()`）；监听 `(prefers-reduced-motion: reduce)`（开启时调用 `orb.renderStill(6)` 停在静帧）；若 `!orb.supported` 或 WebGL context 永久丢失，自动回退调用既有 `drawLivingCore` 2D Canvas 拓扑。
   - **修改 [src/ui/brain-ui/p1-cockpit-stage.js](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/p1-cockpit-stage.js)**（预计改动 **35–50 行**）：
     - 在模块内引入 `./p2-living-orb.js`，初始化时对 `#p1-core-canvas` 调用 `mountLivingOrb(coreCanvas)`；
     - 在 `syncAll()` 原 `drawLivingCore(coreCanvas, ...)`（第 987–992 行）位置改为 `livingOrb.setState(...)` 更新实时状态与失败计数；
     - 移除原来第 1102–1105 行每秒全量重绘 Canvas 的 `setInterval`（或保留仅更新倒计时文字而不反复重绘 WebGL 画布）。
   - **修改 [src/ui/brain-ui/styles.css](file:///root/work2/ArkBrain-Agent-ui/src/ui/brain-ui/styles.css)**（预计改动 **15–25 行**）：
     - 调整 `.p1-core-visual`（第 7311 行）与 `.p1-core-canvas`（第 7334 行）尺寸：建议给定明确宽高盒模型（例如 `width: 240px; height: 240px;` 或自适应容器宽且 `min-height: 220px`，1280×800 下不压缩成 `0`），并移除或弱化冗余的 CSS `.p1-core-aura` 呼吸动画，使 WebGL 活体核心成为唯一视觉焦点（满足同屏动画预算 `<= 3`）。
3. **预计工作量与帧率**：
   - 总改动约 **160–215 行代码**（含 vendor 单文件约 700 行）；
   - 预计实机帧率：**硬件 GPU 下稳定 60fps**（闲态可主动限频到 30fps 或低流速省电；SwiftShader 软件渲染下 `240×240` 画布也可跑至 30–60fps）；页面隐藏时 **0fps**。

---

### 2. 备选方案：`RubenM1990/APEX-UI`（核心推理网 `ReasoningWeb` + 背景流 `ShaderBackground`）
**什么时候换成它**：
- 如果老板后续评审认为：**单颗活体球还不够，中央舞台必须直接把“核心 + 12 个 AI 数字员工节点 + 节点之间随工具调用实时飞脉冲连线”整张活体神经网络画在一起**，则切换为移植 `APEX-UI` 的两个原生内核模块：
  1. 剥离 [ReasoningWeb.jsx](file:///root/third-party-repos/apex-ui/components/ReasoningWeb.jsx)（319 行纯 SVG DOM + rAF，把其中 18 个 `ROSTER` 替换为 ArkBrain `p1-cockpit-stage.js` 里的 12 个临床/研发/情报/经营/风控岗位），把 `fire(ids)` 接入真实 SSE `tool_call` 事件；
  2. 叠入 [AI-Orb](file:///root/third-party-repos/ai-orb)（`coreless: true` 模式把 `AI-Orb` 置于中心，替代重型的 R3F `ApexCore3D.jsx`）——**注意必须保留 `CREDITS.md` MIT 署名**。
- *(另：若未来需要独立的 3D 知识/记忆图谱全屏弹窗，直接 vendor `vasturiano/3d-force-graph/dist/3d-force-graph.min.js`；若需 4D/粒子体积 Three.js 特效，可参考 `abektes/lumaform-orb` 复用已有的 Three r160。)*

---

### 3. 否决清单（5 个明确不选的仓库）

1. **`ringhyacinth/Star-Office-UI` — 否决（许可红线 + 风格冲突 + 字体缺字）**
   - [LICENSE](file:///root/third-party-repos/star-office-ui/LICENSE#L33-L45) 明确禁止所有美术素材用于商业场景（仅限非商用学习）；且像素风办公室与 ArkBrain 严肃医疗辅助驾驶舱定位严重冲突，在无额外字体环境的 headless Chrome 下中文状态栏退化为豆腐框（`□`）。
2. **`23blocks-OS/ai-maestro` — 否决（架构过重 + 离线风险 + 实测无代理空白）**
   - 仓体 638MB（装依赖后 2.3GB），52 个运行依赖里混杂 `node-pty`/`cozo-node`/`onnxruntime-node` 等原生编译包，强绑定 Next.js + `server.mjs`；实测 `/world` 默认被 beta 开关拦住，开启开关后在无本地 Agent 进程时仅有 `0 agents · 0 islands` 加载圈，且 3D 群岛总览默认 `frameloop="demand"` 静止不动；另有外网请求 `raw.githubusercontent.com`。
3. **`ds-spec/detent-ui` — 否决（开源/Pro 割裂 + 必须重构建 + 风格不符）**
   - 经核对 [src/catalog/pro.ts](file:///root/third-party-repos/detent-ui/src/catalog/pro.ts#L4-L50)，最核心的 `agent-canvas`、`agent-chat`、`voice-mode`、`trace`、`approval` 等 32 个组件与 12 个屏幕均锁在付费 Pro 源中，MIT 仓内仅有 5 个基础营销区块；且强绑定 Next.js 16 + React 19 + Tailwind 4 + Motion，浅色 SaaS 风格与本项目暗色控制台互斥。
4. **`pixel-agents-hq/pixel-agents` — 否决（强绑定构建与消息协议 + 风格不符）**
   - 虽是 10.6k stars 纯 MIT 精品，但 `webview-ui` 强绑定 React 19 + Vite 8 + Tailwind 4 构建链；脱离 VS Code 扩展或 Fastify 后端跑在独立浏览器时，办公室内无角色生成（仅见空桌椅与 `Connecting…`）；且像素画风不适合医疗临床决策场景。
5. **`krispuckett/murmur-web` — 否决（性价比低于 `AI-Orb`）**
   - 效果同样惊艳（实测 27 个画布流畅运行），但强依赖 `vgpu` 与 `@vgpu/wgsl/loader-vite` 编译管线，构建产物 `dist/murmur.js` 达 551KB（仍需外部 `vgpu`）；在仅需要 1–2 个活体控制核心的场景下，不如零依赖 18KB 的 `weeeha/AI-Orb` 轻便可控。

---

## 五、移植风险与避坑指南

1. **许可证陷阱（尤其“代码 MIT、资产/模板私有”）**：
   - `Star-Office-UI`：代码 MIT 但美术素材严禁商用，且内含第三方免费但限制条约的 `LimeZu` 访客精灵。
   - `detent-ui`：仓库根是 MIT，但 `PRO_COMPONENTS`/`isProBlock` 走付费授权与远端拉取，切勿误判为整站全 MIT。
   - `APEX-UI`：明确写明核心粒子人偶不在本仓；内部两个组件源自 21st.dev MIT 社区，复用必须保留 `CREDITS.md` 声明。
2. **Three.js 体积与 addons 缺失**：
   - 本项目 `src/ui/brain-ui/vendor/three/three.module.js` **已内置 Three.js r160（1.27MB，MIT）**。若选 `weeeha/AI-Orb`（纯 WebGL1），**无需再碰 Three.js，新增体积仅 ~18KB**；若选 `abektes/lumaform-orb`，虽主包版本匹配 r160，仍须补齐 `EffectComposer`、`UnrealBloomPass`、`Line2` 等 addons 文件；若选 `vasturiano/3d-force-graph` 的 `dist/3d-force-graph.min.js`，它会自带一份 Three.js（额外增加 **1.5MB**），须留意重复加载或改用 ESM 共享同一份 `THREE`。
3. **Electron 离线可用性**：
   - 本项目运行于 Electron 桌面端，**严禁保留任何外部 CDN 或在线遥测**：实测中 `3d-force-graph` 示例默认引用 `cdn.jsdelivr.net`、`murmur-web`/`lumaform-orb` demo 引用 `fonts.googleapis.com`、`ai-maestro` 请求 `raw.githubusercontent.com`、`detent-ui` 请求 `api.github.com`。移植时必须全部剥离，仅使用本地静态文件与同源 API。
4. **字体、无障碍与 GPU 资源回收**：
   - **字体豆腐框**：实测 `Star-Office-UI` 在无中文字体回退的 Linux 环境下出现 `□`；移植组件文本必须继承 ArkBrain `styles.css` 中的中文系统字体栈（`--font-sans` / `--font-mono`），避免硬编码未打包的英文字体。
   - **WebGL 上下文限制与异常**：同一页面 WebGL 上下文上限通常为 8–16 个（ArkBrain 已有 `#voice-canvas` 和热点地球等模块），**严禁把过多小图标做成独立 WebGL 画布**；须正确处理 `webglcontextlost` 并提供 2D Canvas 降级。
   - **节能与医疗合规**：后台切屏（`document.hidden`）或 `prefers-reduced-motion: reduce` 时必须停止 `requestAnimationFrame` 并落到静帧；任何核心动画状态变化不得遮挡或覆盖“需医学顾问审核 / 执业医师签发”红线提示。
