# 共享槽位方案 v2（Shared Slots）：让 OpenViking 近似具备 MemoryHub 的共享能力

> ⚠️ **已废弃（2026-12-07 标注）**：本文的 `derive` / 共享槽位 / `/api/resync` 等能力**代码已全部移除**（`web/resync.js`、`/api/derive`、`/api/resync` 均不存在）。现行共享方案见 [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md) 与合作共享代码 `src/domain/share.py`。保留原文仅作设计演进记录。

> Status: **草稿 v2.3 · 落点已由实测校正 · 范围收敛为「团队记忆共享」· 未实施**
> 目标读者：方案评审人 / 后续实现者
> v2.3 关键变更：**共享经验落点由 `agent/share` 改为 `resources/share`**（P0 实测证明 agent 下
> 不进默认语义召回）；提炼阶梯整体延后至附录 C；本期只做分享/撤销/对账/审计/读鉴权。
> v2.2：13.1 全部事项定稿，新增 `follow`/`freeze` 语义与提炼溯源信号。
> v2.1：对账改为「正文 hash + 每日巡检」。
> 前置结论：本方案不是复刻 MemoryHub，而是用「登记句柄 + 受控镜像 + 对账」把 OpenViking
> 逼近其 80% 语义。

---

## 1. 背景

### 1.1 现状

OpenViking 的权限模型是**「位置即权限」**：

- 路径本身就是身份，`viking://user/<id>/...` 里的 `<id>` 即属主，判定靠 `namespace_is_accessible`；
- ACL 仅对 `viking://resources` 生效（`storage/acl.py: is_acl_uri`）；
- 无引用/软链接原语，只有 `cp` / `mv`；
- 检索按路径前缀圈范围（`PathScope("uri", root, depth=-1)` over `visible_roots`）；
- `visible_roots` 只有三个根：`viking://resources`、`viking://agent`、自己的 user root。

因此「把某人某条经验共享给团队」的唯一物理手段是**复制进共享区**。副本与源脱钩，必然漂移。

当前外挂（`ov-memory-console`）实现的是**管理员模式**：root key 收割全员 user key → 预览全员私人记忆 → admin key 代写共享区。技术上可行，但：

- 治理不可接受（管理员可读全员隐私、无 owner 授权）；
- 撤销能力缺失（只能删副本）；
- 副本漂移无补偿机制。

### 1.2 目标

用外挂补上 OpenViking 缺失的「共享」语义，对齐 MemoryHub 的以下行为：

| MemoryHub 行为 | 本方案对应能力 |
| --- | --- |
| 资产默认私有 | OpenViking 天生满足，无需实现 |
| 共享是**所有者**的显式动作 | owner 用**自己的 key** 写入，外挂不代操作 |
| 可见性可切换、可撤销 | `shared_assets.status` 状态机 + 删除镜像（`rm` 自带向量清理） |
| 源头更新可传导 | 对账任务 + `follow` / `freeze` 双策略 |
| 提炼升级（promote） | L0→L1→L2→L3 提炼阶梯（§7.6） |
| 操作可审计 | append-only 审计表 |

### 1.3 已确认的设计前提（评审结论）

| 决策 | 结论 | 依据 |
| --- | --- | --- |
| 原始经验落点 | `viking://resources/share/<user>/` | 实测决定：agent 下无法被默认召回 |
| 提炼/技能落点 | 本期不做，见附录 C | 评审决定：先把共享做扎实 |
| 提炼触发 | —（延后） | 评审决定 |
| 待审区 | 不设 | 评审决定 |
| ACL 策略 | **保持默认（不启用）** | 评审决定：测试环境不追求只读约束 |
| 撤销权限 | owner 自己即可 | `rm` 只需 write，实测普通用户可删 |
| 对账口径 | 只算正文 hash，每日巡检 | 实测记忆文件高频重写，元数据占体积约半 |

### 1.4 非目标（明确不做）

- **提炼/技能升级本期不做**，移到附录 C；
- 不做内容零拷贝（架构不支持，见 §10）；
- 不做 Agent 级配装（OpenViking 无 Agent 实体）；
- 不做跨团队共享（`team_id` 单值即可）；
- 不改 OpenViking 服务端任何代码；
- **不做 ACL 精确授权**（作为可选能力保留设计，默认不启用，见 §4.6）。

> 本期只做一件事：**把「团队记忆共享」做扎实**——分享、撤销、对账、审计、读鉴权五件事闭环。

---

## 2. 保真度矩阵

