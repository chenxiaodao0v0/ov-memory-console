# 团队记忆治理 · 实施方案（四个硬缺口）

> 状态：**方案待评审**（未开始编码）
> 版本：草案 v1 · 2026-11-17
> 适用代码：`ov-memory-console` 0.23.2（`src/domain/memcopy.py`、`src/domain/teams.py`）、`dsh-gateway-switch` 0.2.2
> 目标规模：20 人团队、团队数 1–3

---

## 0. 结论先行

四项缺口都不是性能问题，而是**记忆生命周期**问题：

| # | 缺口 | 一句话 | 不做会怎样 |
| --- | --- | --- | --- |
| 1 | 删除不传播 | 团队删掉的错误结论，在 20 个成员空间里永远留着 | 错误知识无法回收，且越传越广 |
| 2 | 版本会翻转 | 同一文件被多会话更新时，成员侧内容周期性在旧版/新版之间跳 | 排障无解，用户不信任团队记忆 |
| 3 | 成员生命周期 | 退出团队的人仍持有副本、且可能继续接收 | 数据边界失守 |
| 4 | 副本只增不减 | 人均每月新增约 300 条，半年后检索被团队副本淹没 | 检索质量持续衰减 |

容量不是瓶颈：20 人满配一轮约 **3.2 分钟**（写吞吐实测 5–6 次/秒），远低于 30 分钟调度窗口。

---

## 1. 现状：数据模型与关键代码

### 1.1 台账

```sql
-- data/shares.db
CREATE TABLE memory_copy (
    team_id      TEXT NOT NULL,
    source_uri   TEXT NOT NULL,   -- 团队侧记忆文件 URI
    member       TEXT NOT NULL,   -- 成员 user_id
    content_hash TEXT NOT NULL,   -- 团队内容指纹（不含复制时间）
    copied_at    TEXT NOT NULL,
    PRIMARY KEY (team_id, source_uri, member)
);
```

### 1.2 落盘规则

```text
cases        → viking://user/<member>/memories/cases/<team_code>-<文件名>
experiences  → viking://user/<member>/memories/experiences/<team_code>-<文件名>
entities     → viking://user/<member>/memories/entities/<team_code>-<文件名>
```

`cases` 与 `experiences` 目录是 gateway 召回认可的类别；`cases` 不占自动注入配额，
靠模型主动检索命中（决策 A，见 `docs/并发与容量梳理.md` §9.3）。

### 1.3 关键代码位置

| 位置 | 作用 | 与缺口的关系 |
| --- | --- | --- |
| `memcopy.py::_ops()` | 只遍历 `adds` / `updates` | 缺口 1 根因 |
| `memcopy.py::run_round()` | 按**会话**并行（4 线程） | 缺口 2 根因（同 uri 并发写） |
| `memcopy.py::copy_session()` | 读 diff → 逐条写 → 批量落账 | 缺口 2、4 改动点 |
| `memcopy.py::purge_team()` | 删团队时清副本 | 缺口 3 可复用 |
| `teams.py::remove_member()` | 只删成员表 + 移出 OV 组 | 缺口 3 缺口点 |

### 1.4 输入数据（团队侧已提炼产物）

```json
// viking://user/<team>/sessions/<sid>/history/archive_NNN/memory_diff.json
{
  "extracted_at": "2026-11-16T11:08:25.850700+00:00",
  "operations": {
    "adds":    [{"uri": "...", "memory_type": "experiences", "after": "..."}],
    "updates": [{"uri": "...", "memory_type": "cases", "before": "...", "after": "..."}],
    "deletes": [{"uri": "...", "memory_type": "cases", "before": "..."}]
  },
  "summary": {"total_adds": 12, "total_updates": 2, "total_deletes": 0}
}
```

`extracted_at` 是三处修复共同依赖的排序键，必须作为版本水位。

---

## 2. 缺口 1：删除传播

### 2.1 现象

```python
for kind in ("adds", "updates"):   # deletes 被完全忽略
```

团队空间删除一条记忆 → 成员空间副本永久残留；`purge_team` 只在删团队时生效。

