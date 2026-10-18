# Phase 0 P1 修复报告（Claude · 2026-10-17）

- 工作流位置：P→B→R→**F**→V 的 Fix 阶段产物，供 Codex Verify 复核
- 范围：**只修 .ai/REVIEW-codex-20261017.md 的 P1-1 与 P1-2 两项**，P2/P3 未动，未做无关重构
- 基线：v2.0 §3 修复规格；决策边界见 .ai/DECISIONS.md D-008
- 环境：Linux（Node 18.20.8 / Electron 33 run-as-node v20.18.3）；better-sqlite3 按 Electron ABI(130) 编译，DB 相关测试须 `ELECTRON_RUN_AS_NODE=1 electron` 运行（仓库既有约定）

## 一、改动文件清单（git status 实测，共 5 个源文件 + 3 个 .ai 文档）

| 文件 | 类型 | 内容 |
|---|---|---|
| `src/capabilities/executor.js` | 修改 | P1-1 主修复；另含 1 行 P1-2 接线（execInstallTool 标记 source=third_party） |
| `src/capabilities/marketplace/index.js` | 修改 | P1-2 止血闸门（安装/加载/执行三入口） |
| `src/test-cli-injection-fix.js` | 新增 | P1-1 回归测试（48 断言） |
| `src/test-marketplace-allowlist.js` | 新增 | P1-2 回归测试（19 断言） |
| `README.md` | 修改 | 工具系统小节新增"安全边界（P1-2 止血）"，明确静态扫描不是沙箱 |
| `.ai/TODO.md` | 修改 | 勾掉两项 Phase 0 任务 |
| `.ai/DECISIONS.md` | 修改 | append D-008（止血与完整隔离边界） |
| `.ai/FIX-claude-20261017.md` | 新增 | 本报告 |

**未触碰**：shell.js、config.js、tool-factory.js、schemas、agents/、mcp/、既有测试文件、package.json。

## 二、P1-1 修复要点（executor.js）

1. **废除字符串拼接**：删除 `safePrompt 转义 + cmdArgs join + execCommand(shell)` 路径；改为 `spawn(executable, argv, { shell: false })`，`{prompt}` 占位符原样替换为 prompt 本身（独立 argv 元素，无引号包装、无转义）。
2. **受信任 executable 注册表**：裸命令名必须命中内置名单（claude/codex/hermes/ollama/wsl，与 `src/agents/detector.js` 探针一致）或部署环境变量 `ARKBRAIN_AGENT_CLI_ALLOWLIST` 扩展；带路径分隔符一律拒绝；解析为 PATH（含 detector 同款 Electron PATH 兜底目录）上真实存在的文件后才执行。运行时 `known_agents` 表即使被篡改也越不过该闸门。
3. **保留原有机制**：超时（到点进程树终止 + `timed_out` JSON）、AbortSignal（`context.signal` 经 `executeTool` 透传，取消返回 `aborted` JSON）、进程树终止（POSIX detached 进程组 `kill(-pid)`；Windows `taskkill /T /F`）、stdout/stderr 上限（512KB 环形 + 6000 字符首尾截断，与 shell.js 同款）、退出码透传、结果 JSON 字段形状与旧 exec_command 前台路径对齐（下游 isToolFailure / agentDocsHint / 审计推断零改动）、工具审计走既有 `executeTool → writeToolAuditLog`。
4. **POSIX 与 Windows 双路径**：差异仅在解析（PATH vs PATHEXT，.exe/.com 优先）与进程树终止；Windows 上仅找到 .cmd/.bat 垫片时 **fail-closed** 拒绝（Node ≥18.20 出于 BatBadBut 拒绝 shell:false 直启批处理；经 cmd.exe 转壳会重新引入 shell 解释，与修复目标相悖）。
5. **prompt 不再影响控制流**：不再按含 prompt 的命令串做 profile 分类/服务安全检查/快路径判断（旧行为让提示词内容可改变超时上限、触发后台提升或拦截，与"prompt 是数据"相悖）。
6. 测试钩子：`export const __cliAgentTestHooks = { resolveTrustedCliExecutable, buildCliAgentArgv }`（仅供回归测试）。

