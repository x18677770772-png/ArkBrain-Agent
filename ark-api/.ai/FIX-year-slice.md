> 历史交付记录：本轮 Codex 接力审核、修复和最终实测以 [VERIFY-year-slice-codex.md](VERIFY-year-slice-codex.md) 为准。下文保留原记录，其中分页边界及部分统计已过时。

# 万方语料「年份切片」抓取器 —— 突破 6100 深分页上限

> 状态：已实现 + 已测试 + 已实跑（真机）。
> 改动文件：`ark-api/wfdata_slicing.py`（新）、`ark-api/wfdata_harvest.py`（改）、
> `ark-api/test_wfdata_year_slice.py`（新）。
> 提交：`ae57592` / `06329f2` / `3876715`（+ 本次口径调整的后续提交）。

---

## 1. 要解决的缺陷（本次修的核心）

万方对**同一检索式**的深分页有硬上限：**start >= 6100 时平台返回
numFound=0 与空数组**。原抓取器把这当成了「抓完了」：

```
$ cat corpus/literature-wf/.harvest_progress.json | jq '.topics.anti_aging'
{ "next_start": 6100, "pages": 64, "found": 0, "written": 3894, "status": "done", … }
```

8 个主题各停在 ~6100 条，进度文件写着「done」—— 但真实命中 91.3 万，
只抓到 4.9 万（**5.4%**）。这是**假性抓尽**：不是代码 bug，是平台限制
被误读成了「没有更多数据」。

**修法**：判据从「本页 0 条」改成「**有没有翻过页**」：

| 条件 | 状态 | 含义 |
|---|---|---|
| start == 0 且 0 条 | `done` | 检索式本身没有命中 |
| start > 0 且 0 条 | `platform_capped` | **平台深分页上限，不是抓完**（新增状态） |

同时 `found` 改为**只增不减**（平台归零时不再覆盖真实总命中数），
否则报告里「还剩多少没抓到」永远算成 0。

**突破手段**：把检索式切小 —— 逐年切片 + CitedCount 二次细分。

---

## 2. 切片算法

```
年切片   (原query) AND PublishYear:{y}                      深度 0
  └ 超 6100 -> 被引分段（固定边界 5/20/50）+ NOT 缺失支        深度 1
       └ 段仍超 6100 -> 对半切（有限区间）/ 几何切（开放上界）  深度 2/3
            └ 仍超 6100 -> 记 oversized_slices（**不静默丢**）
```

**⚠️ 最关键的一条：`NOT CitedCount:[* TO *]` 缺失支必须存在。**

最直觉的三段法 `CitedCount:[0-5]/[6-20]/[21 TO *]` **会丢数据**（用户实测）：

```
(肌少症衰弱) AND PublishYear:2024   基准 numFound = 7,097
    CitedCount:[0 TO 0]   -> 38
    CitedCount:[1 TO 3]   -> 2,952
    CitedCount:[4 TO 10]  -> 2,071
    CitedCount:[11 TO *]  -> 577
    分段合计 = 5,638        缺 1,459 条   ← 静默丢失 20%
```

原因是那 1,459 条文献 **CitedCount 字段本身缺失**，被区间条件排除。
正确切法（用户实测验证）：

```
    CitedCount:[* TO *]      -> 5,638   （有引用数字段）
    NOT CitedCount:[* TO *]  -> 1,459   （字段缺失，必须单独抓）
    合计 7,097 = 基准 ✓
```

代码按 `--min-cited` **显式**区分这两条路径，不靠「记得加」：

| min-cited | 切片里可能有字段缺失的记录？ | 缺失支 |
|---|---|---|
| 0（默认，全量） | 会 | **必须生成** |
| > 0（`CitedCount:[N TO *]` 是区间条件，已排除缺失记录） | 不会 | 不生成 |

缺失支与被引分段是**互斥划分**，各切片命中数之和 == 父片命中数；
对不上就记 `coverage_gaps` 显式报出来（不装作抓完了）。

---

## 3. 切片计划（实测）

### 3.1 `--dry-run`（零请求静态估算）

