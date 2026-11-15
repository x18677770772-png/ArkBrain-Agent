# 万方年份切片 Codex 审核与接力验证

日期：2026-11-16（Asia/Beijing）。工作分支：`agent-c74c88e7`。
工作目录：`/root/work2/ArkBrain-Agent/.agent-worktrees/agent-c74c88e7`。
用户明确授权本轮先只读审核、后接力修复，覆盖仓库默认的 Codex 只审查约定。

## 结论

**PASS：代码修复、独立审查、指定回归与真实网络验收全部完成。**
指定四文件回归：**85 passed in 37.44s，0 failed**。
独立 Python reviewer 最终复审无剩余阻断问题；其四项关键回归：
**4 passed, 27 deselected in 11.25s**。

## 只读审核（修改前）

审核原状态包含 Claude 三个既有 commit 与未提交修改。下表行号对应接力前备份源码，
不是修改后的行号。主进程先实测 **5 failed, 71 passed in 26.79s**；
独立审核实测年份切片单文件 **5 failed, 19 passed in 24.43s**。

| 项目 | 初审结论 | 修改前证据与后续处理 |
|---|---|---|
| 1. 真实深分页边界 | FAIL | harvest:689–690 未限制 start+rows；现以 6100-start 裁剪 rows，达到边界但尚未取尽时 platform_capped，不发越界请求。新增 rows=80 回归。 |
| 2. platform_capped / done | 基础 PASS，汇总 FAIL | harvest:685–713 区分深页归零并保留 found；但 :958–960 会将 oversized 汇总为 done。已去掉该误报路径，未完成仍可见。 |
| 3. NOT 缺失支 | PASS | slicing:230–234 在 min-cited=0 时生成 NOT CitedCount:[* TO *]，正下限不生成。 |
| 4. 父片零数据页 | FAIL | harvest:701 先 pages+=1 再 :714–725 判 needs_split。响应已丢弃、不落盘；现探查计 calls/成本，父片 pages=0、start=0。 |
| 5. 全部子片消费与续抓 | 恢复路径 FAIL | harvest:888–893 遍历所有子片，当前源码未复现只消费第一片；:919–920 却跳过 subdivided 子树，嵌套 subdivided 不被父片接受。已修递归状态与无重复父片探查的恢复路径。 |
| 6. 覆盖核对 | FAIL | harvest:846 对 covered>=parent 直接返回；:898 在未知子片时仍核对。现全直属子片 found 已知后比较，正负差值均记录，支持更新与清除已消失的缺口。 |
| 7. 老进度兼容 | PASS | harvest:1189–1211 缺 slices 读为空；save_progress 保留 topics/totals 框架，切片模式保留旧 next_start。原有两项回归通过。 |
| 8. ¥0.05 成本护栏 | PASS | reserve:262–269 锁内预扣；_fetch_page:531–536 请求前 reserve，失败重试也计次；实测第六次请求前拒绝，只发五次。 |

“只有父片和第一子片、第一子片 pending”的旧实跑快照，并不能单独证明 for 循环有首片后 break；
当前源码没有该 break。当时日志不可得，外部中断或非预期异常均可能留下这种快照。
本轮用预算停止后续跑、真实五个子片完整结束作为验收证据，不虚构旧故障的唯一根因。

## 分段最终定案

默认 min-cited=0：`[0 TO 5]`、`[6 TO 20]`、`[21 TO 50]`、`[51 TO *]`，
另加 `NOT CitedCount:[* TO *]`。min-cited=5 保持三段 `[5,20] / [21,50] / [51,*]`，无 NOT 支。

三段+NOT 和四段+NOT 在非负整数 CitedCount 下都能构成互斥且穷尽的划分；
从完整覆盖原则无法推导出“三段天然错、四段天然对”。丢缺失字段的原因是缺 NOT，
不是高被引尾段少切一次。选择四段是为对齐既有验收契约并缩小高被引尾段；
最终正确性仍由真实五段 found 合计等于父片 found、差值为零判定。

较大子片继续有限区间二分或开放上界几何切分；深度上限 3、缺失支切不动时记 oversized_slices，
不宣称全量完成。未使用无效的 CorePeriodical/CoreLevel 查询过滤，核心分层保持本地既有行为。

## 修复与测试证据

原五个失败用例全部保留并修复，未放宽四段/NOT/覆盖要求：

- test_cited_bands_boundaries
- test_min_cited_positive_needs_no_missing_branch
- test_oversized_year_generates_citedcount_subqueries
- test_citedcount_missing_records_are_not_silently_dropped
- test_coverage_gap_is_reported_not_hidden

新增 9 个回归：父片探查零页、非整除页长的真实边界、覆盖过量报警、预算恢复不重探父片、
主仓默认输出路径、覆盖报警不能掩盖请求失败、并发主题串行写进度文件、控制台正确显示切片覆盖、已恢复重试不再提示为待重试失败。

前四项修复前 **4 failed in 8.59s**。失败优先级回归修复前 **1 failed in 1.46s**。
并发回归修复前 **1 failed in 0.24s**，复现 `.harvest_progress.json.tmp` rename 的 FileNotFoundError。
独立 reviewer 发现的两项 P1 已关闭：覆盖缺口仅将 done 降为 partial，
以及 _split_slice 三条 save 路径均持共享锁，递归及网络保持锁外。

```bash
cd /root/work2/ArkBrain-Agent/.agent-worktrees/agent-c74c88e7/ark-api
env -i HOME=/root PATH=/usr/bin:/bin /usr/bin/python3 -m pytest -q \
  test_wfdata_year_slice.py test_wfdata_harvest.py \
  test_wfdata_harvest_rejections.py test_wfdata_ingest_jsonb.py
```

