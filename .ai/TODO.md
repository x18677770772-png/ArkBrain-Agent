# 当前任务板（Hermes 每日更新，做完划掉）


## 立即（本周）
- [ ] **【待你操作·有截止】万方开放平台 APPCODE 申请** — 用户 2026-11-13 指定加入待办
  - 地址：https://apps.wanfangdata.com.cn/open 注册 → 申请 APPCODE（个人可申请，审批 1–3 工作日）
  - 用途：这是解决「中文医疗语料只有 183 条真中文」瓶颈的唯一规模化路径
  - 现状：Europe PMC 对中国期刊只给英文翻译摘要（实测 5000 条中真中文仅 183 条 = 3.7%）
  - 到手后：环境变量 WANFANG_APPCODE，接入 ark-api/enrich_abstracts.py 补中文摘要
  - 需实名 + 可能需说明用途（学术/科研用途更易过）
  - **提醒节奏**：11-16 首次提醒（给 3 个工作日审批窗口），未办则每 3 天提醒一次
- [x] Phase 0：executor.js 命令注入修复 + 回归测试（Claude）— 2026-10-17 完成，见 .ai/FIX-claude-20261017.md
- [x] Phase 0：marketplace 进程隔离方案（落地前禁装不可信工具）（Claude）— 2026-10-17 完成止血版（allowlist+来源登记+哈希），完整隔离边界见 D-008
- [x] Phase 0：MCP allowlist/取消/生命周期测试补齐（Claude）— 2026-10-18 P2 加固包完成（P2-1/3/4/5），见 .ai/FIX-claude-20261018.md
- [x] Codex Verify：FAIL→返工→PASS（23/23+43/43+48/48，报告 .ai/VERIFY-codex-20261017.md）
- [ ] 恢复 2026-10-15 中断会话 01a14023（bai 余额中断，现可 codex resume 换 deepseek/gpt）

## 近期（两周）
- [x] Phase 1-2 GW M1：ark-gateway 统一网关落地（脱敏闸门/llm_calls 审计/双 provider 路由/成本计量/限流）— 2026-10-20 Build + Review 返工完成（24/24 测试绿），见 .ai/FIX-claude-20261020.md；待 Codex Verify
- [x] Codex Review ark-gateway M1 — 2026-10-20 完成（FAIL：P1×1 + P2×4 + P3×3，报告 .ai/REVIEW-gw-20261020.md；Claude 同日返工闭环，D-012）
- [x] Codex Verify GW M1 返工轮 — R3 于 2026-11-01 完成 F-01/F-02 修复及独立 Verify，网关全量 34/34 通过；见 .ai/VERIFY-gw-r3-20261101.md
- [ ] Phase 3：主仓 src/llm.js base_url 切到网关（M1 明确不动 src/，切流前先核对 llm_calls 审计完整）
- [ ] .ai/TODO.md 纳入 ArkBrain Daily 巡检
- [ ] AgentMonitor 工作台试用反馈（Seven）

## 排队
- [ ] evidence_documents 表设计评审（Codex 参与挑战）— **R-fix 返工轮已完成（2026-11-04），待 Codex Verify**
  - Codex 挑战评审结论=打回（F1–F5），报告 .ai/REVIEW-evidence-documents.md
  - 返工已落地：迁移 `migrations/0003_evidence_version_fix.sql`（F1 版本唯一性 + F2 撤稿传播/统一入口 + F3 分级可回放）
  - 唯一入口 `ark-api/evidence_query.py`（`eligible_evidence` / `retract_literature`）
  - 测试隔离改造：每 run 独占 schema（`pytest_ev_<uuid4>`），15 项绿（原 5 项）
  - DESIGN 修订：撤回「收敛到一行」承诺（F3）、补可回放契约与 answer_citations 字段规格、
    拆表触发条件改可证伪、索引数与「逐字一致」表述更正（F4）
  - 裁决记录见 .ai/DECISIONS.md D-015
  - 未验证项（不粉饰）：撤稿传播 GIN 反查性能未在代表性规模实测（G13）；真实导入幂等未测（无导入器）；
    分级压缩阈值未标定（G10）；answer_citations 表待 0004（G2）
- [x] GW 网关全轮报告归档 — Review/R2/终验/final2 四份报告均在 .ai/（2026-11-01 收官）
- [x] **语料全量导入 2026-11-08**：6,064 行入库 （drug_evidence 3416 / gene 2410 / clock 233 / literature 5）；分级 strongest 59 / high 95 / moderate 2429 / low 1491 / weakest 1997；幂等复验新增 0
- [x] **引用正确率评测器 2026-11-08**：`ark-api/evaluate_citations.py` 五项指标 + 34 项测试；样例实测 hit_rate 57.14% / valid_rate 100%
- [ ] 评测链路③：接真实 LLM（`eval_e2e.py` 真实回答→grounding→评测器）— Codex 运行中
- [ ] 评测指标定义（引用正确率/红旗拦截率）初稿

## 完成存档
- [x] 2026-10-14 v2.0 融合文档（多 AI 专家评审）
- [x] 2026-10-15 Hermes 升级 v0.22.2
- [x] 2026-10-16 codex 官方 ChatGPT 登录；deepseek 官方通道修复（fast.config 模型名 deepseek-flash）
- [x] 2026-10-17 AgentMonitor 安装上线（systemd: agentmonitor, 127.0.0.1:3456）
