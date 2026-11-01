# GW M1 R3 终局 Verify（2026-11-01）

**最终结论：【继续返工】。** F-01、F-02 和 34 项回归通过，文档清单也满足；但验收基准要求的真实百川 `grounding/search_count` 响应透传证据仍缺失，不能收官。

## 对象、依据与范围

- 本次独立核验时间：2026-11-01，Asia/Beijing。
- worktree：`/root/work2/ArkBrain-Agent/.agent-worktrees/agent-63ed731d`。
- 当前 HEAD 与 main 均为 `41f31d2c0676b6c11e8bf2f4e6735bf098e1bff3`，以本次代码、命令输出和证据文件独立判断，未采用已有 R3 Verify 报告的裁决。
- 验收基准：本 worktree 缺少 R2 报告，读取主仓 `/root/work2/ArkBrain-Agent/.ai/VERIFY-gw-r2-20261031.md` 的复现与返工要求；SHA-256：`6545540f60dab2966da115479c4d40453d144c805d0529975c4d6087eac51825`。其中第 143 行明确要求补齐真实 `grounding/search_count` 透传及审计证据。
- 先阅读 `.ai/ARCHITECTURE.md`、`.ai/DECISIONS.md`；主代理执行复现、完整回归及归档对账，两名独立代理分别走读 F-01/F-02 与核对文档/证据，全部返回后汇总。
- 仅写本报告，未修改业务代码、配置、TODO 或生产部署。指定 pytest 使用 MockTransport 和真实开发 PG，fixture 会清理 `actor LIKE 'pytest%'` 测试行；额外归档对账为 PostgreSQL `READ ONLY` transaction。未调用真实供应商。
- 初始工作区干净；核验期间发现外部追加 `AGENTS.md` 的 claude-mem context（9 行），已保留，非本次修改。

## 验收矩阵

| 项目 | 结果 | 本次证据 |
|---|---|---|
| 1. F-01 单次还原、字面量隔离及随机映射 | **PASS** | 生成的完整占位符重复请求/响应各两次，100 次独立试验均 `restored_count=1`；超次整体不还原；`[PHONE_2]`、HTML entity、无映射及跨请求占位符均不还原。代码走读见下文。 |
| 2. F-02 MiMo 异常嵌套错误归一 | **PASS** | 主代理 7 组嵌套值及 5 组异常信封断言通过；独立代理 100 组 JSON 类型组合通过。完整回归验证 HTTP 502、`X-Request-Id`、error 审计与原始响应哈希。 |
| 3. 指定完整回归 | **PASS** | `34 passed in 5.12s`，exit code 0。 |
| 4a. D-013 条目、README 三 provider、证据存在且脱敏 | **PASS** | DECISIONS:100-110、README:21-23、74-75；证据文件 138 行，无明文密钥或完整手机号，4 条归档记录与真实开发 PG 本次只读查询逐字段一致。 |
| 4b. R2 D-013 真实响应透传与审计证据闭环 | **FAIL** | EVIDENCE:3、138 明确承认未归档真实 `grounding/search_count` 响应；只有审计哈希和 mock 透传断言。R2 收官门槛第 3 项仍不满足。 |
| 5. TODO 中 GW R2 返工勾销 | **PASS（勾选状态）** | TODO:13-14 为 `[x]`；但 TODO:15 真实字段响应证据归档仍为 `[ ]`，勾选前两项不能替代该门槛。 |

## F-01 复现与走读

原样执行 R2 的 F-01 Python 复现（同一干净环境），其缺陷确认断言 `assert result.count(p) == 2` 在本次失败，exit code 1、`AssertionError`。这表示旧缺陷复现不再成立，不是本轮测试失败。旧命令硬编码 `[PHONE_1]`，在当前随机映射下属于未生成的字面量，实际还原次数为 0；因此必须补充合法完整占位符的有效验证，不能将这个失败断言直接当作“最多一次”通过证据。

以下为本次实际执行脚本的等价缩写（仅合并断言及缩短输出文案），以仓内同款合成数据执行，不输出原值：

```bash
cd ark-gateway
env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 - <<'PY'
from desensitize import Desensitizer
p = '13812345678'  # 合成测试数据
for _ in range(100):
    d = Desensitizer()
    cleaned = d.clean(p + ' ' + p)
    ph = next(iter(d.mapping))
    assert cleaned == f'{ph} {ph}'
    assert d.req_ph_counts[ph] == 2
    result = d.restore(cleaned)
    assert result.count(p) == 1 and result.count(ph) == 1
    assert d.restore(f'{cleaned} {ph}') == f'{cleaned} {ph}'
    literals = '[PHONE_1] [PHONE_2] &#91;PHONE_2&#93;'
    assert d.restore(literals) == literals
    other_ph = Desensitizer().clean(p)
    assert other_ph != ph and d.restore(other_ph) == other_ph
print('PASS generated_placeholder: 100 trials, restored_count=1')
d = Desensitizer()
d.clean(p + ' [PHONE_2]')
assert d.restore('&#91;PHONE_2&#93;') == '&#91;PHONE_2&#93;'
assert d.restore('[PHONE_2]') == '[PHONE_2]'
assert Desensitizer().restore('&#91;PHONE_2&#93;') == '&#91;PHONE_2&#93;'
print('PASS literal_PHONE_2: escaped/raw/no-mapping unchanged')
PY
```

原执行脚本覆盖上述断言，exit code 0，原始输出：

