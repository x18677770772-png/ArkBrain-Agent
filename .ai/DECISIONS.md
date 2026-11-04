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

## D-011 GW 唯一出口执行细则（2026-10-20，ark-gateway M1 落地）

D-003「LLM 唯一出口」的可执行版本，ark-gateway/（FastAPI，127.0.0.1:3725，env -i + /usr/bin/python3）为唯一合法出口：

**① 接入契约**
- 业务方 `POST /v1/chat/completions`（OpenAI 兼容）+ `Authorization: Bearer $ARK_GATEWAY_TOKEN`（服务间共享密钥）+ body `provider`（`ark`|`mimo`）。上游 key（ARK_PLAN_KEY/MIMO_TOKEN）只活在 ark-gateway/.env 与网关内存，业务方永远接触不到；未配 ARK_GATEWAY_TOKEN 网关 fail-closed 全 401。
- M1 仅非流式、仅 system/user/assistant 角色；`stream=true`/tool 角色 → 400。灰度分流槽与 L3 provider（百川 M3-Plus 等）本轮只留 TODO 注释不实现。

**② 脱敏闸门铁律（裁决1/裁决8）**
- 顺序不可变：脱敏最迟在上游调用前执行（Adapter 前）。三模式：手机号 `1[3-9]\d{9}` / 18 位身份证+GB11643 校验位（校验不过不拦防误杀）/ 单姓+先生女士小姐（姓氏白名单，复姓与"老先生"等词组不拦）；同值同占位符（跨消息段一致）；响应侧按映射尽力还原。
- 开关 `ARK_GATEWAY_DESENS`（默认 on）只用于受控排查，生产默认不得关。

**③ 审计与计量**
- 每次调用（含上游报错）落 `llm_calls`（复用 arkbrain-pg）：**只存 sha256 哈希不存原文**（prompt_sha256=脱敏后出域文本）；status 枚举 ok/error/rate_limited；响应头 `X-Request-Id` 可对账。
- DDL 位置切分：`llm_calls` 属 GW 治理域，迁移放 `ark-gateway/migrations/`、记账表 `gw_schema_migrations`，与 ark-api 的 `migrations/`+`schema_migrations` 互不干扰（ADR-103 按服务切分，不是另立真源）。
- 成本按 provider 单价表估算（.env 可配）；`GET /admin/metrics` 今日调用/成本/各 provider 用量（同 token 鉴权）。

**④ 边界**
- 网关只管 LLM 调用面：不做业务编排/Agent 逻辑；患者/健康数据规则属 MEM/LAB 域。限流=单进程内存态固定窗（重启清零，非计费）。脱敏是正则闸门不是万能 DLP，健康数据变体漏检风险明示（后续命中采样人审队列）。
- 全体业务方（含 Hermes/ark-api/主仓 llm.js——Phase 3 才切）不许绕过网关直连供应商；发现绕过按违规处理。
- 环境处置记录：开发库曾有无主旧表 llm_calls（0 行、形状不符、仓内无出处），已改名 `llm_calls_legacy_unused_20261020` 保留现场，由 GW 迁移建正式表。

## D-012 响应侧还原默认关闭（2026-10-20，GW M1 Review 返工）

Codex Review（REVIEW-gw-20261020）判 FAIL 的 P2「上游输出可通过占位符触发响应侧 PII 还原」的裁决：

**① 风险定性**
- 脱敏占位符（`[PHONE_n]`/`[ID_n]`/`[NAME_n]`）及其→原文映射只活在单请求内，但上游模型可在响应中原样输出甚至**编造**与映射相同的占位符；旧实现 `restore()` 无条件替换，会把真实 PII 注入回给响应接收方——这是绕过出域脱敏边界的响应侧通道（映射虽限单请求，响应接收者仍可能是不应获得原文的一方）。

**② 决策**
- `ARK_GATEWAY_RESTORE` **默认 off**：响应侧不做占位符还原，占位符原文随响应回传。
- 显式 `on` 时，还原必须同时满足三重约束（`desensitize.restore` 实现）：
  1. 占位符必须是**本次请求 `clean()` 实际生成过的**（不在 mapping 内一律原样保留）；
  2. 占位符在响应中的出现次数 **≤ 请求侧出现次数**，超出则该占位符整体不还原；
  3. 每个占位符**最多还原一次**（单次有界 `str.replace`，不做递归/二次还原）。

