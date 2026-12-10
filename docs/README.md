# 文档索引

> **给人和大模型看的入口。** 改方案前先看这一页，不要顺着文件名瞎读 ——
> 已废弃的文档里有些主张和现行方案**冲突**，读错会污染判断。
> 改文档后请跑 `python scripts/doc_code_drift.py`：它会列出文档里提到、但代码里已经不存在的路由 / 源文件 / 前端文件 / 数据库表 / OV 目录。
> 最近更新：2026-11-26

## ⚠️ 先看这个：已废弃文档（不要作为实现依据）

这些文档的核心主张已被推翻，文件开头都有废弃标注。**遇到它们请直接跳过。**

| 文档 | 废弃原因 | 替代 |
|---|---|---|
| [DESIGN-project-memory-engine.md](./DESIGN-project-memory-engine.md) | 一期租户归集设计（`resources/tenants/` 已删） | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [IMPL-project-memory-engine.md](./IMPL-project-memory-engine.md) | 一期租户归集实现 | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [DESIGN-tenant-memory-phase2.md](./DESIGN-tenant-memory-phase2.md) | 二期规则引擎设计（客户×产品二维） | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [IMPL-tenant-memory-phase2.md](./IMPL-tenant-memory-phase2.md) | 二期规则引擎实现 | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [DESIGN-tenant-rule-acl.md](./DESIGN-tenant-rule-acl.md) | 「规则=空间」+ 客户×产品分类（ACL 机制已并入 v2） | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [DESIGN-jev-rule-engine.md](./DESIGN-jev-rule-engine.md) | Jev 做语义匹配（实测不可用） | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [EXPERIMENT-attribution.md](./EXPERIMENT-attribution.md) | 租户维度实验（结论已被推翻） | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [DESIGN-shared-slots.md](./DESIGN-shared-slots.md) | 共享槽位 / derive / resync 能力**代码已全部移除** | `src/domain/share.py` |
| [TEAM-MEMORY-SCHEME.md](./TEAM-MEMORY-SCHEME.md) | 早期 `messages` 表 + `team-memory` 目录方案（均已不存在） | [DESIGN-team-backflow.md](./DESIGN-team-backflow.md) |
| [BACKFLOW-TEAM-ROLLOUT-PLAN.md](./BACKFLOW-TEAM-ROLLOUT-PLAN.md) | 含已删除的 `team-memory` 目录与阶段二计划 | [DESIGN-team-backflow.md](./DESIGN-team-backflow.md) |
| [BACKFLOW-CHECKLIST.md](./BACKFLOW-CHECKLIST.md) | 检查清单含已失效的团队目录条目 | [DESIGN-team-backflow.md](./DESIGN-team-backflow.md) |
| [团队记忆治理实施方案.md](./团队记忆治理实施方案.md) | 0.24.0 历史实施方案 | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [团队记忆功能现状与20人评估.md](./团队记忆功能现状与20人评估.md) | 基于 0.24.2 的评估，落点/判定均已变更 | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |
| [MAGPIE-ADOPTION.md](./MAGPIE-ADOPTION.md) | magpie 工件系统**未落地**（代码 0 引用） | — |

## ✅ 现行文档

