# FIX-claude-20261020 — GW M1 方舟统一网关交付（Build 阶段，待 Codex Review）

任务：Phase 1-2 第一个模块 ark-gateway/（P→B→R→F→V 的 **B**；R/F/V 由 Codex 承接）。
约束遵守：未改主仓 `src/` 任何文件；未动 ark-api；患者/健康数据规则不在本模块；灰度/L3 只留 TODO 注释。

## 交付清单

```
ark-gateway/
├── app.py                 # FastAPI 主服务：鉴权→限流→脱敏→路由→还原→审计；/v1/chat/completions + /admin/metrics + /healthz
├── config.py              # 手写 .env 解析（环境变量优先，无 python-dotenv，对齐 ark-api 风格）
├── db.py                  # asyncpg 池 + jsonb codec + llm_calls 写入 + 今日指标聚合
├── migrate.py             # 独立迁移 runner（记账表 gw_schema_migrations，与 ark-api 的 schema_migrations 互不干扰）
├── migrations/
│   └── 0001_llm_calls.sql # 审计表：request_id/provider/model/prompt_sha256/response_sha256/tokens/cost_estimate/duration_ms/actor/desens_hits/status/created_at（只存哈希）
├── desensitize.py         # 脱敏闸门：手机号 / 18位身份证+GB11643校验位 / 单姓+先生女士小姐（姓氏白名单）；同值同占位符；响应还原
├── providers.py           # ark OpenAI 直通 + mimo OpenAI↔Anthropic 双向转换（Anthropic 必填 max_tokens 缺省 4096）
├── ratelimit.py           # 每 token 每分钟固定窗（key=sha256 前16位，不存明文；默认 60，超限 429）
├── test_gateway.py        # 18 项测试（上游全 mock）
├── run.sh                 # env -i 干净环境 + /usr/bin/python3 + 127.0.0.1:3725
├── .env / .env.example    # .env 已被根 .gitignore 覆盖不进 git；.example 随仓
└── README.md              # 架构/配置项/接入方式/切换业务方/边界与残余风险
.ai/DECISIONS.md           # 追加 D-011（GW 唯一出口执行细则）
.ai/TODO.md                # GW M1 完成项 + Codex Review/Phase 3 切流任务
.ai/ARCHITECTURE.md        # L3 段落改「已落地」
```

## 测试真实结果（2026-10-20，arkbrain-pg:5433 真库 + httpx MockTransport mock 上游）

```
$ cd ark-gateway && python3 -m pytest test_gateway.py -v
test_phone_replaced_and_deduped PASSED          # 手机号：替换+同值同占位符+还原
test_phone_boundaries PASSED                    # 手机号边界：12位/10位/非1[3-9]不拦
test_id_checksum_and_replace PASSED             # 身份证：校验位真算法（合法拦/校验不过不拦）
test_name_title_patterns PASSED                 # 称谓：单姓拦；欧阳女士/老先生不拦；跨句同占位符
test_all_three_modes_combined PASSED            # 三模式叠加 + restore 往返
test_openai_to_anthropic_body_structure PASSED  # system 提升/消息过滤/采样参数映射
test_openai_to_anthropic_default_max_tokens PASSED
test_openai_to_anthropic_rejects_tool_role PASSED
test_anthropic_to_openai_response_shape PASSED  # 多 text 块拼接/finish_reason 映射/usage 换算
test_auth_required PASSED                       # 无 token / 错 token → 401
test_ark_passthrough_desens_audit PASSED        # ark：出域已脱敏 + 响应200 + 审计行哈希/token/成本/命中
test_mimo_protocol_conversion_e2e PASSED        # mimo：上游收 Anthropic 结构 + 回包 OpenAI 形状 + 占位符还原
test_rate_limit_429 PASSED                      # 限流第 3 次 429
test_desens_off_passthrough PASSED              # ARK_GATEWAY_DESENS=off 直通 + hits 全 0
test_reject_stream_and_unknown_provider PASSED  # stream=true / 未知 provider → 400
test_upstream_error_audited PASSED              # 上游 500 透传 + 审计 status=error
test_metrics_requires_auth_aggregates PASSED    # metrics 401 + 计数/成本/by_provider 断言
test_healthz_no_auth PASSED

18 passed in 2.06s
```

烟测（真启动 uvicorn 127.0.0.1:3725）：`/healthz` ok；`/admin/metrics` 无 token 401；
带 dev token 打 ark 分支 → 真实到达火山上游（占位 key 被上游拒，错误原样透传），审计行 status=error、duration_ms=3741 正常落库。

## 开发中处置（透明记录）

1. **无主旧表**：开发库已有 `llm_calls`（0 行、旧形状 prompt_hash/tokens_in…、仓内无出处 DDL、无迁移记账）。不删数据，改名 `llm_calls_legacy_unused_20261020` 保留现场，由 0001 迁移建正式表。
2. **asyncpg 0.31 无 Json 包装类**：desens_hits 走「dict + SQL `$n::jsonb` cast + 池级 jsonb codec」单次编码（曾双重编码，测试逮住后修复）。
3. **mimo 用例预期修正**：`王先生` 按规格本应被称谓模式拦为 `[NAME_1]`（初版测试预期写错，非实现问题）；mock 响应改为回显占位符，真正锻炼还原路径。

## 已知边界（README/DECISIONS 已明示，Review 时请一并挑战）

- 脱敏=正则闸门非万能 DLP；限流=单进程内存态；上游 4xx/5xx 原样透传；M1 非流式、无 tool 角色。
- 灰度分流槽/L3 provider/百川 M3-Plus 只留 TODO 注释（按本轮边界刻意不做）。
- prompt_sha256 取「脱敏后出域文本」（防 PII 字典撞库），非原始 prompt——语义已写入 D-011。
