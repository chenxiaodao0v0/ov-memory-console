# 团队记忆回流：并发与公司部署方案

> ⚠️ **历史记录（2026-12-07 标注）**：文中「`team-memory` 目录」与阶段二计划已不适用 —— 该目录已删除，共享只落 `resources/share/<user>/`。现行回流实现见 `src/domain/memcopy.py` 与 `src/domain/teamsync.py`。

> 状态：**阶段一已实现并实测**（v0.19.0，2026-11-16）；阶段二（公司服务器）待做
> 日期：2026-11-13 · 关联：[TEAM-MEMORY-SCHEME.md](TEAM-MEMORY-SCHEME.md) 第三章、`teamsync.py`、`app.py`

## 0. 结论先行

当前实现是**演示级**：单控制台、串行重放、`localhost` 地址、无鉴权。支撑不了产研团队（20–50 人）。

目标态：**一台中心控制台**（持 root key）+ **任务化并发池** + **token 鉴权** + **名字解析下沉**。
改完后 20 人 × 5 会话的一轮回流从 3 小时压到 20 分钟内，成员侧零运维（装插件、绑两把 key 即可）。

| 维度 | 现在 | 目标 |
| --- | --- | --- |
| 并发 | 串行，110 秒/commit | 12 worker 池，约 110 秒/12 并发 |
| 部署 | 开发机 `localhost:8765` | 公司服务器 + TLS 反代 + systemd |
| 鉴权 | 无（任何人可调 join/sync） | 控制台 token + 管理动作校验 actor |
| 地址 | 插件写死 `localhost` | 安装参数写入中心地址 |
| 名字反查 | 成员机器带 `team-admin.json`（只读 admin key） | 控制台侧反查，成员端不落 admin 凭证 |
| 一轮耗时（20 人×5 会话=100 commit） | ≈ 3 小时 | ≈ 15–20 分钟 |

---

## 1. 现状（硬事实）

| 事实 | 位置 |
| --- | --- |
| HTTP 层并发 | `app.py`（`ThreadingHTTPServer`） `ThreadingHTTPServer(daemon_threads=True)` |
| 回流串行 | `src/domain/teamsync.py`（v0.18 的串行循环） `for session_id in sessions: for member in members:` |
| 单飞标记 | `src/domain/teamsync.py`（`running` 单飞标记） `running` 标志，`run_async` 直接拒绝重叠 |
| 无线程池 / 无 WAL | `src/domain/teamsync.py` 查无 `ThreadPool`/`journal_mode`/`busy_timeout` |
| join/sync 无鉴权 | `app.py` 路由表：`/api/team/join`、`/api/team/sync` 不校验调用方 |
| 只有会话搬运校验 admin（该功能已删除） | 当时在 `transferviews.py:55` 的 `_require_admin(client, actor)` |
| 插件地址写死本机 | `dsh-gateway-switch/cordis.patch.yml` `syncBaseURL: http://localhost:8765` |
| 常量不可配 | `DEFAULT_INTERVAL_SECONDS=900`、`DEFAULT_MAX_SESSIONS=20`、`MAX_MESSAGES=400`、`MAX_ATTEMPTS=5` |

**实测速度**：2026-11-13 21:36→21:41 一轮，3 次 commit（72/100/3 条消息）耗时 5 分 41 秒，
即 **≈110 秒/commit**（大头是 commit 后的抽取轮询，与消息量弱相关）。

**容量算式**：`一轮耗时 ≈ 待搬任务数 × 110s ÷ worker 数`

| 规模 | 任务数 | 8 worker | 12 worker | 16 worker |
| --- | --- | --- | --- | --- |
| 5 人 × 5 会话 | 25 | 5.7 min | 3.8 min | 2.9 min |
| 20 人 × 5 会话 | 100 | 23 min | 15 min | 11.5 min |
| 50 人 × 5 会话 | 250 | 57 min | 38 min | 29 min |

结论：20 人规模 **12 worker + 30 分钟一轮**；50 人规模要么上 16–24 worker，要么按团队分片（每团队一个控制台实例）。

---

## 2. 目标架构

