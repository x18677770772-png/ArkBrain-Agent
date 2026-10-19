# 技术决策记录（append-only，勿改历史条目）

## D-001 数据真源（2026-10-14）
PostgreSQL 唯一业务真源；SQLite 仅门店缓存+离线 outbox。否决 ChatGPT"SQLite 起步"——SaaS 多租户迁移成本。

## D-002 领域单写者（2026-10-14）
Python ark-api 独占领域逻辑与 DDL；Node 只做 Agent Runtime/UI/DTO。口诀：Python 大脑，Node 身体。

## D-003 LLM 唯一出口（2026-10-14）
所有 LLM 调用过 GW 网关（脱敏→审计→Adapter 路由）。百川 M3-Plus 为默认循证路由（免费、HealthBench 第一）；患者原始数据禁出域。

## D-004 证据分级（2026-10-14）
改良 GRADE 五档 + 监管状态（A 监管批准…E 禁引用）；禁延寿宣称；红旗症状强制转急诊。

## D-005 训练纪律（承自蓝图）
轨迹 <5 万不 SFT；四闸门（数据/业务/资金/合规）代码级开关；先产轨迹不训模型。

## D-006 角色固定（2026-10-17）
Claude=主开发（MiMo/DeepSeek），Codex=审查官（官方 GPT），Hermes=调度（GLM 系）。不轮换、不交叉。工作流唯一：P→B→R→F→V。

## D-007 工具边界（2026-10-17）
多 Agent 框架只此一套（Hermes+Claude+Codex+AgentMonitor 面板）。不引入第四框架、不搞消息队列/向量库/Redis（V1）。AgentMonitor 绑 127.0.0.1，远程走 SSH 隧道。

## D-008 P1 止血与完整隔离的边界（2026-10-17）
Phase 0 两项 P1 只做止血，不等于完整安全方案；完整隔离按 .ai/REVIEW-codex-20261017.md P1-2 在后续版本实施，落地前不得对外宣称"沙箱"。
- **P1-1（已止血）**：CLI 子 Agent 一律 `spawn(executable, argv, { shell:false })`，prompt 只作独立 argv 元素、不再影响任何控制流；executable 只接受受信任注册表裸命令名（内置 claude/codex/hermes/ollama/wsl + 部署环境变量 ARKBRAIN_AGENT_CLI_ALLOWLIST 扩展）并经 PATH 存在性校验；Windows 上 .cmd/.bat 垫片 fail-closed（经 cmd.exe 转壳会重新引入 shell 解释）。超时/AbortSignal/进程树终止/输出上限/退出码/审计保留。
- **P1-2（已止血）**：marketplace 安装/加载 fail-closed——无来源登记（source）/无内容哈希（content_hash）/哈希不匹配一律拒绝并留日志；第三方通道（模型 install_tool，source=third_party）必须列入 ARKBRAIN_MARKETPLACE_ALLOWLIST 才可安装/加载/执行，撤销即失效；受信 first-party 通道（source=local：仓内代码直调 installTool、tool-factory 审核流水线）按来源+哈希放行。
- **边界（残余风险明示）**：正则静态扫描只是 lint 前置检查，不是沙箱；来源登记+内容哈希是登记与防篡改校验，不是密码学签名；已允许工具仍在主进程同 runtime 经 new Function 执行。完整隔离 = 独立低权限进程/容器 + 窄 RPC（不传主进程对象/密钥）+ OS 级 CPU/内存/墙钟/输出/并发/网络目的地限额 + 来源签名与权限清单（REVIEW P1-2）。
- 已知残留：src/test-tool-factory.js legacy 块 4 个断言（期望无来源登记的 permissions-less 安全文件可加载）与止血策略冲突而失败，属策略生效的预期冲突；该测试文件未改动（最小改动纪律），是否更新由 Codex Verify 裁定。

## D-008 P1 止血与完整隔离的边界（2026-10-18）
P1-1 采用 spawn(argv, shell:false) 彻底废除 shell 拼接；P1-2 本阶段只做"来源缺省拒绝 + allowlist 止血"，完整进程隔离（独立低权限进程+窄RPC）留待后续版本，静态扫描永不称为沙箱。

## D-009 AgentMonitor worktree 生命周期风险（2026-10-18）
AgentMonitor 删除 agent 时可能连带清理 worktree 导致未提交成果丢失。对策：重要任务完成后立即让执行 agent commit（Verify 前的工作分支提交），或由 Hermes 在任务结束后 30 分钟内收割 worktree 成果；本教训已写入 Hermes 运维记忆。

## D-010 MCP 默认拒绝与逐次授权绑定语义（2026-10-18）
Phase 0 P2 加固包（P2-1/3/4/5）确立两条 fail-closed 语义，后续功能不得回退：

**① MCP 默认拒绝（P2-1）**
- User MCP server 运行时加载必须命中 `ARKBRAIN_MCP_ALLOWLIST`（逗号分隔 server id）；**空列表 = 拒绝全部**。内建 Chrome DevTools server 不走该通道。未登记拒载并 `console.warn` 留痕。
- stdio `command` 必须是**绝对路径**，或命中 `ARKBRAIN_MCP_COMMAND_ALLOWLIST` 的裸命令名；其余裸命令名一律拒绝（防篡改 MCP 配置拉起任意进程）。保存与加载、连接前三道校验。
- MCP 工具返回内容一律标记 `untrusted: true`；远端 `readOnlyHint`/`destructiveHint` 只作提示，不作授权凭证。

**② 子 Agent 逐次授权绑定（P2-4）**
- `delegate_to_agent` 在全局 `agent_delegation_allowed`（一次性用户意愿）之外，还要求**一次性授权票据**：`request_id + agent_id + 任务摘要 SHA-256 + dataScope + endpoint + 过期时间`（默认 TTL 5 分钟，上限 30 分钟）。
- 票据由可信 UI/runtime 调用 `issueDelegationGrant` 颁发（无模型可调用的工具入口）；executor 在执行边界 `consumeDelegationGrant` 核验并消费。缺失 / 过期 / 不匹配 / 重放一律拒绝；`grant_agent_delegation` 工具写入与 prompt 中伪造"用户已同意"均不能代替票据。
- HTTP Agent endpoint 走 `ARKBRAIN_AGENT_HTTP_ALLOWLIST`（或 `config.agents.httpEndpointAllowlist`）白名单；**空列表 = 拒绝全部 HTTP 委托**。
- 委托上下文最小化默认开启：只传任务 `prompt`，不拼接可选 `context`（`ARKBRAIN_AGENT_MINIMAL_CONTEXT=false` 或 `config.agents.minimalDelegationContext=false` 可关闭）。

**③ 边界（残余风险明示）**
- P2-5 只做明示：`execSandbox=false`（当前默认）时启动打一次 WARN、每次危险命令评估再打 WARN 列明被跳过防护项；**默认行为未改**（仍不拦截）。cwd 与危险命令启发式的控制面拆分、OS 级隔离仍属后续完整方案（D-008）。
- P2-4 票据存内存（进程内 Map），重启即失效——属预期（一次性）；跨进程/持久化授权不在本轮范围。
- UI/runtime 确认回调自动颍发票据的接线（security-confirm → issueDelegationGrant）属后续轮次；当前无票即拒是刻意的 fail-closed。
