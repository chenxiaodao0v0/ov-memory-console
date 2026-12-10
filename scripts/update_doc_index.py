"""把「判定后端已定为生成式大模型」这一结论写进 v2 主文档，并建立文档索引。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def patch_v2() -> None:
    path = DOCS / "DESIGN-project-memory-v2.md"
    text = path.read_text(encoding="utf-8")

    # 1) 顶部状态行
    if "状态：**现行主方案**" not in text:
        text = text.replace(
            "> 阶段：方案梳理，等公司 Jev 部署完成后实施。",
            "> 状态：**现行主方案**（2026-11-26 更新：判定后端已定为**生成式大模型**，"
            "Jev 路线经实测放弃，见 §4.4）\n"
            "> 落点：`viking://resources/projects/`（`resources/tenants/` 已删除）",
            1,
        )

    # 2) §4.4 判定后端选型
    section = '''
### 4.4 判定后端选型（已定：生成式大模型）

判定用哪个模型做，实测过四条路，结论明确。

| 后端 | 本地池命中率 | 公司池命中率 | 同客户相似项目 | 拒绝能力 | 延迟 |
|---|---|---|---|---|---|
| **生成式大模型**（内网 doubao） | **100%**(19/19) | **100%**(20/20) | ✓ 9/9 | ✓ | 5.1s |
| 确定性关键词 | 95% | 未测 | ✓ | ✓ | 0 |
| Jev Choice | 42% | 未测 | ✗ 0/9 | 弱 | 0.3s |
| Jev Noul 逐卡 | — | — | — | ✗ 全 0.99 饱和 | 0.3s |

**为什么放弃 Jev**（证据见 `EXPERIMENT-benchmark-20261126.md` 第七、八章）：

1. 同客户的两个相似项目**完全分不开**（星巴克空值字段 vs 通关状态：0/9），
   而「一个客户多个项目」正是 v2 模型的必然结果
2. `Noul` 对任何候选都给 0.95+，余量 0.00 —— 饱和，无区分度
3. 把整条正文交给他，精确率从 89% 崩到 38%（它在算词语重叠，不是在阅读理解）
4. 公司部署的镜像 `/health` 显示只加载了一个 `multilingual` checkpoint，
   **跑在 CPU 上**，换 `model` 名（large / jev-latest）响应逐位相同 —— 没有更大模型可换

**为什么选生成式大模型**：同一批用例 100% 命中，含盲测（卡片描述去掉技术词、
测试记忆从未读过）也是 100%；同客户两张相似卡 9/9 全对；理由字段可读，
能直接显示在卡片上。

**两个已知限制**：
- **置信度饱和**（0.90~1.00），不能做自动/复核分流 → 落点后一律标「待复核」
- **5.1 秒/次**，只适合增量判定（20 个候选约 20 秒），不适合全量重扫

**待实施**：`decide_memory` 加 `judge_provider` 配置（`genllm` / `jev`），默认 `genllm`。
当前代码仍是 Jev 版，属于待切换状态。

'''

    if "### 4.4 判定后端选型" not in text:
        # 插到 §5 之前
        marker = "\n## 5. 落点四象限"
        if marker in text:
            text = text.replace(marker, section + "---\n" + marker, 1)
        else:
            text = text.rstrip() + "\n" + section

    path.write_text(text, encoding="utf-8")
    print("  v2 主文档已更新（状态行 + §4.4 后端选型）")


def write_index() -> None:
    rows = [
        ("**现行主方案**", "DESIGN-project-memory-v2.md",
         "项目为主角、客户/产品为标签；含判定流程、落点四象限、ACL、UI、判定后端选型"),
        ("**现行实验**", "EXPERIMENT-benchmark-20261126.md",
         "四方案横向对比（生成式大模型 / 关键词 / Jev Choice / Jev Noul），含公司环境盲测"),
        ("现行", "DESIGN-memory-agent.md", "记忆代理 App：一键把 Claude Code / DSH / Codex 指向网关"),
        ("现行", "DESIGN-team-backflow.md", "团队回流：成员经验回灌主账号"),
        ("现行", "DESIGN-pg-storage.md", "账本层 PostgreSQL 设计"),
        ("现行", "IMPL-pg-storage.md", "PG 存储实现与迁移步骤"),
        ("现行", "CODE-MAP.md", "代码地图：四层架构、模块依赖、推荐阅读顺序"),
        ("现行", "ACCESS.md", "各环境访问地址与账号"),
        ("现行", "DEPLOY-company.md", "公司环境部署"),
        ("现行", "部署到K8s.md", "K8s 部署"),
        ("现行", "平台构建配置.md", "平台构建与环境变量"),
        ("现行", "ENVIRONMENTS.md", "环境清单"),
        ("现行", "并发与容量梳理.md", "并发/容量测算"),
        ("现行", "CLIENT-RECIPES.md", "各 AI 客户端配置写法"),
        ("现行", "GUIDE-workbuddy-company-openviking.md", "WorkBuddy 接入公司 OpenViking 指南"),
        ("现行", "VERSIONS.md", "版本速查（由 CHANGELOG 生成，勿手改）"),
        ("现行", "../CHANGELOG.md", "变更记录全文"),
        ("现行", "RELEASE.md", "控制台发版记录"),
        ("现行", "RELEASE-app.md", "记忆代理 App 发版记录"),
        ("参考", "RESEARCH-magpie-deep-dive.md", "外部方案调研"),
        ("参考", "RESEARCH-client-config-hub.md", "客户端配置中心调研"),
        ("参考", "MAGPIE-ADOPTION.md", "调研结论的采纳取舍"),
        ("参考", "TEAM-MEMORY-SCHEME.md", "团队经验管理方案（共享 key + 增量回灌），仍准确"),
        ("参考", "团队记忆治理实施方案.md", "早期团队记忆治理方案"),
        ("参考", "团队记忆功能现状与20人评估.md", "早期 20 人规模评估"),
        ("参考", "BACKFLOW-CHECKLIST.md", "回流上线检查清单"),
        ("参考", "BACKFLOW-TEAM-ROLLOUT-PLAN.md", "回流推广计划"),
        ("参考", "CASE-SHARE-PLAN.md", "案例分享功能方案"),
        ("参考", "COMPILE-PROMPT.md", "提炼提示词"),
        ("参考", "DESIGN-shared-slots.md", "共享槽位设计"),
        ("参考", "DESIGN-derivation-deferred.md", "派生能力延后决策"),
    ]
    stale = [
        ("DESIGN-project-memory-engine.md", "一期租户归集设计（`resources/tenants/` 已删）"),
        ("IMPL-project-memory-engine.md", "一期租户归集实现"),
        ("DESIGN-tenant-memory-phase2.md", "二期规则引擎设计（客户×产品二维）"),
        ("IMPL-tenant-memory-phase2.md", "二期规则引擎实现"),
        ("DESIGN-tenant-rule-acl.md", "「规则=空间」+ 客户×产品分类（ACL 机制已并入 v2）"),
        ("DESIGN-jev-rule-engine.md", "Jev 做语义匹配（实测不可用）"),
        ("EXPERIMENT-attribution.md", "租户维度实验（结论已被推翻）"),
    ]

    lines = [
        "# 文档索引",
        "",
        "> **给人和大模型看的入口。** 改方案前先看这一页，不要顺着文件名瞎读 ——",
        "> 已废弃的文档里有些主张和现行方案**冲突**，读错会污染判断。",
        "> 最近更新：2026-11-26",
        "",
        "## ⚠️ 先看这个：已废弃文档（不要作为实现依据）",
        "",
        "这些文档的核心主张已被推翻，文件开头都有废弃标注。**遇到它们请直接跳过。**",
        "",
        "| 文档 | 废弃原因 | 替代 |",
        "|---|---|---|",
    ]
    for name, reason in stale:
        lines.append(f"| [{name}](./{name}) | {reason} | "
                     f"[DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) |")

    lines += [
        "",
        "## ✅ 现行文档",
        "",
        "| 状态 | 文档 | 内容 |",
        "|---|---|---|",
    ]
    for status, name, desc in rows:
        lines.append(f"| {status} | [{name}](./{name}) | {desc} |")

    lines += [
        "",
        "## 现行方案的边界（2026-11-26）",
        "",
        "| 项 | 结论 |",
        "|---|---|",
        "| 记忆分类 | **项目为主角**，客户/产品是标签（v2） |",
        "| 落点 | `viking://resources/projects/<项目ID>/`；`resources/tenants/` **已删除** |",
        "| 判定后端 | **生成式大模型**（内网 doubao）；Jev 实测不可用，已弃用（保留可切回） |",
        "| 候选怎么挑 | **语义检索**（逐用户检索项目名称+目标，不设扫描上限）；字面关键词已移除 |",
        "| 判定粒度 | 并发 8 路、不设条数上限；单轮 50 秒预算 + 前端自动续判直到判完 |",
        "| 结果可信度 | 模型置信度饱和不可用 → 看**理由**，结果一律标「待复核」 |",
        "| 已实施 | `judge_provider`（默认 `genllm`）、语义检索预筛、并发判定、分轮续判 |",
        "| 未实施 | 聚类建议（从收件箱发现新项目）、后台任务化判定 |",
        "",
        "细节见 [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md)。",
    ]

    (DOCS / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("  docs/README.md 索引已生成")


def main() -> int:
    patch_v2()
    write_index()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
