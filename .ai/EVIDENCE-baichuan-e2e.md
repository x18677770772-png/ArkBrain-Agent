# 百川历史 e2e 审计证据（R3 补录）

**结论：已从真实开发 PG 只读核对到 4 条历史百川 smoke 审计行（3 条 ok、1 条 error）。** 这些行证明对应 actor 的调用及审计记录存在；`llm_calls` 不保存响应原文或 `grounding`／`search_count` 字段，不能单凭本文件证明这两个字段的真实值或原始响应透传。该响应证据缺口保留，不根据旧 commit 标题宣称已补齐。

- 核对时间：2026-11-01（Asia/Beijing）。
- 被核对实现基线：`9d15e278bdf27d610fd518a7de0ef58afc2394a5`（百川 Adapter 提交）；本次导出未重发真实上游调用，也未修改数据库。
- 来源：现有主工作目录 `ark-gateway/.env` 提供的开发 PG 连接；连接串仅在进程内使用，不写入本文件、不输出。
- 筛选：`actor = 'e2e-baichuan-smoke'`，按 `created_at` 排序，在 PostgreSQL `READ ONLY` transaction 内执行 SELECT。时间保留数据库返回的 UTC（`+00:00`）。
- 脱敏：仅导出审计允许字段；没有请求／响应正文、key、token 明文或完整手机号。`desens_hits` 是命中次数，SHA-256 只是不可逆对账标识。
- 医疗相关 AI 输出需医学顾问审核；本文件不构成医学建议、临床验证或生产验收。

## 实际导出

```json
[
  {
    "request_id": "a146f0c171b747d589ba7ab6a5af5a9c",
    "created_at": "2026-10-31 17:54:13.023619+00:00",
    "provider": "baichuan",
    "model": "Baichuan-M3-Plus",
    "actor": "e2e-baichuan-smoke",
    "status": "ok",
    "prompt_sha256": "97e57fa43cd7bacb31f19527c01474d3dd224c58ca92ed2218fb8e94a5fea4e2",
    "response_sha256": "afc6246adcc475c5006e882a030b3c370158268af8ed93cea3c565b493f020c9",
    "prompt_tokens": 12580,
    "completion_tokens": 451,
    "cost_estimate": "0.000000",
    "duration_ms": 14918,
    "desens_hits": {
      "id": 0,
      "name": 0,
      "phone": 1,
      "total": 1
    }
  },
  {
    "request_id": "dfdec38ce4154cf4ad8878c1e796ecb6",
    "created_at": "2026-10-31 19:03:02.879562+00:00",
    "provider": "baichuan",
    "model": "Baichuan-M3-Plus",
    "actor": "e2e-baichuan-smoke",
    "status": "error",
    "prompt_sha256": "deb0dc97cc104ca9c004df3c44d029b08530dd8d72080b32ff67878906093eb0",
    "response_sha256": "2eb844a3200816c058052134154b2bf0ac4f262c5bfa52033437d1f64b0775d2",
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "cost_estimate": "0.000000",
    "duration_ms": 1419,
    "desens_hits": {
      "id": 1,
      "name": 0,
      "phone": 1,
      "total": 2
    }
  },
  {
    "request_id": "6f410ed89fdd4ccea58495949cc58b15",
    "created_at": "2026-10-31 19:04:47.418158+00:00",
    "provider": "baichuan",
    "model": "Baichuan-M3-Plus",
    "actor": "e2e-baichuan-smoke",
    "status": "ok",
    "prompt_sha256": "97ca652c7a0c8071366a60382a1ba3356f7ff7984ecc9bea2780754e38cb746a",
    "response_sha256": "b76941218c5444d7ef1f41a8a7f7b37f0e202f8c36ec56a99db8a4421f62d6a3",
    "prompt_tokens": 11796,
    "completion_tokens": 614,
    "cost_estimate": "0.000000",
    "duration_ms": 14209,
    "desens_hits": {
      "id": 1,
      "name": 0,
      "phone": 1,
      "total": 2
    }
  },
  {
    "request_id": "5a598b06a9f749008aec49b714a12b0d",
    "created_at": "2026-10-31 19:10:45.853641+00:00",
    "provider": "baichuan",
    "model": "Baichuan-M3-Plus",
    "actor": "e2e-baichuan-smoke",
    "status": "ok",
    "prompt_sha256": "64a754016f3dd87a5d91a5ed05f2a6f84646f1fbfd2f77e06d0e8d827319eb73",
    "response_sha256": "938e4761c4dcf5ff35e07b21904f6f3e0d69b0b6f47986685b81b1665161cb28",
    "prompt_tokens": 11772,
    "completion_tokens": 653,
    "cost_estimate": "0.000000",
    "duration_ms": 15161,
    "desens_hits": {
      "id": 1,
      "name": 0,
      "phone": 1,
      "total": 2
    }
  }
]
```