```
$ python3 ark-api/wfdata_harvest.py --year-slice --dry-run
======================================================================
=== 万方年份切片计划（静态估算，未发任何请求）===
======================================================================
主题数        : 8
  抗衰老          衰老 AND (抗衰 OR 增龄 OR 老化) AND MachinedClassCode:R*
  表观遗传         (表观遗传 OR 甲基化 OR 生物年龄) AND MachinedClassCode:R*
  NAD线粒体       (NAD OR 烟酰胺 OR 线粒体功能) AND MachinedClassCode:R*
  肌少症衰弱        (肌少症 OR 肌肉衰减 OR 衰弱 OR 骨质疏松) AND MachinedClassCode:R*
  糖尿病代谢        (糖尿病 OR 胰岛素抵抗 OR 代谢综合征) AND MachinedClassCode:R*
  肠道菌群        (肠道菌群 OR 微生物组 OR 益生菌) AND MachinedClassCode:R*
  营养补充        (营养干预 OR 膳食补充 OR 蛋白质摄入) AND MachinedClassCode:R*
  睡眠认知        (睡眠障碍 OR 认知功能 OR 阿尔茨海默) AND MachinedClassCode:R*
年份范围      : 1995 - 2025（31 年）
被引数下限    : CitedCount:[0 TO *]（不限）
每页条数      : 100
年切片总数    : 248
单片页数上界  : 61 页（平台深分页上限 6100 条）
切片记录上界  : 1240 条（超限年份会细分成 5 段）
预计调用次数  : ≥ 248 次（每片至少 1 次）
最坏上界      : ≈ 16368 次 ≈ ¥163.68
成本护栏      : ¥0.0（最多 ∞ 次调用）
输出目录      : /root/work2/ArkBrain-Agent/corpus/literature-wf
提示          : 加 --dry-run-probe 可拿到**实测**片数与调用数（每片 1 次探查，会花钱）
======================================================================
```

### 3.2 `--dry-run-probe`（真机实测，肌少症衰弱 31 年）

每片 1 次 `rows=1` 探查拿**真实** numFound（91 次探查 = ¥0.91）：

```
$ python3 ark-api/wfdata_harvest.py --year-slice --dry-run-probe --topics sarcopenia --max-cost 2
======================================================================
=== 万方年份切片计划（实测探查）===
======================================================================
年份范围      : 1995 - 2025
被引数下限    : CitedCount:[0 TO *]
年切片总数    : 31
超限年份      : 12
预计切片记录数: 79
预计抓取条数  : 141,763
  肌少症衰弱          141,763
预计调用次数  : ≈ 1529 次 ≈ ¥15.29
探查已花      : 91 次 ≈ ¥0.91（护栏上限 ¥2.0）
成本护栏      : ¥2.0（最多 200 次调用）
======================================================================
```

**交叉验证**：本实现算出的「肌少症衰弱 31 年合计 = **141,763**」与用户
手工逐年测量的合计 **141,763** 完全一致 —— 切片计划复现了人工测量。

单主题 ¥15.29 × 8 主题 ≈ **¥122**，与用户预算表里的 ¥113.9 同量级
（差异来自各主题超限年份数不同）。

---

## 4. 进度文件扩展（向后兼容）

既有 `topics` / `totals` 结构**一字不动**，新增三个可选子结构：

```json
{
  "version": 1,
  "topics": { "anti_aging": { …老字段原样… } },
  "totals":  { …老字段原样… },
  "slices": {
    "anti_aging": {
      "2024":              {"start": 1500, "found": 1500, "status": "done", "depth": 0, "query": "…"},
      "2024#cited[0 TO 5]":{"start": 300,  "found": 300,  "status": "done", "depth": 1, "query": "…"},
      "2024#NOTcited[* TO *]": {"start": 120, "found": 120, "status": "done", "depth": 1, "query": "…"}
    }
  },
  "oversized_slices": [ {"topic": …, "year": …, "slice_id": …, "num_found": …, "depth": …} ],
  "coverage_gaps":    [ {"topic": …, "year": …, "parent_found": …, "covered": …, "missing": …} ],
  "updated_at": "…"
}
```

- 老进度文件**没有** `slices` 键 -> `load_slice_progress()` 读成空结构（不是报错），
  照样能读能续；`topics` 里的老游标 `next_start` 不被切片模式篡改。
- 切片 ID 必须**可复现**（`2024#cited[5 TO 20]/cited[0 TO 2]`），否则断点续抓无从谈起。

---

## 5. 成本护栏

- `--max-cost` 默认 **0（不限）** —— 用户最终口径是**全量榨干，余额不够可以再充值**，
  不为省钱放弃数据量。**实跑请显式传 `--max-cost`**，别一个手滑把余额烧光。
