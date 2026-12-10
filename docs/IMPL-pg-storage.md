# 存储改造 · PostgreSQL 实施记录

> 状态：**已实施，本地验收通过**
> 日期：2026-11-24
> 分支：`feat/pg-only-storage`（备份分支 `backup/pre-pg-sqlite`，快照提交 `635b173`）
> 前置设计：[DESIGN-pg-storage.md](./DESIGN-pg-storage.md)
> 环境：本地 PostgreSQL **16.16**（docker，端口 55432）+ 本地 OpenViking（1933）

---

## 一、改了什么

### 1.1 新增

| 文件 | 作用 |
|---|---|
| `src/core/db.py` | 连接层唯一入口：连接池、事务、`?`→`%s` 转换、schema 版本查询 |
| `scripts/schema.pg.sql` | 14 张表的 DDL（13 张业务表 + `schema_version`），幂等 |
| `scripts/init_db.py` | 建表 + 写版本；可重复执行，支持 `--print-only` |
| `scripts/migrate_sqlite_to_pg.py` | SQLite → PG 一次性迁移，含体检、类型归一、逐表内容校验 |
| `test/pgfixture.py` | 测试库自动派生（`ov_console_test`）+ 建表 + `reset()` |
| `test/test_pg_storage.py` | 10 条方言专项用例 |

### 1.2 修改

| 文件 | 改动 |
|---|---|
| `src/domain/share.py` | 删 `_SCHEMA`/`_migrate`；`_connect` → `db.connect()`；`find_active` 加 `?::text` 类型转换 |
| `src/domain/teams.py` | 同上；`INSERT OR REPLACE team_members` → `ON CONFLICT DO UPDATE` |
| `src/domain/teamsync.py` | **`claim` 重写**为 CTE + `SKIP LOCKED` + `RETURNING`；`INSERT OR IGNORE` → `ON CONFLICT DO NOTHING`；删 `SCHEMA`/`INDEX`/`COLUMNS` |
| `src/domain/memcopy.py` | `INSERT OR REPLACE` → `ON CONFLICT DO UPDATE`（显式全列）；删 `SCHEMA`/`INDEXES`/`MIGRATIONS` |
| `src/domain/agentcfg.py` | 删 `_ensure`/`SCHEMA`；`INSERT OR IGNORE` → `ON CONFLICT DO NOTHING` |
| `src/domain/distill_store.py` | 删 9 个 `ALTER TABLE` 补丁与 `SCHEMA`；两处行访问改列名 |
| `src/domain/tenantmem/store.py` | 裸 `sqlite3.connect` 收口；`lastrowid` → `RETURNING id`；`INSERT OR REPLACE` → upsert |
| `src/views/transferviews.py` | 裸 `sqlite3.connect` 收口；`dict(zip(keys,row))` → `dict(row)` |
| `app.py` | 删 `_db_path`；新增 `_init_db`（配池 + ping + 版本校验 + 降级）；退出改 `db.close()` |
| `src/core/ovclient.py` | `share_db` → `db_url`；新增 `DB_URL_ENV=OV_DB_URL` |
| `src/views/api_routes.py` | `/api/health` 增加 `db_backend` / `db_schema_version` |
| 4 个 config 模板 | `share_db` → `db_url`（值留空，部署时用环境变量注入） |
| `Dockerfile` / `pyproject.toml` / `k8s/*` | 依赖、环境变量、PVC 与注释同步 |

### 1.3 删除

- `src/core/sqliteutil.py`（整个文件）
- 6 个 store 里的 `_migrate` / `PRAGMA table_info` / `ALTER TABLE ... ADD COLUMN` / `executescript(SCHEMA)`
- `k8s` 与代码注释里「SQLite 单写者」的说明

净变化：**代码变短约 80 行**（补丁式迁移代码全部消失），但因为新增了连接层与脚本，文件数 +5。

---

## 二、踩坑记录（都是实测撞出来的）

### 2.1 `? IS NULL` 在 PG 推断不出类型

