# 租户记忆归集 · 实现方案（一期）

> ⚠️ **已废弃（2026-11-26）**：一期「租户记忆归集」实现方案，落点 `resources/tenants/` 已废弃。
> 现行方案见 [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md)。
> 本文仅作历史留档，**不要作为实现依据**。

> 配套设计：[DESIGN-project-memory-engine.md](./DESIGN-project-memory-engine.md)
> 状态：待评审
> 范围：控制台侧（`ov-memory-console`）；不改 OpenViking 上游源码

---

## 一、总体结构

```
┌─ 触发 ───────────────────────────┐
│ 手动 API（一期唯一入口）           │
└──────────────┬───────────────────┘
               ↓
┌─ 匹配（纯函数，可单测）───────────┐
│ rules.py：白名单匹配 + 疑似检测    │
│ 输入：记忆条目 → 输出：租户 or None │
└──────────────┬───────────────────┘
               ↓
┌─ 归集 ───────────────────────────┐
│ collector.py：读原文 → 守卫 → 写副本│
│              → 加归属头 → 更新索引  │
└──────────────┬───────────────────┘
               ↓
┌─ 存储 ───────────────────────────┐
│ store.py：批次与结果（可撤销）      │
└──────────────────────────────────┘
```

**一期没有 ACL 模块**——租户目录全员可读，直接继承 `resources` 根的权限（设计文档六.1 方案 A）。
仅在 `_unassigned/` 需要限制管理员时调一次 `set_acl`（附带重试）。

---

## 二、模块划分

### 2.1 新增文件

| 文件 | 预估行数 | 职责 |
|---|---|---|
| `src/domain/tenantmem/rules.py` | ~140 | 白名单匹配、疑似检测（纯函数） |
| `src/domain/tenantmem/store.py` | ~170 | SQLite：白名单、批次、结果、待定 |
| `src/domain/tenantmem/collector.py` | ~240 | 归集执行：读→判→守卫→写→索引 |
| `src/domain/tenantmem/service.py` | ~180 | 编排：dry-run、批量归集、撤销 |
| `src/domain/tenantmem/__init__.py` | ~10 | 导出 |
| `src/views/tenantviews.py` | ~150 | HTTP 路由 |

单文件均 < 700 行。

### 2.2 复用既有能力

| 复用 | 来源 | 用途 |
|---|---|---|
| `OVClient.list_memories` | `src/core/ovclient.py` | 列个人记忆 |
| `OVClient.read_text` / `write_text` | 同上 | 读写 `viking://` |
| `sqlite_connect` / `OVError` / `utc_now` | 既有 | DB / 错误 / 时间 |
| `set_acl` 调用 | `src/domain/share.py` | 仅 `_unassigned` 用 |

**不新建**：不新造调度器（一期手动触发）、不新造 ACL 客户端、不新造配置加载。

---

## 三、数据模型

### 3.1 表结构

```sql
-- 租户白名单与别名（从 config 导入）
CREATE TABLE tenant_alias (
    tenant      TEXT NOT NULL,
    alias       TEXT NOT NULL,
    is_primary  INTEGER DEFAULT 0,   -- 主名（中文名）
    PRIMARY KEY (tenant, alias)
);

-- 归集批次
CREATE TABLE collect_batch (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mode        TEXT NOT NULL,       -- dryrun | apply
    status      TEXT NOT NULL,       -- running | done | failed | rolled_back
    users       TEXT DEFAULT '',     -- 本次扫描的用户，逗号分隔
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    stats       TEXT                 -- JSON
);

-- 每条记忆的归集结果（撤销依据）
CREATE TABLE collect_row (
    batch_id    INTEGER NOT NULL,
    user_id     TEXT NOT NULL,
    uri         TEXT NOT NULL,
    tenant      TEXT DEFAULT '',
    action      TEXT NOT NULL,       -- copied | indexed | skipped | unmasked | suspect
    target      TEXT DEFAULT '',
    content_hash TEXT DEFAULT '',
    matched_alias TEXT DEFAULT '',
    error       TEXT DEFAULT '',
    PRIMARY KEY (batch_id, uri)
);

-- 待人工确认：疑似租户但不在白名单
CREATE TABLE suspect_tenant (
    uri         TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    title       TEXT,
    hint_zh     TEXT DEFAULT '',     -- 抽到的中文名
    hint_en     TEXT DEFAULT '',     -- 抽到的英文简称
    reason      TEXT,
    created_at  TEXT
);
```

