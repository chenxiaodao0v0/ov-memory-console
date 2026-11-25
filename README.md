# OpenViking 共享记忆控制台

外挂式控制台：以管理员视角读取**全员的个人记忆**，批量挑选后把副本写进团队共享区（`viking://resources/`），让团队语义召回得到同一份经验。

> **文档索引**
> - 本文 = 当前已实现版本（v1，管理员模式）
> - [`docs/DESIGN-shared-slots.md`](docs/DESIGN-shared-slots.md) = 下一版设计（v2，owner 模式 + 提炼阶梯），**未实施**

## 为什么需要它

OpenViking 当前版本（v0.5.2 / v0.5.3）没有"共享个人记忆"的原语，不是权限没开，而是架构上没有：

1. 可见范围只有三个根：`viking://resources`、`viking://agent`、自己的 `viking://user/<id>/`（`core/namespace.py: visible_roots`）。
2. ACL 只对 `viking://resources` 生效（`storage/acl.py: is_acl_uri`），个人记忆**不可授权**，纯靠 owner 隔离。
3. skills 有 `viking://agent/skills` 共享位，memories 没有。

所以"共享记忆"唯一实现方式是**把内容复制进 resources**。本工具就是补这个缺失的 promote 操作。

## 三种身份，各管一段（务必按此分工，否则 403）

| 操作 | 使用身份 | 原因 |
| --- | --- | --- |
| 列账号 / 列用户 / 取 user key | **root key** | 只有 root 能访问 `/api/v1/admin/**` |
| 列某个人的记忆、读其正文 | **该用户自己的 key** | root 被硬禁数据面；admin 也读不到别人的个人记忆 |
| 写共享区、设置 ACL | **admin key** | `has_implicit_manage` 要求 `role == admin` |

root key 与各用户 key 只在服务端进程内使用，浏览器拿不到任何密钥。控制台只监听 `127.0.0.1`。

## 运行

**前置：一个 PostgreSQL**（账本层，13 张表）。本地起库一条命令：

```bash
docker run -d --name ovpg-local -e POSTGRES_USER=ovconsole -e POSTGRES_PASSWORD=ovconsole \
  -e POSTGRES_DB=ov_console -p 55432:5432 -v ovpg-local-data:/var/lib/postgresql/data \
  postgres:16-alpine
python scripts/init_db.py --dsn postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console
python scripts/migrate_sqlite_to_pg.py --dsn postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console  # 从旧 SQLite 搬数据，首次才需要
```

```powershell
cd ov-memory-console
$env:OV_ROOT_KEY = "<root key>"          # 或写进 config.json 的 root_key
$env:OV_DB_URL   = "postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console"
python app.py
# 打开 http://127.0.0.1:8765/
```

配置文件：`config.json`，当前指向本地实例（`http://localhost:1933`，账号 `demo`）。换成别的部署时改 `server_url` / `account_id` 即可，模板见 `config.example.json`；`OV_CONSOLE_CONFIG` 可指定其他配置文件。

**存储**：账本（团队 / 成员 / 共享登记 / 回流队列 / 副本台账 / 提炼记录 / 归集批次 / 搬运台账 / 代理期望态）全在 PostgreSQL；记忆正文仍在 OpenViking。`db_url` 留空不会偷偷回落到文件，而是降级启动、`/api/health` 返回 503 并说明原因。详见 [DESIGN-pg-storage.md](./docs/DESIGN-pg-storage.md)。

单测也需要一个 PG（自动派生 `ov_console_test` 库）：

```powershell
$env:OV_DB_URL = "postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console"
python -m unittest discover -s test -v
```


## 使用流程

1. 左侧选成员 → 中间列出该成员全部记忆（含 events 的 `年/月/日` 深层目录）
2. 每条记忆右侧有一个状态开关：
   - **私有**（灰色）——点一下即共享
   - **已共享**（绿色）——点一下即收回
3. 也可以先用复选框多选，再点「共享选中项」批量共享
4. 列表顶部会显示 `已共享 N` 计数，一眼看出这个人的经验共享了多少

共享后其他成员做正常语义检索即可召回（实测跨用户命中 score 0.90+）。

