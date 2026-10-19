# ArkBrain 当前真实架构（2026-10-17 核对）

## 分层
- **L1 编排**：ArkBrain-Agent（Node/Electron，~20 万行）。主循环 `src/index.js`、LLM `src/llm.js`、工具 `src/capabilities/executor.js`、记忆 `src/memory/`、Scene 协议 `UI=f(scene)`、ACI 预判注入、tick 心跳。
- **L2 领域（Python 唯一单写者）**：`ark-api/`（FastAPI, 127.0.0.1:3724，经 3721 薄代理暴露 /slice/*）。检测录入→diff 签发→preference_pairs 落库（A5 纵切片已跑通）。Node 侧禁止业务写 PG，只建 DTO 层。
- **L3 治理**：GW 网关=`ark-gateway/`（FastAPI，127.0.0.1:3725，2026-10-20 M1 落地）=唯一 LLM 出口：脱敏三模式闸门（手机/身份证校验位/单姓称谓）→ 双 provider 路由（ark OpenAI 直通 + mimo Anthropic 协议双向转换）→ 审计 llm_calls（只存 sha256，独立迁移 ark-gateway/migrations/）→ 成本计量+metrics → 每 token 限流；L3 灰度槽/百川接入留 TODO（D-011）；PG=唯一业务真源（plans/preference_pairs/consents/lab_results/llm_calls/audit_log/signoffs…）；SQLite 仅门店缓存+离线 outbox。
- **双壳一脑**：Shell-A 门店 Electron（DSK 裁剪版）+ Shell-B 总部 Vue3（WEB），共享 design-tokens/kind 语义，不共享运行时。

## 12 模块 MVP 九件套
GW→TRJ→IAM→MEM→LAB→PLN→DSK→WEB→CMP；V1: OUT（随访结局）；V2: FRC（30 店多租户）、L3D（四闸门全绿才训模型，轨迹<5 万不 SFT）。

## 已跑通
A5 纵切片、ark-api migrations、睿美云 Bridge（mock）、火山语音 TTS/ASR（openspeech /api/v3/plan/*，seed-tts-2.0）、出厂长寿专家人格 `src/persona-default.js`。

## 已知安全问题（Phase 0 待修，见 v2.0 文档 §3）
- P1：executor.js CLI 子 Agent 参数拼接命令注入（须 spawn(argv, shell:false)）
- P1：marketplace 同进程执行不可信代码（须独立低权限进程；落地前禁装不可信工具）
- P2：MCP=本地执行权限边界 / 子 Agent 授权须绑 request_id / 文件沙箱≠OS 隔离