```text
PASS generated_placeholder: 100 trials, restored_count=1; over_count unchanged
PASS literal_PHONE_2: escaped/raw/no-mapping unchanged; PHONE_1 value not injected
PASS cross_request: 100 unrelated placeholders unchanged
```

走读 `ark-gateway/desensitize.py:66-79`：每实例以 `secrets.token_hex(16)` 生成 128-bit 随机后缀，数字到 `g-p` 一一转换，保留随机空间且防止后缀再次命中数字 PII 正则。同值复用完整占位符；只在真实生成时累计请求次数。`:96-116` 仅匹配本次 mapping 的完整字符串；先按原响应计数执行超次整体拒绝，再单遍扫描并用 `restored` 集合限制每个占位符一次，不递归解释插入值，也不解码 HTML entity 或篡改编号。

对应回归：`test_gateway.py:587-616`。随机后缀降低跨请求碰撞和猜测风险；上游仍可回显本次实际看到的合法占位符，restore 默认关闭边界未变。

## F-02 Mock 与协议链路

实现位置为 `ark-gateway/app.py:54-83`。非空字符串保留；`None`/空字符串使用兜底；dict/list/数值/布尔使用 `json.dumps(..., ensure_ascii=False, sort_keys=True)` 转成稳定字符串。

主代理在相同 `env -i` 环境导入 `_normalize_upstream_error`，分别构造以下 `(message, type)`，断言两字段与 code 均为字符串、`code=upstream_bad_gateway`、输出符合预期 JSON 表示且 JSON round-trip 后一致：

```python
[
    ({'detail': 'bad'}, ['api_error']),
    (['bad'], {'kind': 'bad'}),
    (123, 456), (0, False), (None, None), ({}, []),
    ({'z': [2, {'b': 1, 'a': '坏'}], 'a': 0}, ['error', 123]),
]
```

另交换嵌套对象的键插入顺序，确认输出相等；补测顶层 `[]`、`None`、字符串、空 dict、error 为字符串的 dict。结果 exit code 0：

```text
PASS mimo_nested: 7 cases, message/type/code strings; deterministic JSON and key order
PASS mimo_unexpected_envelope: 5 cases
```

独立代理额外验证 dict/list/整数/零/浮点数/False/None/空字符串/空容器的 10×10 组合，100 组通过。`app.py:328-337` 保持上游错误 HTTP 状态，先审计，再归一错误体并带回 `X-Request-Id`。完整回归中 `test_gateway.py:619-641` 的 6 组参数化 mock 实际核对了 502、请求 ID 对应审计行、error 状态、provider/actor 与原始上游响应 SHA-256。

## 指定回归

原样执行：

```bash
cd ark-gateway && env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q
```

实际结果，exit code 0：

```text
..................................                                       [100%]
34 passed in 5.12s
```

这些测试使用真实开发 PG 核对审计，模型上游全部 mock，不能代替百川真机响应证据。

## D-013 文档、安全与真实证据

`.ai/DECISIONS.md:100-110` 有 D-013 与 D-012 R3 补充，`ark-gateway/README.md:21-23,74-75,94,114` 已覆盖三 provider、默认模型、计价边界、字段透传及 34 项回归。

对 `.ai/EVIDENCE-baichuan-e2e.md` 全文执行 Python 扫描和 JSON 断言，exit code 0：

```text
full_phone=0
private_key=0
provider_key=0
credential_assignment=0
PASS evidence_schema: 4 rows, 3 ok / 1 error, 8 valid sha256
```

扫描涵盖独立 11 位大陆手机号、私钥头、常见 sk-/ak-/AKIA key 与带字面量值的 credential 赋值；并人工通读，未发现明文凭据或完整手机号。此为文件内容核验，不代表部署密钥配置审计。

额外复核该文件的归档可信度：使用主仓 `ark-gateway/db.py` 的 `load_dsn()` 在进程内加载连接配置，不输出连接串；通过 `asyncpg` 在 `conn.transaction(readonly=True)` 中查询 `actor='e2e-baichuan-smoke'` 的 14 个显式审计字段，按 `created_at` 排序，将时间/Decimal 转字符串、jsonb 解析成对象后与文档 JSON 全量比较。exit code 0：

```text
PASS readonly_PG_archive_match: 4 rows, 3 ok / 1 error; all exported fields equal
```

**仍阻塞收官的事实**：这 4 行能核实历史调用及审计存在，不能恢复原始响应或证明真实 `grounding/search_count` 的字段位置、值与透传。EVIDENCE 第 3、138 行对此明确说明，TODO 第 15 行也明确未完成。`test_gateway.py:130-131,313-314` 中新增 mock 字段及透传断言已通过，但其来源仍是合成上游。

R2 基准第 143 行要求的是真实字段透传及审计证据；本次清单中“证据文件存在且无敏感信息”的形式要求满足，不会自动消除这一既定门槛。

## 剩余返工与最终裁决

唯一剩余门槛：补充可与 `request_id` 和审计记录关联的、去除凭据及个人数据的真实百川响应记录，保留调用时间、代码版本、模型、HTTP 状态以及 `grounding/search_count` 的实际位置和值；若供应商未返回某字段，也必须如实保留响应并核对该行为与验收要求，不能用 mock 值代填。随后独立复验该证据，再裁定收官。此项属于证据补齐，本轮未修改业务代码或发起真实模型调用。

**最终结论：【继续返工】。**
