# ArkBrain-Agent 代码审查报告（Codex）

- 审查日期：2026-10-17
- 范围：按任务指定文件与架构、医疗域调用链只读审查
- 基线：`.ai/PROJECT.md`、`.ai/ARCHITECTURE.md`、`.ai/DECISIONS.md`、`方舟大脑技术文档与迭代规划-v2.0.md`，重点复核 §3、裁决 C、§5
- 结论：2 项 P1 问题仍成立；P2 的 MCP、子 Agent 授权、工具沙箱、GW 单一 LLM 出口与循证链路均有未闭环风险。v2.0 清单可作为基线，但以下结论来自当前代码核对。

## P1

### P1-1：CLI 子 Agent prompt 拼入 shell 命令，命令注入仍成立

- **位置：** `src/capabilities/executor.js:1292-1302`；命令字符串执行路径 `src/capabilities/tools/shell.js:73-96`。
- **问题描述：** 子 Agent 的 `fullPrompt` 来自任务描述和上下文，代码只对双引号及换行做有限替换，再把 prompt 插入 CLI 命令字符串并调用 `execCommand`。POSIX 路径最终使用 `spawn(command, { shell: true })`；Windows 路径经 `powershell.exe -Command` 解释。转义规则不能覆盖不同 shell 的语法。
- **影响场景：** 用户内容、模型生成内容、检索网页或 MCP 返回值若进入 `agentPrompt`/`agentContext`，其中的 `$()`、反引号、分号、换行、PowerShell 子表达式或变量插值可被 shell 解释，令 Agent 主进程权限执行非预期命令。
- **修复建议：** 按 v2.0 §3 改为 `spawn(executable, argv, { shell: false })`，prompt 作为独立 argv 元素或通过 stdin 传入。executable 从受信任注册配置解析并验证绝对路径/allowlist；保留超时、AbortSignal、进程树终止、stdout/stderr 上限、退出码及审计。不将 prompt 拼接进任何 shell 命令。
- **测试要点：** POSIX 与 Windows 分别覆盖 `$()`、反引号、引号、换行、分号、PowerShell `$()`/变量/反引号，断言 child 收到原样单一参数且 marker 命令未执行；另测 executable 路径拒绝、超时、取消、进程树终止、输出截断、退出码与审计。

### P1-2：Marketplace 工具代码在 Agent 主进程内动态编译执行

- **位置：** `src/capabilities/marketplace/index.js:40-109`（扫描）；`151-195`（`new Function` 编译）；`236-260`（安装/注册）；`296-330`（调用与启动加载）。
- **问题描述：** Marketplace 通过正则 denylist 和参数遮蔽做静态检查，然后使用 `new Function` 编译并在同一个 Node 进程执行。helper 对 fetch/exec 的包装不构成 JS runtime、文件系统、进程环境或其他对象能力的隔离；落盘工具会在启动时被重新加载编译。静态扫描不是 sandbox。
- **影响场景：** 第三方或被篡改工具可以绕过正则检查，在桌面 Agent 权限下读写文件、访问凭据、联网外传、启动子进程、阻塞或耗尽主进程；自动加载意味着无需每次运行重新确认。
- **修复建议（只提方案，不实施）：** 落地隔离前，功能级禁用不可信工具的 install/load，只允许受信任内建签名或显式 allowlist。后续将 worker 放入独立低权限进程/容器，默认无网络、文件系统和系统命令；仅经窄 RPC 暴露按 manifest 授权的能力，不传主进程对象/密钥。加 OS 级隔离，并限制 CPU、内存、墙钟、输出、并发与网络目的地；记录来源、版本、内容哈希和权限清单。正则扫描仅作为 lint 前置检查。
- **测试要点：** 未 allowlist 的安装和已安装不可信工具启动 reload 必须 fail-closed；constructor/prototype/Reflect、编码拼接、动态 import 等逃逸载荷不得读文件、取 env、起子进程或联网；测试 worker 死循环、崩溃、大输出和超时不影响主进程；校验 RPC schema、越权拒绝、网络目的地约束、manifest/hash 篡改和审计记录。

## P2

### P2-1：MCP 命令和远端工具 allowlist 默认拒绝策略缺失

- **位置：** `src/mcp/config.js:59`、`83`；`src/mcp/client-manager.js:160`。
- **问题描述：** 配置校验要求命令非空且长度受限，但没有可执行文件注册表、路径验证或命令 allowlist；命令值会交给 stdio transport。`allowedTools` 缺失或为空时，过滤函数允许服务器提供的全部工具。
- **影响场景：** 加入或篡改 MCP 配置即可在本机启动任意命令；工具清单中新出现的工具默认可见、可调用，不符合 v2.0 §3 的受信命令和逐工具本地 allowlist 要求。
- **修复建议：** 仅允许登记的可执行文件及路径；配置变更时展示 executable、参数、cwd、env 与权限。工具 allowlist 默认拒绝，逐项显式启用；服务端工具清单变化后重新校验/审批。远端 `readOnlyHint` / `destructiveHint` 只作提示，不作为授权凭证。
- **测试要点：** 未登记命令、路径替换、相对路径/PATH 命令均拒绝；缺失或空 `allowedTools` 不暴露任何工具；远端新增工具默认拒绝；非 allowlist 工具无法调用。