**③ 权衡（代价明示）**
- 代价：默认 off 下，业务方拿到的响应可能残留 `[PHONE_1]` 等占位符——依赖还原的调用方需显式开启 `on`，并接受上述次数上限（超次不还原可能留下占位符）。
- 收益：上游（含 prompt injection 场景）无法诱导网关把未授权的真实 PII 写进响应；还原行为可审计、可按请求计量。
- 同轮闭环（对应 REVIEW-gw-20261020 问题清单）：429 限流落 `llm_calls`（status=rate_limited，P1）；mimo 错误体统一转 OpenAI `{"error":{message,type,code}}`（P2）；迁移加 PG advisory lock 固定 key（P2）；单价配置 nan/inf/负值启动 fail-fast（P2）；README 补 `.env chmod 600`、metrics 共用 token、tenant_id/actor 归属不校验（P3，仅记录）。

## D-012 GW 响应还原边界（2026-10-21）
ARK_GATEWAY_RESTORE 默认 off（安全默认）。on 时已知边界：原文字面量占位符可能与脱敏产生的占位符碰撞导致 restore 误还原。修复方案（随机后缀占位符）待后续版本实施。超量还原（有界替换）已修复。GW Review R2 中 4/5 项 PASS。

## D-013 百川 M3-Plus 接入（2026-10-31；R3 文档补录于 2026-11-01）

- **接入**：新增 `provider=baichuan`，默认模型 `Baichuan-M3-Plus`；通过 `https://api.baichuan-ai.com/v1/chat/completions` 走 OpenAI 协议直通，`BAICHUAN_API_KEY` 只在网关配置和内存中使用。与 ark/mimo 共用鉴权、限流、Adapter 前脱敏及 `llm_calls` 审计，不新增业务数据出口。此项取代 D-011 当时“百川仅预留”的实现状态，灰度分流仍未实现。
- **计价**：百川免费额度期间，`BAICHUAN_PRICE_IN/OUT` 默认均为 `0.0` 元／百万 token；价格仍经非负有限数启动校验。0 是当前网关估算配置，不证明供应商永久免费、免费余额或账单为零；额度／收费变化后由运维按实际单价调整。
- **响应**：百川成功响应保持 OpenAI 原 JSON，保留 `search_count` 及供应商实际返回的 grounding 等扩展字段；不生成、校验或背书循证内容。默认 restore=off；显式开启 restore 仍受 D-012 三重约束。
- **证据**：原实现提交 `9d15e27` 的百川接入基线为 25 项 mock 上游／真实开发 PG 测试；历史 `actor=e2e-baichuan-smoke` 的真实审计行只读导出到 `.ai/EVIDENCE-baichuan-e2e.md`。审计仅存哈希，不能据此恢复正文或证明 grounding/search_count 的具体值；证据边界须明示，不以 commit 标题替代响应记录。
- **边界**：本次不切换主仓 `src/llm.js`，不做自动选路、流式／tool／多模态扩展或生产部署。正则脱敏不是完整 DLP，`tenant_id/actor` 不校验归属、metrics 共用 token 等 D-011 既有边界继续生效。医疗相关 AI 输出必须带“需医学顾问审核”；诊断／处方逻辑只能由执业医师签发。

### D-012 的 R3 补充（2026-11-01）

R3 落实随机后缀占位符和单次有界还原：映射只接受本次 `clean()` 生成的完整占位符，禁止将旧字面量／不同编号规范化成已生成占位符；响应超请求次数时该占位符整体不还原，允许还原时也最多一次。此项取代 2026-10-21 条目中“随机后缀待实施”的状态；历史条目原文保留。随机后缀用于降低碰撞／猜测风险，不改变 restore 默认关闭，也不能阻止上游回显本次请求实际看到的合法占位符。

## D-014 证据层表结构：单表 + doc_type 判别（2026-11-03）

Phase 1 数据层第一张表 `evidence_documents`（迁移 `migrations/0002_evidence_documents.sql`）的结构裁决，完整论证见 `.ai/DESIGN-evidence-documents.md`：