**现象**：共享一条记忆时报 `IndeterminateDatatype: could not determine data type of parameter $3`，
但同样的 SQL 在 SQLite 下正常。

**原因**：`share.py` 的 `find_active` 用 `((team_id IS NULL AND ? IS NULL) OR team_id = ?)`
把 `None` 当参数传。PG 的 `IS NULL` 不接受无类型参数——它需要知道这个 `$3` 是什么类型。

**改法**：显式转换 `?::text IS NULL`。**这是 PG 的普遍规则**：任何「参数不参与比较、只做 IS NULL /
IS NOT NULL」的位置都要加类型。

### 2.2 psycopg_pool 的 `configure` 回调会把连接留在 INTRANS

**现象**：启动卡满 5 秒后 `PoolTimeout: pool initialization incomplete`，
日志里刷 `connection left in status INTRANS by configure function ... discarded`。

**原因**：想用回调统一执行 `SET statement_timeout = 30000`，但 `SET` 会开启事务，
回调结束时连接处于事务中，池子判定不可用并丢弃重连，无限循环。

**改法**：把超时塞进 libpq 的 `options`，根本不进回调：

```python
kwargs={"row_factory": dict_row, "options": "-c statement_timeout=30000"}
```

### 2.3 psycopg3 的 `executemany` 在游标上，不在连接上

**现象**：`AttributeError: 'Connection' object has no attribute 'executemany'`，
迁移脚本第一批就挂。

**原因**：`sqlite3.Connection` 有 `executemany`，psycopg3 只有 `Connection.execute`，
批量写入要拿 `cursor()`。

**改法**：`db.Conn.executemany` 内部 `cursor = conn.cursor(); cursor.executemany(...)`。
顺带处理空序列（`memcopy.record_many([])` 是正常场景，psycopg 不喜欢空列表）。

### 2.4 `dict(zip(keys, row))` 在 dict 行下把字段名当值

**现象**：搬运记录列表的每个字段都等于字段名，比如 `{"id": "id", "status": "status"}`。

**原因**：原来行是 `sqlite3.Row`，迭代它得到**值**，`zip(keys, row)` 恰好配成键值对；
换成 `dict_row` 后迭代 dict 得到**键**，于是把键名当成了值。**这个错误不会抛异常**，只是数据错。

**改法**：`dict(row)`。同时全代码扫了一遍 `row[0]` 这类下标访问（共 2 处，已改列名）。

### 2.5 SQLite 的动态类型：整数被存成字符串

**现象**：迁移时 `teams` 表内容校验不一致（源 `f470f0...` / 目标 `153d2b...`），
另外 `provisioned` 直接撞 `NotNullViolation`。

**原因**：老库用 `ALTER TABLE teams ADD COLUMN provisioned TEXT` 补的列，
代码写入的 `1` 被存成字符串 `'1'`；另一个用户该列是 `NULL`，而 PG 侧是 `NOT NULL DEFAULT 0`。

**改法**：迁移脚本按目标列类型做归一（`data_type` → int/bool/str），
并对「目标 NOT NULL 且有默认值、源为 NULL」的列补默认值。改完后逐表摘要全等。

### 2.6 字面量百分号必须转义

**现象**：设计阶段预判，实施时用单测锁死。`memcopy` 的淘汰查询里有
`source_uri NOT LIKE '%/memories/cases/%'`，psycopg 的 pyformat 把裸 `%` 当占位符。

**改法**：`sql.replace("%", "%%").replace("?", "%s")`，**顺序不能反**。
`test/test_pg_storage.py::test_like_with_literal_percent_runs` 直接跑这条真实 SQL。

---

## 三、迁移结果

本地 `data/` 下三个库 → PG，**2021 行**：

| 源库 | 表 | 行数 |
|---|---|---|
| `shares.db` | shared_assets | 219 |
| | share_audit | 184 |
| | teams | 3 |
| | team_members | 8 |
| | team_sync | 12 |
| | memory_copy | 455 |
| | agent_members / agent_clients / agent_events | 1 / 4 / 168 |
| | distill_runs | 13 |
| `tenant_memory.sqlite3` | collect_batch / collect_row | 275 / 675 |
| `transfers.db` | session_transfers | 4 |