DB 文件：`state/tenant_memory.sqlite3`。

### 3.2 为什么没有 `project_meta` 表

一期没有项目层，`_tenant.md` 的统计在归集时直接重写，不需要缓存表。

---

## 四、匹配引擎（rules.py）

### 4.1 接口

```python
@dataclass
class Match:
    tenant: str
    alias: str          # 命中的是哪个别名，写进归属头
    source: str         # title | summary | text

def match_tenant(entry: dict, tenants: dict) -> Match | None:
    """命中返回 Match，否则 None。纯函数，无 IO。"""

def detect_suspect(entry: dict, tenants: dict) -> tuple[str, str] | None:
    """疑似租户但不在白名单时，返回抽到的 (中文名, 英文简称)。"""
```

### 4.2 匹配顺序

```
标题 → 摘要 → 正文
     ↓ 都未命中
None（调用方跳过）
```

同一段文本里，**长别名优先**：

```python
for alias in sorted(aliases, key=len, reverse=True):
    if match_alias(text, alias):
        return tenant
```

### 4.3 别名匹配

```python
def match_alias(text: str, alias: str) -> bool:
    if alias.isascii():
        # 英文必须加词边界：lego 不能匹配 college，bsd 不能匹配 lbsdd
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])",
                         text, re.IGNORECASE) is not None
    return alias in text
```

### 4.4 疑似检测（白名单建设的输入）

当匹配失败时，用格式粗筛找“像租户”的：

```python
SUSPECT_RE = re.compile(r"([\u4e00-\u9fa5]{2,6})\s*[（(]\s*([A-Za-z][A-Za-z0-9_-]{2,15})\s*[)）]")

# 只在标题里找（正文噪声太大）
# 排除常见非租户词
STOPWORDS = {"压缩", "虚拟", "通用", "平台", "系统", "接口", "版本", "缓存"}
```

命中且中文名不在白名单 → 记进 `suspect_tenant`，供人工确认。
**它不参与归集**，只作为白名单扩充的线索。

### 4.5 配置

`config.json`：

```json
{
  "tenant_memory": {
    "tenants": {
      "星巴克": ["starbucks", "sbux"],
      "乐高": ["lego"],
      "福耀": ["fuyao"],
      "喜茶": ["heytea"],
      "波司登": ["bsd"],
      "快乐蜂": ["jfcchina"]
    },
    "sensitive_words": ["sk-", "ovgw_", "password", "secret", "token", "192.168."],
    "batch_limit": 200,
    "enabled": false
  }
}
```

`enabled` 默认 `false`——一期**必须人工触发**。

---

## 五、归集器（collector.py）

### 5.1 单条流程

```
① 读源记忆全文
     ↓
② 敏感词守卫
     命中 → action=indexed（只写索引，不写正文）→ 结束
     ↓
③ content_hash = sha256(正文)
     ↓
④ 查已归集记录
     hash 相同 → action=skipped → 结束
     hash 不同 → 覆盖更新
     ↓
⑤ 写副本到 tenants/<租户>/memory/{owner}-{slug}.md
     内容 = 归属头 + 正文
     ↓
⑥ action=copied，记 target
     ↓
⑦ 批次结束后统一更新 _tenant.md
```

### 5.2 归属头

```markdown
<!-- memory-meta
owner: Jiashuai_Chen
source: viking://user/Jiashuai_Chen/memories/cases/地图导师联动.md
category: cases
tenant: 星巴克
matched_alias: starbucks
collected_at: 2026-11-23T10:00:00+08:00
content_hash: sha256:abc123...
-->

# 原记忆标题

（原文正文）
```

### 5.3 文件名

```python
def slug(title: str) -> str:
    text = re.sub(r"[\\/:*?\"<>|\s]+", "-", title.strip())
    return text[:60] or "untitled"
```

最终：`{owner}-{slug}.md`，重名追加 `-2`、`-3`。

### 5.4 索引重写

`_tenant.md` 的「## 记忆」段**整段重写**，不追加：

```python
def rewrite_memory_section(text: str, items: list[dict]) -> str:
    """替换 '## 记忆' 到下一个 '## ' 或文件尾。frontmatter 与人工段不动。"""
```

好处：多次运行不会积累重复行。

### 5.5 多用户扫描

一期要扫「所有人的租户记忆」，但**一次只处理一个用户**，避免单批过大：

```python
def collect(user_id: str, limit: int, dry_run: bool) -> dict
```

