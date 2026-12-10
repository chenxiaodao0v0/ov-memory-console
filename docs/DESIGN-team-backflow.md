# 团队记忆回流机制（当前实现）

> **状态**：线上 `team_backflow_mode = products`（成品复制）。本文描述 **0.25.8** 的实际行为。
> **历史方案**：`docs/TEAM-MEMORY-SCHEME.md` 写的是早期思路与 `messages` 模式（重放消息 + 水位）；
> 两者的差别见 §2。本文以代码为准，代码在 `src/domain/memcopy.py`、`src/domain/teamsync.py`。

---

## 一、它解决什么问题

### 1.1 两次身份切换，两个存储位置

| 身份 | 记忆落在哪 | 谁能读 |
|---|---|---|
| 个人 | `viking://user/<本人>/memories/*` | 本人 |
| 团队 | `viking://user/<团队代号>/memories/*` | 所有持团队 gateway key 的成员 |

用团队 key 聊天时，**网关直接把记忆写进团队空间**——所有成员实时共享，这一步**不经过回流**。

问题出在切回个人身份时：个人 AI 只读本人的记忆空间，读不到团队空间。所以需要把团队结论
复制一份到每个人的个人空间。**这就是回流的唯一职责**：

```
团队空间  viking://user/team-console-verify/memories/{cases,experiences,entities}
    │
    │  回流（异步、有延迟、只增不删源）
    ▼
个人空间  viking://user/<成员>/memories/<类别>/team-console-verify-<文件名>.md
```

### 1.2 与早期方案（`messages` 模式）的差别

| | `messages`（旧） | `products`（当前默认） |
|---|---|---|
| 做什么 | 把团队会话消息**重放**到每个成员空间，再 commit 触发提炼 | 直接复制**已提炼好的 markdown** |
| 模型调用 | 每个成员各提炼一次（20 人团队 = 同一会话提炼 20 次） | **零调用** |
| 延迟 | 分钟级到十几分钟（等提炼） | 秒级（读 + 写文件） |
| 成本 | 随团队人数线性增长 | 与人数无关（N 次读 + N 次写） |
| 开关 | `team_backflow_mode = "messages"` | `team_backflow_mode = "products"` |

`memcopy.py` 的模块注释把这条演进写得很清楚：v0.23 起默认换成「复制成品」。旧模式保留下来
做 A/B，代码路径在 `TeamSyncService._run`，成品模式在 `_run_products`。

---

## 二、一轮回流做什么

入口只有一个：`MemoryCopyService.run_round(teams)`。五个阶段：

```
① 选会话        sessions_of(team)                → 团队用户下、空闲 ≥ N 分钟的会话
② 取增量        latest_archive → memory_diff.json → _ops()
③ 合并去重      merge_ops()                       → 按 (团队, uri) 取最新一条，adds/updates/deletes 归一
④ 写副本        apply_ops() → _write_one()        → 按成员写，hash 幂等
⑤ 对账清理      backfill / clean_orphans / reconcile / prune
```

### ② 取增量：只读「最新归档」

每次 commit，OV 会在 `sessions/<sid>/history/archive_NNN/memory_diff.json` 里记下这次
提炼产出了哪些记忆（`adds` / `updates` / `deletes`）。回流只读**序号最大的那个归档**：

```python
def latest_archive(self, team, session_id):   # 只取 archive_NNN 里 N 最大的一个
```

这么做的理由：团队记忆本身都由 commit 产生，最新归档已经包含「当前应有的状态」。

### ④ 写副本：两道防线

```python
digest = sha256(f"{团队名}\n{uri}\n{内容}")     # 指纹刻意不含复制时间
if row["hash"] == digest:      return "skip"   # ① 同版本不重写
if row["source_ts"] > op["ts"]: return "skip"  # ② 库里更新，不能用旧版覆盖
```

指纹里放复制时间会导致每轮都被当成新版本，无限重写——这是最容易写错的一处。

写进副本的正文会加来源头，避免个人 AI 把团队结论误当自己的经历：

```
> 来源：团队「控制台联调验证」· viking://user/team-console-verify/memories/cases/回流落库排查.md
> 由控制台复制于 2026-11-25T11:38:06+08:00

<原正文>
```

时间用 `display_now()`（固定 `+08:00`）。容器多半跑在 UTC，用 `astimezone()` 会写出
`+00:00`，人读起来差 8 小时。

### ⑤ 对账清理：三条独立路径

| 路径 | 判据 | 处理什么 |
|---|---|---|
| `backfill` | 团队空间现存 − 该成员台账 | 新增文件、晚加入的成员漏掉的历史 |
| `clean_orphans` | 成员侧有 `团队代号-` 前缀、团队空间已无对应源 | 残留、类别错位的副本 |
| `reconcile` | 台账里有、团队空间现存没有 | 源被删 → 删副本 |
| `prune` | `per_member_limit` 超出部分 | 默认 0 = 不限，不淘汰 |

---

## 三、「增量」到底增在哪

**写的时候严格增量，发现变化的方式并不统一**——这点必须说清，否则容易误判。

