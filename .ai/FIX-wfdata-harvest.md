# 万方 A/B 双层抓取与入库验证

## 当前状态

第 1 步真实 100 条验证通过。第 2/3 步在预检时发现旧万方数据与导入缺陷，尚未启动新的付费抓取或真实入库。等待旧万方记录的版本处置方案明确后继续。以下数字均来自本次实测，未把旧库 20,000 条计为本次抓取成果。

## 第 1 步

- 主题：`anti_aging`；原始 100 条；A 层 76 条；B 层 40 条；真实剔除 24 条。
- B 中不在 A 的记录：0；A 与 rejected 交集：0；rejected 中“非核心期刊”：0。
- 成功调用 1 次，无失败或重试；按接口单价 ¥0.01/次计成本 ¥0.01（未独立读取平台账单）。
- 剔除：`pcc非R类:NQ` 9、`TQ` 4、`GA` 2、`G8/S8/NT/S7/F2` 各 1；`刊名非医学:养生` 2、`生活` 1；`标题通知类:稿约` 1。
- 数据及代码备份：`/root/backups/wfdata-step1-20261114-032808`，清理前逐文件校验 SHA-256。
- 修复：仅 `tier is None` 才写 rejected；普通 A 层不再因不属于核心期刊而重复记为剔除。
- 主代理回归：30 passed、6 deselected；独立审查 PASS。

## 第 2/3 步预检发现

数据库 `evidence_documents` 已有 31,064 行：非万方原有 11,064 行、旧 `wanfang_zh` 20,000 行、`wanfang_zh_core` 0 行。已应用 0001–0006，0007 尚未应用。

旧万方行全部为 `v1`，更新时间为 2026-11-14 02:47:13–02:48:24 +08。其主题归属仅覆盖 anti_aging、epigenetics、microbiome、sarcopenia，缺另外四个主题；全部缺少期刊分类号与核心标记，1,289 行无摘要，无法无损还原本次合格 A/B 层。当前新样本 76 条在旧库均存在，标题、摘要、DOI 一致，但 checksum 全部不同，不能直接用 v1 覆盖重导。

导入器与连接池重复序列化 JSON，导致已有 payload/authors 的 jsonb 类型为 string。原有 11,064 行保留现状；本次仅修复新导入链路，并在独占 schema 验证，不批量修旧行。

原有数据保护基线：`/root/backups/wfdata-step23-20261114-033231/evidence-baseline-hashes.json`，保存所有既有行的 id 与完整行 MD5；最终须对非万方 11,064 行比较完整 id 集与逐行 hash。预检非万方全行聚合指纹：`ff894955d96cdb2836e0745e692761ca`。

预检中文检索 `衰老`：全库 5,867 行，其中旧万方 A 层 5,817 行；这些数字不代表本次入库验收。

## 后续验收要求

- 每主题目标 A 层 2,500 条，8 主题总目标 20,000；每页 100，主题并发 3，同主题串行。
- 使用 `wt.TIER_A` / `wt.TIER_B`；按 doc_id 去重，索引保留交叉主题归属与层级。
- 断点恢复、页内配额中断、累计成本护栏和失败重试须先通过回归及独立审查。
- 仅在旧万方版本策略明确后执行真实写库；应用 0007；验证新导入 JSON 结构、第二次新增 0、中文检索和原有 11,064 行零变动。
- 待实际抓取完成后补各主题数量、真实剔除原因、调用与成本、A/B 各 10 条抽样、摘要/DOI 比例及摘要长度中位数。

## 本轮代码加固与验证

已修复全局 A 配额计数、每主题配额、页内停止后精确游标、续传拼写错误、A/B 档位及跨主题索引恢复、累计预算护栏和网络/JSON 失败重试。规范主题名为 metabolic/cognition，兼容旧 diabetes/sleep_cognition。新增 `--topic-limit 2500`，避免前三个长任务耗尽全局配额后其余主题没有覆盖。

恢复时按落盘文件重建每主题计数；应属核心的 A 记录缺失对应 B 时显式报错，旧 rejected 无主题且无法唯一推断时显式阻断，避免静默丢失或误分类。导入器改用 `::text::jsonb` 参数，兼容 custom/default asyncpg codec。

最终主代理命令：

```bash
/usr/bin/python3 -m pytest \
  ark-api/test_wfdata_harvest_rejections.py \
  ark-api/test_wfdata_ingest_jsonb.py \
  ark-api/test_wfdata_harvest.py \
  ark-api/test_ingest.py \
  ark-api/test_ingest_cn.py -q
```

结果：**88 passed in 16.63s**；独立审查 PASS（最后新增启动前持久化回归的测试文件 15 passed），首次旧 index 迁移窗口已关闭：线程池启动前先持久化 progress 中的 rejected 归属；`git diff --check` 通过。DB 测试仅写独占 schema。预检后再次核对 public 全部 31,064 行与基线逐行 hash，一致，新增/修改/缺失均为 0。

本轮新增付费 API 调用为 0；0007 未应用；未真实导入或变更旧万方行。推荐旧万方 v1 保留历史并标记 superseded，新语料使用 v2；该版本处置尚待用户答复。不能把隔离测试结果表述为实库入库完成。

语料仅作为检索证据，医学应用需医学顾问审核。