4 行均为 `provider=baichuan`、`model=Baichuan-M3-Plus`，`cost_estimate=0.000000` 与当时免费额度的网关估算配置一致，不等于供应商账单证明。`status=error` 的调用也保留在导出中，未筛掉失败记录；表内无 HTTP 状态码／错误正文，不能反推该次具体失败原因。

## 复核命令

以下命令在保留真实 `.env` 的主工作目录运行；只读取连接配置，不打印连接串或其他密钥，也不调用供应商。显式列举导出字段，避免将后续新增正文列意外带入证据。

```bash
cd /root/work2/ArkBrain-Agent/ark-gateway
env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 - <<'PYCODE'
import asyncio
import json
import asyncpg
from db import load_dsn

async def main():
    conn = await asyncpg.connect(load_dsn())
    try:
        async with conn.transaction(readonly=True):
            rows = await conn.fetch(
                """SELECT request_id, created_at, provider, model, actor, status,
                          prompt_sha256, response_sha256, prompt_tokens,
                          completion_tokens, cost_estimate, duration_ms, desens_hits
                   FROM llm_calls WHERE actor = $1 ORDER BY created_at""",
                "e2e-baichuan-smoke",
            )
            print(json.dumps([dict(row) for row in rows],
                             ensure_ascii=False, default=str, indent=2))
    finally:
        await conn.close()

try:
    asyncio.run(main())
except Exception as exc:
    # 不输出异常详细信息，避免连接失败时暴露连接配置。
    print("QUERY_FAILED", type(exc).__name__)
    raise SystemExit(1)
PYCODE
```

实际复核：命令 exit code 0，返回上述 4 行；`desens_hits` 的 jsonb 字符串在“实际导出”中解析成对象以便阅读，其他字段未改写。完整 grounding/search_count 原始响应若需验收，仍需关联 request_id 的脱敏响应记录；本轮未发现这样的可复核历史记录。


---

# EVIDENCE · 百川 M3-Plus 真机透传证据（D-013 收官项）

> 生成时间：2026-11-01 10:13:04　|　采集方式：经 ark-gateway(127.0.0.1:3725) 真实调用 api.baichuan-ai.com/v1，非 mock
> 本文件补齐 R2 收官门槛第 3 项：真实 grounding/search_count 响应透传 + 审计对账。

## 1. 调用元数据

| 项 | 值 |
|---|---|
| request_id | `de0f743bb6f1408a903b0f5c42c800bc` |
| provider / model | baichuan / Baichuan-M3-Plus |
| 网关 | ark-gateway M1（ARK_GATEWAY_DESENS=on, RESTORE=off） |
| prompt 主题 | 雷帕霉素抗衰老循证等级（公开医学问题，无个人数据） |
| HTTP | 200 OK |

## 2. 真实响应透传字段（关键证据）

**2a. `usage.search_count`（顶层 usage 内）**

```json
{"prompt_tokens": 14733, "completion_tokens": 432, "total_tokens": 15165, "search_count": 1}
```

→ `search_count = 1`：百川内部真实触发了一次联网循证检索，字段经网关透传到达业务方。

**2b. `choices[0].grounding.evidence[]`（循证引用数组）**

- 顶层 grounding 结构存在：`choices[0].grounding.evidence` 共 12 条证据
- 证据含 `ref_num`（对应正文 `^[n]^` 引用角标）、`id`、`url`（PubMed 实链）
- 实样（前 3 条，url 截断显示）：

| ref_num | url |
|---|---|
| 1 | https://pubmed.ncbi.nlm.nih.gov/42661334/ |
| 2 | https://pubmed.ncbi.nlm.nih.gov/42737424/ |
| 3 | https://pubmed.ncbi.nlm.nih.gov/41497909/ |

正文引用角标验证：响应 content 含 `^[1]^` 式角标，与 grounding.evidence[].ref_num 对应——即"每条建议带文献锚点"的循证链路在真实链路上成立。

## 3. 网关审计对账（llm_calls 表，同 request_id）

```
de0f743bb6f1408a903b0f5c42c800bc|baichuan|Baichuan-M3-Plus|ok|14733|432|0.000000|12718|{"id": 0, "name": 0, "phone": 0, "total": 0}|2026-11-01 10:10:53.677293+08
```

→ 审计行 status=ok、token 计量与 usage 一致、cost 按 0 计价（免费额度）、脱敏命中记录在案。

## 4. 脱敏声明

- 本文件不含 API key（所有密钥仅存在于 .env，chmod 600）
- prompt 为公开医学问题，无手机号/姓名/患者数据；desens_hits 原值见审计行（本例无个人敏感字段命中）
- 原始完整响应存档：/tmp/baichuan_e2e_resp.json（易失区，临时采集件）

## 5. 结论

R2 收官门槛第 3 项（真实 grounding/search_count 透传与审计证据闭环）已满足：mock 证明代码路径 + 本文件证明真实链路，两者齐备。
