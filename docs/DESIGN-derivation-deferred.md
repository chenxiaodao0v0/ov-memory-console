# 提炼阶梯（延后设计草案）

> Status: **延后 · 不属于本期范围** · 未实施
> 归属：`DESIGN-shared-slots.md` 的附录 C，因主文档行数超限而独立成文。
> 前置条件：先把「团队记忆共享」（分享/撤销/对账/审计）跑稳，再启动本设计。

## C.0 说明

> 保留设计草案，待共享链路稳定后再启动。以下内容**不属于本期范围**。

### C.1 阶梯

```
L0 原始经验    viking://user/<id>/memories/experiences/x.md     个人私有
      │ 共享（§7.1）
L1 共享经验    viking://resources/share/<user>/x.md             全员可召回   ← 本期终点
      │ 提炼：多人经验聚合（手动选材）
L2 蒸馏产物    viking://resources/<owner>/                      按形态落位
      │   ├─ doc   ：主题文档 / 决策记录
      │   ├─ wiki  ：调 /api/v1/compile 生成互链 Wiki（L0/L1/L2 分层摘要）
      │   └─ other ：清单、检查表、模板等任意 markdown 资产
      │ 提炼：转成可执行技能（可选进阶）
L3 可执行技能  viking://agent/skills/<name>/SKILL.md            注入通道，全队自动可见
```

触发方式：手动选材（不做自动聚合、不做定时提炼）。

### C.2 实现要点

1. **L1→L2 不自研 LLM**：`POST /api/v1/compile` 已内置蒸馏能力（`can_create=true`，生成互链 Wiki + L0/L1/L2 摘要）。
2. **L2 落点按来源人**：`resources/<owner_user_id>/<topic>.md`；多来源共同提炼归发起人，`source_shares` 记全来源。
3. **不设待审区**：技能上架门由接口鉴权承担——`kind=skill` 仅 admin 可调，直接 `add_skill(target_uri="viking://agent/skills")`。
4. **治理提醒**：`agent/skills` 下的技能会在每个成员会话启动时注入 `<available-skills>`；OpenViking 侧对 `agent/skills` 写入**不设角色限制**，任何登录成员都能写。外挂只能在接口层把关，无法阻止有人直接调 API 绕过。

### C.3 产出形态与落点

| `kind` | 落点 | 谁可触发 |
| --- | --- | --- |
| `doc` | `resources/<owner>/<topic>.md` | owner |
| `wiki` | `resources/<owner>/<topic>/` | owner |
| `other` | `resources/<owner>/<name>.md` | owner |
| `skill` | `agent/skills/<name>/SKILL.md` | 仅 admin |

### C.4 数据模型（届时再建）

```sql
CREATE TABLE derived_assets (
  derived_id      TEXT PRIMARY KEY,
  owner_user_id   TEXT NOT NULL,
  kind            TEXT NOT NULL,                 -- doc|wiki|skill|other
  content_uri     TEXT NOT NULL,
  source_shares   TEXT NOT NULL,                 -- JSON：[{share_id, src_uri, src_version, src_hash}]
  derived_version INTEGER NOT NULL DEFAULT 1,    -- 同 topic 重提炼递增
  needs_rederive  INTEGER NOT NULL DEFAULT 0,    -- 源 version 已超前时置 1
  created_at      TEXT NOT NULL
);
```

### C.5 产物溯源与「该重提炼了」信号

动因：实测 experiences 有 91% 会被重写（最高 v9）。基于 v3 提炼的团队文档，源可能明天就到 v5，若不记录基准版本，团队会长期使用旧经验整理出的结论而无从察觉。

产物 front-matter 记录：

```yaml
---
title: <topic>
derived_id: <uuid>
derived_by: <user_id>
kind: doc|wiki|other|skill
derived_version: 1
sources:
  - share_id: <id>
    src_uri: viking://user/<u>/memories/experiences/x.md
    src_version: 3            # 提炼时源的 MEMORY_FIELDS.version
    src_hash: <正文 hash>
created_at: <iso>
---
```

判定（并入每日对账）：回源比对当前 `version`，若 > 记录的 `src_version` → 标 `needs_rederive=true`，界面提示"本文基于旧版经验，建议重提炼"。

用 version 而非正文 hash 作信号是有意的：提炼是跨多条经验的语义聚合，源正文小幅改动未必需要重提炼，version 递增更不容易刷屏，是否重提炼由人判断。