其他按钮：

- **共享清单**：查看所有共享（含已撤销）。每条支持：
  - **查看** —— 就地展开副本正文（已撤销的显示"副本已删除"）
  - **撤销** —— 删除副本并置 revoked
- **对账**：比对源记忆与共享副本的**正文 hash**（默认 dry-run，只报告不写入）

### 撤销

删镜像文件即可，**不需要 reindex、不需要 admin**。但要注意：实测撤销后检索要**约 1 分钟**才完全归零（期间残留的是父目录摘要 `.overview.md`，不是副本正文）。

### 对账说明

记忆文件会被反复重写（实测 experiences 有 91% 更新到 v2 以上，最高 v9），但**主要变的是元数据**（`links`/`backlinks`，占文件体积中位数约 49%）。所以对账**只算正文 hash**，避免 backlink 抖动导致共享副本被无意义重写。

每条共享副本都带溯源 front-matter：

```yaml
---
share_id: <id>
owner: <来源用户>
src_uri: viking://user/<id>/memories/...
src_hash: <正文 sha256>
src_version: <源的经验版本号>
shared_at: <首次共享时间>
synced_at: <最近同步时间>
synced_by: ov-memory-console
---
```

## 团队是什么（面板上的三个词）

| 面板上的词 | 含义 | 存在哪 |
| --- | --- | --- |
| **团队名** | 用户组的名字，例：研发团队 | `teams.name` |
| **团队代号** | 团队记忆空间的主人在 OpenViking 里的用户，例：`TeamRD` | `teams.memory_user` |
| **团队 key** | 成员凭它加入团队（网关生成，`ovgw_` 开头） | `teams.gateway_key`，详情页可显示/复制 |

**新建团队 = 开通一个团队标识用户**：填团队名（用户组名）+ 团队标识，控制台自动完成
「建 OpenViking 用户 → 签发团队 key → 建组/目录/ACL」，团队 key 立刻可在详情页复制下发；
删团队时这些一并回收。团队标识必须是 ASCII（实测 OpenViking 拒收中文 user_id），
团队名可以中文，标识在名字是英文时自动镜像。

团队 key 一律由服务端生成，控制台只负责保存、展示、下发，不提供手工登记或重签入口
（密钥轮换走网关侧，不在控制台暴露）。

加入团队**只靠插件**：成员在 DSH 小药丸里粘贴团队 key，插件自动向控制台登记并开启回流，
控制台不需要（也不建议）手动加人。

## 团队记忆回流（团队 → 个人）

团队 key 让所有人用同一个记忆空间，但**团队成员自己的记忆里不会自动多出东西**——
OpenViking 的 commit 只能写进调用者自己的空间。

默认回流方式（v0.23+，`team_backflow_mode="products"`）：**复制 commit 产物，不重放原材料。**
团队会话每轮 commit 后，OV 会在会话归档里写出 `memory_diff.json`（提炼好的结论），
控制台直接把这些结论写进每个成员的标准记忆目录（`memories/cases/`、`memories/experiences/`、`memories/entities/`，文件名带团队标识前缀），带来源标注；
只写文件 + 建索引，**零模型调用**，实测 12 个会话 23 份记忆 1.4 秒（旧模式同样内容要 48.9 秒起）。

- 只搬结论型记忆：`cases / experiences / entities`（`team_memcopy_types` 可配），`cases` 保持 `cases/`（官方定位是「遇到类似问题时参考」的案例库，不占自动注入配额，按需检索）；
  过程类（`events / trajectories`）与 `profile` 不搬——后者会覆盖成员自己的画像；
- 同一份内容按 hash 幂等，改过才重写；删团队时连带清副本台账。

- **自动**：控制台每 30 分钟跑一轮（`config.json` 的 `team_sync_interval_seconds`，0 = 关闭），
  团队卡片直接标注**下一次自动回流时间**（如 `下次回流 16:38（约 29 分钟后）`），
  团队详情页的「记忆回流」区块能看到下次时间、周期、水位与失败原因；