- **共表**：单表 + `doc_type` 判别 + `payload jsonb` 兜底（不按 gene/drug/literature/guideline/dataset/clock 分表）。理由：评测链路跨类型反查需单一索引与统一 SQL；异构字段多而浅（Open Genes 34 键 / DrugAge 15 列 / Europe PMC 7 键），拉平会产生上百稀疏可空列；量级独大时可按 doc_type 做 LIST 分区，单表模型无需先拆后合。推翻条件已写入设计文档 §1.4。
- **唯一性按实测收窄**：`doi_pmid` 部分唯一索引仅限 `doc_type='literature'`（DrugAge 3423 行仅 664 个 PMID，PMID 33008901 独占 449 行，全表唯一必冲突）；`doc_key` 只作反查锚点不设唯一（Open Genes 2410 行仅 2406 symbol）；记录身份由 `(source_system, source_id, source_version)` 三元组唯一保证——加版本维是为让 `status='superseded'` 的新旧并存语义自洽。
- **CJK 二元切分自建**：PG 默认解析器不切中文，故自建 IMMUTABLE 函数 `evidence_cjk_bigrams` / `evidence_search_query`（索引侧与检索侧必须同用同函数，否则 tsquery 与 tsvector 不同构）。分词配置选 `simple` 而非 `english`——english 停用词含 not/no/without，会毁掉医学否定语义，且随词典版本漂移破坏评测基线可复现。
- **向量检索占位**：开发库 PG 16 官方镜像无 pgvector（实测 `CREATE EXTENSION vector` 不可用），`embedding` 先用 `real[]`，迁移 0003 改 `vector(N)` + hnsw（维度待嵌入模型定）。
- **本轮对恢复稿的唯一偏离**：`content_tsv` 生成表达式由 `evidence_cjk_bigrams(content_text)` 改为 `evidence_cjk_bigrams(title || ' ' || content_text)`——使行是否可检索不依赖导入层是否记得把 title 复制进 content_text（隐式契约 → 显式列）。代价是标题词在 tsvector 中可能重复一次，不影响命中与否。
- **已知缺口（明示不粉饰）**：pgvector 待 0003；`answer_citations` 表未建（引用正确率评测链路①断裂，须另立表不可硬塞 payload）；撤稿传播未落库（派生证据的「背书已塌」在 status 三态中无处安放，本轮用检索期谓词兜并须封装为唯一取候选入口）；撤稿通知自身标识未存；`cited_by` 为数组非关联表（无法记录逐字引用片段）；`source_system` CHECK 写死 5 个源；Open Genes 88% 最低置信级需分级压缩否则五档无区分度。
- **纪律**：本迁移只建表结构与检索基建，不导入全量语料；实测后 `evidence_documents` 为 0 行。

## D-015 证据层返工轮裁决（F1–F5，2026-11-04）

Codex 挑战评审（`.ai/REVIEW-evidence-documents.md`，结论：打回，F1–F5 必改）的返工裁决。
本条取代 D-014 中与本条冲突的部分（唯一性边界、撤稿传播口径、分级可回放口径）。

**① 文献实体/版本去重边界（F1）**
- 采用**两层边界**：文献**实体** = literature 行的规范主标识符 `doi_pmid_norm`；
  证据**版本** = `(source_system, source_id, source_version)` 三元组。
- 唯一性收窄为**部分唯一索引** `evidence_documents_doi_pmid_active_uidx`：
  同一文献实体同时**至多一条 active（当前）版本**；历史版本（superseded/retracted）
  自由共存且仍可按 id 定位。
- **不选** `(doi_pmid, source_version)` 复合唯一：`source_version` 是各源自由文本、跨源无可比序，
  且该键表达不了「同一实体同时只有一条 active」——v1/v2 可同时 active，「当前版本」失去定义。
- 跨通道合并：同一文献的元数据 JSONL 与 OA 全文 XML 两条都 active 会被拒 → 导入层须按
  `doi_pmid` 合并到一行。导入层契约：主标识符必须一致（优先 DOI，无则 PMID）。
- **不加**「同一来源记录至多一条 active」的全局唯一索引（G11）：`source_id` 语义未在真实语料上
  核验，若某源的 `source_id` 是「按文献」而非「按记录」，该索引会逼导入层把**独立证据**
  误标 superseded。版本收敛改为读取期检测（`version_resolution='ambiguous_multiple_current'`），
  **不丢数据**。

**② 撤稿传播与统一入口（F2）**
- 保留生命周期三态，**不升第四态**（Codex 裁定选项 A）。派生证据行**绝不**被写成
  `status='retracted'`（伪写会误导审计）——其失格只在**检索期排除**。
- 标识符统一归一化（剥 `pmid:`/`pubmed:`/`doi:` 前缀 + 小写）+ **别名集合** `alt_ids`：
  引用侧 `cited_by_norm` 与文献侧 `identifiers_norm` 求交才判传播。
  此前只拼 `'pmid:'||doi_pmid`，导致 `cited_by` 存 `'doi:'` 的引用**全部漏排**（Codex 已实测）。
- 传播两条口径：**①引用侧**（本行引用的文献实体被撤 → 本行失格）、
  **②实体侧**（本行所属文献实体存在被撤稿版本 → 本行失格；v1 撤稿后 v2 即使 active 也不可引用）。
  任一背书被撤即失格（保守口径）；**保守排除 ≠ 认定所有论断已被推翻**，两问分开裁决。