### 2.2 设计

1. `_ops()` 增加 `kind=delete` 的产出，携带 `uri`、`memory_type`。
2. 合并阶段（见缺口 2）对同一 `uri` 取**最新**操作，因此“先 add 后 delete”最终是删除，
   “先 delete 后 add”最终是写入——不需要额外状态机。
3. 删除执行：

```python
def _remove(self, member: str, code: str, uri: str, memory_type: str) -> bool:
    dest = self._dest(member, code, {"memory_type": memory_type}, _relative(uri, code))
    try:
        self.client.delete_path(self.client.user_key(member), dest)
    except OVError as exc:
        if exc.status != 404:          # 已不存在视为成功，其余上报
            raise
    self.store.forget_one(team_id, uri, member)   # 新增单行删除
```

4. **失败语义**：单个成员删除失败 → 记 `errors`，该条台账**不删**，下一轮重试。

### 2.3 验收

- 构造含 `deletes` 的 diff（单测，假 client）→ 成员侧对应文件被删、台账 0 残留；
- 连续跑两轮 → 第二轮 `deleted=0`，不报错；
- 真实环境：团队侧删一个 `cases` 文件后跑一轮，成员空间 404，`/api/team/sync` 报告 `deleted=1`。

### 2.4 工作量

约 **30 行** + 单测。风险低。

---

## 3. 缺口 2：版本收敛（同 uri 串行化）

### 3.1 现象

同一团队记忆文件被会话 A、B 先后更新，两个 `memory_diff.json` 各带自己的 `after`。
当前按会话并行写同一目标路径：**先完成的先写、后完成的覆盖**，与内容新旧无关。

更糟的是台账比的是“内容是否等于记录”，于是：

```text
第 1 轮：A 后写 → 内容旧；台账记旧 hash
第 2 轮：A 与台账不符 → 重写旧的；B 与台账相符 → 跳过 → 仍然是旧
第 3 轮：可能翻成新的 …
```

**周期性翻转**，不是“短暂错版”。

### 3.2 设计：两阶段 + 时间戳水位

```text
阶段 1（并行读，4 线程）
  所有会话 → 各自最新归档的 memory_diff.json（含 extracted_at）

阶段 2（合并，单线程，纯函数 merge_ops）
  key = uri
  取 extracted_at 最大的一条操作（add/update 取 after；delete 取删除意图）
  extracted_at 相同则按 archive 序号大者优先

阶段 3（并行写，4 线程）
  按 (uri) 分组，一个 uri 只写一次，写给团队全部成员
```

合并函数（可单测，无 IO）：

```python
def merge_ops(entries: list[dict]) -> list[dict]:
    """entries: [{uri, kind, memory_type, text, ts}]  → 每 uri 一条最新操作"""
    best: dict[str, dict] = {}
    for e in entries:
        cur = best.get(e["uri"])
        if cur is None or (e["ts"], e.get("rank", 0)) > (cur["ts"], cur.get("rank", 0)):
            best[e["uri"]] = e
    return list(best.values())
```

### 3.3 台账加时间戳水位

```sql
ALTER TABLE memory_copy ADD COLUMN source_ts TEXT NOT NULL DEFAULT '';
ALTER TABLE memory_copy ADD COLUMN state     TEXT NOT NULL DEFAULT 'active';  -- active / pruned
```

写入前判断（防跨轮竞态、防手动触发与定时轮重叠）：

```python
if stored.source_ts and incoming_ts < stored.source_ts:
    skip          # 库里的更新，不能拿旧的覆盖
```

### 3.4 顺带的收益

同一文件被 3 个会话更新过，现在写 3 次；合并后写 1 次 —— 20 人规模下约 **2/3 的无效写入消失**，
写预算（另一个待办）也更容易控制。

### 3.5 边界

- `extracted_at` 缺失（老归档）→ 退化用 `archive_序号` 作为次级排序键，再缺则跳过该条并记 warning；
- 多进程同时跑（未来多实例）不覆盖本方案 → 需数据库级锁，**明确列为不做**（见 §8）。

