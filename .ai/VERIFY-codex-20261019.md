# P2 加固包终验（Codex）— 2026-10-19

## 结论：FAIL

当前 HEAD 为 `096d82114147eb52dab708c95bb4f50700931266`。上轮列出的六个行为缺口在源码与指定测试中已闭环，指定六组测试均通过；但提交范围审计发现 `096d821` 额外跟踪 `.agent-worktrees/agent-e676991a` gitlink（指向 commit `5b61aeb`），这是 worktree 收割产物，不属于 P2 加固代码。故“两个提交无越界改动”的终验条件未满足。除此之外，P2-2/6/7/8/9 相关业务源码未被触碰。

注：本 worktree 内不存在上轮引用的 `.ai/VERIFY-codex-20261018.md`，本次按用户提供的八项清单复核。

## 逐项复核

1. **P2-1 缺口一：PASS。** `src/mcp/config.js` 将未显式设为 `false` 的 `enforceAllowedTools` 规范化为 `true`；`src/mcp/client-manager.js` 缺省强制逐工具 allowlist。独立探针构造不含 `enforceAllowedTools` 的标准配置 `{ command: process.execPath, allowedTools: [] }`，经 `normalizeStoredServer` 后 `enforceAllowedTools=true`，`isRemoteToolAllowed(..., "echo")=false`。`src/test-mcp-allowlist.js` 另有标准配置加载/零工具目录断言，46/46 通过。
2. **P2-1 缺口二：PASS。** `validateMcpStdioCommand` 对绝对路径要求命中 `ARKBRAIN_MCP_TRUSTED_PATHS` 或 `ARKBRAIN_MCP_COMMAND_ALLOWLIST` 中的绝对路径前缀；未登记路径拒绝，登记路径可用。测试覆盖空登记拒绝、受信前缀通过及 `..` 越界拒绝，见 `src/test-mcp-allowlist.js`，46/46 通过。
3. **P2-4 缺口一：PASS。** `issueDelegationGrant` 对空 endpoint 与缺失 `toolScope` 抛错；消费时票据端或执行端 endpoint 任一为空返回 `endpoint_missing`。测试覆盖两类空 endpoint 和签发缺字段，`src/test-agent-auth-binding.js` 38/38 通过。
4. **P2-4 缺口二：PASS。** 票据绑定 `toolScope`；执行请求工具须逐一属于该 scope，越界返回 `tool_scope_mismatch`，空 scope 禁止全部工具。测试覆盖通过、越界和空 scope，`src/test-agent-auth-binding.js` 38/38 通过。
5. **P2-5：PASS（源码核验）。** `src/capabilities/tool-policy.js` 使用 append 写入 `logs/execsandbox-warn.log`，记录规则命中、命令长度及 SHA-256 前 12 位，不拼接命令原文；stderr 的 `console.warn` 也只输出被跳过防护和规则命中描述，不含原命令。所列测试套件未调用该落盘分支，因此本次没有生成或读取实际日志文件；本项依据实现核验，持久化运行时证据未取得；写日志异常会被 catch 静默忽略，因此只能确认正常写入路径。
6. **P2-3 遗留：PASS。** connect catch 路径将失败连接恢复为可重试状态并调用 `scheduleReconnect`；退避为 1、2、4、8、16 秒，最多 5 次，shutdown、主动关闭、配置替换有守卫。`src/test-mcp-allowlist.js` 与 `src/test-mcp-client.js` 通过；另以 Electron mock 实测首次 connect 失败后约 1 秒重试，第二次成功（calls=2、status=connected）。
7. **全量指定测试：PASS。** 使用 `env ELECTRON_RUN_AS_NODE=1 /root/work2/ArkBrain-Agent/node_modules/.bin/electron <test>` 运行：
   - `src/test-mcp-allowlist.js`：46/46，exit 0
   - `src/test-agent-auth-binding.js`：38/38，exit 0
   - `src/test-cli-injection-fix.js`：48/48，exit 0
   - `src/test-marketplace-allowlist.js`：23/23，exit 0
   - `src/test-tool-factory.js`：43/43，exit 0
   - `src/test-mcp-client.js`：15 项检查全部 PASS，exit 0
   输出中的 `execSandbox=false` WARN 为预期安全提示，不影响测试结果。
8. **提交范围：FAIL（存在越界文件）。** `git diff --stat 9eb1aec..096d821` 显示 P2 相关改动限于 MCP/授权/execSandbox 和对应测试；P2-2/6/7/8/9 业务源码未改。但 `git show --stat 096d821` 还包含 `.agent-worktrees/agent-e676991a` 新增 gitlink，mode `160000`，指向 `5b61aeb741dc0ef712914ef33127e17f5b2a0663`。该 worktree 引用不是本轮加固所需文件，因此不能确认两个提交“无越界改动”。

## 验证命令

- 独立配置探针：以 Electron `--input-type=module -e` 导入 `normalizeStoredServer` 和 `isRemoteToolAllowed`，输出 `standardConfigHasEnforce=false`、`normalizedEnforce=true`、`emptyAllowlistRemoteEchoAllowed=false`、`emptyAllowlistDenied=true`。
- 范围检查：`git diff --stat 9eb1aec..096d821`、`git diff --name-only 9eb1aec..096d821`、`git ls-tree -rl 096d821 -- .agent-worktrees`。
- `git diff --check`：通过；测试与探针完成后工作区无源码/测试变更。
