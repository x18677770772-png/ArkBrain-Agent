# 当前任务板（Hermes 每日更新，做完划掉）

## 立即（本周）
- [x] Phase 0：executor.js 命令注入修复 + 回归测试（Claude）— 2026-10-17 完成，见 .ai/FIX-claude-20261017.md
- [x] Phase 0：marketplace 进程隔离方案（落地前禁装不可信工具）（Claude）— 2026-10-17 完成止血版（allowlist+来源登记+哈希），完整隔离边界见 D-008
- [x] Phase 0：MCP allowlist/取消/生命周期测试补齐（Claude）— 2026-10-18 P2 加固包完成（P2-1/3/4/5），见 .ai/FIX-claude-20261018.md
- [x] Codex Verify：FAIL→返工→PASS（23/23+43/43+48/48，报告 .ai/VERIFY-codex-20261017.md）
- [ ] 恢复 2026-10-15 中断会话 01a14023（bai 余额中断，现可 codex resume 换 deepseek/gpt）

## 近期（两周）
- [ ] Claude 按 v2.0 文档 §5 接入百川 M3-Plus（GW Provider Adapter #1 设计稿，先不动手写码）
- [ ] .ai/TODO.md 纳入 ArkBrain Daily 巡检
- [ ] AgentMonitor 工作台试用反馈（Seven）

## 排队
- [ ] evidence_documents 表设计评审（Codex 参与挑战）
- [ ] 评测指标定义（引用正确率/红旗拦截率）初稿

## 完成存档
- [x] 2026-10-14 v2.0 融合文档（多 AI 专家评审）
- [x] 2026-10-15 Hermes 升级 v0.22.2
- [x] 2026-10-16 codex 官方 ChatGPT 登录；deepseek 官方通道修复（fast.config 模型名 deepseek-flash）
- [x] 2026-10-17 AgentMonitor 安装上线（systemd: agentmonitor, 127.0.0.1:3456）