### 3.6 验收

- 单测：两个 diff 同 uri、ts 不同 → 只产生一条写、内容为 ts 大者；
- 单测：库里 `source_ts` 比来件新 → 跳过，不写；
- 真实环境：连续 3 轮对同一会话，成员侧文件内容 hash 稳定（不翻转）。

### 3.7 工作量

约 **80 行**（含合并函数与迁移），中等风险，改动 `run_round` 主流程。

---

## 4. 缺口 3：成员生命周期

### 4.1 现象

| 环节 | 现状 |
| --- | --- |
| 插件退团 | `remove()` 只删本地 key，**不通知控制台** |
| 控制台移除成员 | `POST /api/team/members` → 移除组 + 成员表（可用，但需人工） |
| 已复制的副本 | **不清理**，留在该成员空间 |
| 回流是否停 | 停止（`members_of()` 不再包含他） |

### 4.2 设计

**控制台侧（必做）**

```python
def remove_member(self, team_id: str, user_id: str) -> dict:
    team = self._require(team_id)
    if user_id == team.owner_user_id:
        raise OVError(400, "不能移除团队 owner")
    purged = self.memcopy.purge_member(team, user_id)   # 新增
    self.client.remove_group_member(team.group_id, user_id)
    self.store.remove_member(team_id, user_id)
    return {"removed": True, "user_id": user_id, **purged}
```

```python
# memcopy.py
def purge_member(self, team, member) -> dict[str, int]:
    """清掉某成员空间里的团队副本并删台账（按成员过滤）。"""
    removed = failed = 0
    for source_uri, in self.store.rows_of_member(team.team_id, member):
        dest = self._dest(member, code, {"memory_type": _type_of(source_uri)}, _relative(source_uri, code))
        try:
            self.client.delete_path(self.client.user_key(member), dest); removed += 1
        except OVError as exc:
            if exc.status != 404: failed += 1
    self.store.forget_member(team.team_id, member)
    return {"removed_copies": removed, "failed_copies": failed}
```

**插件侧（建议做）**

新增 `POST /api/team/leave`（token-free，与 `join` 对称）：

```http
POST /api/team/leave
{ "gateway_key": "<团队 key>", "team_id": "rd-team"(可选) }
```

控制台用 key 反查 `personal_user` → 调 `remove_member` → 返回清理结果。
插件 `remove()` 在删除**团队** key 时调用它；个人 key 不动。

### 4.3 边界

- owner 不可退出/移除（需先转移 owner，本次不做转移功能，只报错提示）；
- 一个成员属于多个团队时，只清指定团队；
- 成员空间里他**自己**的记忆不动（只删台账登记过的团队副本）。

### 4.4 验收

- 真实环境：临时成员加入 → 跑一轮（有副本）→ 移除 → 其 `memories/{cases,experiences}` 中 `TeamXX-*` 全部 404、台账该成员 0 行；
- 移除后跑两轮 → 不再向其复制（`copied` 不含该成员）；
- owner 移除 → 400 且无副作用。

### 4.5 工作量

控制台 **约 50 行**；插件 **约 40 行**（可后置）。风险低。

---

## 5. 缺口 4：副本生命周期（含防回流墓碑）

### 5.1 现象

无 TTL、无上限、无归档。实测：研发团队 17 个会话 → 32 份产物（约一天重度开发）。

```text
每天 10 份新产物 × 20 人 = 200 文件/天
每月 ≈ 6000 文件（合计），人均 ≈ 300/月
半年后人均 1800+ 条团队记忆
```

`experiences` 默认配额 0，不会自动注入，所以**不挤占注入预算**；
但成员主动 `search` 时结果会被团队副本淹没。

### 5.2 设计：上限 + 最旧淘汰 + 墓碑防回流

**关键陷阱**：直接删文件+删台账 → 下一轮源文件仍在团队侧、diff 仍是 `add`，
会被当成“未复制”重新写回 → 形成**删除-重写振荡**。

所以淘汰必须留**墓碑**（复用台账，不删行）：

