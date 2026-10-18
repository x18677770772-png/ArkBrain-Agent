# ArkBrain-Agent P1-1 / P1-2 Verify 报告（Codex）

- 复核日期：2026-10-18
- 复核基线：`f4a92c9356f02a2c0f75768146deba19f1f37e0a`（`recover-p1-28c2fa32`）
- 复核依据：`.ai/ARCHITECTURE.md`、`.ai/DECISIONS.md`、`.ai/REVIEW-codex-20261017.md` P1-1/P1-2、`.ai/FIX-claude-20261017.md`
- 最终裁定：**FAIL**。P1-1 核心修复通过；P1-2主要止血闸门有效，但 install API 缺省来源会被提升为可信 `local`，且基线提交包含未报告的绝对路径 `node_modules` 符号链接。两项均需修正/裁定后才能通过完整 Verify。

## 1. P1-1 静态核对：PASS（Windows 未实机运行）

- `src/capabilities/executor.js:1394-1399` 将 `{prompt}` 原样替换为 argv 单项，没有 shell quoting 或拼接。
- `:1343-1358` 只接受内置 Agent CLI 名或 `ARKBRAIN_AGENT_CLI_ALLOWLIST` 扩展名，并拒绝空值、含路径分隔符及未登记 executable；`:1360-1391` 再从 PATH 查找文件。旧实现的字符串命令路径已由 `:1455-1460` 的 `spawn(executable, argv, { shell:false })` 替代。
- 生命周期及输出处理仍在：超时 `:1496-1513`、AbortSignal `:1478-1494`、进程树终止 `:1409-1428`、stdout/stderr 累积限制 `:1515-1527`、最终展示截断 `:1430-1437`、退出码和错误返回 `:1530-1562`；`executeTool` 的 `writeToolAuditLog` 调用仍在 `:431-442`。
- Windows 分支按 `.exe/.com` 解析并拒绝 `.cmd/.bat` 垫片（`:1366-1385`），进程树由 `taskkill.exe /T /F` 终止（`:1415-1420`），执行端没有转交 `cmd.exe` 或 PowerShell。主注入边界与 POSIX 一样不经 shell；本机为 Linux，Windows 行为仅静态审查，未实机执行。

### P1-1 独立攻击验证

先用独立临时 fixture 构造组合 prompt：`$(touch marker)`、反引号 `touch marker`、分号、换行、`$env:USERNAME`、`${env:PATH}`、`$(Get-Date)` 与 PowerShell 反引号转义。通过真实 `delegate_to_agent` 路径执行后，结果为 `ok=true`、子进程收到 1 个 argv、参数与 prompt 完全一致、marker 未创建。

随后执行指定回归命令：

```text
ELECTRON_RUN_AS_NODE=1 /root/work2/ArkBrain-Agent/node_modules/.bin/electron src/test-cli-injection-fix.js
结果：48/48 PASS，exit 0
```

覆盖 `$()`、反引号、引号、换行、分号、PowerShell 插值/子表达式、`&&`/管道；并通过超时、取消、未登记 executable、路径 executable、退出码、输出截断和审计断言。

## 2. P1-2 核对：主体止血通过，source 缺省存在偏差

- 默认关闭：`getMarketplaceAllowlist()` 读取空环境变量时返回空 Set（`src/capabilities/marketplace/index.js:34-40`）。显式 `source='third_party'` 的安装只有工具名在 allowlist 才能继续（`:283-291`）；executor 的模型 `install_tool` 路径显式标记 `third_party`（`src/capabilities/executor.js:487-491`）。
- 磁盘加载对缺失/无效 `source` 拒绝（marketplace `:391-393`），对缺失/不匹配 SHA-256 拒绝（`:395-404`），对未 allowlist 的第三方工具拒绝（`:406-408`）。执行前重新检查 allowlist，移除后失效（`:359-367`）。哈希涵盖 `name/description/parameters/permissions/code`（`:43-47`）。
- **偏差：** `normalizeToolSource()` 将 `undefined`、`null`、空字符串默认为 `local`（`:50-56`），所以 `installTool()` API 没有做到“调用者未登记来源则默认拒绝”。`tool-factory.js:306` 调用没有显式传 source，会被隐式登记为可信 `local`。模型 `install_tool` 目前显式走 `third_party`，但 API 默认值是 fail-open，和“来源必须显式登记”的 README / D-008 表述不一致。此项是 P1-2 fail-closed 语义缺口。
- `marketplace/index.js:17-20,84-86` 与 README 的安全边界段落（`:199-207`）均明确静态扫描只是 lint 前置检查、不是 sandbox，工具仍用 `new Function` 在主进程运行；D-008 也说明哈希不是签名、需后续进程隔离。关于同进程风险和静态扫描的描述如实。来源默认值的差异未在文档中披露。