结果：**85 passed in 37.44s**（33 个年份切片测试 + 52 个既有测试）。
未运行整个 ark-api 的裸 pytest：其中其他业务集成测试涉及数据库写入/TRUNCATE，
本次验证范围采用用户指定的四文件完整回归。未安装依赖。

## 真实网络复验

输出：`/tmp/codex_repro_2024`。进度：该目录 `.harvest_progress.json`。
运行日志：`/tmp/codex-year-slice-live.log`。使用 env -i 注入 WFDATA_APP_KEY，
命令为任务书所列 sarcopenia、year-slice、2024–2024、max-cost=4.0、concurrency=1。
密钥仅从主仓配置读取到进程环境，未写入源码、日志或本报告。

实跑进程退出码 **0**，耗时 **2,857 秒（47 分 37 秒）**。

| 切片 | found | 数据页 pages | 游标 start | 终态 |
|---|---:|---:|---:|---|
| 2024（父片） | 7,097 | 0 | 0 | subdivided |
| CitedCount:[0 TO 5] | 3,979 | 40 | 3,979 | done |
| CitedCount:[6 TO 20] | 1,532 | 16 | 1,532 | done |
| CitedCount:[21 TO 50] | 112 | 2 | 112 | done |
| CitedCount:[51 TO *] | 15 | 1 | 15 | done |
| NOT CitedCount:[* TO *] | 1,459 | 15 | 1,459 | done |
| 五个叶片合计 | **7,097** | **74** | **7,097** | **全部 done** |

- 切片记录数 **6**（1 父片 + 5 叶片），平台截断 **0**，oversized **0**，coverage_gaps **0**。
- 五段 found 之和 **7,097 = 父片 7,097**，差值 **0**；全部原始记录 **7,097** 均已消费，切片完成率 **100%**。
- A 层 **6,585** 条，B 层 **1,416** 条（B 是 A 的严格核心子集）；按既有本地判据剔除 **512** 条，重复 **0**，无 id **0**。
- **76 次尝试、75 次成功、1 次超时重试**；按全部尝试计费 **¥0.76 <= ¥4.0**。
- 父片只发起一次探查，**calls=1、pages=0、start=0**。探查沿用 rows=100，响应不落盘；正常小片可直接复用首页，不额外花一次补抓调用。
- start=1200 的一次读取超时已经重试恢复，进度历史项标记 recovered=true，无未恢复失败页。
- 全部 JSONL 行数与进度 written/written_core 对账通过，且 5 叶片游标之和精确等于 7,097。
- 首次真实付费运行结束进度快照另存 `/tmp/codex-year-slice-live-final-progress.json`，避免续跑覆盖本次 api_attempts 统计。

真实网络运行启动后，补入了状态优先级、并发落盘及打印修正；它们不改变本次成功串行抓取的检索式与翻页结果。
最终源码在同一目录续跑成功，退出码 **0**，**新增调用 0、费用 ¥0.00**，
累计仍 **76 次 / ¥0.76**，A/B 条数不变。日志 `/tmp/codex-year-slice-resume.log`。
最终日志覆盖核对显示 **父片 7,097 / 子片合计 7,097 / 差值 0 / 子片数 5**。

实跑最后发现并修正两项报告展示错误：父片没有 topic 字段，原打印代码误找不到子片、显示覆盖 0；
改为从 slices 的主题键关联。另将已 recovered 的历史超时从“待重试失败页”提示中剔除，历史进度不删除。
两项回归修复前 **2 failed, 31 deselected in 0.18s**，最终均通过。
独立 reviewer 另发现恢复标记只匹配 start、未匹配 slice 的 P2；
补强失败回归后修前 **1 failed, 32 deselected in 1.20s**，现同时匹配子片和游标，避免跨子片误恢复。
两项相关回归独立复验 **2 passed, 31 deselected in 1.45s**。

## 遗留问题

- 本次 2024 单年验收无未完成切片、无覆盖差值、无未恢复请求失败，未发现剩余阻断问题。
- 递归最多 3 层；缺失支或单一被引值仍超过 6,100 时无法继续按被引数细分，记 oversized_slices 并保持主题 partial。这是既有算法边界，未来全量运行需关注该清单。
- 控制台主题级 4.8% 使用 CONFIG 中跨年总量作为分母；本次只跑 2024，不能据此认定单年未完成，单年切片口径为 100%。

## 范围与保留事项

- 默认年份 1995–2025、min-cited=0、max-cost=0，均保留用户最终口径。
- 默认输出实测为 `/root/work2/ArkBrain-Agent/corpus/literature-wf`。
- 修改前另备份 `/tmp/codex-year-slice-backup/`，含两个模块、测试、复现脚本、误建语料及 before.patch。
  用户给出的 recovered 备份路径在当前环境未找到，因此未依赖它作为唯一备份。
- 仅删除 worktree 内误建的 `ark-api/corpus/`，已逐文件核对备份相同；未删主仓语料。
- `wfdata_client.py`、`wfdata_tiering.py`、`wfdata_filter.py` 无修改；未重启服务、未操作 main、未使用 --reset。
- Claude 原 `_repro_oversize.py` 保留为未跟踪文件；它是历史临时复现脚本，不计入正式回归依据。
- 旧 `FIX-year-slice.md` 中过时的 start>=6100、三/四段与历史测试统计，以本报告和本轮实测为准。
- 成本按实际发起次数乘平台检索单价 ¥0.01，失败重试保守计费；未通过余额账单进行独立对账。

## 提交记录

- `bbf1dc9`：接力完成切片分段、边界、父片探查、恢复、覆盖、并发落盘及回归。
- `c94d5c2`：修正覆盖打印、已恢复失败提示、跨子片恢复标记，最终回归 85 passed。
- 本验收报告及原交付报告的过时提示单独提交。