```sql
-- 已在 3.3 增加
state TEXT NOT NULL DEFAULT 'active'   -- active | pruned
```

淘汰流程（`run_round` 末尾，每团队每成员）：

```python
limit = config.team_memcopy_per_member_limit        # 默认 300
if count_active(team, member) > limit:
    for row in oldest_active(team, member, count - limit):
        delete dest file
        update memory_copy set state='pruned' where ...
        # 保留 content_hash 与 source_ts，作为“已处理过这一版本”的墓碑
```

复制时的判断：

```python
row = ledger.get(team, uri, member)
if row and row.hash == digest and row.state == 'pruned':
    skip                     # 这一版本已被淘汰，不回流
elif row and row.hash == digest and row.state == 'active':
    skip                     # 已是当前版本
else:
    write; state = 'active'  # 内容变了（或从未复制）→ 重新写
```

即：**同一版本不重复回流；内容更新则重新激活。**

### 5.3 参数

| 配置 | 默认 | 含义 |
| --- | --- | --- |
| `team_memcopy_per_member_limit` | 300 | 每成员每团队保留条数上限 |
| `team_memcopy_prune_batch` | 50 | 每轮最多淘汰条数（避免单轮 IO 峰值） |
| `team_memcopy_retention_days` | 0（关闭） | 按天数淘汰，0 表示只按条数 |

### 5.4 不做的替代方案（记录理由）

| 方案 | 不采用原因 |
| --- | --- |
| 检索降权 | OV 侧无按来源加权的接口，不在控制台能力范围 |
| 只保留被检索过的 | 无检索访问日志，拿不到命中数据 |
| 月报式摘要压缩 | 需要 LLM 提炼，破坏“零模型调用”这个核心优势 |

### 5.5 验收

- 单测：`limit=3`、写入 5 条 → 最旧 2 条 `state=pruned`，文件已删；
- 单测：淘汰后同内容再跑一轮 → **不重写**（振荡回归测试）；
- 真实环境：把 `limit` 设成 5 跑轮 → 每成员恰好保留 5 条 active，其余文件 404。

### 5.6 工作量

约 **60 行** + 迁移 + 单测。风险中（涉及删除，必须有回归测试兜底）。

---

## 6. 汇总：改动清单

| 文件 | 改动 | 行数 |
| --- | --- | --- |
| `src/domain/memcopy.py` | `_ops` 支持 delete；`merge_ops`；两阶段 `run_round`；`purge_member`；淘汰逻辑；墓碑判断 | ~180 |
| `src/domain/memcopy.py` | 台账迁移：`source_ts`、`state`、`rows_of_member`、`forget_member`、`forget_one`、`oldest_active` | ~60 |
| `src/domain/teams.py` | `remove_member` 调 `purge_member` 并返回清理结果 | ~10 |
| `src/views/api_routes.py` | 新增 `POST /api/team/leave`；`/api/team/members` 返回清理统计 | ~25 |
| `src/core/ovclient.py` | 三个新配置项 | ~6 |
| `config.json` / `config.company.json` | 新配置默认值 | ~6 |
| `web/teams.js` | 移除成员时提示“将清理 N 份副本”；显示淘汰上限 | ~20 |
| `dsh-gateway-switch/index.js` | 删团队 key 时调用 `/api/team/leave` | ~40 |
| `test/` | 4 组单测（合并、删除、墓碑、水位） | ~150 |

总计约 **500 行**，2 天内可完成并验证。

---

## 7. 实施顺序与放行标准

### 7.1 顺序（依赖驱动）

```text
① 缺口 2（版本收敛）
   理由：它把 _ops 的产出统一成「每 uri 一条操作」，缺口 1 的 delete 才能直接接到同一合并里；
        缺口 4 的墓碑判断也依赖稳定的 source_ts。先做它，后面两项都省事。

② 缺口 1（删除传播）   —— 依赖 ① 的合并结果
③ 缺口 3（成员生命周期）—— 独立，可与 ② 并行
④ 缺口 4（生命周期）   —— 依赖 ①②，最后一做
```

### 7.2 放行标准