批次记录里记 `users`，多用户由上层循环调用。

---

## 六、HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tenant/stats` | 概览：各租户记忆数、待确认数 |
| GET | `/api/tenant/list` | 租户列表 |
| POST | `/api/tenant/collect` | 触发归集 `{user, dry_run, limit}` |
| GET | `/api/tenant/batch/<id>` | 批次详情 |
| POST | `/api/tenant/rollback` | 撤销批次 `{batch_id}` |
| GET | `/api/tenant/suspect` | 疑似租户列表（仅管理员） |
| POST | `/api/tenant/suspect/confirm` | 确认并加入白名单 `{zh, en}` |
| POST | `/api/tenant/alias` | 维护别名 |

### 6.1 collect 请求/响应

```json
{"user": "Jiashuai_Chen", "dry_run": true, "limit": 200}
```

```json
{
  "batch_id": 12,
  "dry_run": true,
  "stats": {
    "scanned": 200,
    "matched": 11,
    "skipped": 189,
    "unmasked": 2,
    "suspect": 3
  },
  "samples": [
    {"uri": "...", "title": "星巴克考试错题集需求",
     "tenant": "星巴克", "alias": "星巴克", "source": "title"}
  ]
}
```

### 6.2 rollback

按 `collect_row` 里 `action=copied` 的记录删除 `target`；`indexed` 的只删索引行。
**只删副本，不动源记忆。** `batch.status → rolled_back`。

---

## 七、实施顺序

| 阶段 | 内容 | 写入 | 验收 |
|---|---|---|---|
| **P0** | `rules.py` + 单测 | 无 | 20+ 用例，零误配 |
| **P1** | `store.py` + dry-run | 无 | 真机出统计与样本 |
| **P2** | `collector.py` 写副本 | **首次写入** | 跑通一个租户 |
| **P3** | `_tenant.md` 索引重写 | 写元数据 | 多次运行无重复行 |
| **P4** | rollback + suspect | 可回退 | 撤销后目录复原 |
| **P5** | `tenantviews.py` + 页面 | — | 管理员能操作 |

**P2 之前零写入**。

---

## 八、测试策略

### 8.1 单元测试

| 对象 | 用例重点 |
|---|---|
| `rules.match_tenant` | 中文名命中、英文别名命中、词边界（`lego` vs `college`）、长别名优先、标题优先于正文、全不命中 |
| `rules.detect_suspect` | 抽中文+英文、停止词排除、已在白名单的不报 |
| `collector.slug` | 中文保留、特殊字符、超长截断、重名 |
| `collector.rewrite_memory_section` | 段落替换不破坏 frontmatter、空列表、重复运行不叠加 |

**不做**：纯 getter/setter、常量断言。

### 8.2 真机验证

| # | 验证 | 方法 |
|---|---|---|
| 1 | 目录结构 | 读 `viking://resources/tenants/<租户>/` |
| 2 | 归属头完整 | 读副本前 12 行 |
| 3 | 可回溯 | 按 source 读原文，内容一致 |
| 4 | 幂等 | 同批跑两次，第二次全 skipped |
| 5 | 撤销 | rollback 后目录无残留 |
| 6 | 跳过不留痕 | 未命中记忆没产生文件 |
| 7 | 多用户 | owner 字段与扫描用户一致 |

---

## 九、风险与降级

| # | 风险 | 降级 |
|---|---|---|
| 1 | 白名单不全漏识别 | dry-run 输出 suspect 样本，人工补全后重跑 |
| 2 | 误归集污染租户目录 | 默认 `enabled=false`；dry-run 先行；批次可撤销 |
| 3 | 隐私外泄 | 敏感词守卫；先只跑 1-2 个用户看效果 |
| 4 | OV 接口慢 | 单批 200 条上限 |
| 5 | `_tenant.md` 人工内容被覆盖 | 只重写「## 记忆」段 |
| 6 | `set_acl` 锁超时（仅 `_unassigned`） | 重试 3 次 |

---

## 十、不做的事

| # | 不做 | 原因 |
|---|---|---|
| 1 | 改 OpenViking 上游 | 外挂实现，上游升级会覆盖 |
| 2 | 自动 apply | 外部影响不可逆，一期人工触发 |
| 3 | 项目层 | 二期 |
| 4 | 平台经验 | 二期 |
| 5 | 定时调度 | 先手动跑通 |
| 6 | 会话继承 | 记忆↔会话链路不存在 |
| 7 | 语义聚类 | 误报率高 |
