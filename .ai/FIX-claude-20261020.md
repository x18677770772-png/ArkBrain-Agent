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

---

## Review 返工轮（2026-10-20，响应 Codex Review FAIL：`.ai/REVIEW-gw-20261020.md`）

针对报告问题清单逐项返工（P→B→R→**F**→V 的 F；报告原文归档见 `.ai/REVIEW-gw-20261020.md`）。

### 报告条目 → 闭环方式

| 报告条目 | 修法 | 落点 |
|---|---|---|
| **P1** 429 不写 `llm_calls`，`rate_limited` 不可达 | 限流命中即写审计行：`status='rate_limited'`、prompt_sha256 照算（脱敏后出域文本哈希）、tokens/cost=0、desens_hits/duration_ms 记实际值；429 回包补 `X-Request-Id` 可对账；0001 的 CHECK 本已含 `rate_limited`（未改已应用文件），新增 0002 幂等防御性 ALTER（约束缺失才重建，已含跳过） | `app.py` 限流分支 + `migrations/0002_status_rate_limited.sql` + `test_rate_limit_writes_rate_limited_audit` |
| **P2** 占位符触发响应侧 PII 还原（restore 旁路） | 默认关闭：`ARK_GATEWAY_RESTORE=off`；开启时三重约束：①仅本次请求 `clean()` 实际生成的占位符；②响应出现次数 ≤ 请求出现次数，超出整体不还原；③每占位符单次有界替换最多还原一次。README 记录安全权衡；决策入 D-012 | `desensitize.py`（req_ph_counts + restore 守卫）、`app.py` 还原开关、3 个新用例（①默认不泄漏 ②on 正常还原 ③超次不还原） |
| **P2** mimo 错误体未转 OpenAI 结构 | `_normalize_upstream_error`：mimo（Anthropic `{"type":"error","error":{...}}`）→ `{"error":{"message","type","code"}}`；ark/OpenAI 形状原样透传、仅补缺省 `error.code`（HTTP 状态映射表）；4xx/5xx 与非 JSON 错误体同路径 | `app.py` 错误分支 + `test_mimo_error_converted_to_openai_shape`（429/500 双断言）+ ark 透传断言补进 `test_upstream_error_audited` |
| **P2** 迁移并发竞态 | `pg_advisory_lock($1::bigint)` 固定 key（`MIGRATION_LOCK_KEY`）包裹整个迁移，finally 必然 unlock；多实例并发启动串行化，防重复 DDL/账本主键冲突 | `migrate.py` |
| **P2** 单价接受负值/nan/inf | `config.get_price`：非负有限数校验，非法直接抛错（含非数字，不静默回退默认）；`validate_prices()` 在 app lifespan 启动时调用，fail-fast 拒绝带病启动 | `config.py`、`app.py` lifespan、`test_price_config_fail_fast` |
| **P3** `.env` 权限无部署要求 | README + `.env.example` 明确 `chmod 600 ark-gateway/.env` | `README.md`、`.env.example` |
| **P3** metrics 与业务共用 token | README 明示「任何持 token 调用方都能读指标、无独立 admin scope」，按 D-011 共享密钥契约暂接受（仅记录，不改代码） | `README.md` |
| **P3** `tenant_id`/`actor` 归属可伪造 | README 标注「需上游认证服务注入，网关不校验归属，不可作授权/计费依据」（仅记录，不改代码） | `README.md` |

### 改动清单

```
ark-gateway/app.py               # 429 审计分支 + _prepare_outbound/_write_llm_call 复用 +
                                 # _normalize_upstream_error 错误归一 + ARK_GATEWAY_RESTORE 开关 +
                                 # lifespan validate_prices fail-fast + 429 回包带 X-Request-Id
ark-gateway/desensitize.py       # req_ph_counts 计数 + restore 三重安全约束（D-012）
ark-gateway/config.py            # get_price/validate_prices/PRICE_KEYS（拒负值/nan/inf/非数字）
ark-gateway/migrate.py           # PG advisory lock 固定 key 包裹迁移（finally unlock）
ark-gateway/migrations/0002_status_rate_limited.sql  # 幂等防御性 ALTER（0001 未改动）
ark-gateway/test_gateway.py      # 新增 6 用例（见下）+ fixture 默认 delenv RESTORE + 2 处补强
ark-gateway/README.md            # RESTORE 配置行/chmod 600/共用 token/tenant 归属/还原权衡/测试命令
ark-gateway/.env.example         # ARK_GATEWAY_RESTORE=off + chmod 600 提示
.ai/DECISIONS.md                 # D-012 响应侧还原默认关闭（安全权衡）
.ai/REVIEW-gw-20261020.md        # Codex 报告归档（原件从 Review worktree 收入本 worktree）
```

### 测试真实结果（2026-10-20，env -i 干净环境 + arkbrain-pg:5433 真库 + MockTransport）

```
$ cd ark-gateway && env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q
24 passed in 3.28s
```

新增/补强用例全绿：
- `test_rate_limit_writes_rate_limited_audit` —— 429 落库断言（status/tokens/cost/sha/hits/duration + X-Request-Id）
- `test_upstream_placeholder_no_pii_leak_by_default` —— 默认 off：回显+伪造占位符均不还原，真实手机号不出现
- `test_restore_on_restores_legitimate_placeholders` —— on 时合法回显正常还原
- `test_restore_on_over_count_not_restored` —— 超次不还原 + mapping 外占位符原样保留
- `test_mimo_error_converted_to_openai_shape` —— mimo 429/500 双状态错误体转 OpenAI 形状
- `test_price_config_fail_fast` —— 负值/nan/inf/非数字全拒、合法值通过
- `test_upstream_error_audited` 补断言 —— ark 错误体透传 + 补 `error.code`

迁移验证：`gw_schema_migrations` 已记账 `0002_status_rate_limited.sql`；`llm_calls_status_check`
约束含 `rate_limited`；advisory lock 在测试进程多次启动/退出下无残留（finally unlock 路径被 lifespan 反复执行验证）。