| 阶段 | 条件 |
| --- | --- |
| 5 人试点 | 现在即可（① 可先不做，错了手工清） |
| 20 人上线 | ①②③④ 全部完成 + 4 组单测通过 + 一次真实环境回归（临时成员加入→回流→移除→删源→淘汰） |

### 7.3 明确不在本方案范围

| 事项 | 原因 |
| --- | --- |
| 部署到公司服务器、TLS、服务化 | 属基础设施，需另行排期（这是 20 人规模的**最大实际风险**：现在跑在一台笔记本上） |
| 多实例并发控制（数据库级锁） | 单实例假设不变；多实例需要 leader 选举，改动大 |
| 写预算 / 索引风暴观测 | 20 人满配一轮 3.2 分钟，窗口内有余量，可后置 |
| 检索降权 | OV 侧无能力 |
| 公司环境控制台 token | 独立小项，启用 8766 对外前必须补 |

---

## 8. 验收测试设计（可执行）

### 8.1 单测（假 client，不碰真实 OV）

```python
def test_merge_keeps_newest():
    a = {"uri": "u1", "kind": "update", "text": "old", "ts": "2026-11-16T10:00:00+00:00"}
    b = {"uri": "u1", "kind": "update", "text": "new", "ts": "2026-11-16T11:00:00+00:00"}
    assert merge_ops([a, b])[0]["text"] == "new"

def test_delete_wins_over_older_add():
    add = {"uri": "u1", "kind": "add", "ts": "...T10:00:00"}
    dele = {"uri": "u1", "kind": "delete", "ts": "...T11:00:00"}
    assert merge_ops([add, dele])[0]["kind"] == "delete"

def test_older_source_ts_not_written():
    # 库里 source_ts 较新 → 跳过写入，只计 skipped

def test_pruned_tombstone_prevents_rewrite():
    # 内容未变 + state=pruned → 不重写（振荡回归）

def test_prune_keeps_limit():
    # limit=3, 写 5 条 → 2 条 pruned 且文件已删
```

### 8.2 真实环境回归（一次跑完）

```text
1. 临时成员 tmp-probe 加入 rd-team
2. 跑一轮 → 确认 tmp-probe 空间有 TeamRD-* 副本、台账有行
3. 移除该成员 → 确认副本 404、台账 0 行、后续轮次不再复制
4. 团队侧删除一份 cases 文件（或构造 deletes diff）→ 跑一轮 → 成员侧同步删除
5. 把 limit 设 5 → 跑一轮 → 每成员 5 条 active，多余文件 404
6. 再跑一轮 → copied=0（墓碑生效，无振荡）
7. 清理限时配置，恢复默认
```

---

## 9. 风险与回滚

| 风险 | 缓解 |
| --- | --- |
| 删除类改动误删成员自己的记忆 | 只删台账登记过的 `(team, uri, member)`；dest 路径由同一个 `_dest()` 生成，绝不按目录批量删 |
| 迁移失败 | `ALTER TABLE ... ADD COLUMN` 带默认值，可重复执行；`data/*.db` 改动前先备份 |
| 淘汰把还在用的内容删掉 | 先只开 `limit` 不开 `retention_days`；观察一周再调 |
| 插件侧 leave 未部署 | 控制台侧移除成员已能完成治理，插件改动可后置 |

回滚：代码回退到 0.23.2 即可——新增列不参与旧逻辑读取，旧代码忽略 `state`/`source_ts` 两列，
数据无需回滚（只是 `pruned` 的条目不会自动恢复，需要时重新跑一轮会按新状态写回）。

---

## 10. 待确认（评审时请拍板）

1. **淘汰上限默认值**：300 是否合适？（按实测 300 约等于 1 个月的人均产出）
2. **是否启用按天数淘汰**（`retention_days`），还是只用条数上限？
3. **插件侧 `/api/team/leave`** 是否本轮就做（做则同事退团自动清副本，不做则靠管理员手动移除）？
4. **`cases` 是否也纳入淘汰**（它是按需检索的高价值内容，可能应豁免、只淘汰 `experiences`）？
