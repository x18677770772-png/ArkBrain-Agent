
## 2026-10-17 开发纪要（自动）
- 当日提交: 1 个
- docs: .ai/ 共同大脑五文件 + Claude/Codex 角色与 P-B-R-F-V 工作流 (ARK AI OS V1 Phase 2)
- TODO 未完成: 10 项

## 2026-10-17 开发纪要（自动）
- 当日提交: 3 个
- docs: Codex 全仓审查报告 P1/P2/P3 (gpt-6-luna, 101万token)
- docs: v2.0 融合技术文档入库（供 worktree 审查）
- docs: .ai/ 共同大脑五文件 + Claude/Codex 角色与 P-B-R-F-V 工作流 (ARK AI OS V1 Phase 2)
- TODO 未完成: 10 项

## 2026-10-18 开发纪要（自动）
- 当日提交: 2 个
- fix(security): Verify返工轮 — installTool source缺省拒绝(23/23) + node_modules出索引/gitignore修正 + Codex断言更新合流(43/43) + FIX报告第八节
- fix(security): P1-1 executor.js spawn(argv,shell:false) + P1-2 marketplace allowlist 止血 (从会话日志回放恢复 19/19 ops; 测试 48/48+19/19+39/43)
- TODO 未完成: 8 项

## 2026-10-19 开发纪要（自动）
- 当日提交: 7 个
- docs: P2 终验报告 + FIX/TODO/DECISIONS 归档（Phase 0 收官）
- chore: 移除误入索引的嵌套 worktree gitlink（终验唯一FAIL项,属收割产物非加固代码）+ gitignore 补充
- fix(security): P2 返工轮二补全 — execSandbox WARN 持久化(logs/execsandbox-warn.log)+脱敏(规则名/长度/sha256前12,不记命令原文) [Hermes 补完 F2 中断项]
- fix(security): P2 返工轮二 — enforceAllowedTools语义反转+受信路径(TRUSTED_PATHS) + endpoint空值fail-closed+toolScope绑定 + execSandbox持久化脱敏日志 + connect失败退避 (测试46/46+38/38+48/48+23/23+43/43+mcp-client全绿; F2会话ECONNRESET中断,Hermes按D-009收割)
- fix(security): Phase0 P2 加固包 — MCP默认拒绝/生命周期/逐次授权绑定/execSandbox明示 (P2-1/3/4/5)
- docs: TODO 勾销 Phase 0 两项 + D-008/D-009 决策记录
- chore: 清理 patch 残留 .orig + gitignore 补充
- TODO 未完成: 6 项

## 2026-10-20 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-21 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-22 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-10-23 开发纪要（自动）
- 当日提交: 1 个
- docs: TODO — GW 网关 M1 收官勾销
- TODO 未完成: 9 项

## 2026-10-24 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-25 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-26 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-27 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-28 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-29 开发纪要（自动）
- 当日提交: 2 个
- docs: D-012
- fix(gateway): R2 P2 响应还原 — 超量还原有界替换(修复) + 字面量碰撞记录为RESTORE=off边界(已知)
- TODO 未完成: 9 项

## 2026-10-30 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-10-31 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 9 项

## 2026-11-01 开发纪要（自动）
- 当日提交: 8 个
- docs: TODO 终勾 — GW M1 收官
- docs: GW M1 收官 — Codex 终验【收官】(6/6 PASS)，M1→R2→R3→终验四轮闭环
- docs: 终局 Verify 报告归档 — F-01/F-02/回归/文档 5/6 PASS，仅剩真实响应透传证据一项
- TODO 未完成: 7 项