```
成员机器                                   中心服务器（公司内网）
┌─────────────────────────┐               ┌──────────────────────────────────┐
│ DSH + dsh-gateway-switch│  join(token)  │ ov-memory-console                │
│  个人 key / 团队 key     │ ────────────▶ │  ├ /api/team/join   登记+建组     │
│  本地 keys.json（含指纹）│               │  ├ /api/team/sync   状态/触发     │
└─────────────────────────┘               │  ├ /api/identity/resolve 名字反查 │
            │                              │  └ teamsync 调度器（worker 池）   │
            │ 对话                          │        │                          │
            ▼                              │        │ 用成员自己的 key 重放      │
      OpenViking Gateway ──recall/capture─▶│        ▼                          │
            │                              │  OpenViking Server (root key)     │
            └────── 团队 key ⇒ 团队空间 ◀───┴────── 个人 key ⇒ 个人空间 ◀────────┘
```

三层职责，别混：

1. **横向共享**：成员都用团队 key ⇒ 同一个 OV 用户空间（`teams.memory_user`），天然共享。
2. **纵向回流**：控制台把团队会话重放进每个成员自己的空间再 commit；**必须由持 root key 的中心进程做**，成员本机做不了（拿不到成员 api_key，也写不进别人空间）。
3. **召回**：网关侧按当前 key 的账号空间注入记忆（本次会话开头的 `<openviking-context>` 即此），与控制台无关。

---

## 3. 并发模型

### 3.1 任务化（把嵌套循环变成队列表）

`team_sync` 扩展为任务表：

```sql
CREATE TABLE IF NOT EXISTS team_sync (
  team_id       TEXT NOT NULL,
  session_id    TEXT NOT NULL,
  personal_user TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'pending',  -- pending|running|done|empty|failed|gave-up
  watermark     TEXT NOT NULL DEFAULT '',
  attempts      INTEGER NOT NULL DEFAULT 0,
  lease_until   TEXT NOT NULL DEFAULT '',          -- worker 租约，防进程崩溃后卡死
  worker        TEXT NOT NULL DEFAULT '',
  next_retry_at TEXT NOT NULL DEFAULT '',          -- 指数退避
  messages      INTEGER NOT NULL DEFAULT 0,
  task_id       TEXT NOT NULL DEFAULT '',
  error         TEXT NOT NULL DEFAULT '',
  updated_at    TEXT NOT NULL,
  PRIMARY KEY (team_id, session_id, personal_user)
);
CREATE INDEX IF NOT EXISTS idx_sync_pending ON team_sync(status, next_retry_at);
```

### 3.2 领取（原子，避免重复 commit）

```sql
UPDATE team_sync SET status='running', worker=:w, lease_until=:now_plus_10m
WHERE rowid IN (
  SELECT rowid FROM team_sync
  WHERE status IN ('pending') AND next_retry_at <= :now
  ORDER BY updated_at LIMIT :n);
SELECT * FROM team_sync WHERE worker=:w AND status='running';
```

崩溃恢复：启动和每轮结束时把 `status='running' AND lease_until < now` 重置为 `pending`（`attempts+1`）。

### 3.3 池与限流

- `ThreadPoolExecutor(max_workers=team_sync_concurrency)`，默认 12，配置化。
- **单成员信号量 = 2**：一个人的多个会话最多两个并发 commit，避免打爆他名下的抽取配额。
- 单团队可选上限（默认不限），团队多时按团队分片部署。
- SQLite：`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=30000;`，写失败重试 3 次（`database is locked`）。

### 3.4 只搬"已静默"的会话（质量约束）

正在进行的会话被搬半截，会把半句话蒸馏成经验。新增 `team_sync_min_idle_seconds`（默认 1800）：
只处理 `updated_at < now - 1800s` 的会话；后续追加的消息靠水位增量补齐。

### 3.5 幂等（沿用现有机制）

- 目标会话 id 由 `(团队, 会话, 成员)` 决定 → `team-sync-<team>-<sid尾10>-<member>`；
- 重跑前先删目标会话，再重放；
- 水位 = 已成功 commit 的最后一条消息 `created_at`；失败不推进；
- 连续失败 `MAX_ATTEMPTS=5` 转 `gave-up`，人工「重置失败记录」后回 `pending`。

---

![团队记忆回流时序](BACKFLOW-SEQUENCE.svg)

> 一条「团队会话 → 成员记忆」的完整路径。图源：`docs/diagrams/gen_backflow_sequence.py`
> 重新生成：`python docs/diagrams/gen_backflow_sequence.py`

## 4. 配置项（全部从常量改为配置）

