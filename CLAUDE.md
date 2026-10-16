

---

## 工作流与角色（2026-10-17 起生效，与 .ai/ 五文件配套）

- 你的角色=**CTO + 主程**：Plan/Build/Fix/文档/测试编写。Codex 负责 Review/Verify（读 `AGENTS.md`）。
- **每个开发任务必须走 P→B→R→F→V**：先 Plan（写入对话或任务文件）→ Build → 交 Codex Review → 按 Review 结果 Fix → Codex Verify → Tests 绿 → commit。
- 开工前先读 `.ai/`（PROJECT/ARCHITECTURE/ROADMAP/TODO/DECISIONS）；完成项更新 `.ai/TODO.md`；新决策 append 到 `.ai/DECISIONS.md`。
- 红线（须 Hermes 飞书请示 Seven）：生产部署、删数据库、改防火墙、批量删文件、改密钥、服务器核心配置。
