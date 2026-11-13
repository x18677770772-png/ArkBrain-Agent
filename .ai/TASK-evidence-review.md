你是挑战评审官。对象：evidence_documents 证据层（Phase 1 第一张表），commit 1867738。

必读三件：
1. .ai/DESIGN-evidence-documents.md（设计文档，338 行，含三道硬题回答、10 项已知缺口、1 处对恢复稿的偏离声明）
2. migrations/0002_evidence_documents.sql（12.8KB，含 CJK bigram 函数与 6 索引）
3. ark-api/test_evidence.py（冒烟测试，6 passed）

你的挑战重点（设计文档明确请你挑战的位置已标出）：
1. §1.4「推翻本裁决的触发条件」是否合理——共表裁决什么时候会崩
2. §2.2 结论"本表不覆盖①段（回答→引用绑定），必须另立 answer_citations"——同意还是反对？若反对，请给出在本表内解决①段的方案
3. §3.3 派生证据撤稿缺口（G3）：检索期谓词兜底 vs 升级第四态，裁定哪个
4. §6 对恢复稿的偏离（title 并入 tsv 索引表达式）：批准还是打回
5. 实测验证：进 PG（docker exec arkbrain-pg psql）实际跑一次 CJK 检索（'遗传'命中'表观遗传时钟与衰老'），贴输出
6. 表结构核对：8 索引/字段类型/CHECK 约束与 DESIGN 是否一致
7. 测试覆盖：test_evidence.py 是否真测了幂等/撤稿流转/CJK 检索，还是只测了个寂寞

输出 .ai/REVIEW-evidence-documents.md：每项 PASS/FAIL/CHALLENGE + 证据；结论=批准 或 打回（附必改清单）。
注意：你是挑战者不是橡皮图章——重点找"听起来合理但其实站不住"的裁决。