`config.json` / 环境变量：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `team_sync_interval_seconds` | 1800 | 一轮间隔；0 = 关闭定时（只手动） |
| `team_sync_concurrency` | 12 | 全局 worker 数 |
| `team_sync_member_concurrency` | 2 | 单成员并发上限 |
| `team_sync_min_idle_seconds` | 1800 | 会话静默多久才搬 |
| `team_sync_max_sessions` | 30 | 单团队单轮最多扫多少会话 |
| `team_sync_max_messages` | 400 | 单会话单次最多搬多少条 |
| `team_sync_lease_seconds` | 600 | worker 租约时长 |
| `console_token` | — | 控制台 API token（必填，非空才启用鉴权） |
| `team_sync_enabled` | true | 总开关（成员自建实例时设 false） |

---

## 5. 鉴权与安全

| 接口 | 现状 | 目标 |
| --- | --- | --- |
| `POST /api/team/join` | 无 | `X-Console-Token` 必填；限速 10 次/分钟/IP |
| `GET /api/team/sync` | 无 | token |
| `POST /api/team/sync` | 无 | token + `actor == admin_user`（reset/run 都要审计） |
| `POST /api/identity/resolve` | 新增 | token；只回 `name/user_id/key_id`，**永不回明文 key** |
| 其他 `/api/*` | 无 | 阶段二统一放到反代后面（basic auth / 内网白名单） |

密钥纪律：

- root key 只存在中心服务器环境变量 `OV_ROOT_KEY`（或 600 权限文件），不进仓库、不进日志；
- 数据库只存 `user_id` + `sha256(key)[:16]` 指纹，**不存明文 key**（现状已如此）；
- 成员机器 `keys.json` 存明文 key（插件要用），这是本地存储，需在插件 README 里写明风险；
- `team-admin.json` 从成员机移除（名字反查改走控制台），中心机保留；
- 审计：每次 run/reset/join 写 `audit_log`（谁、哪个团队、多少任务）。

---

## 6. 公司服务器部署

### 6.1 拓扑

```
浏览器/成员 DSH ──HTTPS──▶ nginx（TLS，内网证书） ──▶ 127.0.0.1:8765 ov-memory-console
                                                          │
                                                    OpenViking Server（内网地址）
```

### 6.2 systemd

```ini
[Unit]
Description=OpenViking memory console (team backflow)
After=network.target

[Service]
WorkingDirectory=/opt/ov-memory-console
Environment=OV_ROOT_KEY=<root key>            ; 走 systemd EnvironmentFile 更稳
Environment=CONSOLE_TOKEN=<token>
ExecStart=/usr/bin/python3 app.py   # 工作目录设为仓库根
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### 6.3 运维

- 健康：`GET /api/health`（含版本、OV 地址、admin 身份）；
- 状态：`GET /api/team/sync`（running、队列深度、失败数、last_report）；
- 备份：每日 `sqlite3 shares.db "VACUUM INTO 'backup/shares-$(date +%F).db'"`；
- 日志：`print` → journald，审计单独 `audit_log`；
- 升级：`git pull` + `systemctl restart`，DB 迁移用 `CREATE TABLE IF NOT EXISTS` + `ALTER TABLE` 兜底；
- 回滚：保留上一版目录 + DB 备份，`systemctl stop` 后换回即可。

### 6.4 与本地环境的差异

| 项 | 本地 | 公司 |
| --- | --- | --- |
| OV 地址 | `http://localhost:1933` | 内网域名 + TLS |
| root key | 环境变量（`ov.conf` 取） | systemd `EnvironmentFile` |
| 端口 | 8765 | 8765（仅 127.0.0.1，外部走反代） |
| 数据 | `shares.db` 本地 | 挂载盘 `/var/lib/ov-console/shares.db` |
| 插件 `syncBaseURL` | `http://localhost:8765` | `https://memory.<内网域>`（安装参数写入） |

---

## 7. 阶段一：本地可完成（已实现 ✅）