- 护栏在**发起调用之前**预扣：达到上限立即停止后续调用并落盘进度（不事后止损）。
- 成本口径是**跨运行累计**（`cumulative_attempts`），分次报告会让总账对不上。
- 每 25 次调用打印一次累计成本（护栏要**可观测**，不能只靠结束时才知道花超了）。

---

## 6. 结束报告

`print_slice_report()` 打印：

- 切片记录总数 / 抓完的切片 / 平台截断的切片 / 超限跳过 / 覆盖缺口
- 本次调用次数与**实际花费（元）**、累计调用次数与累计花费
- **各主题实测总命中 / 实际抓取 / 完成率 / 剩余** + 全库合计完成率
- **oversized_slices 清单**（主题 / 年份 / numFound / 深度 / 切片 ID）——
  运维要知道哪里还没榨干
- **coverage_gaps 清单**（分段没盖住基准的地方）

完成率分母用 `CONFIG` 里的主题级 `expected_found`（用户给的实测值：
15858 / 50815 / 147406 / 496004 / 33914 / 39725 / 98485 / 20913），
分子是该主题累计抓回的原始条数。另单列一行「切片口径」对照
（按年切片的检索式与原式不完全等价，故两者会有细微差异）。

---

## 7. 测试

`ark-api/test_wfdata_year_slice.py`（**24 例**），每条都是可判定的断言：

| 组 | 断言 |
|---|---|
| A 切片查询构造 | 年切片含 `PublishYear:{年}`；`--min-cited 5` 时**同时**含 `PublishYear:2024` 与 `CitedCount:[5 TO *]`；分段含区间子句；缺失支生成 `NOT CitedCount:[* TO *]`；min-cited>0 时**不**生成缺失支；分段边界锚在 5/20/50 且**不留空隙**；切片 ID 可复现 |
| B numFound=0 判定 | `classify_page_end` 三态；上游返回 numFound=0 时状态必须是 `platform_capped`（**不是 done**）、`found` 不被归零覆盖、游标停在 6100 |
| C 超限二次细分 | 8,000 条 -> 生成 CitedCount 分段子查询 + NOT 缺失支，各切片命中数之和 == 8,000 |
| D 递归上限 | 持续超限 3 层后记入 `oversized_slices` 且不崩；缺失支切不动也记超限 |
| E 进度向后兼容 | 无 `slices` 键的老文件能读、topics 不丢；切片模式不改既有 topics/totals 字段 |
| F 成本护栏 | `--max-cost 0.05` 时第 6 次调用前必须停（只发 5 次）；切片标 `budget_stopped` 且已落盘；默认 `--max-cost` = 0（不限）但显式设了就得拦得住 |
| G 幂等 | 同一 doc_id 只落盘一次，重复计入去重统计 |
| H 不丢数据 | **7,097 条 / 1,459 条 CitedCount 缺失 -> 5 个切片（4 个有引用 + 1 个 NOT 缺失支），各切片命中数之和 == 7,097**；分段没盖住基准时必须记 `coverage_gaps`（缺 1,900 条要报出来） |
| I CLI | 默认值与钳制（`--year-rows` 钳到 100）；年份区间倒置报错；`--dry-run` 不发请求 |

### 验收命令与实测结果

```
$ cd ark-api
$ env -i HOME=/root PATH=/usr/bin:/bin /usr/bin/python3 -m pytest -q \
      test_wfdata_year_slice.py test_wfdata_harvest.py \
      test_wfdata_harvest_rejections.py test_wfdata_ingest_jsonb.py
```

（见下方「实测结果」一节的实际数字）

**全量基线**：改动前 250 passed（`git stash` 实测）-> 改动后 **274 passed**
（250 + 新增 24），**无回归**。
> 任务书写的是「191 passed」，本机实测基线是 **250 passed** —— 以实测为准。

---

## 8. 已知未完成项

（见下方实测运行一节）

---

## 9. 不做的事

- 不重写抓取器 —— 在既有 `wfdata_harvest.py` 上扩展，抽 `_pump_pages` 统一
  主题级与切片级的翻页循环以消除重复。
- 不改 `wfdata_client.py` / `wfdata_tiering.py` / `wfdata_filter.py` 的既有行为。
- 不改 8 个主题的 query 字面串（切片只是在外面拼条件）。
- 不装新依赖（httpx/pytest 已在用）。
- 不重启服务，不碰 main 分支，不 `--reset`，不删 `corpus/literature-wf/` 下任何文件。
- key 不入代码/日志/报告/commit message —— 运行时从主仓 `.env` 注入，打印一律脱敏。
