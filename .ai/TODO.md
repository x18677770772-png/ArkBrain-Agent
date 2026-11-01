# 当前任务板（Hermes 每日更新，做完划掉）

## 立即（本周）
- [x] Phase 0：executor.js 命令注入修复 + 回归测试（Claude）— 2026-10-17 完成，见 .ai/FIX-claude-20261017.md
- [x] Phase 0：marketplace 进程隔离方案（落地前禁装不可信工具）（Claude）— 2026-10-17 完成止血版（allowlist+来源登记+哈希），完整隔离边界见 D-008
- [x] Phase 0：MCP allowlist/取消/生命周期测试补齐（Claude）— 2026-10-18 P2 加固包完成（P2-1/3/4/5），见 .ai/FIX-claude-20261018.md
- [x] Codex Verify：FAIL→返工→PASS（23/23+43/43+48/48，报告 .ai/VERIFY-codex-20261017.md）
- [ ] 恢复 2026-10-15 中断会话 01a14023（bai 余额中断，现可 codex resume 换 deepseek/gpt）

## 近期（两周）
- [x] Phase 1-2 GW M1：ark-gateway 统一网关落地（脱敏闸门/llm_calls 审计/双 provider 路由/成本计量/限流）— 2026-10-20 Build + Review 返工完成（24/24 测试绿），见 .ai/FIX-claude-20261020.md；待 Codex Verify
- [x] Codex Review ark-gateway M1 — 2026-10-20 完成（FAIL：P1×1 + P2×4 + P3×3，报告 .ai/REVIEW-gw-20261020.md；Claude 同日返工闭环，D-012）
- [x] Codex Verify GW M1 返工轮 — R3 于 2026-11-01 完成 F-01/F-02 修复及独立 Verify，网关全量 34/34 通过；见 .ai/VERIFY-gw-r3-20261101.md
- [x] 百川 M3-Plus GW Adapter 接入（9d15e27）及 R3 D-013 文档补齐 — 三 provider、0 估算计价、search_count/grounding mock 透传断言、4 条历史审计行；见 .ai/EVIDENCE-baichuan-e2e.md
- [ ] 百川历史 grounding/search_count 原始响应证据归档（llm_calls 只有哈希，R3 审计行导出不替代原始响应证明）
- [ ] Phase 3：主仓 src/llm.js base_url 切到网关（M1 明确不动 src/，切流前先核对 llm_calls 审计完整）
- [ ] .ai/TODO.md 纳入 ArkBrain Daily 巡检
- [ ] AgentMonitor 工作台试用反馈（Seven）

## 排队
- [ ] evidence_documents 表设计评审（Codex 参与挑战）
- [x] GW 网关全轮报告归档 — Review/R2/终验/final2 四份报告均在 .ai/（2026-11-01 收官）
- [ ] 评测指标定义（引用正确率/红旗拦截率）初稿

## 完成存档
- [x] 2026-10-14 v2.0 融合文档（多 AI 专家评审）
- [x] 2026-10-15 Hermes 升级 v0.22.2
- [x] 2026-10-16 codex 官方 ChatGPT 登录；deepseek 官方通道修复（fast.config 模型名 deepseek-flash）
- [x] 2026-10-17 AgentMonitor 安装上线（systemd: agentmonitor, 127.0.0.1:3456）