| 能力 | 近似方式 | 保真度 | 主要损失 |
| --- | --- | --- | --- |
| 默认私有 | 复用现有 owner 隔离 | 100% | — |
| 显式共享 | 登记 + 镜像写入 | 90% | 多一次写操作 |
| 撤销生效 | 状态机 + `rm`（自带向量清理） | 90% | 无（实测即时生效） |
| 源头更新传导 | 定时对账 | 75% | 非实时 |
| 冻结快照 | `freeze` 策略（不覆盖） | 70% | 无法回滚任意版本 |
| 提炼升级 | 延后（附录 C） | — | — |
| 审计 | 外挂独立审计表 | 95% | 与 OpenViking 侧日志不互通 |
| 精确授权（ACL） | 目录 ACL `restricted` | 85% | 默认不启用；改授权需 admin + reindex |
| 零拷贝 | — | 20% | 必然是副本 |
| Agent 配装 | — | 0% | 无对应实体 |

---

## 3. 总体架构

```
┌──────────────────────────────────────────────────────────┐
│ 治理层（外挂，SQLite）                                     │
│   shared_assets（句柄）· shared_asset_acl · slots · audit   │
└────────────────────────┬─────────────────────────────────┘
                         │ 编排：写镜像 / 撤销 / 对账 / 提炼 / ACL
┌────────────────────────▼─────────────────────────────────┐
│ 存储与检索层（OpenViking，不改动）                          │
│   resources/share/<user>/**   原始经验（共享层）                │
│   resources/**            提炼产物（doc / wiki / 其他）     │
│   agent/skills/**         提炼产物（技能，注入通道）         │
└──────────────────────────────────────────────────────────┘
```

**核心思想**：OpenViking 只当存储与检索层；「谁共享了什么、给谁看、源头是否变了、提炼到第几级」全部由外挂的登记表承载。这是 MemoryHub `meta_assets` 的迷你版。

---

## 4. 落点设计

### 4.1 三个落点及理由

| 落点 | 内容 | 为什么是这里 |
| --- | --- | --- |
| `viking://resources/share/<user>/` | 原始经验共享 | **唯一同时满足「可被默认召回」+「将来可上 ACL」+「支持 add_resource」的位置** |
| `viking://agent/skills/<name>/` | 技能（本期不做，见附录 C） | 走 `<available-skills>` 清单注入 + SKILL 专用检索范围 |

> `viking://agent/share/**` **已排除**：实测无法进入默认语义召回（见 §4.2），放那里等于"共享了但团队搜不到"。

### 4.2 agent vs resources 能力实测对比

以下均为本机实测（v0.5.2），非推测：

| 操作 | `agent/**`（非 skills） | `resources/**` |
| --- | --- | --- |
| `content/write` 裸写 | ✅ 200 | ✅ 200 |
| `content/read` 读 | ✅ 200 | ✅ 200 |
| `fs/mv` 搬运（两向） | ✅ 200 | ✅ 200 |
| **默认语义召回能否命中** | ❌ **不能** | ✅ **能** |
| 显式 `target_uri` 指定时能否命中 | ✅ 能 | ✅ 能 |
| `add_resource` 解析入库 | ❌ **400** `parent must target resource content` | ✅ 200 |
| 设 ACL | ❌ 不支持（`is_acl_uri` 排除） | ✅ 支持 |
| 普通用户 `reindex` | ❌ 403 | ❌ 403（一样受限） |

**A/B 对照实测（同内容、同标记）**：

| 位置 | 12 秒后默认召回 |
| --- | --- |
| `viking://resources/_p0_control/control.md` | ✅ 命中 score 0.931 |
| `viking://agent/share/_p0_probe/recall-probe.md` | ❌ 连续 60 秒 0 命中（索引已就绪，仅不在默认范围） |

**根因**（`core/retrieval_targets.py: default_target_directories`）：

```python
if context_type == ContextType.SKILL:
    return _dedupe([*_default_skill_targets(ctx), AGENT_SKILLS_ROOT])
return [user_root, "viking://resources"]      # 默认范围只有这两个，不含 agent
```

即：**`viking://agent` 只在"技能"这一种内容类型下被显式纳入检索范围**；其它内容虽然能读写、能索引，但默认召回永远搜不到。

> 重要区分：`visible_roots`（含 agent）决定的是**访问控制**范围，`default_target_directories` 决定的是**检索默认范围**，两者是不同的列表。v2.1 曾把两者混用，导致落点判断错误，此处修正。

**两个关键结论：**

1. `add_resource` 对 agent 的拒绝是**命名空间限制，不是权限限制**——连 root key 也一样被拒。
2. **`agent` 下只有 `skills` 是"检索可达"的**，其他目录都是"路径可达、召回不可达"。