## 2026-11-02 开发纪要（自动）
- 当日提交: 5 个
- restore: 恢复百川 M3-Plus 接入（医疗垂直基座，误清理前状态 c033e6e）— 三provider/34测试绿/真机e2e通过(search_count=1+grounding)
- docs: 历史规划文档剥离百川路由假设（用户指令：b.ai的都删除）
- chore: 清除 app.py 末处百川注释 + .env 备份不入库
- docs: 删除含百川的 VERIFY 验收报告 + JOURNAL 清理（GW 已回退双 provider，报告不再对应现状）
- docs: 清理 .ai/ 文档层百川残留（架构/路线/待办/历史报告）
- TODO 未完成: 6 项

## 2026-11-03 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-11-04 开发纪要（自动）
- 当日提交: 3 个
- fix: R-fix evidence F1-F5 — 0003版本索引修正/evidence_query统一入口(归一化PMID+DOI)/DESIGN可回放契约/测试隔离schema+精确异常断言(16+34绿)
- docs: evidence_documents Codex 挑战评审归档 — 打回(F1版本冲突/F2撤稿漏DOI/F3收敛承诺/F4论证/F5测试隔离)，Claude Fix 待派
- feat: Phase1-evidence 落地 — evidence_documents 证据层建表 + 设计文档 + 冒烟
- TODO 未完成: 6 项

## 2026-11-05 开发纪要（自动）
- 当日提交: 1 个
- feat(gateway): ark provider 切 coding plan — ARK_URL→/api/coding/v3, 默认模型→ark-code-latest, 新 key 注入; 34测试绿+真机e2e(脱敏/审计正常)
- TODO 未完成: 6 项

## 2026-11-06 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 6 项

## 2026-11-07 开发纪要（自动）
- 当日提交: 1 个
- docs: Codex 复验归档 — F1/F2/F3/F5 PASS，F4 文档残留 P3 待修
- TODO 未完成: 6 项

## 2026-11-08 开发纪要（自动）
- 当日提交: 2 个
- feat(eval): 引用正确率评测器
- feat(evidence): 语料导入器 + 20 项测试 + F4 文档撤回
- TODO 未完成: 6 项

## 2026-11-09 开发纪要（自动）
- 当日提交: 1 个
- feat(eval): 真实回答→引用评测端到端流水线
- TODO 未完成: 7 项

## 2026-11-10 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-11 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-12 开发纪要（自动）
- 当日提交: 1 个
- docs: JOURNAL 补录 11-02~11-11 开发纪要（自动生成，纯追加53行无删除）
- TODO 未完成: 7 项

## 2026-11-13 开发纪要（自动）
- 当日提交: 5 个
- docs: FIX-cn-corpus 实测报告 + 万方APPCODE待办
- merge: 中文文献语料三层入库（Claude 交付，183条真中文可检索）
- feat(corpus): 中文文献摘要补全 + 三层分级入库（真中文183条已可检索）
- merge: 0004 answer_citations + 四指标契约（Codex 交付，14/14 隔离 schema 测试绿）
- feat(citations): 0004 answer_citations 迁移 + 四指标契约 + 14项迁移测试
- TODO 未完成: 8 项

## 2026-11-14 开发纪要（自动）
- 当日提交: 14 个
- feat(eval): 规模评测执行器 + 80题题库（实测 80/80 全过）
- feat(db): 结构化字段迁移 + 回填（15 列就位，34974 行已填）
- feat(rag): HTTP 端点 + answer_citations 归档（P1 收口）
- feat(rag): 长寿医学双源问答集成 + 指标契约（1+1>2 架构）
- feat(rag): 中文多路召回检索器 — 修复 bigram-AND 召回缺陷
- fix(wfdata): --reset 走别名映射，同时清理旧主题文件名（Codex 审核 P2）
- feat(wfdata): 万方中文语料 v2 双层入库完成（A 25000 / B 9974）
- merge: 万方抓取器+双层迁移（Claude交付，已知bug待Codex修）
- TODO 未完成: 7 项

## 2026-11-15 开发纪要（自动）
- 当日提交: 3 个
- feat(db): 补齐 3.1 万行结构化元数据 — 摘要覆盖 58,502 → 64,328
- fix(gateway): ARK 统一走 Agent Plan + URL 可配置 + 防空回复下限
- fix(retrieval): 排序优先证据质量而非关键词命中数 + 零成本检索体检器
- TODO 未完成: 7 项

