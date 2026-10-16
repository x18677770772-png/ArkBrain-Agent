# ArkBrain 项目说明书（三 AI 共同认知 · 2026-10-17）

## 一句话
ArkBrain = 长寿医学垂直系统的 Agent 入口（数字员工身体），二开自 MIT 桌面 Agent（20 万行 JS/Electron），不是大模型本身。

## 三角色（永久固定，勿轮换）
- **Claude = CTO + 主程**：理解架构、规划、拆任务、写代码、重构、修 Bug、写文档。模型：MiMo v2.6-flash（默认）/ DeepSeek V4.1-flash（`--settings /tmp/ark-plan-settings.json` 走 ark Agent Plan）。
- **Codex = Principal Engineer（审查官）**：Code Review、找 Bug、测试、安全检查、边界条件、性能、架构挑战、最终 Verify。模型：官方 ChatGPT 登录（gpt-6.1-sol / gpt-6-luna / gpt-6-astra）；省钱档 deepseek-flash。
- **Hermes = COO**：接收 Seven 指令、任务分类、调度 Claude/Codex、cron、服务器巡检、飞书汇报。

## 唯一开发工作流（所有 ArkBrain 开发必须遵守）
需求 → Claude Plan → Claude Build → Codex Review → 有问题？→(YES: Claude Fix → Codex Verify 循环) / (NO) → Tests → Commit → Hermes 向 Seven 汇报。
简称 **P→B→R→F→V**。不要发明新模式。

## 文档真源
- 技术文档与迭代规划：`方舟大脑技术文档与迭代规划-v2.0.md`（融合版，含 Phase 0 安全修复规格）
- 架构蓝图 v1.0：`.claude/plans/方舟大脑二开架构蓝图-v1.0.md`（12 模块定义/DAG/四闸门）
- 仓库事实与环境约束：`CLAUDE.md`

## 关键人
Seven（肖觉慧）= 最终决策人。涉红线操作（生产部署/删库/防火墙/批量删除/密钥/服务器核心配置）必须经 Hermes 飞书请示，回复"执行"才动。