| 状态 | 文档 | 内容 |
|---|---|---|
| **现行主方案** | [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) | 项目为主角、客户/产品为标签；含判定流程、**落点三分类（项目 / 收件箱 / 不归集）**、ACL、UI、判定后端选型 |
| **现行实验** | [EXPERIMENT-benchmark-20261126.md](./EXPERIMENT-benchmark-20261126.md) | 四方案横向对比（生成式大模型 / 关键词 / Jev Choice / Jev Noul），含公司环境盲测 |
| 现行 | [DESIGN-memory-agent.md](./DESIGN-memory-agent.md) | 记忆代理 App：一键把 Claude Code / DSH / Codex 指向网关 |
| 现行 | [DESIGN-team-backflow.md](./DESIGN-team-backflow.md) | 团队回流：成员经验回灌主账号 |
| 已完成 | [DESIGN-pg-storage.md](./DESIGN-pg-storage.md) | 账本层 PostgreSQL 设计（已实施，SQLite 已下线） |
| 已完成 | [IMPL-pg-storage.md](./IMPL-pg-storage.md) | PG 存储实现与迁移步骤（已实施） |
| 现行 | [CODE-MAP.md](./CODE-MAP.md) | 代码地图：四层架构、模块依赖、推荐阅读顺序 |
| 现行 | [ACCESS.md](./ACCESS.md) | 各环境访问地址与账号 |
| 现行 | [DEPLOY-company.md](./DEPLOY-company.md) | 公司环境部署 |
| 现行 | [部署到K8s.md](./部署到K8s.md) | K8s 部署 |
| 现行 | [平台构建配置.md](./平台构建配置.md) | 平台构建与环境变量 |
| 现行 | [ENVIRONMENTS.md](./ENVIRONMENTS.md) | 环境清单 |
| 现行 | [并发与容量梳理.md](./并发与容量梳理.md) | 并发/容量测算 |
| 现行 | [CLIENT-RECIPES.md](./CLIENT-RECIPES.md) | 各 AI 客户端配置写法 |
| 现行 | [GUIDE-workbuddy-company-openviking.md](./GUIDE-workbuddy-company-openviking.md) | WorkBuddy 接入公司 OpenViking 指南 |
| 现行 | [VERSIONS.md](./VERSIONS.md) | 版本速查（由 CHANGELOG 生成，勿手改） |
| 现行 | [../CHANGELOG.md](./../CHANGELOG.md) | 变更记录全文 |
| 现行 | [RELEASE.md](./RELEASE.md) | 控制台发版记录 |
| 现行 | [RELEASE-app.md](./RELEASE-app.md) | 记忆代理 App 发版记录 |
| 参考 | [RESEARCH-magpie-deep-dive.md](./RESEARCH-magpie-deep-dive.md) | 外部方案调研 |
| 参考 | [RESEARCH-client-config-hub.md](./RESEARCH-client-config-hub.md) | 客户端配置中心调研 |
| 参考 | [MAGPIE-ADOPTION.md](./MAGPIE-ADOPTION.md) | 调研结论的采纳取舍 |
| 参考 | [TEAM-MEMORY-SCHEME.md](./TEAM-MEMORY-SCHEME.md) | 团队经验管理方案（共享 key + 增量回灌），仍准确 |
| 参考 | [团队记忆治理实施方案.md](./团队记忆治理实施方案.md) | 早期团队记忆治理方案 |
| 参考 | [团队记忆功能现状与20人评估.md](./团队记忆功能现状与20人评估.md) | 早期 20 人规模评估 |
| 参考 | [BACKFLOW-CHECKLIST.md](./BACKFLOW-CHECKLIST.md) | 回流上线检查清单 |
| 参考 | [BACKFLOW-TEAM-ROLLOUT-PLAN.md](./BACKFLOW-TEAM-ROLLOUT-PLAN.md) | 回流推广计划 |
| 参考 | [CASE-SHARE-PLAN.md](./CASE-SHARE-PLAN.md) | 案例分享功能方案 |
| 参考 | [COMPILE-PROMPT.md](./COMPILE-PROMPT.md) | 提炼提示词 |
| 参考 | [DESIGN-shared-slots.md](./DESIGN-shared-slots.md) | 共享槽位设计 |
| 参考 | [DESIGN-derivation-deferred.md](./DESIGN-derivation-deferred.md) | 派生能力延后决策 |

## 现行方案的边界（2026-11-26）

| 项 | 结论 |
|---|---|
| 记忆分类 | **项目为主角**，客户/产品是标签（v2） |
| 落点 | `viking://resources/projects/<项目ID>/`；`resources/tenants/` **已删除** |
| 判定后端 | **生成式大模型**（内网 doubao）；Jev 实测不可用，已弃用（保留可切回） |
| 候选怎么挑 | **语义检索**（逐用户检索项目名称+目标，不设扫描上限）；字面关键词已移除 |
| 判定粒度 | **批量**：一次检索预筛（各项目并集）→ 每条记忆对全部卡片只判一次 |
| 调度 | `scripts/judge_projects.py --apply` 循环到 `pending=0`；手动走「判定全部项目」按钮 |
| 结果可信度 | 模型置信度饱和不可用 → 看**理由**，结果一律标「待复核」 |
| 已实施 | `judge_provider`（默认 `genllm`）、语义检索预筛、并发判定、分轮续判 |
| 未实施 | 聚类建议（从收件箱发现新项目）、后台任务化判定 |

细节见 [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md)。