| 变更类型 | 靠什么发现 | 增量语义 |
|---|---|---|
| 新增 | `backfill` 全量对账 | 补「缺的」 |
| **更新** | `diff`（最新归档的 `memory_diff.json`） | 按内容指纹判断 |
| 删除 | `clean_orphans` + `reconcile` 全量对账 | 源没了就删副本 |

也就是说：每轮都会**列一遍团队空间的所有文件**做对账，再叠加 diff 里的增量操作。
不是「只扫变化」，但也绝不会重复写相同内容。

### 已知边界（重要）

1. **更新可能漏**：`diff` 只读最新归档。若某次更新发生在 `archive_003`、而 `archive_005`
   的 diff 没再提到它，增量路径看不到；`backfill` 的判据是「台账有 + 文件在 → 跳过」，
   **不比较内容**，补不上。删除有 `reconcile` 兜底，更新没有。
   彻底堵住的办法：让 `backfill` 也比对一次内容哈希（多一次读文件，代价可控）。
2. **`preferences` 永不回流**：复制范围只有 `cases` / `experiences` / `entities`
   （`DEFAULT_COPY_TYPES`）。`profile` 也显式排除——团队版本写进去会覆盖真人画像。
3. **落点不是 `resources/team-memory/`**：那是团队工作区目录（ACL、团队内共享用）。
   回流的落点是成员**个人**空间。这两处极易混淆，排障时先确认看的是哪个。
4. **团队记忆只增不删**：`per_member_limit = 0`、`retention_days = 0`，除非源文件消失，
   否则副本不会被淘汰。

---

## 四、什么时候跑

| 触发 | 频率 | 代码 |
|---|---|---|
| 定时 | 启动后等 60 秒，之后每 `team_sync_interval_seconds`（默认 1800 秒）一轮 | `teamsync.start_scheduler` |
| 成员变动 | 加入 / 退出团队时立刻跑一轮 | `route_team_join` / `route_team_leave` |
| 手动 | 页面上点「立即回流一次」 | `POST /api/team/sync {action: run}` |

### 两个「30 分钟」不要混淆

| 配置 | 含义 |
|---|---|
| `team_sync_interval_seconds = 1800` | **调度周期**：后台多久醒一次 |
| `team_sync_min_idle_seconds = 1800` | **会话空闲门槛**：会话要安静多久才会被选中 |

后台每 30 分钟醒一次，但只挑「已空闲满 30 分钟」的会话。最坏情况接近 1 小时才看到新记忆。
想让结果更及时，调小**调度周期**即可，空闲门槛保持不动。

---

## 五、配置项

`config.json` / `config.company.json`：

| 键 | 默认 | 说明 |
|---|---|---|
| `team_backflow_mode` | `products` | `products` 复制成品；`messages` 重放消息 |
| `team_memcopy_types` | `["cases","experiences","entities"]` | 复制哪几类；`preferences` 不在此列 |
| `team_memcopy_parallel` | `4` | 读写并发 |
| `team_memcopy_per_member_limit` | `0` | 每成员副本上限，0 = 不限 |
| `team_memcopy_prune_batch` | `50` | 单轮最多淘汰多少 |
| `team_memcopy_retention_days` | `0` | 按天保留，0 = 不按时间清理 |
| `team_sync_interval_seconds` | `1800` | 调度周期 |
| `team_sync_min_idle_seconds` | `1800` | 会话空闲门槛 |
| `team_sync_max_sessions` | `30` | 单轮最多看多少个会话 |
| `team_sync_max_messages` | `400` | 单会话最多重放多少条（`messages` 模式用） |

台账表（PostgreSQL）：

```sql
memory_copy(team_id, source_uri, member, content_hash, copied_at, source_ts, state)
team_sync  (team_id, session_id, personal_user, watermark, status, messages, task_id, ...)
```

---

## 六、前端入口

```
左侧菜单「团队」 → 点开某个团队 → 面板中部「记忆回流（团队空间 → 成员个人记忆）」
    ├─ 状态卡片：团队记忆空间 <团队代号> [自动/已暂停/进行中]  [成品复制]
    │            成员 N 人 · 已复制记忆 M 份 · 上一轮：复制 x · 跳过 y · 失败 z · n 秒
    │            下次自动回流 hh:mm · 周期 30 分钟
    ├─ [立即回流一次]   → POST /api/team/sync {action: run}
    └─ [重置失败记录]   → POST /api/team/sync {action: reset}
```

说明文案按 `mode` 切换（`web/teams.js` → `refreshSyncBox`），别写死成其中一种。

---

## 七、排障速查

| 症状 | 先看什么 |
|---|---|
| `sessions = 0` | ① 团队是否有 `memory_user`（成员用团队 key 加入过）；② 会话是否都还没过空闲门槛；③ **会话列表的 `mod_time` 不可信**，见 §8.1 |
| `sessions > 0` 但 `files = 0` | 团队空间那几类里没有东西，或 diff 里的记忆都是 `preferences` |
| 成员空间看不到副本 | 确认看的是**个人空间** `memories/<类别>/`，不是 `resources/team-memory/` |
| 副本内容比团队侧旧 | 命中了 §3 的「更新可能漏」；先删副本让 `backfill` 重发，再定位增量路径 |
| `errors` 里有 `Requested Range Not Satisfiable` | 命中了 §8.2，0.25.8 之前的行为 |
| 副本来源时间差 8 小时 | 容器 UTC + `astimezone()`，0.25.8 起改用 `display_now()` |