### P2-2：MCP 调用没有按健康数据范围、用途和同意状态做本地出站校验

- **位置：** `src/mcp/config.js:38`；`src/mcp/client-manager.js:449`、`579`。
- **问题描述：** 配置可保存符合变量名格式的任意 env 值并传给 MCP server；调用路径将工具参数原样交给远端，未见患者主体、用途、同意、数据类别或 server 信任状态的本地校验。返回内容（含 `structuredContent`）进入工具结果；长度限制不等于脱敏或授权。
- **影响场景：** Agent 可把报告、身份信息、检验或基因数据发送给未审核 MCP；配置中的凭据也可能授予该进程访问其他系统的能力。
- **修复建议：** 每次调用在本地核验主体、用途、同意范围、数据类别及 server 信任级别；默认阻止敏感健康数据发往未审核 server，外发/写操作要求明确确认。按工具配置数据范围、最小化参数，禁止将敏感值写入普通日志、错误或工具描述。
- **测试要点：** 含患者标识、病历正文、基因数据的调用默认阻断；授权仅在主体/用途/范围匹配时通过；未审核 server 即使声明只读也不得接收敏感数据；错误与日志不包含敏感输入。

### P2-3：MCP 连接超时、关闭与重连的生命周期管理不完整

- **位置：** `src/mcp/client-manager.js:250`、`269`、`300`、`326`。
- **问题描述：** 连接超时通过 `Promise.race()` 返回，但不会取消底层 `client.connect()`；失败时尝试 `client.close()`，未显式保证 transport 子进程退出。断开后仅更新状态/工具目录，没有自动重连；shutdown 清空 pending 状态，但没有统一取消在途连接，存在迟到连接完成的竞态。
- **影响场景：** 慢启动或卡住的 server 在超时、配置替换或应用退出后残留；断线后工具持续不可用；shutdown 与 connect 并发可能留下失效连接或工具注册。
- **修复建议：** 每个连接持有 AbortController 和 transport 生命周期；超时、配置替换、shutdown 时取消并等待子进程退出。断线后按有界退避重连，重连后重新拉取并校验工具清单；用 generation/token 阻止过期连接迟到注册。
- **测试要点：** connect 超时后底层请求取消且无残留进程；shutdown 与 connect 并发最终断开且无迟到注册；配置更新关闭旧进程；断线后退避重连并刷新工具；工具清单变化重新套用 allowlist。

### P2-4：子 Agent 授权是持久全局开关，逐次授权依赖模型遵循提示

- **位置：** `src/agents/registry.js:103-109`、`151-175`；`src/capabilities/executor.js:1275-1278`、`1362-1373`；`src/capabilities/schemas/agents.js:8,18-23`；`src/capabilities/tool-policy.js:41-42`、`132-157`。
- **问题描述：** executor 依据全局委派授权布尔值放行，没有绑定本次 `request_id`、`agent_id`、任务摘要、数据/工具范围、endpoint 或超时的授权票据。先发送消息、等待用户确认的要求仅体现在 schema/system prompt，不能在执行边界阻止模型越过。`delegate` 为 high 风险工具，但 autonomous user-auth-required 列表含 `grant` 未含 `delegate`。`grant_agent_delegation` 根据工具参数直接写授权设置，未验证这是 UI 确认事件。
- **影响场景：** 用户曾设置全局授权后，恶意网页/MCP/其他不可信上下文诱导模型直接调用 delegate，可把上下文中的健康或隐私信息发送至 HTTP/CLI Agent，或触发本地 Agent 副作用；提示词中声称“用户已同意”也可能诱导授权写入。
- **修复建议：** 由可信 UI/runtime 生成一次性 pending grant，并绑定 `request_id + agent_id + task digest + data scope + tool scope + endpoint + expiry`；executor 在执行前核验并消费，不信任模型文字或参数作为确认。写操作及数据外发二次确认；HTTP endpoint allowlist、最小上下文；授权写入只能来自可信确认回调。
- **测试要点：** 已有全局授权但无本次票据时，用户回合、自主 tick、注入诱导调用均拒绝；票据不能跨 request/agent/任务/范围/endpoint/超时重放；撤销即时生效；prompt 中伪造用户同意不能授权；不匹配健康数据范围时拒绝。