- **手动**：同一个区块的「立即回流一次」「重置失败记录」；
- **旧模式**：`team_backflow_mode="messages"` 会退回「重放成员会话」的老路径（需要重跑 LLM 提炼，慢 20 倍以上）；
- **接口**：`GET /api/team/sync` 看状态，`POST /api/team/sync` `{action: run|pause|resume|reset, team_id?}`。

功能点与待办的状态表见 **[docs/BACKFLOW-CHECKLIST.md](docs/BACKFLOW-CHECKLIST.md)**（每轮讨论后更新）。

实现文件 `src/domain/memcopy.py`（成品复制）与 `src/domain/teamsync.py`（调度与旧模式），**当前实现的完整口径、增量语义、已知边界与踩坑见 [docs/DESIGN-team-backflow.md](docs/DESIGN-team-backflow.md)**；早期方案见 `docs/TEAM-MEMORY-SCHEME.md` 第三章；
团队级并发与公司服务器部署见 `docs/BACKFLOW-TEAM-ROLLOUT-PLAN.md`；
并发场景、实测耗时与 20 人规模推演见 `docs/并发与容量梳理.md`。

### 并发与鉴权（v0.19+）

- 时序图：[`docs/BACKFLOW-SEQUENCE.svg`](docs/BACKFLOW-SEQUENCE.svg)（由 `docs/diagrams/gen_backflow_sequence.py` 生成）；
- 任务落 `team_sync` 队列，`ThreadPoolExecutor(team_sync_concurrency)` 并发领取，单成员并发受限；
  实测 4 成员 × 5 会话（20 个 commit）在 12 并发下 **359 秒**跑完，重跑一轮 4 秒全部 `current`；
- 只搬**静默 30 分钟以上**的会话（`team_sync_min_idle_seconds`），避免半截对话被蒸馏；
- `config.json` 里设了 `console_token` 后，除 `/api/health`、`/api/team/join`、`/api/identity/resolve`
  外所有 API 都要带 `X-Console-Token`；这三个免 token 是刻意的：成员机器上的插件只调后两个，
  身份由「贴进来的 gateway key 能反查到本账号用户」保证，且都只回名字 / user_id、不回 key 本身，
  token 因此不必下发给任何人；
  控制台网页第一次 401 会提示输入 token；同事的插件用安装参数写入：

```powershell
node scripts/install.mjs --profile "<profile 目录>" `
  --sync-url "http://<本机 LAN IP>:8765" --sync-token "<console_token>"