## 三、P1-2 修复要点（marketplace/index.js，止血）

1. **安装入口 fail-closed**：`installTool` 校验来源登记（source ∈ local/third_party，未知拒绝）；`source=third_party`（模型 `install_tool` 通道，executor.js 接线传入）必须列入 `ARKBRAIN_MARKETPLACE_ALLOWLIST`（逗号分隔工具名，环境变量）否则拒绝并 `console.warn` 留痕、不写盘、不进注册表。落盘 manifest 记录 `source` + `content_hash`（sha256 覆盖 name/description/parameters/permissions/code）。
2. **加载入口 fail-closed**：`loadInstalledTools` 逐文件校验——无来源登记拒绝；哈希缺失/不匹配（含装后篡改）拒绝；第三方未列入 allowlist 拒绝；均 `console.warn` 留痕后跳过。
3. **执行入口可撤销**：`executeInstalledTool` 对非受信工具每次执行前重查 allowlist，移出列表即刻失效。
4. **信任线**：受信 first-party 通道（`source=local`：仓内代码直调 installTool、tool-factory 审核流水线）按来源+哈希放行，既有 tool-factory 流程不破坏。
5. **注释与 README**：代码头部与 `CODE_DENY_RULES` 处均明示"正则扫描是 lint 前置检查，不是沙箱"；README 工具市场小节同步；完整隔离方案指向 REVIEW P1-2 与 D-008。本阶段无密码学签名——来源登记+哈希是登记与防篡改校验，不等价于签名（D-008 已声明）。

## 四、测试结果（真实运行，2026-10-17）

### 成功

| 测试 | 命令 | 结果 |
|---|---|---|
| 新增 P1-1 回归 | `ELECTRON_RUN_AS_NODE=1 electron src/test-cli-injection-fix.js` | **48/48 PASS**（exit 0） |
| 新增 P1-2 回归 | `node src/test-marketplace-allowlist.js` | **19/19 PASS**（exit 0） |
| 既有 tool-factory 主体 | `node src/test-tool-factory.js` | 39/43（见"失败"） |
| 既有 schema 去重 | `node src/test-tool-schema-dedup.js` | passed |
| 既有 run_command | `ELECTRON_RUN_AS_NODE=1 electron src/test-run-command.js` | passed |
| 既有文件编辑 | `ELECTRON_RUN_AS_NODE=1 electron src/test-filesystem-edit.js` | ok |
| 既有严格模式策略 | `ELECTRON_RUN_AS_NODE=1 electron src/test-strict-evaluation.js` | PASS |

P1-1 覆盖：`$()`、反引号、单双引号、换行、分号、PowerShell 变量插值/子表达式/反引号、`&&`/`|` 共 9 类载荷——断言 child 收到**原样单一 argv**、marker 文件全部未生成；另覆盖超时（5.0s 终止）、AbortSignal 取消（0.5s 返回）、未注册/带路径/空 executable 三类拒绝、exit_code=7 透传、600KB stdout 截断、审计留痕、argv 构建与解析器单元断言。
P1-2 覆盖：未列入 allowlist 的第三方安装被拒（不写盘）、无效 source 被拒、allowlist 内可装可执行且落盘带 source+hash、撤销 allowlist 执行被拒、allowlist 内落盘工具可加载、**未登记工具被拒载**（断言日志留痕）、**哈希不匹配被拒载**（错误哈希与内容替换两种，含受信来源）、受信 local 来源免 allowlist 可载（信任边界锚定）、静态扫描仍拦截 process 访问。

### 失败（1 项，预期内的策略冲突，未越界修改既有测试）

- `node src/test-tool-factory.js`：**39/43，exit 1**。4 个 FAIL 全部集中在最后一个 legacy 块：该块手工落盘两个**无来源登记、无哈希**的 permissions-less 工具文件，旧断言期望"不安全代码被拒的同时，安全代码仍可加载并执行"。P1-2 止血要求"无来源登记一律拒绝"（新回归测试同款场景断言被拒），旧期望被策略 supersede；且该块对 `executeInstalledTool(safeName)` 无 try/catch，加载被拒后抛错导致隔离子进程退出码非 0，连带 4 断言全红。**根因是策略生效，不是回归缺陷**；按最小改动纪律未改该测试文件，是否更新其 legacy 断言请 Codex Verify 裁定（建议后续把该块改为断言"无登记即拒载"）。

