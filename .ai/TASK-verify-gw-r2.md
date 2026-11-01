# Codex Verify 任务书 — GW M1 返工轮（R2）

**角色**：Principal Engineer 审查官（Verify 帧）
**对象**：ark-gateway M1 返工轮（commit c18b591 + ebdba85 + b42671a + 9d15e27）
**重点核验项**（对应 REVIEW-gw-20261020 返工清单）：
1. 429 rate_limited 审计可达且字段完整（prompt_sha256 照算/desens_hits 实值/duration）
2. restore 三重约束实现正确（占位符必须本次生成/出现次数≤请求侧/单次有界替换）
3. mimo 错误体归一 OpenAI 形状（含非预期结构兜底）
4. PG migration advisory lock（固定 key）
5. 单价 fail-fast（nan/inf/负值拒绝带病启动）
6. **D-013 新增**：baichuan provider adapter——OpenAI 直通/脱敏闸门复用/_estimate_cost 分支/审计链路/25 测试全绿/真机 e2e（grounding+search_count 透传）

**验收标准**：
- 跑测试：`cd ark-gateway && env -i HOME=/root PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -m pytest test_gateway.py -q`（预期 25 passed）
- 代码走读 R2 返工 6 项 + D-013 diff（9d15e27）
- 输出报告到 .ai/VERIFY-gw-r2-20261031.md：每项 PASS/FAIL + 证据；结论=收官/继续返工
