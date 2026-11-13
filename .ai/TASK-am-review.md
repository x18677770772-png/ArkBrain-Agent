# Codex 审核任务书 — AgentMonitor Codex-review 加固

## 审核对象
分支 feat/codex-review-hardening（Claude 提交的三项改造）

## 审核方式（本次本身就是改造 1 的首次实战）
优先用官方 review：cd /opt/AgentMonitor && codex review --base main
若不可用，退回：git diff main...feat/codex-review-hardening 逐项走读

## 必须核验
1. 【改造1】buildCodexCommand 的 reviewMode 分支：确实拼成 `review --base X -- <prompt>`；review 模式**没有**带 --dangerously-bypass-approvals-and-sandbox / --sandbox / --full-auto；原 exec 分支未被破坏
2. 【改造2】判定 fail-closed：`|| 'pass'` 已移除；解析失败必须等价 FAIL 并留原因。构造一个"模型输出非 JSON"的场景验证不会放行
3. 【改造2】结构化协议：verdict/severity/findings(file+line+evidence+fix)/blocking 全字段落地；类型定义同步
4. 【改造2】revision prompt 是否逐条带 findings（file:line+fix），而非一句 feedback
5. 【改造3】P0_BLOCK → 不自动返工、走人工介入路径（notifyHumanNeeded 或 human:needed 事件真实接通）
6. 【改造3】maxRevisions 默认 2、baseCommit/headCommit 记录
7. 构建与测试：cd server && npx tsc --noEmit && npm test 全绿
8. 无新增依赖（package.json dependencies 未变）

## 输出
.ai/REVIEW-codex-review-hardening.md：每项 PASS/FAIL + 证据（命令+输出片段）；结论=可合并 或 继续返工