### P2-5：`execSandbox=false` 同时关闭 cwd 边界校验和危险命令启发式

- **位置：** `src/capabilities/tools/shell.js:105`、`109`；`src/capabilities/tool-policy.js:165`。
- **问题描述：** `execSandbox=false` 时 `resolveExecCwd()` 放开物理路径范围检查，`isDangerousShellCommand()` 也跳过父目录/绝对路径、递归删除、格式化、`Invoke-Expression` 等启发式。`blockedTools` 和 autonomous 授权等调用策略仍可执行，但它们不构成命令内容安全或 OS 隔离；命令仍由 shell 解释。
- **影响场景：** 为允许 cwd 越界关闭该开关，会同时失去危险命令拦截。误生成或被诱导的命令可访问 sandbox 外路径并以当前用户权限操作。
- **修复建议：** 将 cwd 范围、危险命令策略和 OS 隔离拆成独立控制；危险命令及显式授权检查不随 cwd 开关关闭。shell 使用低权限子进程/OS sandbox。
- **测试要点：** 两种设置分别测试父目录、绝对路径、递归删除、`Invoke-Expression`；确认 false 只影响预期 cwd 边界；验证 `blockedTools` 与 autonomous 授权仍工作，并确认子进程权限符合预期。

### P2-6：文件路径 realpath 校验与后续文件操作/进程启动之间有 TOCTOU 窗口

- **位置：** `src/capabilities/sandbox.js:19`、`44`；`src/capabilities/tools/shell.js:114`、`712`。
- **问题描述：** 路径先经 existing-prefix 解析与边界校验，随后才读写文件、下载/rename 或启动进程。检查到使用之间没有基于已打开目录句柄的操作；并发替换 sandbox 内目录为 symlink/junction 可使实际目标偏离校验目标。
- **影响场景：** 若本机其他进程或并发工具能在时间窗口内改变目录项，文件写入/覆盖或 shell cwd 可能指向 sandbox 外。当前检查可阻挡静态 symlink，但不消除竞态。
- **修复建议：** 高风险文件操作用目录句柄相对操作、禁止跟随链接的打开标志及原子创建/替换策略；减少路径重复解析。shell cwd 依赖 OS 级隔离；重复 realpath 只能缩小竞态窗口。
- **测试要点：** 并发将 sandbox 目录轮换为 symlink/junction，覆盖读写、下载、rename 和 exec cwd；验证目标在校验后变链接、父目录被替换时不会触达 sandbox 外。

### P2-7：主循环与 Provider 层直连供应商，尚未满足 GW 唯一 LLM 出口裁决 C

- **位置：** `src/index.js:1413-1421`；`src/llm.js:72-80`、`232`、`484-500`；启动/激活探测另见 `src/config.js:1143-1155`、`1398-1423`。
- **问题描述：** 主循环直接调用本地 `callLLM()`；`llm.js` 自行构造 OpenAI SDK client，使用用户配置的 `baseURL` 和 `apiKey` 调 `responses.create()`，并在 MiMo fallback 中直接切换模型。激活/配置探测也直接请求供应商端点。当前调用链未经过集中 GW，因此没有统一保证脱敏、`llm_calls` 审计、成本/限流、路由与灰度策略。
- **影响场景：** 主对话及其他复用 `callLLM` 的记忆/上下文任务可绕过 GW；自定义 `baseURL` 还使 Provider 端点由本地配置决定。即使业务功能可用，也无法以代码证明每次 LLM 调用都执行 GW 的治理策略。
- **修复建议：** 建立唯一 Gateway client/API 边界，`index.js`、`llm.js`、`context/`、`memory/`、启动探测均只调用 GW；Provider Adapter 与密钥留在 GW。将脱敏、ActorContext 传递、`llm_calls` 审计、成本/限流、fallback 来源标记和失败降级置于 GW；增加静态检查禁止业务模块直接 import provider SDK 或请求供应商 URL。注意与裁决 C 一致，能力型 LLM（如视觉槽位）也纳入统一治理或明确边界。
- **测试要点：** mock GW 验证所有主循环、记忆、上下文与激活调用只到 GW；断言健康数据脱敏、ActorContext 和审计字段贯穿；Provider 不可用时按 GW fallback/显式降级；静态扫描阻止业务模块直接调用 OpenAI SDK 或供应商 endpoint；核对成本/限流记录和取消传播。

### P2-8：知识库引用已有来源定位基础，但临床证据字段和生成后引用验证未闭环

