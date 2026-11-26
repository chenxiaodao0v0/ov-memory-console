# 租户记忆 · 规则引擎与项目级 ACL

> ⚠️ **已废弃（2026-11-26）**：「规则 = 空间」+ 客户×产品二维分类。分类模型已被 v2 推翻；其中 ACL 机制（先锁门再搬东西、restricted 语义）仍然有效，已并入 v2。
> 现行方案见 [DESIGN-project-memory-v2.md](./DESIGN-project-memory-v2.md)。
> 本文仅作历史留档，**不要作为实现依据**。

> 目标闭环：小明拜访小美生成记忆 → 规则把它归到「安踏项目A」空间 → 小王第二天能复习该项目全部记忆，局外人读不到。
>
> 本文记录的是**已实现并真机验证**的版本，不是设计草案。

---

## 一、核心模型：一条规则 = 一个项目空间 = 一套 ACL

规则负责三件事：

1. 从候选池里挑出哪些记忆属于它（`match`）
2. 这些记忆写到哪些租户目录（`tenants`，多租户时扇出多份）
3. 目录对谁开（`members` / `admin`）

**为什么规则必须独占目录**：`PUT /api/v1/acl` 的语义是「entries 整体替换 direct grants」。
同一个目录若被两条规则写，后跑的会把先跑的成员表**静默覆盖**——这种 bug
只在「某人某天发现看不了」时才暴露。让规则独占目录，问题从根上不存在。

---

## 二、配置格式

规则存在 `config.json` 的 `tenant_rules` 数组里（文件即事实，不另存一份状态）。

```jsonc
{
  "tenant_rules": [
    {
      "id": "ai-peilian",              // 小写字母/数字/-/_，2-49 位，兼作记账标识
      "name": "AI陪练",
      "enabled": true,
      "scope": {                        // 候选池：不填 users = 全员（排除服务账号）
        "users": ["alice", "bob"],
        "since_days": 180,              // 按修改时间粗筛
        "limit": 300
      },
      "tenants": ["安踏", "福耀", "星巴克"],   // 多租户 → 扇出多份
      "members": { "alice": "write", "bob": "read", "zhangsan": "read" },
      "admin": "alice",                 // 兜底 manage，防成员全离职后目录锁死
      "summary_only": true,             // 与租户空间同时命中时，租户侧只留摘要
      "output": "projects/AI陪练",       // 产物子目录，禁止 .. 和绝对路径
      "match": {
        "categories": ["cases", "experiences", "events", "entities"],
        "none_of": { "title_contains": ["内部工具"] },
        "any_of": [
          { "title_contains": ["AI陪练", "ai-coach"] },
          { "text_contains": ["陪练"] }
        ]
      }
    }
  ]
}
```

### 匹配字段语义

| 字段 | 查哪里 | 说明 |
|---|---|---|
| `categories` | 记忆类别 | 白名单。公司环境 events 占 39%，**池子必须含 events** |
| `title_contains` | 标题 | 英文按词边界（`anta` 不匹配 `Santa`） |
| `summary_contains` | 摘要 | 摘要由统一特征层按类别抽取 |
| `text_contains` | 标题+摘要+正文 | 泛词用这个，不必记该填哪个字段 |
| `date_after/before` | 日期 | 路径 `YYYY/MM/DD` → 正文日期 → 空。**缺失时跳过范围条件**（宁可放过） |
| `chars_lt/chars_gt` | 正文字数 | 按真实字符数，不用字节数（中文一字 3 字节） |
| `filename_contains` | 文件名 | 只查 slug。文件名是写入时定的、标题是从正文抽的，两者会不一致 |
| `links_to_category` | 链接目标 | 记忆链接到了哪些类别。实测链接路径自带类别，不用读目标文件 |
| `any_of` | — | OR 组，可写在 `match` 内或规则顶层 |
| `none_of` | — | 排除组，命中即整条否决 |

---

## 三、执行流程

```
个人记忆池（全员或指定用户）
  ↓ 预筛 1：文件名 + 类别（不读正文，最便宜）
  ↓ 预筛 2：服务端 grep 捞正文关键词候选
  ↓ 读正文 → 统一特征 MemoryFeature（title/summary/date/chars/text）
  ↓ 规则判定
  ↓ **先锁门**：mkdir → ensure_acl_target → set_acl(restricted)
  ↓ 再搬东西：写 tenants/<租户>/<output>/memory/<owner>-<title>.md
  ↓ 记账：每条 规则×租户 一个批次（rule_id + space_uri）
```

### 为什么每条规则 × 每个租户单开一个批次

