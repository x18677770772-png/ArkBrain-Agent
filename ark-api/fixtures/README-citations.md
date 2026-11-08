# 引用正确率评测样例与验收

本轮实现链路②（反查）与③（当前资格判定），用 JSON/JSONL 模拟①段绑定。
不建 `answer_citations` 表，不判定回答论断与文献内容之间的语义支持，不倒推历史时点资格。
医学相关 AI 输出需医学顾问审核。

## 输入与运行

输入是 JSON 数组或 JSONL，每条包含字符串 `answer_id`（批内唯一）、`question`、
`answer_text` 和数组 `citations`。每次引用包含字符串 `raw`、`ref_type`、`ref_id`。
`ref_type` 仅接受 `pmid`、`doi`、`doc_key`；可选 `evidence_id` 为 UUID 字符串。
同一证据重复引用按出现次数计数。空引用列表合法，空分母返回 `0.0`。

```json
{"answer_id":"ans-001","question":"如何查证？","answer_text":"参考 ^[1]^；需医学顾问审核。","citations":[{"raw":"^[1]^","ref_type":"doc_key","ref_id":"GHRH"}]}
```

在仓库根目录执行，数据库配置沿用 `DATABASE_URL` / `ark-api/.env`：

```bash
/usr/bin/python3 ark-api/evaluate_citations.py \
  --input ark-api/fixtures/citations_sample.jsonl \
  --output /tmp/citations-report.json --format text
```

`--output` 始终保存完整结构化 JSON（逐回答、逐引用、全部候选、最终定位与汇总）。
`--format json|text` 控制控制台格式。已有输出文件会报错，请使用新路径。
可选 `--tenant-id` 默认为 `1`；数据库查询均限该租户。

## 五项指标

| 指标 | 判定与分母 |
|---|---|
| `hit_rate` | 标识符在该租户下存在候选的引用次数 / 总引用次数。doc_key 精确匹配；PMID/DOI 通过数据库 `evidence_cite_norm()` 和主标识符、`alt_ids` 集合匹配；不把 `cited_by` 当正文献身份。DOI URL 先由导入器公共函数去包装，归一化后检验 PMID/DOI 形态，类型误用不命中。 |
| `valid_rate` | 唯一定位且其 ID 出现在 `eligible_evidence()` 返回集中的引用次数 / 命中次数。多候选未消歧或错绑 UUID 均无效。 |
| `citation_accuracy` | 唯一定位且有效的引用次数 / 总引用次数。 |
| `grade_distribution` | 已唯一定位的命中引用按 strongest/high/moderate/low/weakest 计数，包含已定位但失效的证据；歧义或错绑不计，候选各自等级仍在明细中保留。 |
| `failure_reasons` | 无候选计 not_found；已定位行自身 retracted/superseded 优先计对应原因；active 但被权威入口排除计 tainted_by_retracted_backing，包含 backing 撤稿和同文献实体历史版本撤稿。每次失效引用只计一个原因。 |

多候选（包括历史版本）不按最新、最高等级或唯一 active 任挑：无精确 UUID 绑定时，
`reason=ambiguous`、`hit=true`、`valid=false`，单列 `ambiguous_count`。
UUID 不属于引用标识符候选集合时，若集合非空，仍 `hit=true`，但 `valid=false`，
`reason=binding_mismatch`，单列 `binding_mismatch_count`；无候选仍是 `not_found`。
因此四类失效原因之外还保留这两项解析问题，全部留在总引用分母内。

## 样例真实运行结果

2026-11-08，在开发库现有语料上只读运行，未补入或篡改任何证据：

| 指标 | 实测 |
|---|---:|
| 回答 / 引用次数 | 7 / 7 |
| 命中 / 有效次数 | 4 / 4 |
| hit_rate | 4/7 = 57.14% |
| valid_rate | 4/4 = 100.00% |
| citation_accuracy | 4/7 = 57.14% |
| 等级分布 | strongest 0；high 2；moderate 0；low 2；weakest 0 |
| not_found | 3 |
| retracted / superseded / tainted_by_retracted_backing | 0 / 0 / 0 |
| ambiguous / binding_mismatch | 0 / 0 |

命中项为 `GHRH`、PMID `42549039`、`abec`、`altumage`。
未命中项为 DOI `10.7554/eLife.61073`、PMID `19587680` 和故意不存在的
`DELIBERATE_WRONG_EVIDENCE_DOES_NOT_EXIST`。前两项是实际文献标识，当前未作为
可反查证据行入库；DOI 出现在时钟记录的 `cited_by` 中也不等于原文献已入库。
这组数字证明当前可定位性，不证明回答语义正确率；随着语料变化应重新运行。
撤稿、superseded、tainted 和歧义分支由独占 schema 中的合成数据覆盖。

## 验证

新增 `test_evaluate_citations.py` 共 34 项；首次缺模块及两类边界问题均先确认 RED，
实现后 GREEN。独立 Python reviewer 复验 34 passed，无剩余 P1/P2。

全套验证覆盖 `test_slice.py`、`test_evidence.py`、`test_ingest.py`、
`test_evaluate_citations.py`，结果 **70 passed in 13.19s**。
因 test_slice 会截断切片表，必须隔离运行：

```bash
PYTHONPATH=ark-api /usr/bin/python3 - <<'PY'
import os
import subprocess
import sys
from test_evidence import _setup_env, _teardown_env
from db import load_dsn

base_dsn = load_dsn()
env = _setup_env()
try:
    separator = '?' if '?' not in base_dsn else '&'
    child_env = dict(os.environ, DATABASE_URL=base_dsn + separator + 'search_path=' + env.schema)
    result = subprocess.run([
        '/usr/bin/python3', '-m', 'pytest', 'test_slice.py', 'test_evidence.py',
        'test_ingest.py', 'test_evaluate_citations.py', '-q',
    ], cwd='ark-api', env=child_env)
finally:
    _teardown_env(env)
sys.exit(result.returncode)
PY
```

该命令给切片测试分配独占 `pytest_ev_<uuid4>` schema；evidence、ingest 和 evaluator
测试继续使用各自独占 schema，结束后清理，不截断 public。
当前环境没有 coverage / pytest-cov，未测量覆盖率百分比。
