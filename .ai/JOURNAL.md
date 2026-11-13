
## 2026-10-17 开发纪要（自动）
- 当日提交: 1 个
- docs: .ai/ 共同大脑五文件 + Claude/Codex 角色与 P-B-R-F-V 工作流 (ARK AI OS V1 Phase 2)
- TODO 未完成: 10 项

## 2026-10-17 开发纪要（自动）
- 当日提交: 3 个
- docs: Codex 全仓审查报告 P1/P2/P3 (gpt-6-luna, 101万token)
- docs: v2.0 融合技术文档入库（供 worktree 审查）
- docs: .ai/ 共同大脑五文件 + Claude/Codex 角色与 P-B-R-F-V 工作流 (ARK AI OS V1 Phase 2)
- TODO 未完成: 10 项

## 2026-10-18 开发纪要（自动）
- 当日提交: 2 个
- fix(security): Verify返工轮 — installTool source缺省拒绝(23/23) + node_modules出索引/gitignore修正 + Codex断言更新合流(43/43) + FIX报告第八节
- fix(security): P1-1 executor.js spawn(argv,shell:false) + P1-2 marketplace allowlist 止血 (从会话日志回放恢复 19/19 ops; 测试 48/48+19/19+39/43)
- TODO 未完成: 8 项

## 2026-10-19 开发纪要（自动）
- 当日提交: 7 个
- docs: P2 终验报告 + FIX/TODO/DECISIONS 归档（Phase 0 收官）
- chore: 移除误入索引的嵌套 worktree gitlink（终验唯一FAIL项,属收割产物非加固代码）+ gitignore 补充
- fix(security): P2 返工轮二补全 — execSandbox WARN 持久化(logs/execsandbox-warn.log)+脱敏(规则名/长度/sha256前12,不记命令原文) [Hermes 补完 F2 中断项]
- fix(security): P2 返工轮二 — enforceAllowedTools语义反转+受信路径(TRUSTED_PATHS) + endpoint空值fail-closed+toolScope绑定 + execSandbox持久化脱敏日志 + connect失败退避 (测试46/46+38/38+48/48+23/23+43/43+mcp-client全绿; F2会话ECONNRESET中断,Hermes按D-009收割)
- fix(security): Phase0 P2 加固包 — MCP默认拒绝/生命周期/逐次授权绑定/execSandbox明示 (P2-1/3/4/5)
- docs: TODO 勾销 Phase 0 两项 + D-008/D-009 决策记录
- chore: 清理 patch 残留 .orig + gitignore 补充
- TODO 未完成: 6 项

## 2026-10-20 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-21 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-22 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-23 开发纪要（自动）
- 当日提交: 1 个
- docs: TODO — GW 网关 M1 收官勾销
- TODO 未完成: 9 项

## 2026-10-24 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-25 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-26 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-27 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-28 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-29 开发纪要（自动）
- 当日提交: 2 个
- docs: D-012
- fix(gateway): R2 P2 响应还原 — 超量还原有界替换(修复) + 字面量碰撞记录为RESTORE=off边界(已知)
- TODO 未完成: 9 项

## 2026-10-30 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-31 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-11-01 开发纪要（自动）
- 当日提交: 8 个
- docs: TODO 终勾 — GW M1 收官
- docs: GW M1 收官 — Codex 终验【收官】(6/6 PASS)，M1→R2→R3→终验四轮闭环
- docs: 终局 Verify 报告归档 — F-01/F-02/回归/文档 5/6 PASS，仅剩真实响应透传证据一项
- TODO 未完成: 7 项

## 2026-11-02 开发纪要（自动）
- 当日提交: 5 个
- restore: 恢复百川 M3-Plus 接入（医疗垂直基座，误清理前状态 c033e6e）— 三provider/34测试绿/真机e2e通过(search_count=1+grounding)
- docs: 历史规划文档剥离百川路由假设（用户指令：b.ai的都删除）
- chore: 清除 app.py 末处百川注释 + .env 备份不入库
- docs: 删除含百川的 VERIFY 验收报告 + JOURNAL 清理（GW 已回退双 provider，报告不再对应现状）
- docs: 清理 .ai/ 文档层百川残留（架构/路线/待办/历史报告）
- TODO 未完成: 6 项

## 2026-11-03 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-11-04 开发纪要（自动）
- 当日提交: 3 个
- fix: R-fix evidence F1-F5 — 0003版本索引修正/evidence_query统一入口(归一化PMID+DOI)/DESIGN可回放契约/测试隔离schema+精确异常断言(16+34绿)
- docs: evidence_documents Codex 挑战评审归档 — 打回(F1版本冲突/F2撤稿漏DOI/F3收敛承诺/F4论证/F5测试隔离)，Claude Fix 待派
- feat: Phase1-evidence 落地 — evidence_documents 证据层建表 + 设计文档 + 冒烟
- TODO 未完成: 6 项

## 2026-11-05 开发纪要（自动）
- 当日提交: 1 个
- feat(gateway): ark provider 切 coding plan — ARK_URL→/api/coding/v3, 默认模型→ark-code-latest, 新 key 注入; 34测试绿+真机e2e(脱敏/审计正常)
- TODO 未完成: 6 项

## 2026-11-06 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-11-07 开发纪要（自动）
- 当日提交: 1 个
- docs: Codex 复验归档 — F1/F2/F3/F5 PASS，F4 文档残留 P3 待修
- TODO 未完成: 6 项

## 2026-11-08 开发纪要（自动）
- 当日提交: 2 个
- feat(eval): 引用正确率评测器
- feat(evidence): 语料导入器 + 20 项测试 + F4 文档撤回
- TODO 未完成: 6 项

## 2026-11-09 开发纪要（自动）
- 当日提交: 1 个
- feat(eval): 真实回答→引用评测端到端流水线
- TODO 未完成: 7 项

## 2026-11-10 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-11 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-12 开发纪要（自动）
- 当日提交: 1 个
- docs: JOURNAL 补录 11-02~11-11 开发纪要（自动生成，纯追加53行无删除）
- TODO 未完成: 7 项

## 2026-11-13 开发纪要（自动）
- 当日提交: 5 个
- docs: FIX-cn-corpus 实测报告 + 万方APPCODE待办
- merge: 中文文献语料三层入库（Claude 交付，183条真中文可检索）
- feat(corpus): 中文文献摘要补全 + 三层分级入库（真中文183条已可检索）
- merge: 0004 answer_citations + 四指标契约（Codex 交付，14/14 隔离 schema 测试绿）
- feat(citations): 0004 answer_citations 迁移 + 四指标契约 + 14项迁移测试
- TODO 未完成: 8 项