`collect_row` 主键是 `(batch_id, uri)`。一条记忆在多租户扇出时要写多份，
同一批内必然撞主键。拆成独立批次后落点天然隔离，撤销也能按批次精确回滚。

---

### 3.1 统一特征提取层（features.py）

四类记忆结构完全不同，但规则只该面向同一组字段。这一层负责归一化：

```python
MemoryFeature(uri, user_id, category, title, summary, date, chars, text, link_categories)
```

**摘要按类别分派**（实测出来的优先级，不是猜的）：

| 类别 | 首选 | 次选 | 兜底 |
|---|---|---|---|
| cases | `## Task Signature` | `## Summary` | 正文前 300 字 |
| experiences | `## Situation` | — | 正文前 300 字 |
| events | 一级 `# Summary` | `## Summary` | 正文前 300 字 |
| entities | 标题下第一段 | `## Description` | 正文前 300 字 |

**日期三级兜底**：路径 `YYYY/MM/DD` → 正文 `YYYY-MM-DD` → 空。
events 路径带日期，覆盖率 100%；cases/experiences 两者都没有，取不到。

**链接类别**：实测 `Linked Experiences` 的格式是 `[名字](../experiences/xxx.md)`，
路径里带类别，所以一条正则就能判断「它关联的是经验还是案例」，不用读目标文件。

**容错三点**：
1. 结构缺失不报错，返回兜底值
2. 结构漂移靠 `SECTION_ALIASES` 加别名（中文小标题、`## 1. Summary` 都认）
3. 批次内缓存 `uri → MemoryFeature`：`run_rules` 整轮共享，多条规则扫同一个池
   时同一条记忆只读一次正文。实测两条规则跑同一池：读正文次数从 34 降到 17。

**实测**（抽样 32 条真实记忆）：

| 指标 | 值 |
|---|---|
| 结构命中 | **31/32 = 97%**（验收线 95%） |
| 兜底截断 | 3% |
| 空摘要 | 0 |
| events 日期覆盖 | 100% |
| 单条耗时 | 0.27 秒 |

`scripts/verify_features.py` 可随时复跑。

---

## 四、ACL 语义（全部实测）

### 4.1 restricted 真的切断继承

```
acl_mode     = restricted
direct       = [{alice, manage}, {bob, read}]
inherited    = [{"principal": "user:*", "level": "manage"}]   ← 父级仍然挂着全员
effective    = [{alice, manage}, {bob, read}]                  ← 但被切断了
```

`resources/tenants/*` 默认是 `inherit`，继承到的是 `user:* manage`——**全账号可读可改**。
不打 restricted，规则里配的成员表等于没写。判断是否生效**必须看 effective，不要看 inherited**。

### 4.2 必须先设 ACL 再写文件（这条最要命）

实测：写完 20 个文件后立刻 `set_acl` → `409 lock acquire timed out`。
此时目录仍是 `inherit`，**局外人直读和检索都能拿到数据**——这是一个真实的泄漏窗口。

改为「先锁门再搬东西」后：

| 身份 | 直读 | 检索 |
|---|---|---|
| alice（manage） | OK | 命中 |
| bob（read） | OK | 命中 |
| Zhi_Liang（局外人） | **403** | **0 条** |

并且 `apply_rule_acl` 失败时**直接跳过该租户的写入**：门没锁上就不搬东西。

### 4.3 存量目录从 inherit 收紧，检索层立即隔离

同轮验证中局外人检索 0 条，**没有触发 reindex**。
`ovclient.py` 里「ACL 改完检索仍按旧权限命中」的记录在本场景未复现。
保守起见，把 `spaces.reindex_space()` 留作存量改成员时的可选补救。

### 4.4 ACL 开关是全局的

`acl_enabled=false` 时 `set_acl` 不报错、目录看起来也有 ACL，但**完全不生效**。
`spaces.require_acl_enabled()` 在真实执行前硬性拦截，不静默放过。

---

## 五、实测数据

| 项 | 值 |
|---|---|
| 池子扫描 | 1417 条个人记忆 |
| 预筛后读正文 | 30 条 |
| 规则命中 | 20 条 |
| 端到端耗时 | **10.4 秒**（含 grep + 写入 + ACL） |
| 写入失败 | 0 |
| ACL 失败 | 0 |
| 规则卡片 | hits=20，contributors=alice，acl_mode=restricted |

预筛修复前是 1414 条全读正文——见踩坑 1。

---