- **位置：** `src/db/schema.js:645-690`、`716-730`；`src/db/repositories/knowledge.js:48-59`、`243-285`、`322-347`；`src/knowledge/chunker.js:91-104`；`src/knowledge/formatter.js:41-50`、`66-79`；`src/index.js:1010-1021`、`1081-1089`、`1175`；`src/knowledge/injector.js:53-94`。
- **问题描述：** 当前已有来源 URI、文档版本、内容 hash、active 状态、chunk locator/hash、稳定 citation ID，并将来源元数据注入 prompt，具备一定回查能力。但 §5.2 的发布日期/检索时间、证据类型/质量等级、来源支持的 claim、人群/限制/冲突、不确定性、模型/提示词/工作流版本、推荐强度、中国适用性、监管状态、禁忌/相互作用、利益冲突等未见强制结构化校验；repository ingest 主要收任意 metadata。未见生成后 validator 对 citation ID、来源版本、hash、locator 与 claim 做校验。检索无结果/不可用会返回 reason，但不能保证医学回答降级；audit 写入 best-effort 并吞错，最终回答引用版本未冻结。
- **影响场景：** 模型可能编造 citation ID 或引用实际不支持主张的来源；来源更新后不能证明生成时引用版本；缺少证据分级/适用性/监管限制使医学输出不完整可审计；数据库或审计失败时仍可能产生看似循证的医学内容。
- **修复建议：** 将 §5.2 字段定义为必填或明确 `unknown`；生成后按 citation ID 回查来源版本/hash/定位符，拒绝无效引用。医疗能力遇到无证据、检索错误或审计失败时启用 evidence-missing 硬闸，明确降级为“证据不足”或转人工；append-only 记录回答到 citation、文档版本/hash 的关系。
- **测试要点：** 旧版本冻结与来源更新回查；不存在/错版本/坏 locator 引用拒绝；证据等级/监管/适用性缺失不能签发或显式未知；空检索、DB/audit 故障触发证据不足；评估来源原文是否支持对应 claim。

### P2-9：知识文档提示注入目前依赖 prompt 约束，缺少导入/检索与执行边界闭环

- **位置：** `src/knowledge/formatter.js:7-12`、`57-81`；`src/knowledge/injector.js:62-75`；`src/prompt.js:918-932`。
- **问题描述：** formatter 对 `&<>` 做转义、以 evidence wrapper 包裹文本并标为参考材料；系统 prompt 也要求引用来源。这能减少标签闭合和语义混淆，但属于提示层缓解。未见文档导入/检索阶段的注入检测、风险标记或相应测试；命中的来源正文仍以原文交给模型，无法靠 wrapper 确定性阻止自然语言“忽略指令”等内容影响模型计划。工具权限还需独立授权层兜底。
- **影响场景：** 恶意文献、网页、PDF、OCR 内容可能诱导模型改变回答、尝试工具调用或外发上下文；医疗来源中的不可靠指令可能被混作系统策略。
- **修复建议：** 对导入与检索阶段落实 §5.4 的注入样本测试并标记风险；证据使用模型支持的 untrusted region/独立数据通道（若可用），系统策略和工具权限只由可信层提供；检索内容触发的工具调用仍需授权校验。高风险来源触发人工审核，不把 XML escape 或 prompt 文案视作隔离。
- **测试要点：** 覆盖中英文忽略指令、伪造 system/tool 标签、Unicode/HTML 编码、跨 chunk 攻击；证据不能修改工具权限/外发范围或触发未授权工具；引用 locator 保持可追溯；风险来源阻止自动签发或要求审核。

## P3

本次指定范围内未另列 P3。上述发现均涉及可执行代码边界、健康数据外发、架构强制治理或医疗证据安全，按 P1/P2 处理。

## 架构差距汇总：主循环与 LLM Provider 对照裁决 C

1. **调用入口：** `index.js` 直接进入本地 `callLLM`，无 GW API 边界。
2. **Provider 执行：** `llm.js` 持有 OpenAI SDK client，并使用本地 provider/baseURL/key 直连供应商。
3. **激活和探测：** `config.js` 在激活、自定义 endpoint 配置时直连供应商，未统一经过 GW。
4. **Fallback/路由：** Provider fallback 在 `llm.js` 内执行，缺少由 GW 统一记录的路由决策与来源标记。
5. **治理与审计：** 当前代码路径不能保证统一脱敏、ActorContext、`llm_calls`、成本/限流及失败降级。
6. **非主循环任务：** `context/`、`memory/` 等多个模块复用 `callLLM`；必须一并迁移，否则仍存在旁路。
7. **能力模型请求：** 视觉能力槽位有独立 OpenAI-compatible fetch 路径（`src/capabilities/tools/api-capability.js:344-369`），应纳入裁决 C 的明确边界与治理。

## 审查范围与验证记录

- 依据当前 checkout 进行静态只读审查；分工审查后汇总并复核项目文档基线和 LLM 关键行。
- 未修改业务代码、配置或其他文档；仅新增本报告；未执行测试或构建。此报告是安全/架构审查结论，不代表运行时行为已通过动态复现。