### 跳过

- 依赖图形环境/网络/浏览器且与本次改动无直接关系的 test-*（browser/web-read/llm/brain-ui 等）：未运行。
- Windows 动态复现：本机为 Linux；Windows 分支（PATHEXT 解析、.cmd/.bat fail-closed、taskkill 树终止）为代码路径实现与审查覆盖，未在 Windows 实机执行——请列入 Verify 观察项。

## 五、有意行为差异（请 Codex 重点复核）

1. delegate CLI **恒前台**执行、超时按调用方 `timeout`（5–300s 全额，与 http 分支一致）：移除了旧实现按 prompt 内容分类 profile 导致的"提示词触发后台提升 / 120s 封顶 / 服务安全拦截"。这是剥离"prompt 影响控制流"缺陷的有意结果。
2. 结果 JSON 的 `command` 字段现为**仅展示用**的引号拼串（绝不再被解释执行）；`command_profile` 恒为 `task`。
3. Windows 上仅有 .cmd/.bat 垫片的受信任 CLI 现在返回明确错误（fail-closed），需原生 .exe。
4. prompt 超长（>~128KB 单参数上限）会以 spawn 错误进入结果 JSON（旧路径在 shell 命令行长度上限处同样失败）。
5. 模型 `install_tool` 现默认被拒，除非工具名列入 `ARKBRAIN_MARKETPLACE_ALLOWLIST`；tool-factory 通道不受影响。

## 六、回滚方式（每处可独立回滚）

```bash
# 当前为未提交工作区改动——单文件丢弃即可独立回滚：
git checkout -- src/capabilities/executor.js          # 回滚 P1-1（含 1 行 P1-2 接线；旧 installTool 忽略多余 source 参数）
git checkout -- src/capabilities/marketplace/index.js # 回滚 P1-2（executor.js 留下的 source='third_party' 会被旧 installTool 静默忽略）
git checkout -- README.md .ai/TODO.md .ai/DECISIONS.md
rm -f src/test-cli-injection-fix.js src/test-marketplace-allowlist.js .ai/FIX-claude-20261017.md

# 若已提交：建议 P1-1 / P1-2 各一个 commit，git revert 对应 commit 即可独立回滚
```

依赖关系：executor.js 依赖 shell.js 既有导出 `getCommandFailureHint`（本来就导出，shell.js 零改动，单滚 executor 不破坏 shell）；marketplace 独立；两个新测试文件依赖对应修复，随源码一起增删。建议以 commit 为单位 revert（两 P1 各一个 commit 亦可，当前为未提交工作区改动）。

## 七、越界自查

- `git status`：仅上表 8 个文件；无 shell.js/config.js/tool-factory/schemas/agents/mcp/package.json 改动；无既有测试文件改动。
- 未实现完整进程隔离（按任务与 D-008 属后续版本）；未动 P2/P3 任何问题。

## 八、Verify 返工轮（2026-10-18 · Codex Verify FAIL 两项返工，未 commit）

Codex Verify 对第四节 P1 修复给出 FAIL，指出两处待修（其余通过）。本轮只修这两处 + 对应测试与修 1 的必要接线；未 commit（Verify 通过后统一提交）。

### 修 1：installTool 的 source 缺省不再默认可信 "local"

- **问题**：`normalizeToolSource` 把缺省/空 source 映射为受信 `'local'`，违反"未登记默认拒绝"——未显式登记来源的安装请求可绕过 allowlist 闸门。
- **改动（src/capabilities/marketplace/index.js）**：
  1. `normalizeToolSource`：缺省/`null`/空串/纯空白 → 返回 `null`（未登记）；未知非空值仍抛 `来源登记无效`（行为不变，用例②保持通过）。只有**显式传入**受信枚举（`TRUSTED_TOOL_SOURCES`，当前仅 `local`）才免验。
  2. `installTool` 闸门无需改动：`!TRUSTED_TOOL_SOURCES.has(null)` 恒为真 → 未登记来源一律走 `ARKBRAIN_MARKETPLACE_ALLOWLIST` 校验，不在列表即 `console.warn` 留痕 + throw，不写盘、不进注册表。边角一致性：即使因 allowlist 装入（落盘 `source: null`），加载入口仍按"无来源登记"拒载，全程 fail-closed。
  3. 文件头注释补第 3 条语义说明；受信枚举维持 `{local}`（如 `verified` 等新受信通道随签名体系 D-008 一并引入，本轮不预置）。