> 补充：`viking://agent` 根下实际已存在 `endpoints`、`payments`、`tools` 等非 `skills` 目录，说明当前版本不拦截此类路径。故 v1 中「规范外路径会被清理」的风险判断过重，予以撤回。

### 4.3 目录结构

```
viking://resources/share/
└── <user_id>/                     # 每人一个目录
    └── <category>/<slug>.md       # 镜像经验（category = experiences/cases/events/...）

viking://agent/skills/<name>/       # 技能（本期不做，见附录 C）
```

### 4.4 写入权限与隔离

默认 ACL 关闭状态下：**任何成员对 `resources/share/**` 与 `resources/**` 均可读写删**（`is_accessible` 对两者恒返回 True）。

隔离只能靠**目录约定 + 外挂侧校验**（登记表里 `owner_user_id` 决定谁能撤销），**不靠 OpenViking 权限**。

这是本方案接受的显式取舍：简单，但无强制力。

### 4.5 槽位（可选能力，默认关闭）

若将来要启用「每人只能写自己目录、他人只读」，需由 admin 预置目录 ACL：

```json
{
  "uri": "viking://resources/share/<user>",
  "acl_mode": "restricted",
  "entries": [
    { "principal": "user:<user>", "level": "write" },
    { "principal": "user:*",      "level": "read"  }
  ]
}
```

前提条件（缺一不可）：

1. 账号 `acl.enabled = true`（`PATCH /api/v1/admin/accounts/{id}/settings`）；
2. 目录由 admin 预置——因为设 ACL 要求 `role == admin`，且 `restricted + user:* read` 的目录**普通用户写入会 403**，必须显式给 owner `write`；
3. 改授权后**必须 admin 触发 reindex** 才在检索层生效（见 §8）。

### 4.6 提炼产物是否会被召回

`resources/<owner>/` 位于 resources 下，会被语义索引与召回。这是**期望行为**——提炼产物的目的就是被团队召回。无需额外隔离处理。（原 v1 的 `_candidates` 待审区已按评审决定取消，见 §7.6。）

---

## 5. 数据模型（SQLite）

```sql
-- 句柄：一次共享 = 一行
CREATE TABLE shared_assets (
  share_id      TEXT PRIMARY KEY,          -- uuid4
  owner_user_id TEXT NOT NULL,             -- 谁能撤销/改授权
  asset_type    TEXT NOT NULL,             -- experiences|cases|events|entities|preferences|note
  src_uri       TEXT NOT NULL,             -- 源记忆路径（user/<id>/memories/...）
  src_hash      TEXT NOT NULL,             -- sha256，治漂移
  src_version   INTEGER NOT NULL DEFAULT 1,
  share_path    TEXT NOT NULL,             -- 原文镜像：resources/share/<owner>/...
  status        TEXT NOT NULL DEFAULT 'active',  -- active|stale|revoked
  sync_policy   TEXT NOT NULL DEFAULT 'follow',  -- follow|freeze
  shared_at     TEXT NOT NULL,
  synced_at     TEXT NOT NULL,
  revoked_at    TEXT,
  last_used_at  TEXT,
  usage_count   INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX ux_shared_active
  ON shared_assets(owner_user_id, src_uri)
  WHERE status <> 'revoked';

-- 提炼产物登记（derived_assets）本期不建表，见附录 C

-- 授权明细（仅 ACL 启用时使用）
CREATE TABLE shared_asset_acl (
  id           TEXT PRIMARY KEY,
  share_id     TEXT NOT NULL REFERENCES shared_assets(share_id) ON DELETE CASCADE,
  subject_type TEXT NOT NULL,              -- user|group
  subject_id   TEXT NOT NULL,
  level        TEXT NOT NULL,              -- read|write
  granted_by   TEXT NOT NULL,
  created_at   TEXT NOT NULL
);

-- 审计（append-only，不提供更新/删除接口）
CREATE TABLE share_audit (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts       TEXT NOT NULL,
  actor    TEXT NOT NULL,
  action   TEXT NOT NULL,   -- share|revoke|resync|derive|approve|grant|revoke_grant
  ref_id   TEXT,            -- share_id 或 derived_id
  ok       INTEGER NOT NULL,
  detail   TEXT NOT NULL    -- JSON：入参摘要 + 结果
);
```

`slots` 表在 ACL 默认关闭的路线下不需要，仅 §4.5 启用时引入。

---

## 6. 接口设计

外挂继续用 stdlib `http.server`，新增以下路由（现有 `/api/memories`、`/api/publish` 保留为兼容视图）。

