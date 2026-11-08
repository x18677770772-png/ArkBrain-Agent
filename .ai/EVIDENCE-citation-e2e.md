# citation-e2e 真实调用验收（2026-11-09）

## 三步流水

1. 只读查询 evidence_documents，按 gene / drug_evidence / clock 轮转选择去重 doc_key；默认 --limit 5，--limit 0 才遍历全部键。
2. 经 ark-gateway /v1/chat/completions 请求 baichuan。用 user 消息要求 ^[n]^ 角标、末尾引用清单及医学审核提示；保存 X-Request-Id、usage 和原始 grounding。
3. 按 ref_num 映射正文每次角标，PubMed URL 归一为 PMID；写 JSONL 后通过 load_answers 重新读取并调用 evaluate_citations。原有三个证据模块无修改。

角标重复出现仍按次数计入分母；未引用的 grounding 保留在 groundings / unused_groundings，不能当作正文实际引用。数量或编号集合不一致均标记 citation_mismatch；其汇总允许与 no_grounding 重叠。无 grounding 或 search_count=0 时，每个正文角标使用不可命中的 unresolved PMID，明确计 not_found。任意网页 URL 不猜测成 PMID。

## 5 条成功批次实测

| answer_id | 类别 / doc_key | grounding | 角标次数 | tokens | status | request_id |
|---|---|---:|---:|---:|---|---|
| e2e-0001 | gene / A1BG | 12 | 15 | 14943 | citation_mismatch | defba28ad9cd4920b54336bbe3714afd |
| e2e-0002 | drug_evidence / 10-hydroxy-2-decenoic Acid / Caenorhabditis elegans | 12 | 15 | 28303 | citation_mismatch | 2dc88fc3bf8a43f0ba9ad047518787f3 |
| e2e-0003 | clock / abec | 7 | 18 | 39446 | citation_mismatch | c2f509a8209543e781f00f4847a25bab |
| e2e-0004 | gene / A2M | 12 | 11 | 12945 | citation_mismatch | 373297b8d22a4bdc9e1dacbd4bdd44e7 |
| e2e-0005 | drug_evidence / 1,2,3-Triazolyl ester of ketorolac / Caenorhabditis elegans | 12 | 16 | 28173 | citation_mismatch | e55700420a994efdb8e8c194f9071c1c |

```json
{
  "total_answers": 5,
  "total_citations": 75,
  "hit_count": 0,
  "valid_count": 0,
  "hit_rate": 0.0,
  "valid_rate": 0.0,
  "citation_accuracy": 0.0,
  "grade_distribution": {
    "strongest": 0,
    "high": 0,
    "moderate": 0,
    "low": 0,
    "weakest": 0
  },
  "failure_reasons": {
    "not_found": 75,
    "retracted": 0,
    "superseded": 0,
    "tainted_by_retracted_backing": 0
  },
  "ambiguous_count": 0,
  "binding_mismatch_count": 0,
  "seed_count": 5,
  "llm_ok": 5,
  "llm_error": 0,
  "no_grounding": 0,
  "citation_mismatch": 5,
  "usage": {
    "prompt_tokens": 117745,
    "completion_tokens": 6065,
    "total_tokens": 123810
  },
  "usage_missing_count": 0
}
```

5 个 request_id 均已只读对账 llm_calls，provider=baichuan、status=ok，输入/输出 tokens 逐条一致。

指标解释：75 次正文引用均 not_found；分级分布五档均为 0。PMID/DOI 只定位 identifiers_norm，cited_by 背书数组不代表文献实体已入库；不能将低命中率直接解释成模型虚构，亦不能将本指标当作论断语义支持准确率。

## 踩坑与修复

- 百川 M3-Plus 拒绝 system role，只支持 user / assistant。最初 5 次请求均 400，另有 1 次诊断请求同样 400；随后合并指令与问题为 user 消息，完成上表 5 条成功回答。HTTP 尝试共 11 次，成功生成回答 5 条。被拒请求未返回 usage，不能把其真实消耗宣称为 0；上表 token 总数仅为成功批次 usage 之和。
- 最初失败批次已备份为 /tmp/eval_e2e_report.rejected-system-role.json 与 /tmp/eval_e2e_answers.rejected-system-role.jsonl；诊断请求错误原因为 The role only supports user、assistant。
- 百川返回 grounding 条目数与正文角标数不同是实测常态。按 ref_num 对齐，不能按数组位置或丢掉多余条目制造一致。
- 独立 Review 发现并修复：非 JSON 响应丢审计 ID、畸形响应中断批次、no_grounding 与 mismatch 重叠时汇总漏计；均有先红后绿回归。
- worktree 不含 .env，真实运行显式使用主仓 --gateway-env 和环境 DATABASE_URL；没有打印 token。
- test_slice 会 TRUNCATE。完整回归先在独占 pytest_e2e_* schema 执行迁移，再给测试进程的 DATABASE_URL 设置 search_path，结束删除测试 schema，不修改 public 切片数据。

## 验证与复跑

- ark-api：在上述隔离 schema 内运行 /usr/bin/python3 -m pytest -q，93 passed（含 test_slice、test_evidence、test_ingest、test_evaluate_citations、test_eval_e2e）。
- 新增测试单独运行：/usr/bin/python3 -m pytest ark-api/test_eval_e2e.py -q，23 passed。
- 网关：env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q，34 passed（mock 上游）。
- py_compile、git diff --check 通过；独立 python-reviewer 最终 PASS，无剩余 P1/P2。

在已配置 ark-api/.env 或 DATABASE_URL 的环境运行：

```bash
/usr/bin/python3 ark-api/eval_e2e.py --limit 5 \
  --gateway-env /root/work2/ArkBrain-Agent/ark-gateway/.env
```

默认输出 /tmp/eval_e2e_report.json、/tmp/eval_e2e_answers.jsonl；文件已存在则拒绝覆盖。复跑请先备份或指定新的 --output / --jsonl 路径。每条记录含 usage、seed、grounding、角标数、request_id；JSONL 每条调用后 flush，即使后续评测失败仍可追溯。

所有医疗相关 AI 输出需医学顾问审核。