- **必要接线（修 1 生效的必然组成，同 P1 轮 executor.js `source='third_party'` 接线先例）**：
  - `src/capabilities/tool-factory.js`：action=install 的 `installTool` 调用显式补 `source: 'local'`——tool-factory 审核流水线是受信 first-party 通道，此举把第三节.4/第五节.5"tool-factory 通道不受影响"的合同从"靠缺省隐式成立"改为"显式登记"；不接线则所有审批通过的工具安装均被拒。
  - `src/test-tool-factory.js`：direct-perms 隔离脚本中 2 处**成功路径**直调补 `source: 'local'`（该块测试意图是权限语义而非来源缺省；不补则隔离子进程因未捕获拒绝崩溃，连带约 7 条断言全红）。3 处 expectReject 用例未动（lint 前置于来源闸门，行为不变）。
- **对应测试（src/test-marketplace-allowlist.js）**：新增用例 ②b——无 source 安装被拒（消息含 `ARKBRAIN_MARKETPLACE_ALLOWLIST`）、`console.warn` 留痕、不进注册表、不写盘，共 4 断言；文件头覆盖说明同步。

### 修 2：node_modules 软链移出索引

- `git rm --cached node_modules`：软链（绝对路径指向主仓）移出 git 索引，**本地软链保留**以便跑测试（已复验 rm --cached 后两测试照常运行）。
- `.gitignore`：原有 `node_modules/`（尾斜杠=仅目录）经实证**不覆盖软链接**——git 对软链按文件条目处理，这正是该软链能绕过忽略规则被误提交的原因；改为无斜杠 `node_modules`（目录/文件/软链全覆盖）并加注释说明。

### 测试结果（真实运行，ELECTRON_RUN_AS_NODE=1 electron，2026-10-18）

| 测试 | 返工前基线 | 返工后 | 结论 |
|---|---|---|---|
| `src/test-marketplace-allowlist.js` | 19/19 | **23/23 passed** | 全绿（19 基线 + ②b 新用例 4 断言） |
| `src/test-tool-factory.js` | 39/43（4 FAIL 全在 legacy 块，见第四节"失败"） | **39/43** | 4 个 FAIL 标签与基线逐一相同（isolated legacy load process exits cleanly + permissions-less ×3），**零新增失败** |

**关于验收口径"确认仍 43/43"**：本仓（f4a92c9）与主仓的 test-tool-factory 基线均为 **39/43**——4 个失败全部出自第四节已记录的 legacy 块（手工落盘无来源登记的 permissions-less 工具，旧断言期望"安全代码仍可加载执行"，已被 P1-2"无登记即拒载"策略 supersede，当时即提交 Codex 裁定）。本轮未动该块（不在"两处待修"清单内，且其结局与修 1 无关——加载路径语义未变）；若裁定将该块断言改为"无登记即拒载"（第四节已建议），改后即可达 43/43，可随时执行。

### 本轮改动清单（git status 实测，共 6 项，未 commit）

| 文件 | 类型 | 内容 |
|---|---|---|
| `src/capabilities/marketplace/index.js` | 修改 | 修 1 核心（normalizeToolSource + 注释） |
| `src/capabilities/tool-factory.js` | 修改 | 接线：installTool 显式 `source='local'`（1 处调用 + 注释） |
| `src/test-marketplace-allowlist.js` | 修改 | 新增用例 ②b（4 断言）+ 头注释 |
| `src/test-tool-factory.js` | 修改 | 接线：direct-perms 脚本 2 处成功安装补 `source='local'` |
| `.gitignore` | 修改 | `node_modules` 无斜杠规则 + 注释 |
| `node_modules` | 索引删除（D） | 越界软链移出索引，本地软链保留 |
