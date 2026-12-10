# 方舟大脑 Chat Completions 协议支持实施报告

- 分支：`feat/llm-chat-completions`（基线 `081a76f`）
- 工作区：`/root/work2/ArkBrain-Upgrade`（未触碰生产树 `/root/work2/ArkBrain-Agent` 与 `/root/work2/ArkBrain-Agent-ui`，未装依赖、未修改 `package.json` 或 `.githooks`、未 `push`）

## 1. 改动文件与行数统计

### 新增文件
| 文件 | 行数 | 说明 |
| --- | ---: | --- |
| `src/llm-chat-completions.js` | 484 | Chat Completions 协议适配模块（`buildChatCompletionsRequest`、`toChatCompletionsMessages`、`createChatCompletionsAccumulator`、`chatCompletionsStreamError`、`isTransientError`、`isAuthenticationError`、`normalizeApiFormat`） |
| `src/test-llm-chat-completions.js` | 502 | 基于本地 `node:http` SSE mock server 的单元测试与端到端闭环测试（6 个用例） |
| `src/test-llm-default-regression.js` | 147 | 默认 `responses` 路径回归对比脚本（对比基线 `081a76f`） |
| `docs/llm-chat-completions-report.md` | — | 本报告 |

### 修改文件（`git diff --stat`）
| 文件 | 变更 | 说明 |
| --- | --- | --- |
| `src/llm.js` | +276 / -2 | 增加 `buildLLMRequestParams` 分支、`streamOnceChatCompletions`、在 `streamOnce` 入口按 `config.apiFormat === 'chat-completions'` 分流、补充瞬时错误判定；**原 Responses `streamOnce` 函数体一行未改** |
| `src/config.js` | +138 / -65（`145` 行变更） | `config.apiFormat`（默认 `responses`，兼容缺失该字段的旧配置）、`buildPingParams`/`probeProvider`/`detectProvider` 支持协议选择、`prepareActivation`/`commitPreparedActivation`/`activate`/`switchModel`/`switchProviderConfig`/`saveLLMSettings`/`setApiFormat` 持久化与返回 `apiFormat` |
| `src/api/routes/settings.js` | +26 / -4（`30` 行变更） | `POST /settings/model` 支持 `apiFormat`、新增 `POST /settings/api-format`、`GET /settings` 返回 `llm.apiFormat` 与各 provider `apiFormat` |
| `src/api/routes/activation.js` | +5 / -4（`9` 行变更） | `/activate/prepare` 与 `/activate` 透传并返回 `apiFormat` |
| `src/ui/brain-ui/app-shell.js` | +7 / -0 | 设置弹窗增加「接口格式」下拉（Responses / Chat Completions） |
| `src/ui/brain-ui/settings.js` | +13 / -1（`14` 行变更） | 绑定 `#settings-api-format-select` 的回显与自动保存 |
| `activation.html` | +16 / -3（`19` 行变更） | 自定义端点折叠区增加「接口格式」下拉并在激活请求中透传 `apiFormat` |

- **UI 改动状态**：**已实施**，共 +36 / -4 行（总变更 40 行，远低于 150 行上限，未破坏现有设置与激活页布局）。

## 2. 四条验收实测结果

### 验收 1：`src/test-llm-chat-completions.js`（本地 `node:http` SSE mock，6/6 PASS）
命令：`node src/test-llm-chat-completions.js`（exit code `0`）
- **Case 1（纯文本多段 delta 流）**：PASS — 3 段 `choices[0].delta.content` + `finish_reason: 'stop'` + 尾部 `usage`（total 15 tokens）完整拼接为 `Hello, ArkBrain!`，确认请求打到 `/v1/chat/completions`。
- **Case 2（并发 `tool_calls` 分片拼装）**：PASS — `index: 0` 与 `index: 1` 交错分片合并 `id` / `name` / `arguments` 为 `call_a:read_file({"path":"a.txt"})` 与 `call_b:list_dir({"dir":"."})`，`tool_preparing` 触发 2 次。
- **Case 3（`finish_reason: 'tool_calls'` 工具结果回放）**：PASS — `toChatCompletionsMessages` 单元测试及完整 2 轮 `callLLM` 本地 SSE 闭环实测通过，第 2 轮请求体包含 `assistant.tool_calls` 与 `{ role: 'tool', tool_call_id: 'call_loop_1', content: '{"ok":true,"content":"ok"}' }`，最终回复 `The note says ok.`。
- **Case 4（中途 error 事件与错误分类）**：PASS — 流内返回 `error` 事件时抛出 `code='upstream_overloaded'` 的可判定错误；`isTransientError`（5xx / 408 / `ECHATCOMPLETIONSSTREAM`）与 `isAuthenticationError`（401）语义与现有实现一致。
- **Case 5（abort 及时退出）**：PASS — 服务端延迟 5000ms 发送下一分片，收到首片后触发 `AbortController.abort()`，在 **5ms** 内退出并返回 `{ aborted: true, content: 'First' }`。
- **Case 6（配置与 API 路由读写 `apiFormat`）**：PASS — `GET /activation-status`、`POST /settings/api-format`（合法切换 200 / 非法格式 400）、`POST /settings/model`、`activate()` 及缺失 `apiFormat` 的旧配置文件回退 `responses` 均通过。