## 六、踩过的坑

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | 1414 条记忆全部读正文，预筛形同虚设 | `cheap_hit` 只读 `rule.match`，没捞 `match.any_of` 里的关键词 → needles 为空 → 全部放行 | 把 `any_of` 的关键词也并进 needles |
| 2 | ACL 设不上且局外人能读（真实安全窗口） | 先写 20 个文件再 `set_acl`，撞 409；失败只记录不回滚，数据留在 inherit 目录 | **先锁门再搬东西**；ACL 失败则跳过该租户写入 |
| 3 | `output="/abs/path"` 校验通过 | `compile_rule` 里 `.strip("/")` 把绝对路径悄悄改成了相对路径 | 只去空白，绝对路径交给 `validate_rule` 报错 |
| 4 | 卡片标题显示 `alice-xxx.md` 和 `{{ov_privacy:...}}` | 标题取自正文首个 `# ` 行，未脱敏；找不到时直接用文件名 | 标题走 `sanitize_title()`；回退文件名时剥掉 owner 前缀 |
| 5 | 卡片依赖账本，本地无 PG 时全空 | 卡片按 `rule_id` 查 `collect_row` | 卡片改为**直接列 OV 目录**并解析文件头；账本只补「上次执行时间」 |
| 6 | 清理撞 `409 Resource is being processed` | 刚写完 20 个文件，OV 还在建索引 | `delete_dir_with_retry` 退避重试 |

---

## 七、API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tenant/rules` | 规则列表（含校验错误、上次执行） |
| POST | `/api/tenant/rules` | 整体保存 `{rules: [...]}`，任一条不合法整批拒绝 |
| POST | `/api/tenant/rule/run` | 执行 `{id, dry_run}`，**dry_run 默认 true** |
| GET | `/api/tenant/rule/card` | 规则卡片：配置 + 命中记忆 + **现场 ACL 快照** |

---

## 八、代码地图

| 文件 | 职责 |
|---|---|
| `src/domain/tenantmem/rules_engine.py` | 纯函数：编译、匹配、校验。无 IO，可离线单测 |
| `src/domain/tenantmem/features.py` | 统一特征提取：四类记忆结构 → 同一组字段 |
| `src/domain/tenantmem/spaces.py` | ACL 落地：幂等、开关守卫、快照 |
| `src/domain/tenantmem/rule_service.py` | 编排：池 → 预筛 → 匹配 → 锁门 → 写入 → 记账 |
| `src/views/ruleviews.py` | 4 个 API |
| `web/rules.js` + `web/pages-rules.css` | 规则卡片页 |
| `test/test_rule_engine.py` | 24 个单测 |
| `scripts/verify_rule_engine_loop.py` | 真机闭环验证（`--apply` / `--cleanup`） |

---

## 九、规则卡片页（控制台）

侧边栏「规则卡片」（`data-tab="rules"`），文件 `web/rules.js` + `web/pages-rules.css`。

一条规则一张卡，展开后是三段：

| 区块 | 内容 |
|---|---|
| 配了什么 | 匹配条件（标题/正文/排除）、归属租户、成员与级别、管理员 |
| 命中了什么 | 已归集记忆列表（标题 / 贡献者 / 租户 / 时间），直接列 OV 目录 |
| 谁能看 | **服务端实时 ACL 快照**，每行显示 `restricted` 还是「未收紧」 |

三个动作：

- **预览（不写）**：dry-run，只显示扫描数、命中数、样例
- **执行**：先建目录并收紧 ACL，再写入；ACL 失败会直接提示「已跳过写入」
- **编辑**：表单回填原配置，保存时整批提交

表单字段：规则名、规则 ID、项目目录、租户（逗号分隔）、成员（`user:级别`）、管理员、标题关键词、正文关键词、排除关键词。

**表单里关键词之间是「或」，标题组和正文组之间也是「或」** —— 对应后端
`match.any_of: [{title_contains: [...]}, {text_contains: [...]}]`。

执行结果区的文案刻意写明了顺序：「先建目录并收紧 ACL，再写入记忆」，
因为这是这个功能最容易做反的一步（见 4.2）。

---

## 十、尚未完成

1. **租户空间脱敏摘要**：一条记忆同时命中「租户规则」和「项目规则」时，
   租户空间那份要退化成脱敏摘要（`summary_only`）。开关已进配置模型，
   `collector` 侧联动还没接。
2. **存量改成员后的 reindex 策略**：现在不做，留了 `reindex_space()` 待接。
3. **撤销规则批次**：`rollback_batch` 已支持按批次删，但还没接到规则页。
4. **规则卡片页未做浏览器截图验证**：本机 Electron GUI 起不来（`electron.exe script.js`
   在加载脚本前就退出，`--version` 正常），静态资源与脚本语法已校验，视觉需人工确认。