---

## 八、踩过的坑（2026-11-25 真机实证）

### 8.1 会话列表的 `mod_time` 恒为「当前时刻」

- **现象**：每轮 `sessions=0`，看起来像没数据；等 30 分钟也不会变。
- **根因**：`GET /api/v1/sessions` 对**每个**会话都返回同一个「现在」，连三周前的老会话也是。
  拿它判断空闲 → 恒为「刚活跃过」→ 全部跳过。
- **证据**：陈嘉帅名下 77 个会话，`mod_time` 全是 `2026-11-25T03:00:37Z`，
  而详情里 `updated_at` 从 `2026-11-04` 到 `2026-11-25` 都有。
- **修法**：逐条查会话详情的 `updated_at`（线程池并发，上限 30 个）。
- **版本**：0.25.8（`b9610a7`），回归测试 `test/test_teamsync_sessions.py`。

### 8.2 空 `messages.jsonl` 读出 500，回流直接失败

- **现象**：会话被选中后整轮报错，`errors` 里出现 `Requested Range Not Satisfiable`。
- **根因**：commit 之后 live 的 `messages.jsonl` 被清空（0 字节），对象存储对空文件做
  范围读会抛错，接口原样透出成 500；而 `_read_jsonl` 只吞 403/404。
- **修法**：把「500 + range」按空处理，继续读 `history/archive_*`。
- **版本**：0.25.8（`d664204`）。

### 8.3 界面时间比实际早 8 小时

- **现象**：今天 11:02 写的记忆显示成 03:02。
- **根因**：前端直接 `slice(0, 16)` 切 UTC 的 ISO 串当本地时间用。
- **修法**：新增 `fmtTime` / `fmtDate` 统一转本地时区，替换 9 个页面 15 处裸切片。
- **版本**：0.25.8（`2193b96`）。

### 8.4 副本里的来源时间用 UTC

- **现象**：`由控制台复制于 2026-11-25T03:12:08+00:00`。
- **根因**：容器跑在 UTC，`datetime.astimezone()` 给的就是 `+00:00`。
- **修法**：新增 `display_now()`，固定 `+08:00`。
- **版本**：0.25.8（`cdf8837`）。

### 8.5 回流卡片说明与模式不符

- **现象**：卡片徽章写「成品复制」，底下说明却是「按水位增量重放」（旧 `messages` 模式的说法）。
- **修法**：按 `data.mode` 切换文案。
- **版本**：0.25.8（`cdf8837`）。

---

## 九、验收记录（2026-11-25 真机）

环境：公司控制台 `https://intra-t-ov-memory-console.exexm.com`，团队「控制台联调验证」
（`team-console-verify`，owner `Jiashuai_Chen`，member `Jingyu_Luo`）。

| 变更 | 触发 | 报告 | 成员副本 |
|---|---|---|---|
| 新增 2 个文件（1 case + 1 experience） | 手动 | `backfilled=4`（2 成员 × 2 文件） | ✅ 两边都出现 |
| 修改团队侧文件内容 | 手动 | `backfilled=0 copied=0` | ❌ 仍是旧内容（见 §3 边界 1） |
| 删除团队侧文件 | 手动 | `orphans_removed=2` | ✅ 两边清零 |
| 删副本后重跑 | 手动 | `backfilled=2` | ✅ 按最新内容重建，来源时间 `+08:00` |
| 会话选取（修复后） | 手动 | `sessions=3`、`errors=[]`、3.3 秒 | — |

复现用的关键命令：

```bash
# 触发一轮
curl -s -X POST https://intra-t-ov-memory-console.exexm.com/api/team/sync \
  -H "X-Console-Token: $OV_CONSOLE_TOKEN" -H "Content-Type: application/json" \
  -d '{"action":"run","team_id":"<team_id>"}'

# 看报告
curl -s https://intra-t-ov-memory-console.exexm.com/api/team/sync \
  -H "X-Console-Token: $OV_CONSOLE_TOKEN" | jq '.last_report, .memcopies'

# 看某人的记忆（确认副本落到个人空间）
curl -s "https://intra-t-ov-memory-console.exexm.com/api/memories?user=Jiashuai_Chen&category=cases" \
  -H "X-Console-Token: $OV_CONSOLE_TOKEN" | jq '.memories[].uri'
```

---

## 十、一句话总结

> 团队身份下聊天，记忆实时进团队空间（不过回流）；回流负责把团队空间里
> `cases / experiences / entities` 的**成品**复制到每个成员的个人空间，供切回个人时读取。
> 写入严格增量（内容指纹 + 防止旧覆盖新），但「发现变化」靠全量对账 + 最新归档 diff，
> 所以**更新**这一环是唯一的薄弱点。