### 验收 2：语法与 import 图加载
命令：`node --check` 与 `node -e "import('./src/llm-chat-completions.js').then(...)"`（全部 exit code `0`）
- `node --check` 全部 9 个新建/修改 `.js` 文件通过：`src/llm-chat-completions.js`、`src/llm.js`、`src/config.js`、`src/api/routes/settings.js`、`src/api/routes/activation.js`、`src/ui/brain-ui/app-shell.js`、`src/ui/brain-ui/settings.js`、`src/test-llm-chat-completions.js`、`src/test-llm-default-regression.js`。
- `node -e "import('./src/llm-chat-completions.js').then(() => console.log('IMPORT OK: ./src/llm-chat-completions.js'))"` 输出 `IMPORT OK: ./src/llm-chat-completions.js`。

### 验收 3：现有相关测试回归
| 测试文件 | 结果 | 实测输出摘要 |
| --- | --- | --- |
| `src/test-llm-responses.js` | PASS (0) | `PASS Responses API request, typed stream, tool Items, usage, and terminal states` |
| `src/test-llm-responses-loop.js` | PASS (0) | `PASS Responses API agent loop replays native Items and call_id-linked tool output` |
| `src/test-llm-incomplete-retry.js` | PASS (0) | `PASS isTransientError ERESPONSEINCOMPLETE retry semantics` |
| `src/test-config-upgrade.js` | PASS (0) | `All config upgrade tests passed.`（含场景 A–J） |
| `src/test-activation-intro-gate.js` | PASS (0) | `activation intro gate and sound cue tests passed` |
| `src/test-api-slice.js` | PASS (0) | exit code 0 |
| `src/test-key-auto-config.js` | PASS (0) | exit code 0 |
| `src/test-runtime-messages.js` | PASS (0) | `All runtime message checks complete.` |
| `src/test-reply-sanitizer.js` | PASS (0) | `test-reply-sanitizer passed` |
| `src/test-tool-protocol.js` | PASS (0) | `test-tool-protocol passed` |
| `src/test-write-file-preview.js` | PASS (0) | `test-write-file-preview passed` |
| `src/test-api-origins.js` | 环境阻塞 FAIL (1) | 非代码回归：`better_sqlite3.node` 为 Electron ABI 130，当前 CLI `node v22.22.0`（ABI 127）加载报 `ERR_DLOPEN_FAILED` |
| `src/test-api-message-utf8.js` | 环境阻塞 FAIL (1) | 同上：`better_sqlite3.node` ABI 130 vs Node 22 ABI 127 导致 `/message` 返回 `ERR_DLOPEN_FAILED` |

### 验收 4：默认路径回归（对比 `081a76f` main 版本）
命令：`node src/test-llm-default-regression.js`（exit code `0`）
- 覆盖 6 组场景（DeepSeek `thinking=true/false`、OpenAI `gpt-5` `thinking=true/false` 含 `reasoning.encrypted_content`、智谱温度钳位 `1.5 -> 1`、Moonshot `kimi-k2.6` 采样参数省略、含 `reasoning`/`function_call`/`function_call_output` 的多轮输入），`buildLLMRequestParams` 输出与 `081a76f` 版本 **6/6 逐字节完全一致**（`deepStrictEqual` 与 `JSON.stringify` 全等）。

### 禁用词检查
- 对全部新增/修改文件（含本报告）执行不区分大小写扫描，命中数 `0`。

## 3. 回滚方法
删除本特性分支即可完整回滚：`git checkout <target-branch> && git branch -D feat/llm-chat-completions`
