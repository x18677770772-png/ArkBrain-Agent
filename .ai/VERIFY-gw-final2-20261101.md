# GW M1 最后证据项快验（2026-11-01）

**本项：PASS。最终结论：【收官】。** 新增真实百川响应记录补齐上轮唯一 FAIL；其余项目仅引用上轮 PASS，本轮不复验。

## 范围与基线

- 只裁定 `.ai/VERIFY-gw-final-20261101.md` 的 4b：真实百川 grounding/search_count 透传及审计证据闭环。
- 核验 HEAD：`4796558c1c5d99dfcf6f6157ebebd7258b2bb302`；证据文件与该 commit 内容逐字一致。
- `git diff --name-only 41f31d2..4796558` 仅有 EVIDENCE 与上轮 VERIFY 两份文档，代码仍为上轮已验基线 `41f31d2c0676b6c11e8bf2f4e6735bf098e1bff3`。这是 Git 文件基线对账，不是运行进程版本证明。
- 主核验负责字段断言、静态扫描、Git 对账；独立 reviewer 对照收官门槛和响应记录，全部返回后汇总。
- 业务代码、配置、数据库及供应商均未写入或调用；本轮仅新增本报告。核验期间发现外部修改 `AGENTS.md`，未触碰该修改。

## 单项结果

| 核验要求 | 结果 | 依据 |
|---|---|---|
| request_id、调用时间、模型与 HTTP 状态 | PASS | EVIDENCE:145-156；`de0f743bb6f1408a903b0f5c42c800bc`，Baichuan-M3-Plus，200 OK。 |
| `usage.search_count=1` | PASS | EVIDENCE:160-166；JSON 可解析，usage 四个字段与本地完整响应一致。 |
| `choices[0].grounding.evidence[]` PubMed URL | PASS | EVIDENCE:168-178；本地响应实际含 12 条 evidence，前三条 ref_num/URL 与表格逐项一致。 |
| 同 request_id 审计对账行 | PASS | EVIDENCE:182-188；provider/model/status=baichuan/Baichuan-M3-Plus/ok；prompt/completion token=14733/432，与 usage 一致，total=15165；保留审计时间及 desens_hits。 |
| 脱敏声明与静态敏感信息扫描 | PASS | EVIDENCE:190-194；全文扫描完整手机号、private key、常见 provider key、带字面量凭据赋值，均 0 命中；人工通读未发现明文 API key。 |
| 上轮唯一 FAIL 的门槛闭环 | PASS | 新增章节保留实际字段位置和值及审计关联；并只读核对其指向的 `/tmp/baichuan_e2e_resp.json`，外层 request_id 和 response 内关键字段一致。 |

## 验证命令与实际结果

执行 `python3` 只读脚本，全文正则扫描并解析新增 JSON、审计行、PubMed URL；使用 `git show 4796558:.ai/EVIDENCE-baichuan-e2e.md` 逐字对账。exit code 0：

```text
full_phone=0
private_key=0
provider_key=0
credential_assignment=0
PASS evidence_fields_and_audit: request_id/model/status/tokens/time/3 PubMed URLs/declaration
PASS evidence_equals_commit_4796558
```

另执行 `python3` 只读加载完整响应，断言 request_id、usage 对象、evidence 数量及前三条 ref_num/URL。exit code 0：

```text
PASS local_raw_response: request_id/usage/search_count/12 evidence entries/first 3 ref_num and PubMed URLs match
literal_content_anchor_1_present=False
```

证据文件 SHA-256：`a41c3da85c677f33bb390db3db8e69dfcae13145fd1ef9a52740e75442f77b88`。

## 非阻塞表述及核验边界

EVIDENCE:180 声称正文含 `^[1]^` 式角标；本轮附加断言未找到字面量 `^[1]^`，该断言初次执行 exit code 1，故不采信“每条建议带文献锚点”的延伸结论。核心字段与审计断言随后独立执行通过；正文角标并非本次唯一剩余门槛，不影响本项 PASS。EVIDENCE:170 的“顶层 grounding”应按明确路径理解为 choice 下字段；:172 的“url 截断显示”与表中完整 URL 的措辞不一致，均属非阻塞编辑问题。

本轮核验的是已归档响应及审计摘录的存在与一致性，未实时查询 PG、访问 PubMed 页面或重发模型调用；不据此背书文献内容或医学建议。临时完整响应位于易失 `/tmp`，本轮已读取核对。静态规则扫描不构成对所有密钥格式的穷尽证明。医疗相关 AI 输出需医学顾问审核。

## 最终裁决

上轮 F-01、F-02、34 项回归、文档清单及 TODO 勾选状态的 PASS 均按用户要求引用 `.ai/VERIFY-gw-final-20261101.md`，不作为本轮重跑结果。真实 grounding/search_count 响应透传与审计记录证据已补齐，上轮唯一 FAIL 解除。

**本项 PASS；GW M1【收官】。** 该裁决限于本轮证据项与上轮既有验收结论，不涉及生产部署。