| 方法 | 路径 | 身份 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/health` | 任意 | 服务端/账号/共享区/ACL 状态 |
| GET | `/api/users` | 任意 | 成员清单（不含 key） |
| GET | `/api/memories?user=&category=` | 任意 | 记忆列表，**默认 `category=cases`**；带 `shared`/`share_id` 状态；`category=all` 取全部 |
| GET | `/api/content?user=&uri=` | 任意 | 读个人记忆正文（限该用户 `memories/` 前缀） |
| POST | `/api/share` | owner | `{user, uris[], policy?, with_linked?}` → 共享；**case 默认连带关联经验** |
| POST | `/api/share/revoke` | owner（控制台代行并留痕） | `{share_id}` → 撤销（删镜像，无需 reindex） |
| GET | `/api/shares?owner=&include_revoked=` | 任意 | 共享清单（含状态、版本、来源） |
| GET | `/api/share/content?share_id=` | 任意 | **查看某条共享的副本正文**；已撤销返回 `content=null` + `note` |
| POST | ~~`/api/resync`~~ | 任意 | ~~`{share_id?, dry_run?}` 对账~~（0.57.2 随「对账」页一起下线） |
| GET | `/api/audit` | admin | 审计查询 |

### 6.1 身份模型

**成员用自己的 key 登录，控制台不再持 root key 收割。**

```
成员 → POST /api/session/login {key}
       → 控制台 GET /health（带该 key）→ {account_id, user_id, role}
       → 会话内保存该 key（仅内存，不落盘）
       → 后续所有操作用该 key 调用
```

- 外挂只在「复核通过后 promote 技能」和「ACL/reindex」时需要 admin key，可只留在管理员机器；
- 普通成员实例完全不需要 root key。

---

## 7. 核心流程

### 7.1 分享

```
1. 校验会话 user_id == src_uri 的属主段（viking://user/<id>/ 前缀比对）
2. 本人 key 读源正文 → content/read
3. 计算 src_hash = sha256(正文)
4. 查重：对 resources/share/<owner>/ 做 search/find
     > 0.95 → 拒绝（返回既有 share_id）
     0.8~0.95 → 标记 needs_confirm，界面二次确认
5. 敏感信息扫描（正则：AKIA/sk-/ghp_/BEGIN PRIVATE KEY/手机号/邮箱/内网地址）
     命中 → 默认阻断，可强制覆盖但记审计
6. 写镜像：content/write（本人 key，wait=false）
     front-matter：share_id / owner / src_uri / src_hash / version / shared_at
7. 插 shared_assets（status=active）
8. 写审计
```

**注意：不需要调用 reindex。** `content/write` 自身触发语义与向量更新（`semantic_status: queued`）。

### 7.2 撤销

```
1. 校验会话 user_id == owner_user_id
2. status → revoked，记 revoked_at
3. 删镜像：DELETE /api/v1/fs?uri=<share_path>&recursive=true
4. 写审计
```

**不需要 reindex，也不需要 admin。** 依据（源码注释）：

```
Delete file/directory + recursively update vector index.
Acquires a path lock, deletes VectorDB records, then FS files.
```

`rm` 会先删向量记录再删文件，且递归处理子树。

**实测生效时间（P0-②，v0.5.2，两次测量）**：

| 时点 | 现象 |
| --- | --- |
| 删除后立即 | 文件 404、目录已空，但检索**仍命中 1–2 条** |
| 残留物是什么 | 父目录的 `.overview.md` / `.abstract.md`（目录摘要），不是副本正文 |
| 约 40–60 秒后 | 摘要被语义层自动刷新（`trigger: parent_refresh`），检索归零 |

结论：**撤销是"约 1 分钟内生效"，不是立即生效，但也不需要人工 reindex。** 界面提示应为"约 1 分钟后完全不可召回"，不能宣称立即消失。

撤销前可能因 pathlock 返回 409，需退避重试（见 §9）。实测写后立即删除会连续 409，控制台对删除单独配了更长重试预算（6 次 × 递增 3s）。

> **删目录的坑（实测）**：删除 `resources/share` 后它可能"再次出现"——语义队列里还排着旧的父目录刷新任务，跑完会把 `.abstract.md` / `.overview.md` 写回该路径，从而重建目录。**正确做法是等 Semantic 队列空闲后再删**，而不是立刻重试。控制台的撤销只删**单条文件**，不受此影响。

### 7.3 对账（治漂移）

**实测依据**：记忆文件会被反复重写。alice 的 713 个记忆文件中，experiences 有 **91%**（177/195）已更新到 v2 以上，最高 v9；entities 89%，最高 v23。但版本膨胀主要来自**元数据**（`links` / `backlinks` 累积），元数据占文件体积中位数约 **49%**（v9 样本达 57%）。

因此**不能用整文件 hash 判定漂移**，否则 backlink 抖动会反复触发无意义重写。

```
hash 口径：只算正文（截到 <!-- MEMORY_FIELDS 之前的部分）