1. `src/domain/teamsync.py`：任务表改造（新列 + 索引 + claim/lease/退避）、`ThreadPoolExecutor` 池、单成员信号量、WAL、`min_idle` 静默过滤、配置化参数；
2. `app.py`：token 鉴权（join/sync/resolve）、`/api/identity/resolve`、sync 状态加队列深度/worker 数；
3. `src/core/ovclient.py`：`Config` 增加上述 8 个键（`team_sync_*`、`console_token`）；
4. 插件 `dsh-gateway-switch`：`syncBaseURL` 从安装参数注入；名字反查改调控制台 `identity/resolve`（拿不到 admin 凭证时回退掩码）；
5. 压测脚本 `scripts/loadtest_sync.py`：本地造 5 成员 × 5 会话（探针会话），跑 3 轮，断言
   - 水位单调、无重复搬运（目标会话消息数 == 水位内消息数）
   - 并发下 SQLite 无锁死（`database is locked` 计数 = 0）
   - 杀掉 worker 后租约回收、重试 1 次后成功

**实测（2026-11-16，本机 12 并发）**：

| 场景 | 结果 |
| --- | --- |
| 4 成员 × 5 会话（20 commit） | **359 秒**全部 `done`，3 波 × 约 110 秒（受单成员并发 2 限制） |
| 重跑幂等轮 | **4.1 秒**，20/20 `current`，零重复搬运 |
| 目标会话数 | 每人恰好 5 个（确定性 id），无重复 |
| SQLite 并发 | `database is locked` **0 次**，`sync.log` 无 WARNING |
| 租约回收 | 重启后 5 条僵死 `running` 行被回收重试，未产生重复会话 |
| 静默过滤 | 30 分钟内有更新的会话未入队（`enqueued` 少于会话总数） |

## 8. 阶段二：公司服务器

1. 控制台按 §6 部署，`CONSOLE_TOKEN`、`OV_ROOT_KEY` 进 `EnvironmentFile`；
2. 团队 key 分发（线下/密钥平台），成员在插件里添加；
3. 成员加入：装插件 → 自动识别个人 key（已实现）→ 填团队 key → 自动 join（token 由安装参数写入）；
4. 观察一周：队列深度、失败率、单轮耗时；按 §4 调 `concurrency` 与 `interval`；
5. 配额评估：每次 commit 消耗**成员本人**的抽取配额，20 人 × 5 会话/天 = 100 次/天，按实测 110s 折算约 3 小时机时（并发后 15 分钟）。

---

## 9. 风险与对策

| 风险 | 触发 | 对策 |
| --- | --- | --- |
| 重复 commit 造成记忆膨胀 | 进程崩溃后租约未回收、双实例 | 租约 + `running→pending` 回收；**单实例部署**（用文件锁或 systemd `ExecStartPre` 检查端口） |
| SQLite 并发写锁 | 12 worker 同时写台账 | WAL + `busy_timeout=30s` + 写重试；规模再大换 Postgres |
| 半截会话被蒸馏 | 会话进行中就搬 | `min_idle_seconds` 静默过滤 |
| 抽取配额被打爆 | 全量首搬 | 单轮 `max_sessions` 限流；首次接入分批（每轮只搬 N 个会话） |
| 成员 key 泄露 | 成员机 `keys.json` 明文 | 文档告知 + 文件 600 权限；后续可改 OS keychain |
| 控制台被任意调用 | 暴露到内网 | token + 反代白名单；join/sync 审计 |
| 团队 key 外泄 | 线下分发 | 团队 key 定期轮换（网关侧可吊销） |

---

## 10. 验收标准（可量化）

| 项 | 门槛 |
| --- | --- |
| 并发正确性 | 12 worker 下 `database is locked` = 0；无重复目标会话 |
| 幂等 | 连续 3 轮后 `done` 任务水位不变，`current` = 任务数 |
| 崩溃恢复 | `kill -9` 后重启，`running` 任务在租约到期后自动重试且不重复 |
| 吞吐 | 100 任务 ≤ 20 分钟（12 worker，本地模拟） |
| 鉴权 | 无 token 的 join/sync 返回 401；错误 token 401；正确 token 200 |
| 安全 | `/api/identity/resolve` 响应中无任何明文 key；日志无 key |

---

## 11. 工作量

| 项 | 估时 |
| --- | --- |
| teamsync 任务化 + 并发池 + 租约 | 1.5h |
| 配置化 + WAL + 退避 | 0.5h |
| token 鉴权 + identity/resolve | 1h |
| 插件 syncBaseURL/名字反查下沉 | 0.5h |
| 压测脚本 + 本地验收 | 1h |
| 公司服务器部署 + 反代 + systemd | 1h |
| 合计 | ≈ 5.5h |