```

可调项：`team_sync_interval_seconds`（默认 1800）、`team_sync_concurrency`（12）、
`team_sync_member_concurrency`（2）、`team_sync_max_sessions`（30）、
`team_sync_max_messages`（400）、`team_sync_lease_seconds`（600）。

压测：`python scripts/loadtest_sync.py --members bob,Baogen_Zhang`（自动建临时团队、跑两轮、清理现场）。

## 代码结构

```
app.py                入口：装配 + HTTP 服务 + token 校验
src/paths.py          运行时路径唯一来源（ROOT/DATA/WEB/BACKUPS）
src/core/db.py        数据库连接层：连接池 + 事务 + 占位符转换（唯一入口）
src/core/             平台访问层：ovclient、aclops、linkfix、snapshot、replacement
src/domain/           业务层：share、teams、teamsync、distill、compose、transfer…
src/views/            路由层：route_*(client, query, body) → dict
src/tools/            版本索引校验
web/                  前端（无构建，纯 HTML+JS）
scripts/              建表/迁移、启动/停止/重启/发布、并发压测
data/                 运行期文件：audit.log、backups/、conflicts/（账本在 PostgreSQL）
docs/                 方案、部署、代码地图、时序图
```

完整模块职责、四条数据流、建议的阅读顺序见 **[docs/CODE-MAP.md](docs/CODE-MAP.md)**。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务端/账号/共享区/ACL 状态 |
| GET | `/api/users` | 成员清单（不含任何 key） |
| GET | `/api/memories?user=&category=` | 某成员的记忆文件（管理员可看全员） |
| GET | `/api/content?user=&uri=` | 读正文，只允许该用户自己的 `memories/` 路径 |
| POST | `/api/share` | `{user, uris[], policy?}` 共享到 `resources/share/<user>/` |
| POST | `/api/share/revoke` | `{share_id}` 撤销（删副本并置 revoked） |
| GET | `/api/shares?owner=&include_revoked=` | 共享清单 |
| POST | `/api/resync` | `{share_id?, dry_run?}` 对账 |
| POST | `/api/share/acl` | `{target?}` 收紧共享区为全员只读 |
| GET | `/api/audit?limit=` | 审计日志（每次读取与发布都留痕） |

## 已知约束（都是实测结论，不是猜测）

1. **只读共享需要账号启用 ACL**，默认情况下共享区全员可读写（本项目默认走这条，测试环境足够）。若要只读：先把 `share_readonly` 设为 `true`，再用 root key 开启账号 ACL：
   `PATCH /api/v1/admin/accounts/<账号>/settings`，body `{"acl":{"enabled":true}}`。
2. **写入要用 `wait=false`**。`wait=true` 会同步等语义处理，客户端必然超时。
3. **上锁很紧**：服务端 pathlock 超时只有十几毫秒，写入后立刻删/改同一路径会返回 `409 Resource is being processed`。控制台对 409 有重试。
4. **tag 不可靠**：文件刚写入时语义记录尚未生成，`set_tags` 会被 skip，因此不依赖 tag，溯源写在正文 front-matter 里（可被检索）。
5. **复制即漂移**：没有"引用/链接"原语，副本与本人后续更新脱钩。`src_hash` 可用于对账，但未自动同步。
6. **语义索引依赖上游**：若部署实例的 Embedding/VLM 不通（队列大量 Errors + Requeued），写入会长期停在进行中、路径一直被锁，且共享内容只能靠 `fs/ls`/`grep` 找到，语义召回不生效。

## 治理提示

这个工具默认具备"读取全员私人记忆"的能力，因为跨用户读取必须有对方 key。建议：

- 只在管理员机器上运行，且 `audit.log` 保留；
- 读取范围按需缩小（`config.json` 的 `categories`）；
- 若只想要团队召回、不需要扫私人记忆，改走 TeamAI 事实源同步链路更干净。

## 版本管理

版本号写在 `VERSION`，变更记录在 `CHANGELOG.md`，界面底栏显示 `v<版本> · <commit>`。

```powershell
git log --oneline          # 看历史
git tag                    # 看发布点

.\scripts\release.ps1 0.2.1 "修复 xxx"   # 升版本 + 提交 + 打 tag
```

版本规则：主版本 = 破坏性变更（接口/表结构），次版本 = 新增功能，修订号 = 修复与微调。

**密钥不进仓库**：`config*.json` 的 `root_key` 一律留空，真实密钥走环境变量
（`OV_LOCAL_ROOT_KEY` / `OV_COMPANY_ROOT_KEY`）。`shares*.db`、`audit*.log`、`__pycache__/`
已在 `.gitignore` 中排除。

## 本机自启（可选）

机器重启后，Docker、OpenViking 容器和两个控制台都需要重新拉起来。用计划任务 + 一个脚本可以自动化：

- 脚本：`scripts/start.autostart.ps1`（幂等：已在运行就跳过；密钥运行时从本机配置读取，不落盘）
- 计划任务：`OV-Memory-Console-Autostart`，登录后 1 分钟触发，用系统 PowerShell 5.1 执行
- 日志：`data/autostart.log`（每步都有记录，排障先看它）

实测冷启动（Docker 引擎关闭 + 两个控制台都停）：约 100 秒后 `8765` / `8766` 均健康。
顺序是 Docker 引擎 → 等 `1933` 端口 → 等 OV 自己的 `/health` 就绪（冷启动时模型还在加载，
提前起控制台会卡住）→ 再起两个控制台（失败自动重试一次）。

运维命令：

```powershell
# 手动跑一次（等同登录触发）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start.autostart.ps1

# 看任务状态 / 立即触发
Get-ScheduledTaskInfo -TaskName 'OV-Memory-Console-Autostart'
Start-ScheduledTask -TaskName 'OV-Memory-Console-Autostart'

# 不再需要自启
Unregister-ScheduledTask -TaskName 'OV-Memory-Console-Autostart' -Confirm:$false
```