触发：每日一次巡检 + 界面手动刷新（不挂高频定时器）
范围：status ∈ {active, stale}

for each share:
  raw  = content/read(src_uri, owner_key)
  body = raw 截断至 "<!-- MEMORY_FIELDS"
  h    = sha256(body)
  记录 src_version（从 MEMORY_FIELDS 解析，仅用于展示）

  if h == src_hash:
      continue                      # 正文未变，即使文件被重写过也不动
  if sync_policy == 'follow':
      重写 share_path（src_version+1，更新 front-matter）
      更新 src_hash / synced_at；status → active
  if sync_policy == 'freeze':
      仅 status → stale（不动内容）
      首次转 stale 通知 owner
```

`follow` 近似「永远最新」；`freeze` 为本方案新增档位（MemoryHub 无此能力）。

成本估算：195 条 experiences ≈ 195 次 `content/read`，单次毫秒级，每日一次可忽略。

### 7.3.1 已知的源文件重写行为（实测）

| 现象 | 数据 | 对设计的影响 |
| --- | --- | --- |
| experiences 被重写 | 91%（177/195），最高 v9 | 漂移真实存在，对账必要 |
| entities 被重写 | 89%（48/54），最高 v23 | 实体类会持续追加事实 |
| cases 稳定 | 1%（2/159） | 几乎不需对账 |
| events 稳定 | 6%（7/120） | 按日期分目录，天然不重写 |
| 元数据占比 | 中位数 49% | 必须按正文算 hash |
| mtime 不可用于判断是否更新 | 只反映最后一次重写 | 不要用 mtime 做变更检测 |

### 7.4 谁能看

默认路线：**外挂不参与读时鉴权**，任何成员都能读 `resources/share/**` 与 `resources/**`。

启用 ACL 路线（§4.5）后：由 OpenViking 的 `visible_roots` + 目录 ACL 决定，外挂仍不参与判定。

### 7.5 管理员可见范围

默认**只能看共享区**，看不到任何私人记忆。

保留「全域预览」为显式开关（`config.admin_full_scan=true`）：开启时界面常驻告警、每次读私人记忆强制写审计，仅排障时使用。

### 7.5.1 记忆分类的父子关系（实测，影响共享粒度）

实测 alice 的 475 条实体记忆后确认，三类记忆不是平行的：

```
case（父，容器）──links[related_to]──→ experience（子，内容）
                                    └→ trajectory（原始轨迹）
experience ──backlinks──→ 指回 case（自动生成的反向索引）
```

| 事实 | 数据 |
| --- | --- |
| case 的 links 指向 experience | 277 条 |
| case 的 links 指向 trajectory | 181 条 |
| case 自身的 backlinks | **恒为空**（它是根） |
| 有回指 case 的 experience | 184 / 202（91%） |
| 有 experience 关联的 case | 159 / 162（98%） |
| 每个 case 平均关联 | 1.71 条 experience（最多 7） |

版本差异（container 稳定、content 易变）：case 最高 v2，experience 最高 **v9**。

**因此共享时必须连带**：只共享 case 不带 experience，团队拿到的是"没有做法的空壳"。

### 7.5.2 共享 case 时自动连带关联经验（已实现）

```
POST /api/share { user, uris[], with_linked=true }
  → case 解析 MEMORY_FIELDS.links[]，取出指向 experiences 的 to_uri
  → 与显式传入的 uris 合并去重后逐条共享
  → 返回 { requested, expanded, auto_linked[] }
```

`with_linked=false` 可关闭（默认开）。实测：共享 1 个 case → expanded=3（自动带 2 条经验）。

**注意：解析链接必须用 `content/read?raw=true`。** 默认读取会剥掉 `MEMORY_FIELDS` 块（实测默认 1164 字 / raw 4984 字），拿不到 `links` 与真实 `version`。写入副本时仍用剥离后的正文，不把元数据带进共享区。

### 7.5.3 列表默认只显示 case

`GET /api/memories?user=X` 默认 `category=cases`，可通过 `category=experiences|events|entities|all` 切换。

理由：case 是父、experience 挂在它下面，平铺混列会让人从 162 条 case + 202 条 experience 里挑，实际只需先挑 case。event 属于"可选留档"，不作为默认视图。

### 7.6 提炼阶梯（本期不做）

> **本期范围外。** 评审决定：先把「团队记忆共享」做扎实，提炼（L1→L2→L3）以后再上。
> 设计草案已保留在**附录 C**，届时直接取用，不影响本期实现。

本期交付到 L1 为止：

```
L0 原始经验    viking://user/<id>/memories/experiences/x.md     个人私有
      │ 共享（§7.1）
L1 共享经验    viking://resources/share/<user>/x.md             全员可召回  ← 本期终点
```

---

## 8. 索引语义：reindex 什么时候真的需要

这一节是 v2 新增，用于纠正 v1 中「撤销需重索引」的错误表述。

### 8.1 索引被哪些功能消费

| 消费方 | 用途 |
| --- | --- |
| `search/find`、`search/search`、`search/recall` | 语义召回，返回 uri + 摘要 |
| `fs/ls`、`fs/tree` 的 abstract / overview | 目录摘要与 L0/L1 分层 |
| `skills/find` | 技能语义检索 |

`<available-skills>` 清单注入**不走索引**（走文件系统扫描），因此技能上架/下架不受索引影响。

### 8.2 五种失效场景

| 场景 | 需要 reindex | 原因 |
| --- | --- | --- |
| **① 改了 ACL 权限** | **必须** | 见 §8.3 |
| ② 正常删文件 | **不需要** | `rm` 自带向量清理 |
| ③ 绕过 API 直接改磁盘文件 | 需要 | 内容与向量不一致 |
| ④ 孤儿向量（删除中断 / `no_vector=true`） | 需要 | 残留记录会命中已删内容 |
| ⑤ 换 embedding 模型或维度 | 需要（全量） | 向量空间变化 |

### 8.3 为什么「改 ACL」必须 reindex

ACL 的授权信息被**反规范化写进了索引记录**：

```python
# 索引记录字段（编码为 mask:principal）
acl_direct_grants     = "7:user:bob"
acl_inherited_grants  = "1:user:*"

# 检索时按它过滤
In("acl_direct_grants", read_grants)
```

而 `set_acl` 只改 ACL 存储，**完全不触碰索引**。

后果——权限变更后、reindex 之前会出现"半失效"：

| 动作 | 结果 |
| --- | --- |
| 直接读正文 `content/read` | ✅ 立即被拒（实时 ACL 判定） |
| 语义召回 `search/find` | ❌ **仍能命中并返回摘要**（索引里是旧 token） |

### 8.4 角色限制

```python
# _authorize_reindex_uri
if ctx.role != Role.USER:
    return uri
# 否则：必须是自己 user 命名空间，否则 403
```

实测：普通用户对 `viking://resources/**` 发起 reindex → **403 `USER can only reindex their own user namespace`**，对 `agent/**` 同理。

**结论：任何共享区的 reindex 都必须由 admin/root 触发。**

### 8.5 对本方案的直接影响

| 动作 | 需要 reindex | 需要 admin |
| --- | --- | --- |
| 分享（写镜像） | 否 | 否 |
| **撤销（删镜像）** | **否** | **否** |
| 改共享内容（对账重写） | 否 | 否 |
| 提炼产物写入 | 否 | 否 |
| **改授权范围（ACL）** | **是** | **是** |

即：**owner 能自助撤销；只有"调整谁能看"才需要 admin 介入。** 而 ACL 默认关闭时，后者根本不发生。

---

## 9. 实测约束（必须写进实现）

以下均为本机实测结论，不是推测：

| 约束 | 表现 | 对策 |
| --- | --- | --- |
| pathlock 超时极短 | 约 17ms，并发写/删返回 `409 Resource is being processed` | 全链路指数退避重试（建议 4 次，0.8s 起步） |
| `wait=true` 必超时 | 同步等语义处理，客户端超时 | 一律 `wait=false` |
| 写后立即读写会失败 | 语义处理持锁可达数十秒 | 对账与撤销前先探测可写性 |
| `add_resource` 不能写 agent | 400 `parent must target resource content` | 提炼产物落 resources；agent 下只裸写 |
| `add_resource` 要求 parent 存在 | 不存在则 404 `Resource not found` | 先 `fs/mkdir` 再写入 |
| ACL 需 admin | 普通用户设 ACL → 403 | 槽位预置（§4.5） |
| 账号 ACL 总开关 | 关闭时 ACL 完全不生效，全员可读写 | 默认路线即接受此状态 |
| 普通用户不能 reindex 共享区 | 403 | 索引维护归 admin |
| events 按日期嵌套 | `fs/ls` 非递归只返回年份目录 | 统一用 `fs/tree` + 过滤 `isDir` |
| tag 不可靠 | 文件语义未就绪时 `set_tags` 被 skip | 溯源只写 front-matter，不用 tag |
| 删除需 `recursive` | 否则 400 | 删目录一律带 `recursive=true` |

---

## 10. 无法近似的部分（如实声明）

1. **零拷贝**：镜像始终是副本。`src_hash` + 对账只能缩短漂移窗口，不能消除。
2. **Agent 级配装**：OpenViking 无 Agent 实体。最接近的替代是 `peers/<repo>` 目录或 gateway key 绑定的 user，粒度粗。
3. **任意版本回滚**：snapshot 未启用，`freeze` 只是「不覆盖」，无法回到历史某一版。
4. **内容级 ACL**：授权粒度是目录，同一目录内无法对单文件再细分。
5. **默认路线下的隔离强度**：ACL 关闭时，"每人只能改自己的"只是目录约定，没有强制力，任何人可删任何共享内容。

> v1 中「撤销即时性依赖重索引」已证伪，本版删除该条。

---

## 11. 分阶段实施计划

| 阶段 | 内容 | 验收标准 |
| --- | --- | --- |
| **P0 前置验证（已完成）** | ① `resources` vs `agent` 默认召回差异（✅ §4.2）；② 撤销后召回何时归零（✅ §7.2，约 1 分钟）；③ 正文 hash 与 version 相关性（✅ §7.3.1 版本统计） | ①②③ 均已回写文档 |
| **P1 鉴权与落点** | `/api/session/login`、`resources/share/<user>` 目录初始化 | 成员可写自己目录、可读他人共享；管理员无需 root key |
| **P2 分享与撤销** | `shared_assets`、`/api/share`、`/api/share/revoke`、front-matter | 分享→他人可召回；撤销→约 1 分钟后不可召回 |
| **P3 对账** | `/api/resync`、每日巡检、`follow`/`freeze` | 改源内容后 follow 自动追平；freeze 仅标 stale |

**本期范围：P0 收尾 + P1 + P2 + P3。** P1+P2 完成即具实用价值。
提炼阶梯（原 P4/P5）**延后**，见附录 C。

---

## 12. 风险与回滚

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| ACL 关闭下误删共享内容 | 高 | 对账任务记录每次分享的 hash，可用于恢复；建议后续启用只读槽位（§4.5） |
| 对账任务误写 | 中 | 默认 `dry_run`；软删先标 revoked 观察 24h |
| 中央 SQLite 丢失 | 中 | 每日备份；镜像 front-matter 可作重建依据 |
| 成员 key 泄露 | 中 | 会话仅内存持有；支持主动登出销毁 |

回滚路径：停用外挂即可。OpenViking 侧只留下 `resources/share/**` 与 `resources/**` 的普通文件（本期不写 `agent/skills`），按目录删除即可完全清除。

---

## 13. 评审结论

### 13.1 已定

| 事项 | 结论 |
| --- | --- |
| 待审区 | **不设**（原 `_candidates` 取消） |
| 提炼触发 | **手动选材**，不做自动聚合/定时 |
| 提炼产物落点 | `resources/<来源人>/`，doc / wiki / other 由人指定 |
| 技能上架 | 仅 admin 可通过控制台触发；OpenViking 侧本身无角色限制，无法阻止绕过 |
| ACL | 保持默认关闭，§4.5 仅作可选能力保留 |
| 对账口径 | 只算正文 hash；每日巡检 + 手动刷新 |
| 对账默认策略 | **`follow`**（自动追平），单条可切 `freeze` |
| 敏感信息命中 | **默认阻断**，可强制覆盖但必须记审计 |
| 管理员全域预览 | **保留该能力**，默认关闭，排障时显式开启（`config.admin_full_scan`） |
| L2 重提炼命名 | **路径覆盖 + `derived_version` 递增**（引用不失效，历史可追溯） |
| 撤销 | owner 自助，删文件即可，无需 reindex / admin |

### 13.2 `follow` / `freeze` 语义（供实现者对齐）

| 值 | 源正文变化时的行为 | 适用 |
| --- | --- | --- |
| `follow`（默认） | 立刻重写共享副本，团队看到最新版 | 工具用法、踩坑记录、排障步骤 |
| `freeze` | **不写**，仅 `status → stale` 并通知 owner 确认 | 结论性文档、决策记录、对外发出过的内容、审计留档 |

存在的意义：`follow` 会让 owner 的后续改动静默生效于团队副本；`freeze` 是这条路径的刹车——宁可团队看到旧版，也不让未确认的改动直接生效。

---

## 附录 A：OpenViking 侧 API 对照

| 用途 | 接口 |
| --- | --- |
| 身份校验 / 取 user_id | `GET /health` |
| 列源记忆（含深层目录） | `GET /api/v1/fs/tree?uri=&level_limit=9&node_limit=2000` |
| 读正文 | `GET /api/v1/content/read?uri=` |
| 写共享镜像 | `POST /api/v1/content/write`（`wait=false`） |
| 删除（自带向量清理） | `DELETE /api/v1/fs?uri=&recursive=true` |
| 建目录 | `POST /api/v1/fs/mkdir` |
| 解析入库（仅 resources） | `POST /api/v1/resources`（`path` 或 `temp_file_id`，parent 需已存在） |
| 上传临时文件 | `POST /api/v1/resources/temp_upload`（multipart） |
| LLM 蒸馏 / 生成 Wiki | `POST /api/v1/compile` |
| 安装技能 | `POST /api/v1/skills`（`target_uri` ∈ {用户 skills 根, `viking://agent/skills`}） |
| 查重 | `POST /api/v1/search/find` |
| 重索引（需 admin） | `POST /api/v1/content/reindex` |
| ACL 读写 | `PUT/GET /api/v1/acl`（仅 resources，需 admin） |
| 账号 ACL 开关 | `GET/PATCH /api/v1/admin/accounts/{id}/settings` |

## 附录 B：变更记录

### v1 → v2

| 项 | v1 | v2 |
| --- | --- | --- |
| 原始经验落点 | `resources/shared/<slot>/` | `resources/share/<user>/` |
| 提炼产物 | 未定义 | 新增 L0→L3 阶梯（§7.6），形态含 doc/wiki/skill/其他 |
| 撤销是否需 reindex | 需 | **不需要**（`rm` 自带向量清理） |
| 撤销是否需 admin | 需 | **不需要** |
| 改授权是否需 admin | 未区分 | **需要**（ACL + reindex） |
| ACL 定位 | 核心能力 | **可选能力，默认关闭** |
| 「非规范路径会被清理」 | 列为风险 | **撤回**（实测已存在同类目录） |
| `add_resource` 限制 | 未记录 | 补入（agent 不可用、parent 需存在） |

### v2 → v2.1

| 项 | v2 | v2.1 | 依据 |
| --- | --- | --- | --- |
| 对账 hash 口径 | 整文件 | **只算正文** | 元数据占文件体积中位数 49%，backlink 抖动会误判 |
| 对账频率 | 10 分钟定时 | **每日 + 手动刷新** | 正文真变化频率远低于文件重写频率 |
| 源更新假设 | 隐含"可能更新" | **实测确认高频重写**：experiences 91% ≥v2（最高 v9）、entities 89%（最高 v23） | 713 个记忆文件版本统计 |
| 待审区 `_candidates` | 有 | **取消** | 评审决定 |
| 提炼触发 | 未明确 | **手动选材** | 评审决定 |
| 提炼产物落点 | `<按形态决定>` | **`resources/<owner>/`** | 评审决定：按来源人 |

### v2.1 → v2.2

| 项 | v2.1 | v2.2 | 依据 |
| --- | --- | --- | --- |
| 对账默认策略 | 待决 | **`follow`**，单条可切 `freeze` | 评审决定 |
| 敏感信息命中 | 待决 | **默认阻断** + 可强制覆盖（记审计） | 评审决定 |
| 管理员全域预览 | 待决 | **保留能力**，默认关闭 | 评审决定 |
| L2 重提炼命名 | 待决 | **路径覆盖 + `derived_version` 递增** | 评审决定 |
| 提炼产物溯源 | 仅记 source_shares | 增记 **`src_version` / `src_hash`**，并派生"该重提炼了"信号（§7.8） | experiences 91% 重写率 |
| `follow`/`freeze` 说明 | 一句话带过 | 独立成 §13.2，附适用场景 | 评审提出需明确语义 |

### v2.2 → v2.3（本轮）

| 项 | v2.2 | v2.3 | 依据 |
| --- | --- | --- | --- |
| 原始经验落点 | `agent/share/<user>/` | **`resources/share/<user>/`** | **P0 实测：agent 下内容不进默认语义召回**（§4.2） |
| 召回可达性判断 | 依据 `visible_roots`（含 agent）推断"可召回" | **修正**：`visible_roots` 是访问控制范围，`default_target_directories` 才是检索范围，后者不含 agent | 源码 `core/retrieval_targets.py` + A/B 对照 |
| 提炼阶梯（L0→L3） | 本期范围（P4/P5） | **整体延后**，移入附录 C | 评审决定：先把共享做扎实 |
| `derived_assets` 表 | 主表 | **本期不建**，移入附录 C | 同上 |
| `/api/derive` 接口 | 本期 | 移入附录 C | 同上 |

---

## 附录 C：提炼阶梯

> **本期不实现**，已独立成文：[`DESIGN-derivation-deferred.md`](DESIGN-derivation-deferred.md)
> （含 L0→L3 阶梯、compile/add_skill 接入、产物溯源与「该重提炼了」信号）