命令：`node src/test-marketplace-allowlist.js`，结果 **19/19 PASS**，exit 0。测试证明第三方默认拒绝、允许项可安装/加载/执行、撤销生效、无来源及哈希篡改落盘文件拒载并留日志、受信 local 路径可加载。

## 3. legacy 断言裁定与处理：属过时断言，已更新 4 条

`src/test-tool-factory.js` 原 legacy 块手工落盘两个均无 `source`、无 `content_hash` 的文件，却期望安全文件可加载执行。新策略明确要求无来源登记的 manifest 拒载，因此旧期望已被策略取代，不是生产代码回归。第一次复跑确认 4 项失败集中在该块：子进程因尝试执行已拒载工具而异常退出，后续三个断言也无法取得结果。

按授权只改了该块 4 条断言（没有改测试其他逻辑或生产代码），现断言无来源危险/安全工具均拒载、且拒载后不能执行。复跑：

```text
ELECTRON_RUN_AS_NODE=1 /root/work2/ArkBrain-Agent/node_modules/.bin/electron src/test-tool-factory.js
结果：43/43 PASS，exit 0
```

## 4. 提交范围及文档核对

`git show --stat f4a92c9` 共 9 个路径。修复报告列出的 8 个路径（executor、marketplace、两个新测试、README、TODO、DECISIONS、FIX 报告）均与 P1 任务相关；额外出现：

```text
create mode 120000 node_modules -> /root/work2/ArkBrain-Agent/node_modules
```

该绝对路径软链接未列入修复报告，依赖宿主机路径、不可移植，属于越界变更。当前 Verify 工作树只额外改动获准的 `src/test-tool-factory.js` 四条断言，并新增本报告；没有修改业务代码，也没有提交。

README / D-008 对“止血≠隔离”、主进程执行、无来源磁盘 manifest 拒绝、allowlist 和哈希用途的描述整体属实；但 API 缺少 source 时默认为 `local` 与“来源需显式登记”存在上述不一致。`.ai/TODO.md` 将 P1 任务标完成可理解为止血完成，不代表完整隔离已完成；D-008 已限定这一边界。

## 5. 对照原审查建议

- P1-1：argv + `shell:false`、受信 executable 名单、prompt 不参与控制流、超时/取消/进程树/输出/退出码/审计均落实。偏差/残余：Windows 未实机验证；POSIX 仅发送 `SIGTERM`，没有 `SIGKILL` 兜底；PATH 条目未强制绝对路径或可信目录，绝对路径保证依赖启动环境 PATH。
- P1-2：已安装 manifest 默认拒绝无来源、缺 hash、hash 不匹配；第三方 allowlist 默认空，撤销会影响执行；静态扫描定位准确。偏差：`installTool()` 缺省 source 隐式成为可信 `local`，严格 fail-closed 要求未完全达到。哈希是完整性校验但不是签名；已允许工具仍在主进程同 runtime 执行，属已声明的后续隔离工作。

## 6. 遗留风险与最终裁定

1. **FAIL 原因一：** `installTool()` 缺来源默认授予 `local` 信任，和来源缺省拒绝的验收语义不符。
2. **FAIL 原因二：** `f4a92c9` 意外包含指向宿主绝对路径的 `node_modules` 软链接，超出修复清单且不可移植。
3. Windows 分支未做 Windows 实机验证；POSIX 进程树终止没有强制终止兜底。
4. P1-2 仍是止血，不是 sandbox：哈希无签名，第三方允许工具仍同进程执行。

因此尽管 P1-1 运行验证为 48/48、P1-2 专项为 19/19、更新 legacy 断言后 tool-factory 为 43/43，本次整体 Verify 仍判 **FAIL**，理由为 P1-2 source 缺省 fail-open 偏差及提交范围问题。