- 谓词落成**唯一可执行入口**：DB 函数 `evidence_eligible_candidates(doc_key, tenant_id, doc_types)`
  + Python 门面 `ark-api/evidence_query.py::eligible_evidence(doc_key, tenant_id=1)` /
  `retract_literature(ref)`。**禁止业务方裸写 `WHERE status='active'`**。
- 撤稿写入只作用于文献版本行（`doc_type='literature'` 且 `status='active'`）；
  新增 `retraction_notice_id` 列关闭原 G4（不能写 payload——payload 是冻结的分级输入快照）。

**③ 撤回的承诺（F3）**
- **撤回**「`doc_key` + (status='active', source_version 最新) 收敛到一行」：
  同 doc_key 可对应多条**独立**证据，取「最新」会把真正被引用的那条替换成另一条；
  `source_version` 跨源无可比序；历史引用行 superseded/retracted 后按 active 反查会消失或错绑。
- **替代口径**：版本收敛只以**生命周期状态**判定（不用 source_version 排序）；
  单行由 `answer_citations.evidence_id` **不可变绑定**获得（该表 0004 预留，本轮只定字段规格：
  `evidence_id` + `verbatim_span` + `citation_snapshot` + `resolve_status` 歧义显式标未解析/多候选）。
- **分级可回放契约** = **规则名@版本 + 输入快照**（选此一项，非「承诺不可变性」）：
  `grade_basis` 强制 `<rule_name>@v<version>`（DB CHECK）；
  输入快照 = `payload` + `checksum`（sha256 十六进制，DB CHECK）；
  四元组（payload/grade/grade_basis/checksum）写入后被触发器冻结，修订走「新版本行 + 旧行 superseded」。
  代价：payload 不可就地补写（故另设 `retraction_notice_id` 独立列）。

**④ 拆表触发条件改为可证伪（F4）**
- 原「某 doc_type 行数 > 全表 90%」**删除**（Codex：9/10 占比超 90% 也推不出成本失控，占比不是成本证据）。
- 改为「指标 + 阈值 + 测量方法」：绝对体量（行数 + p95 延迟 + `EXPLAIN (ANALYZE, BUFFERS)` 佐证）、
  查询延迟（代表性规模实测）、维护成本（VACUUM 时长 + 膨胀率）、
  权限隔离（先评估 RLS）、强约束不可表达（须给 CHECK 表达不了的具体反例）。
- **阈值本身是待标定的承诺**（语料未入库，无法实测），须入库后复核回填。
- 修正「按 doc_type LIST 分区 → 表名/列/索引/查询全部不变」：**删除该表述**。
  PG 分区表唯一约束必须含全部分区键（Codex 实测报错
  `unique constraint on partitioned table must include all partitioning columns`），
  故分区会稀释本表两个唯一索引的语义，是**有迁移代价**的选项。
- 更正三处不实表述：「6 个索引」→ 0002 实为 **8 个**（7 显式 + 1 主键），0003 后共 **12 个**；
  「6 passed」→ 如实（本轮 15 项，见下）；「其余逐字一致」→「其余**有效 SQL 逻辑**一致」。

**⑤ 测试隔离（F5）**
- 每次 run 独占 schema（`pytest_ev_<uuid4>`，连接 `search_path` 钉住），迁移与全部查询都在该
  schema 内，结束整体 DROP —— 与 `public` 及其它 run 完全隔离。
- 负向用例精确断言 `asyncpg.UniqueViolationError` / `CheckViolationError` /
  `exceptions.RaiseError` **及其约束名**，不再「抛了任意异常就算约束生效」。
- 补 F1/F2/F3 回归：版本并存、重复当前版本被拒、历史行按 id 可定位、
  PMID/DOI/别名三种传播、未受影响对照、撤稿写入范围、分级四元组冻结。

**⑥ 本轮未验证（不粉饰）**：撤稿传播的 GIN 反查性能**未**在代表性规模实测（G13）；
真实导入幂等**未**测（本轮无导入器、无 checksum UPSERT 链路，「同三元组重复插入被拒」
不等于「重复导入不产生新行」）；语料未入库，分级压缩阈值未标定（G10）。

**⑦ 升级方法（已记账库的实库升级）**：本轮新增迁移 `0003_evidence_version_fix.sql`
（**不改 0002** —— `schema_migrations` 已记账，runner 会跳过，改 0002 对已记账库无效）。
0003 可重复执行且能收敛到目标状态（含清理非本签名的同族函数重载、替换同名但规则不同的约束）。
