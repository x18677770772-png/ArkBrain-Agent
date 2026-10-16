# 技术决策记录（append-only，勿改历史条目）

## D-001 数据真源（2026-10-14）
PostgreSQL 唯一业务真源；SQLite 仅门店缓存+离线 outbox。否决 ChatGPT"SQLite 起步"——SaaS 多租户迁移成本。

## D-002 领域单写者（2026-10-14）
Python ark-api 独占领域逻辑与 DDL；Node 只做 Agent Runtime/UI/DTO。口诀：Python 大脑，Node 身体。

## D-003 LLM 唯一出口（2026-10-14）
所有 LLM 调用过 GW 网关（脱敏→审计→Adapter 路由）。百川 M3-Plus 为默认循证路由（免费、HealthBench 第一）；患者原始数据禁出域。

## D-004 证据分级（2026-10-14）
改良 GRADE 五档 + 监管状态（A 监管批准…E 禁引用）；禁延寿宣称；红旗症状强制转急诊。

## D-005 训练纪律（承自蓝图）
轨迹 <5 万不 SFT；四闸门（数据/业务/资金/合规）代码级开关；先产轨迹不训模型。

## D-006 角色固定（2026-10-17）
Claude=主开发（MiMo/DeepSeek），Codex=审查官（官方 GPT），Hermes=调度（GLM 系）。不轮换、不交叉。工作流唯一：P→B→R→F→V。

## D-007 工具边界（2026-10-17）
多 Agent 框架只此一套（Hermes+Claude+Codex+AgentMonitor 面板）。不引入第四框架、不搞消息队列/向量库/Redis（V1）。AgentMonitor 绑 127.0.0.1，远程走 SSH 隧道。