## 2026-11-16 开发纪要（自动）
- 当日提交: 15 个
- fix(pmc): 补 JATS 元数据解析 + 跨主题全局去重 —— journal 从 100% 空到 100% 填充
- fix(relevance): 刊名黑名单误杀北大核心《老年医学与保健》—— 子串匹配 + 豁免名单
- fix(wfdata): 完成率分母改用活体测量值 —— 修 191% 假象
- perf(wfdata): 拆分 rejected_topics + checkpoint 索引节流 —— 吞吐 2.9 倍
- perf(wfdata): 索引写入节流 + 去掉 indent —— 修复 95% CPU 但吞吐低的瓶颈
- fix(wfdata): max-cost 按本次运行计 + --out-dir 支持环境变量
- fix(wfdata): 移除检索式里的 MachinedClassCode:R* 并补两个缺失主题
- feat(corpus): 接入 PMC/Europe PMC 英文全文抓取器 — 免费无密钥可商用
- TODO 未完成: 7 项

## 2026-11-17 开发纪要（自动）
- 当日提交: 5 个
- feat(schema): 四源统一语料 Schema v1 + 覆盖率审计 + 跨主题去重
- feat(guard): 检索式守卫 query_guard.py + 14 个回归测试
- docs: OpenAlex 摘要补全(94.9%) + 误判记录(title检索召回小是被误读的通则)
- docs: 团队服务器勘查规划 + 误判之七留痕 + 更正虚高指标
- fix(relevance): 短缩写词边界匹配 + 12标志补英文 + 载体词补英文 + OpenAlex 摘要回填
- TODO 未完成: 7 项

## 2026-11-18 开发纪要（自动）
- 当日提交: 4 个
- test(evidence): 三个验收脚本入库（dual-corpus 端到端/英文库纯度/中文库字段）
- fix(evidence): 判据标签必须在落盘/加载时算 + 概念缺失重罚
- feat(epmc): 带衰老约束的抓取器 v2 + 修正 lang:chi 误判
- feat(cross-lingual): 中文查询→概念锚定→双语检索→六维打分证据排序
- TODO 未完成: 7 项

## 2026-11-19 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-20 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-21 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-22 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-23 开发纪要（自动）
- 当日提交: 3 个
- test(evidence): v9 全量结果存档（入库前 v8 vs 入库后 v9）
- fix(plan-chain): --out 路径归一，避免 plan_chain_out/plan_chain_out 拼错
- feat(ingest): topic_tags 全量回填 + acc2/epmc 两批语料入库
- TODO 未完成: 7 项

## 2026-11-24 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-25 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-26 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-27 开发纪要（自动）
- 当日提交: 8 个
- data(corpus): acc1 全量抓取归档 — 14 主题 100% 完成 + rematch 合并结果
- data(corpus): acc2 五主题补齐至 100% — psychology +5,640 条 / 136 个主题全 done
- test(evidence): 滕燕四维度方案核验产物归档（v1→v6 全版本 + 交付版）
- chore(evidence): 归档 24 个排查探针与修复脚本（本轮留痕）
- feat(evidence): 方案证据链核验引擎闭环 — 双语文锚定+六维排序+方向核验+报告生成
- fix(ingest): 断点文件 done 标记不再无条件跳过，按行数比对补增量
- backfill_topic_tags: superseded 基线不再写死，改为按版本打印构成
- acc2 五主题归因纠错：failed≠无数据，配额/限速/欠费三类分开处置
- TODO 未完成: 7 项

## 2026-11-28 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-29 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-11-30 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-12-01 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-12-02 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-12-03 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-12-04 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项

## 2026-12-05 开发纪要（自动）
- 当日提交: 0 个
- TODO 未完成: 7 项
