# ark-gateway — 方舟统一网关（M1）

全系统**唯一 LLM 出口**（D-003 / D-011）。业务代码禁止直连任何模型供应商；所有调用
过本网关：**鉴权 → 限流 → 脱敏闸门 → provider 路由（协议转换）→ 上游 → 响应还原（默认关，D-012）→ llm_calls 审计（含 429）**。

- 独立轻服务（FastAPI + httpx + asyncpg），不进 Electron、不动 ark-api、不动主仓 `src/`
- 仅监听 `127.0.0.1:3725`（远程访问走 SSH 隧道，对齐 D-007）
- 复用 arkbrain-pg（与 ark-api 同一 PG 实例/库），迁移独立：`ark-gateway/migrations/` + `gw_schema_migrations` 记账

## 架构

```
业务方(ark-api / Hermes / ArkBrain-Agent / …)
   │  POST /v1/chat/completions   Authorization: Bearer $ARK_GATEWAY_TOKEN
   ▼
┌──────────────────────── ark-gateway (127.0.0.1:3725) ────────────────────────┐
│ 1 鉴权（共享服务密钥，fail-closed）                                           │
│ 2 限流（每 token 每分钟 N 次，超限 429）                                       │
│ 3 脱敏闸门（手机号/身份证校验位/单姓+称谓 → 带随机后缀的 PHONE/ID/NAME 占位符）        │
│ 4 provider 路由                                                              │
│    · ark  → OpenAI 直通  https://ark.cn-beijing.volces.com/api/plan/v3/…      │
│    · mimo → OpenAI→Anthropic 转换 https://token-plan-cn.xiaomimimo.com/…      │
│    · baichuan → OpenAI 直通 https://api.baichuan-ai.com/v1/chat/completions │
│ 5 响应还原（ARK_GATEWAY_RESTORE 默认 off；on 时按次数上限还原，D-012）          │
│    + OpenAI 形状归一化（mimo 错误体也统一转 OpenAI {"error":{...}}）            │
│ 6 审计落库 llm_calls（ok/error/rate_limited 全量含 429；只存 sha256 不存原文）  │
└──────────────────────────────────────────────────────────────────────────────┘
        │ 上游 key（ARK_PLAN_KEY / MIMO_TOKEN / BAICHUAN_API_KEY）只活在 .env 与内存
        ▼
   PostgreSQL arkbrain.llm_calls（全量审计，只增）
```

## 配置项（`ark-gateway/.env`，复制 `.env.example`；已被根 `.gitignore` 覆盖不进 git）

| 键 | 说明 | 默认 |
|---|---|---|
| `DATABASE_URL` | arkbrain-pg 连接串 | （必填） |
| `ARK_GATEWAY_TOKEN` | 业务方→网关共享密钥；未配置=全部 401（fail-closed） | （必填） |
| `ARK_PLAN_KEY` | 火山方舟 Agent Plan 上游 key | （必填，接 ark 时） |
| `MIMO_TOKEN` | 小米 token plan 上游 key | （必填，接 mimo 时） |
| `BAICHUAN_API_KEY` | 百川上游 key | （必填，接 baichuan 时） |
| `ARK_GATEWAY_DESENS` | 脱敏闸门 `on`/`off` | `on` |
| `ARK_GATEWAY_RESTORE` | 响应侧占位符还原 `on`/`off`；**默认 off（安全权衡，见 D-012/边界）** | `off` |
| `ARK_GATEWAY_RATE_LIMIT_PER_MIN` | 每 token 每分钟次数，`<=0` 不限流 | `60` |
| `ARK_PRICE_IN` / `ARK_PRICE_OUT` | ark 单价（元/百万 token）；启动校验拒绝负值/nan/inf（fail-fast） | `4.0` / `16.0` |
| `MIMO_PRICE_IN` / `MIMO_PRICE_OUT` | mimo 单价（元/百万 token）；同上 fail-fast | `4.0` / `16.0` |
| `BAICHUAN_PRICE_IN` / `BAICHUAN_PRICE_OUT` | 百川单价（元/百万 token）；免费额度期间暂按 0 计，同上 fail-fast | `0.0` / `0.0` |

密钥纪律：key 只活在 `.env` 与调用链内存；**不入库**（`llm_calls` 只落 sha256）、**不入日志**；
创建/轮换 `.env` 后必须 `chmod 600 ark-gateway/.env`（最小文件权限，防同机其他用户读取）。

## 启动

```bash
# 依赖：PG 容器 arkbrain-pg(5433) 先起
./ark-gateway/run.sh        # env -i 干净环境 + /usr/bin/python3 + 127.0.0.1:3725
curl 127.0.0.1:3725/healthz # {"ok":true,"service":"ark-gateway","version":"M1"}
```

迁移幂等：lifespan 启动自动跑 `ark-gateway/migrations/*.sql`（记账表 `gw_schema_migrations`）；
也可手动 `/usr/bin/python3 ark-gateway/migrate.py`。

## 接入方式（OpenAI 兼容）