校验方式：每表「行数 + 按主键排序后整行 `repr` 拼串的 SHA-256」相等，13 张表全部通过。
迁移后自增序列已校准（`collect_batch` 1–299 连续无空洞，实测插入不撞主键）。

---

## 四、验证证据

### 4.1 单测

```text
Ran 60 tests in 6.5s — OK
```

原 50 条（`test_tenantmem_rules.py` 21 条纯函数 + `test_memcopy_governance.py` 29 条走真库）
+ 新增 10 条方言专项。测试库由 `pgfixture` 自动建 `ov_console_test`，每次用例前 TRUNCATE。

### 4.2 真机接口

| 动作 | 结果 |
|---|---|
| `/api/health` | `db_backend=postgres`、`db_schema_version=1` |
| 团队列表 / 详情 | 3 个团队、成员关系正确 |
| 新建团队（含 OV 用户/组/目录/ACL） | 建 → 列 → 详情 → 删 全通 |
| 共享一条记忆 | `ok=1`，`shared_assets` 落库，OV 副本可读 |
| 撤销该共享 | 状态 `revoked`，OV 副本删除 |
| 租户归集（定时调度真实跑） | 24 个用户批次，`collect_batch`/`collect_row` 落库，id 连续 |
| 撤销归集批次 | 批次 295 `done` → `rolled_back` |
| 提炼历史 | 13 条可读，`output_uris` 正常解析 |
| 搬运台账 | 4 条，字段值正确（修完 §2.4 后） |
| 记忆代理 | 档案可读；切换归属写入成功（版本 159→160→161，已还原原值） |
| 首页 / 静态资源 | 200，13.9 KB + 20.6 KB |

### 4.3 降级

`OV_DB_URL` 指向不存在的端口启动：

```text
[startup] 数据库不可用，跳过回流调度与租户定时归集
GET /api/health → 503
{"error": "控制台以降级模式运行：数据库不可用：连不上 PostgreSQL（PoolTimeout: ...）"}
```

进程不退出、后台线程不启动、原因可读。

---

## 五、怎么跑

```bash
# 1. 起库（端口 55432，避开本机可能已占用的 5432）
docker run -d --name ovpg-local --restart unless-stopped \
  -e POSTGRES_USER=ovconsole -e POSTGRES_PASSWORD=ovconsole -e POSTGRES_DB=ov_console \
  -e TZ=Asia/Shanghai -p 55432:5432 -v ovpg-local-data:/var/lib/postgresql/data \
  postgres:16-alpine

# 2. 建表
python scripts/init_db.py --dsn postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console

# 3. 从旧 SQLite 搬数据（首次；--dry-run 先体检）
python scripts/migrate_sqlite_to_pg.py --dsn postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console

# 4. 起控制台
$env:OV_DB_URL = "postgresql://ovconsole:ovconsole@127.0.0.1:55432/ov_console"
python app.py

# 5. 测试
python -m unittest discover -s test -v
```

公司环境只差两件事：把 DSN 换成公司 PG 的（`OV_DB_URL` 走 Secret），
以及确认账号有没有 DDL 权限（没有就让 DBA 执行 `scripts/schema.pg.sql`，应用只校验版本）。

---

## 六、没做的

| # | 内容 | 原因 |
|---|---|---|
| 1 | 多副本 | 用户明确暂不做。`claim` 已按 `SKIP LOCKED` 写好，但调度锁与 `jobs` 看板仍在内存 |
| 2 | 审计日志入库 | 只追加 + 读尾部，文件更简单 |
| 3 | 团队回流跑整轮、DIstill 新跑一轮 | 改的是进程内逻辑，与存储层无关，留到公司环境首轮验证 |
| 4 | `pg8000` 兜底路径 | 本地能拉到 `psycopg[binary]`，备选方案只写进文档 |
| 5 | 数据迁移的增量模式 | 迁移时停机，一次性搬完，不需要增量 |