```bash
curl -X POST http://127.0.0.1:3725/v1/chat/completions \
  -H "Authorization: Bearer $ARK_GATEWAY_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"provider":"ark","model":"deepseek-v4.1-flash",
       "actor":"arkbrain-agent","tenant_id":1,
       "messages":[{"role":"user","content":"你好"}]}'
```

- `provider`：`ark` | `mimo` | `baichuan`（必填）；`model` 缺省用 provider 默认（`deepseek-v4.1-flash` / `mimo-v2.6-flash` / `Baichuan-M3-Plus`）
- 百川使用 OpenAI 协议直通，共用脱敏、鉴权和审计；响应扩展字段（如 `search_count`、供应商返回的 grounding 信息）不筛除。默认免费额度按 0 计价仅是网关估算配置，并非供应商永久免费承诺；收费变化时需调整百川单价。历史调用审计见 [百川 e2e 证据](../.ai/EVIDENCE-baichuan-e2e.md)。
- 响应即标准 OpenAI `chat.completion`（mimo 的 Anthropic 协议已双向转换，业务方无感）
- 扩展字段：`tenant_id`（默认 1）、`actor`（审计用，默认 `unknown`）——**两字段需由上游认证服务注入，网关不校验归属**，不可当作授权/计费归属依据（P3 已记录）；`temperature`/`top_p`/`max_tokens`/`stop` 透传
- 错误响应带 `X-Request-Id`（含 429），可对 `llm_calls.request_id` 追查审计行
- `GET /admin/metrics`（同 token 鉴权）：今日调用数/成本/各 provider 用量/脱敏命中总数。
  注意：**metrics 与业务接口共用 `ARK_GATEWAY_TOKEN`**，任何持 token 的调用方都能读指标（无独立 admin scope，P3 已记录，暂按 D-011 共享密钥契约接受）
- M1 限制：仅非流式（`stream=true` → 400）；消息角色仅 `system`/`user`/`assistant`

## 业务方切换到网关（以将来 Phase 3 的 llm.js 为例）

把直连上游的 base_url + key 换成网关地址 + `ARK_GATEWAY_TOKEN`，请求体加 `provider` 字段即可，
响应解析零改动（OpenAI 兼容）。灰度：先单能力切流验证 `llm_calls` 审计完整，再全量。
**任何业务方（含 Hermes/ark-api）不许绕过网关直连模型供应商（D-003）。**

## 测试

```bash
cd ark-gateway
env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q
# 百川接入基线 25 项；R3 34 项：脱敏三模式/协议转换/审计（含 429 rate_limited）/限流/鉴权/响应还原防注入/错误归一/单价校验
```

上游一律 httpx `MockTransport` 模拟（不真调、不需要真 key）；DB 断言走真 arkbrain-pg，
测试行 `actor='pytest%'` 标记、每用例清理。
（用 `env -i` 干净环境跑：系统 `python3` 直跑会被 hermes venv 的 pydantic_core 污染。）

## 边界与残余风险（明示）

- 只做 LLM 出入口与安全：不做业务编排、不做 Agent 逻辑、不做患者/健康数据规则（那是 MEM/LAB 域）
- 脱敏是正则闸门，不是万能 DLP：健康数据变体可能漏检（蓝图已留「命中采样人审队列」为后续）
- **响应还原安全权衡（D-012）**：上游模型可在输出中编造／回显带随机后缀的占位符，若无条件
  还原会把网关映射的真实 PII 注入响应（绕过出域脱敏边界的响应侧通道）。因此
  `ARK_GATEWAY_RESTORE` **默认 off**——响应保留占位符原文回传；显式开启时也仅还原
  占位符格式为 `[PHONE_n_<32 位 a-p 随机字母>]`（ID/NAME 同理），后缀使用 128-bit 随机值。仅接受
  「本次请求真实生成过、且响应出现次数 ≤ 请求出现次数」的占位符，每占位符最多还原一次。
  代价：默认情况下业务方拿到的响应可能含随机占位符字样（对还原有依赖的调用方需显式
  `on` 并接受上述限制）。随机后缀降低原文字面量碰撞／猜测风险；上游仍可回显本次看到的合法占位符，默认关闭和次数约束仍须保留。
- 限流是单进程内存态（单实例部署）；重启清零、多实例不共享（限流不是计费）；429 同样落
  `llm_calls`（`status=rate_limited`）供对账
- 百川 provider 已实现（D-013）；灰度分流、自动选路及主仓 `src/llm.js` 全量切流仍属后续范围。医疗相关 AI 输出须带“需医学顾问审核”，诊断／处方逻辑只能由执业医师签发；provider 接入不代表完成临床或生产验收。
- 上游 4xx/5xx：ark（OpenAI 形状）原样透传并补 `error.code`（HTTP 状态映射）；
  mimo（Anthropic 形状）统一转换为 OpenAI `{"error":{"message","type","code"}}` 不外泄协议信封；
  上游超时 120s → 504；审计 `status=error` 留痕
