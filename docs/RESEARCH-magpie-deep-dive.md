# magpie 深度解剖（源码级）

> 对象：`https://github.com/yetone/magpie`（38,645★ / Go / MIT / 2026-09-23 创建）
> 方法：官方设计文档 6 篇（约 1.6MB）+ 源码 3 个文件 + `LESSONS.md` / `code-standards.md`，逐条取证
> 日期：2026-11-19 · 结论供 ov-memory-console 的接入方案决策使用
> 配套：[`RESEARCH-client-config-hub.md`](RESEARCH-client-config-hub.md)（开源生态全景与我们的架构建议）

---

## 零、一句话判词

**magpie 不是一个「切换器」，而是一个把「模型接入 + 配置投影 + 网关 + 配额 + 记忆 + 同步」六件事做进同一个本机二进制的产品。**

它比 cc-switch 高一个维度：cc-switch 改配置，magpie 还接管流量、记账、注入记忆、跨机同步。它唯一没做、也明确拒绝做的，是「被远程驱动去改别人的机器」。

对我们的意义：**落地方这一层已经有人做到工业化水准，重复造是浪费；但团队控制面与团队记忆层它完全没有，那是我们的地盘。**

---

## 一、体量与工程形态（先看数字，判断可信度）

| 指标 | 数值 | 说明 |
| --- | --- | --- |
| 生产 Go 文件 | 1,986 个 / 19.75 MB | 不含 `third_party/` |
| 测试 Go 文件 | 4,693 个 / 27.9 MB | **占全部 Go 文件 70.3%** |
| 测试代码 : 生产代码 | **1.41 : 1** | 测试比生产还多 |
| 支持 Agent | 81 个 | 参考文档 Agent 表逐行计数 |
| Go 版本 | 1.26.8 | |
| Open issues | 4,597 | 与 2 个月 38k★ 的爆发式增长同时出现 |
| 单日峰值 | **220 提交 / 约 170 个发布** | 2026-10-05，见 `LESSONS.md` |

**最值得注意的是最后一行。** `LESSONS.md` 开头写得很直白：magpie 的代码「由 agent 编写、评审、合并、发布」，每晚复盘当天提交，把「同一个问题又被修了一次」的模式沉淀成教训；一条教训被三天独立复现后才晋升进 `docs/code-standards.md`。

这不是宣传语，是账单：`2026-10-05` 一天 220 个提交、约 170 个发布，其中约 40 个是在修当天或前一天刚发布的东西。

### 1.1 包结构（生产代码量 Top 15）

| 包 | 文件 | 代码量 | 职责 |
| --- | --- | --- | --- |
| `internal/gateway` | 366 | 4.9 MB | 网关核心：协议转换、路由、配额、MCP、会话 |
| `internal/provider` | 322 | 3.6 MB | 上游、账号、模型目录、余额、路由组 |
| `internal/agent` | 200 | 2.4 MB | **81 个 Agent 的配置适配器** |
| `internal/gui` | 207 | 1.4 MB | wails 窗口 + 页面 JSON API |
| `internal/library` | 106 | 1.3 MB | 指令 / MCP / Skills 写进各 Agent |
| `internal/sessions` | 124 | 1.2 MB | 会话投影与用量归并 |
| `internal/cli` | 74 | 0.8 MB | 终端命令面 |
| `internal/usage` | 61 | 0.6 MB | 用量与成本 |
| `internal/plugin` | 34 | 0.4 MB | Bun 插件运行时 |
| `internal/redact` | 18 | 0.3 MB | 隐私脱敏 |
| `internal/davsync` | 15 | 0.2 MB | WebDAV / S3 / GitHub 同步 |
| `internal/settings` | 12 | 0.2 MB | 设置与同步契约 |

另有 `internal/memory`、`internal/memdistill`、`internal/memembed`、`internal/pii`、`internal/catalog`、`internal/edit`、`internal/middleware`、`internal/ccswitchlink`（**内置了 cc-switch 的导入器**）。

### 1.2 关键依赖（读依赖就能看出它的技术选择）

- `wailsapp/wails/v3` + `charmbracelet/bubbletea`：**同一套 Go 内核，GUI 与 TUI 两个外壳**
- `modernc.org/sqlite`：纯 Go SQLite，无 cgo，跨平台省事
- `pelletier/go-toml/v2`、`tidwall/jsonc`、`gjson`、`gopkg.in/yaml.v3`：四种配置格式各用专库
- `fsnotify`：**监听配置文件变化**（漂移检测与热加载）
- `coder/websocket`：Codex 的 Responses WebSocket
- `sigstore-go`：**发布产物签名验证**（配合 ed25519 内置公钥校验更新包）
- `godbus/dbus`、`go-ole`：Linux / Windows 的系统集成

---

## 二、能力全景（14 个子系统）

| 子系统 | 它做了什么 | 与我们的关系 |
| --- | --- | --- |
| Agent 配置投影 | 81 个 Agent，原子写、只改关键字段 | **教科书，直接抄** |
| 本地网关 | 127.0.0.1:3425，四协议互转、流式、WebSocket | 我们已有 OV 网关，看差异补齐 |
| Provider / 账号 | 三类上游、多账号、余额与窗口 | 部分借鉴 |
| 网关 key 与限额 | 每 key 最多 5 条限额、多窗口 AND | **最该抄的配额设计** |
| 路由组 | smart/order/rotate/usage/pace、嵌套、意图路由 | 暂不需要 |
| 故障转移 | rest 表 + 退避梯度、Sink 态 | 中价值 |
| **Memory** | 文件即记忆 + 蒸馏 + dream + 本地语义检索 | **直接竞争，必须看清** |
| Library | 指令 / MCP / Skills 一次写进所有 Agent | 思路可借 |
| MCP router | 把多台 MCP 服聚合为一个给所有 Agent | 暂不需要 |
| Plugin 运行时 | Bun 跑插件，可做网关中间件 | 暂不需要 |
| 隐私脱敏 | 请求离开本机前替换密钥/证件/邮箱 | 值得借鉴 |
| Sessions / Usage | 会话身份归一、成本估算、OTLP 导出 | 中价值 |
| 同步备份 | WebDAV / S3 / GitHub，加密、条件写、合并 | **唯一「多机生效」实现** |
| 管理 API | `/v1/magpie/admin/`，可脚本化管供应商与配额 | **有硬边界，见 §8** |

---

## 三、Memory 子系统（最需要正视的部分）

这一节单独拎出来，因为它和 `ov-memory-console` 的记忆能力**正面重叠**。

> ## ⚠️ 读本节前必看：这些机制是 magpie 的，不是 OpenViking 的
>
> **2026-11-19 纠正。** 本节描述的保留策略（候选 30 天归档、归档再 30 天删除、每晚整理）**全部属于 magpie**。
> 我们一度误以为 OpenViking 也有同样的机制，**那是错的**，已实测核实：
>
> | 查什么（本地 OV `v0.5.2`） | 结论 |
> | --- | --- |
> | 账号设置有没有 retention 配置 | 只有 `acl` 和 `agent_evolution` 两项，**没有保留策略** |
> | 有没有记忆数量/容量上限淘汰 | grep `max_memories` / `memory_limit` 等**全为空** |
> | `scheduling/expiry` 模块管什么 | 管 **session 过期**，且只在 `idle_backend=redis` 时启用；本机默认 `local`，**未启用** |
> | 记忆减少的真实原因 | **语义维护**：抽取 prompt 允许 `create / update / delete / reorganize`，覆盖式更新 |
>
> 一句话对比：**magpie 按"时间"淘汰记忆；OpenViking 按"语义"覆盖记忆，基本只增不减。**
> 详见 [3.6](#36-别把它的保留策略当成-openviking-的重要纠正)。

### 3.1 数据模型：文件即记忆

源真相是配置目录下 `memory/` 里的 Markdown，一个文件一条记忆：YAML front matter 存字段，正文是内容。

| 字段 | 取值 | 含义 |
| --- | --- | --- |
| `scope` | `global` / `project:<key>` / `agent:<id>` | 在哪生效。project 按 git 远端的仓库名定位，**同一仓库的所有 clone 与 worktree 共享** |
| `kind` | profile / preference / rule / reference / fact / procedure / episode | 活多久、进摘要的哪一段 |
| `origin` | user / agent / imported / inferred | 谁写的。**agent 的保存永远改不动用户写的正文** |
| `status` | active / candidate / archived / superseded | 只有 active 参与检索与摘要 |
| `pinned` | bool | 列表与摘要置顶 |
| `tags` | 自由词 | 用户自己的分组 |

旁边的三个账本：`meta.json`（项目、已发布摘要、被否掉的建议、删除记录、每条被检索的次数、**每个文件的写入 hash**）、`index.json`（纯缓存，坏了不影响读）、`journal.json`（**多文件改动的预写日志**，半截改动下次读时补齐）。

### 3.2 三个反直觉但正确的设计

1. **hash 即归属**：文件 hash 不等于 magpie 上次写入的值，就认定「用户手改过」，这条从此归用户——整理不动它、同步不会覆盖它、删除也不删。同一思路我在 OV 的 `src_hash` 见过，但它做到了「归属判定」而不只是「漂移检测」。
2. **读失败绝不等于空**：解析不了的文件视为 unknown，既不写入也不删除，同步也跳过；`meta.json` 读不出来时搜索直接失败而不是返回空结果。这条写进了它的代码规范。
3. **摘要只在发布时变**：注入到 Agent 指令里的记忆摘要（预算 global 4000 / project 1500 / agent 1000 / 总 8000 字符）**只有发布时才重写**，否则 Agent 的提示词缓存会频繁失效。用户改一次立刻发布，Agent 写的攒到每天一次。

### 3.3 四个自动化机制

| 机制 | 做法 | 关键约束 |
| --- | --- | --- |
| **蒸馏**（learn from conversations） | 读已完成会话 → 产出候选记忆（To review），每条必须带它在用户原话中的**引文**，引文不在用户写的内容里就丢弃 | 回溯 7/30/90/365 天或全部，最多取最近 400 个会话；单轮最多 30 个会话、静默 30 分钟、至少两轮；一次最多 5 条 |
| **dreaming**（每晚整理） | 03:00 本地时间，让模型指出「说同一件事的」合并、「不再成立」的归档 | 用户写的/钉住的一律不动；跨 scope 不合并；30 天没审的候选自动归档 |
| **保留策略** | 候选 30 天未变归档，归档再 30 天删除 | 删除记在 `removed` 里 180 天，防止别的机器同步回来 |
| **晋升** | 项目级记忆在 2 个以上项目重复 → 建议升为 global；procedure 被检索 5 次以上 → 建议做成 Skill | 建议被否掉记 500 条，且随同步走 |

### 3.4 语义检索：完全本地

- 模型 `paraphrase-multilingual-MiniLM-L12-v2`（Xenova int8 ONNX，**约 135 MB**），从 Hugging Face 拉取时逐个文件校验 size 与 sha256。
- **用 Go 自己跑 BERT 前向**（复用 PII 守卫那套代码），与 ONNX Runtime 的余弦相似度 0.995 吻合。**没有任何数据离开本机。**
- 排序：语义命中（余弦 ≥ 0.30 且距最佳 ≤ 0.15）与词命中用 RRF（k=20）融合，pinned ×1.2、非 global ×1.1。参数是在 97 条真实记忆、16 条查询上标定的。
- 试过 `multilingual-e5-small` 被否：它的余弦全挤在 0.78~0.89，中文查询会把中文记忆排在真正想找的英文记忆前面。

### 3.5 与 OpenViking 记忆的正面比较

| 维度 | magpie Memory | OpenViking |
| --- | --- | --- |
| 存储 | 本机 Markdown 文件，用户可直接看/改/进 git | 服务端，`viking://` 命名空间 |
| 写入时机 | Agent 显式 `memory_save` + 会话蒸馏（回顾式） | 每次 commit 自动提炼（在线式） |
| 注入方式 | 摘要写进指令文件（低频变更） | 每轮按 query 语义召回注入（`recall` policy） |
| 检索 | 本地 ONNX 向量 + 词，RRF 融合 | 服务端向量库 + rerank |
| 作用域 | 个人 / 项目 / 单 Agent | 个人 / 团队（resources + ACL） |
| 团队共享 | **无** | 有（共享区 + ACL + 回流） |
| 多租户 | 无（单用户） | 有（账号 / 用户 / 组） |
| 可解释性 | 极高（文件可读、可手改、可追溯引文） | 中（需控制台看） |

**结论**：magpie 的记忆是「**个人、离线、可读、可控**」，OV 的记忆是「**团队、在线、自动、可检索**」。二者不是替代关系，但 magpie 已经把「个人跨 Agent 记忆」这个场景吃掉了——**我们不该在这个场景里和它抢**，应该守住团队维度。

### 3.6 别把它的保留策略当成 OpenViking 的（重要纠正）

> 这一节是**纠错记录**。写下来的目的不是解释 magpie，而是防止以后（包括 AI）再犯同样的错：
> 把 `3.3` 里那套"30 天归档、再 30 天删除、每晚整理"当成 OpenViking 的机制去引用。

#### 发生了什么

2026-11-19 讨论"记忆会不会越积越多"时，我们把 magpie 的保留策略说成了 OpenViking 的设计。
直接原因是**知识串台**：刚做完 magpie 的记忆子系统源码剖析，转头讲 OV 时把上一套机制套了上去。
教训：**跨系统类比时，必须回到源码或接口取证，不能凭"刚读过的那套"推断。**

#### OpenViking 实测到的四条事实

查证对象：本地实例 `v0.5.2`（`http://localhost:1933`），账号 `demo`。

| # | 查什么 | 怎么查 | 结果 |
| --- | --- | --- | --- |
| 1 | 有没有保留策略配置 | `GET /api/v1/admin/accounts/demo/settings` | 只有 `acl`、`agent_evolution`，**无 retention 项** |
| 2 | 有没有数量/容量上限淘汰 | 源码 grep `max_memories` / `memory_limit` / `memor.*max_count` | **全部为空** |
| 3 | `scheduling/expiry` 是给谁用的 | 源码：`service/core.py`、`service/session_expiry.py` | 服务 **session 过期**，且仅当 `idle_backend=redis` 才启用；本机默认 `local`，**未启用** |
| 4 | 记忆实际怎么"变少" | 抽取 prompt：`session/memory/extraction_output_protocol/prompt_fragments.py` | 允许 `create / update / delete / reorganize`，即**语义覆盖** |

补充：本机 `ov.conf` 里没有 `session` 也没有 `expiry` 配置段，说明这些能力都走内置默认值，且默认不开。

#### 两套机制的差别（这才是要记住的）

| | magpie | OpenViking |
| --- | --- | --- |
| 淘汰依据 | **时间**（候选 30 天 → 归档；再 30 天 → 删除） | **语义**（新结论是否推翻旧记忆） |
| 谁来做 | 每晚定时任务 + 模型审阅，有"To review"待审列表 | 每次 commit 时由抽取模型决定 |
| 用户的干预点 | 开关、"To review"列表、Undo | 改 memory schema，或干脆不管 |
| 默认结果 | 旧记忆会**消失** | 旧记忆**一直留着**，除非被新结论覆盖 |

#### 对当前工作的影响

1. 控制台的「记忆代理」**不需要**做任何记忆清理逻辑——生命周期不归我们管。
2. `events/2026/11/19/` 这种按日期分目录**只是组织方式**，不是过期清理。
3. 但"记忆库会越来越胖"是真实趋势，胖了会让召回噪音变多。以后若感觉"记乱了"，三个方向：
   调 memory schema 控制提炼侧重；调网关 policy 的 `score_threshold`（现为 0.35）提高召回门槛；自建"待审列表"（那才是 magpie 那种做法，属于新功能）。
4. **先不动**，等记忆量到几百条、真的感觉到"记起了不该记的"再处理。

---

## 四、Agent 配置写入引擎（我们 applier 的教科书）

### 4.1 契约形态：结构体 + 闭包钩子 + 全局表

不是 Go interface，而是每个客户端一个构造函数（`openCodeLike` / `dshAt` / `piLike`），汇总进一张全局表。每个 Agent 声明：

- 身份：`ID` / `Name` / `Icon` / `Aliases`
- 安装判定：`Bin` + `Dir`
- 配置文件：`Path`
- 字段表：`Fields []Field{Key, Label, Get, Set, Options}`——**Get/Set 就是闭包**
- 钩子：`Check()`（返回漂移原因，空串表示正常）、`Sync`、`Unwire`、`Join`、`Notice`、`ListsModels`、`Launch`

**多 profile 不是靠字段表达的**，而是**枚举成多个合成 Agent**：`claude#<name>`、`<id>@wsl:<distro>`。这个技巧很实用：一套适配器同时覆盖「同机多实例」与「WSL 里的实例」，UI 与写入路径完全复用。

### 4.2 「只改关键字段、保留注释格式」到底怎么做

**它没有用 AST 库。** 自研 `internal/edit` 三层机制：

1. **键路径 patch**：`GetJSON/SetJSON/DelJSON`、`GetTOMLTop/GetTOMLTable`、`GetYAML*/SetYAML*/DelYAML`、`EditYAMLNode`（只改一个顶层节点）、`GetEnvFile/SetEnvFile`。文档明写：**只写变化的键，经临时文件 rename 覆盖，无变化则不写**。
2. **行级手术**：DSH 这类 YAML 列表，把文件切成 `head []string` + `[]dshItem{id, magpie, lines []string}`，**没碰到的行逐字节保留**，写回时直接拼接。magpie 自己的条目靠行尾 `# magpie` 标记识别。
3. **整文件字节快照**：Pi 系客户端首次写入前复制 `*.before-magpie`，断开时若语义等同而字节不同，**按字节还原**。

**诚实结论**：注释保留的本质是「不动就不丢」，不是 toml_edit 式的保留注释重排。**被它重写的那一个 block 会重新渲染，块内注释会丢。** 这一点我们必须知道，否则会给用户虚假承诺。

### 4.3 写入路径与安全机制

```
POST /api/agents/{action}/{id}
  → ConnectHow / Pick
  → Apply 记 applied.json（期望态账本）
  → Field.Set
  → edit.Set*
  → edit.WriteAtomic（临时文件 + rename）
```

| 机制 | 做法 | 值得抄吗 |
| --- | --- | --- |
| 原子写 | 临时文件 + rename | **抄** |
| 备份 | 不是文件副本，而是 `stash.json` 存「写前原值」，断开时回填 | **抄**（省空间且语义正确） |
| 无变化不写 | 写前比较，相同则跳过 | **抄** |
| 并发 | 进程内模块级 `sync.Mutex`（**非 per-file**）+ **字节级 CAS**：写前重读，与自己读到的 raw 不同就放弃写入 | **抄 CAS** |
| 跨进程 | 无文件锁，改靠「单实例互斥」 | 我们若做常驻要补 flock |
| 写后校验 | 不做字段回读，靠「读-比-写」前置校验 | 够用 |
| 漂移 | `Check()` 报原因，**默认只报不覆盖**，等用户 Reconnect | **抄** |
| 断开 | 字段回默认 + stash 回填 + 写 `<id>.disconnected` 标记 | **抄** |

### 4.4 一个我们必须知道的坑

DSH 会**覆写** `cordis.patch.yml`（启动 import `settings.yaml`、Models 页保存都会重写）。magpie 的解法是 `KeepDshWired` **每 30 秒重写一轮**，并逐字段 merge 保留用户手改项。

这意味着：**「写一次就永久生效」在 DSH 上是不成立的**。我们如果只做一次性写入，用户的配置会在下一次 DSH 启动或保存时被吃掉。

---

## 五、本地网关：协议转换与路由

### 5.1 请求路径（分层清晰）

```
Handler（按路径认协议，解 gzip/zstd，512MB 上限）
  → serve：脱敏 → 模型解析 → key/model 白名单 → 规则与意图 → 候选规划
          → 亲和重排 → 限流 → 
  → attempt（候选循环）→ forwardOnce（厂商 quirk 修正）
  → 直通 或 IR 翻译 → holdWriter 缓冲首包 → 用量记账
```

### 5.2 协议转换：不是 4×4 矩阵

关键洞察：**上游说的就是客户端的 API 就直通，否则走统一 IR 翻译**。避免 16 种组合爆炸。

必须重写的只有六类：模型名、思考/effort、工具形状、工具交换配对、缓存键、思考签名封条。

流式统一按 SSE；3 秒没有首包就发 200 + 注释保活；工具调用分片按 index 归并。Responses 另有 WebSocket 升级。

### 5.3 路由组与亲和

- 组 `group/<id>`，成员是 `provider/model(+effort)`，可嵌套，fallback 可指向组。
- 五种算法：`smart`（未满 90% 中额度最早重置者优先）、`order`、`rotate`、`usage`、`pace`（周剩余 / 距重置小时数）。
- **会话亲和**（`affinity.json`）：键是会话头或首条用户消息 hash。跨轮保持的条件是「上次回复读了缓存且写缓存 ≥ 1024 token，且 5 分钟内」；账号休眠或窗口 ≥ 98% 时打破（Strict 模式不打破）。

这条对成本影响最大：**粘住一个账号才能吃到提示词缓存**。

### 5.4 故障转移：没有 circuit breaker

- 机制是 **rest 表 + 指数退避**，不是熔断器。
- 梯度：额度用完 → rest 到窗口重置；短 429 → 厂商 `Retry-After`（≤1h）或 1 分钟起翻倍至 30 分钟；其他失败 → 1 分钟起翻倍至 10 分钟。
- **Sink 态**专门收「还有额度但被 429」的账号，排到队尾，不丢弃。
- 恢复不等定时器，而是**重读发现窗口已重置**即回。
- **硬规则：回复未发出前才可切**；思考阶段先缓冲，所以拒答可以透明转移。
- 每轮每个 provider/model 只试一次，防 fallback 放大故障。

---

## 六、Provider 与配额（最该抄的一节）

### 6.1 Provider 模型

一类上游一个 `Provider` 结构体，字段相当宽：四协议 base URL、`Keys`、`Fallback`、`Routing`、`Sink`、`UseFirst`、`Affinity`、`MaxAccounts`、`Headers`、`Proxy`、余额查询、`RateWindows`、`KeyPriceRates`、`BillingKind`、`AuthHeader`、`ExtraBody`、`ReplyHeaders`。

三类上游：API key 型、订阅登录型（读 Agent 自己的凭据，`Account` 字段 `json:"-"` **永不落盘**）、插件型。

凭据全部是自己的 0600 文件，**不写系统钥匙串**：上游 key 在 `providers.json`，网关 key 在 `caller-keys.json`，登录态在 `logins.json`。

### 6.2 限额：设计得比大多数商业网关都好

- 一个网关 key 最多 **5 条限额**，**每条占一个窗口，全部要有余量才放行**（AND 语义）。
- 窗口形态：自然日 / 自然周 / 自然月（本地时间）、每 N 天、每 N 小时、`total`（只能手工重置）、**跟随某个订阅账号的窗口**。
- **执行点在调用任何上游之前**，fail fast，不「先花再算」。
- 计数口径写死：uncached input + output + cache write；缓存读由开关决定。**没有已知价格的调用成本记 0，不猜。**
- **在途预留** = body token 数 + 该 key 平均每次输出，所以并发最多超发约一次调用；流式结束按厂商上报的 usage 结算。
- 429 用**目标 API 自己的错误信封**，点名 key / 命中的 limit / 重置时间，带 `Retry-After`。
- 状态 = append-only `usage.jsonl` + 极小 overlay（`since`），**重启天然不丢**，不改日志。

---

## 七、多机同步（唯一「改一次、多台生效」的实现）

- WebDAV / S3 / GitHub 三选一，每 3 分钟一轮（网关运行时）。
- 备份文件**在本机用口令密封**，服务端只存密文。
- 条件写 + 冲突合并：每台机器只覆盖自己读到的那一版；S3 无条件写时用 ETag 兜底，两边同时写会都通过，后写者赢，另一台下次同步时重新合并，**绝不把别人的文件当成自己已看过**。
- 支持「这项保留在本机」（Kept on this computer），其余继续跟随。
- 文件上限 64 MiB，GitHub 模式下每次变更是一个提交（自带加密历史）。

**这条是它最被低估的能力**：`A change to an agent's model on one machine reaches the others.`——个人多设备场景下，这就是「控制台下发」的等价物。

---

## 八、安全与边界（三处硬约束）

### 8.1 管理 API 的边界（对我们最关键）

`/v1/magpie/admin/` 可脚本管理 provider、gateway key、账号组、路由组，鉴权是「带 admin 级别的 gateway key（local / any）」。

但文档明写：

> 没列出的路由一律 404：Routing 的 `found` 与 `skip`（**即设置本机 Agent 的那些**）不提供。永远不提供：provider 的明文 key、gateway key 的密文、导出登录态，以及**改本机其他应用**（移动、显示、重启）。

**结论：远程可以管「供应商与配额」，但绝不能借 magpie 之手改成员机器上的 Agent 配置。** 这条边界是它主动画的，不是能力不足。

### 8.2 浏览器与重绑定防护

管理 API 拒绝一切带 `Origin` 或 `Sec-Fetch-*` 的请求（含 `null`、`*.localhost`），也拒绝经反向代理以别名到达 loopback 的请求。这是被真实漏洞打过才加的（`LESSONS.md` 记了 `Origin: null` 与 `*.localhost` 两个洞，都导致「不带 key 就花掉订阅」）。

### 8.3 供应链

- 发布物走 sigstore + ed25519 内置公钥校验，`SHA256SUMS` 与签名分离校验；macOS 签名公证。
- **但仓库不接受 PR，只有维护者能提交。** 把它当团队基础设施，等于把一条关键链路交给单一作者，且当前有 4,597 个 open issue。

---

## 九、工程哲学（`LESSONS.md` 里最硬的几条）

它的教训不是「要写好代码」，而是带编号、带复现路径的具体规则：

1. **修复要覆盖同类，不是覆盖样本**（Fix the class, not the sample）。
2. **绝不让人为默认值覆盖用户自己设的值**（已晋升为代码规范）。
3. **读失败即 unknown**，绝不当作空、无、相等。
4. **持锁期间不得做可能阻塞的事**。
5. **别的应用的值必须来自那个应用**，不能凭推断写回。
6. **删除或覆盖活凭据前，先找出所有可能匹配同一把 key 的记录**（曾因按显示名匹配 Codex 账号，把同一邮箱的两个团队席位的 `auth.json` 一起删了）。
7. **测试永不联网、用真实输入、测行为不测实现**；main 上红了就是当场要修的 bug，不许说「origin/main 也红」。
8. **文档必须与源码同步**，每个链接都要能解析；改文档站要跑索引重建，校验和不一致会让所有包红灯。
9. **给用户可写副本的功能，必须测「用户改了再同步」**。
10. **大提交必须写清跑了什么、手工验证了什么、什么没试**。

---

## 十、它的真实弱点（别被星数骗了）

| 弱点 | 证据 | 对我们的影响 |
| --- | --- | --- |
| 单点治理 | 不接受 PR，只有维护者提交 | 不能作为团队唯一链路 |
| issue 积压 | 4,597 open | 出问题要等作者 |
| 单用户模型 | 全文无成员/角色/SSO 概念 | 团队维度天然空缺 |
| 本地写盘不开放 | 管理 API 明确 404 | 无法被我们远程驱动 |
| 依赖本机常驻 | 网关是本地进程 | 成员机器必须装且常开 |
| 注释保留有边界 | 重写的 block 会丢块内注释 | 不能过度承诺 |
| 供应商 key 落地 | API key 型必须存本机 0600 文件 | 团队共享一把 key 时轮换困难 |

---

## 十一、对我们的结论

### 11.1 抄（直接照做，不要重新发明）

1. `internal/edit` 式的**键路径 get/set/del + temp+rename + 无变化不写**，别引入 AST 依赖。
2. **stash 存写前原值**，而不是复制整个文件。
3. **字节级 CAS**：写前重读，变了就放弃，报给用户。
4. **漂移只报不抢写**，用户手改即归用户。
5. **限额在任何上游调用前判定**；多窗口 AND；429 用目标 API 的信封 + `Retry-After` + reset 时间。
6. 计数口径写死（uncached in + out + cache write），未知价格算 0。
7. 在途预留 + 结束时按上游 usage 结算，接受「并发超一次」，别上分布式锁。
8. 状态 = append-only 用量日志 + 极小 overlay。

### 11.2 不抄

- 81 个适配器与钩子体系（我们只要 4 个）。
- WSL 双写、DPAPI / Keychain / daemon 兜底（一期不需要）。
- 订阅 OAuth 池、余额探测、预热、按账号窗口限额。
- 意图路由、四协议互转（OV 网关已原生支持三协议，不需要转换层）。
- 60+ 条按厂商修正的 quirk 矩阵（维护成本极高）。

### 11.3 借

- **导入链接**：`magpie://import?name=…&chat=…&anthropic=…&key=…&models=…`，局域网 http 可用。已装 magpie 的成员点一下就有 OV 网关这个 provider。
- **自定义 header**：`magpie provider set <id> header.X-OpenViking-Upstream-Key=<key>`，解决 passthrough 上游 key。

### 11.4 我们的差异化（必须守住）

1. **团队身份**：成员、角色、退团收回——magpie 完全没有。
2. **团队记忆**：magpie 的记忆是「我的」，我们的是「团队的」，且靠 OV 网关每轮召回。
3. **强制与审计**：magpie 默认「只报不写」，我们要能强制且留痕。
4. **服务端唯一事实源**：key 签发、模型策略、别名表集中管理。

### 11.5 修正后的定位

> **我们不做「更好的 magpie」，我们做「magpie 之上、属于团队的那一层」。**
>
> 成员机器上的配置落地，能借 magpie 就借（省 81 个适配器）；团队身份、团队记忆、强制与审计，必须自己做。

---

## 十二、证据清单

**本机已归档（`%TEMP%`）**

| 文件 | 大小 | 用途 |
| --- | --- | --- |
| `mg-docs_subsystems_agent-wiring.md` | 341 KB | 配置写入引擎全文 |
| `mg-docs_subsystems_providers-accounts.md` | 296 KB | Provider / 账号 / 配额 |
| `mg-docs_subsystems_memory.md` | 27 KB | 记忆子系统 |
| `mg-docs_subsystems_sync-backup.md` | 44 KB | 同步与备份 |
| `mg-docs_subsystems_gateway-request-hooks.md` | 13 KB | 网关钩子 |
| `mg-internal_agent_agents.go` | 85 KB | Agent 注册表源码 |
| `mg-internal_agent_dsh.go` | 126 KB | DSH 适配器源码 |
| `mg-LESSONS.md` | 111 KB | 工程教训 |
| `magpie-docs_code-standards.md` | 26 KB | 代码规范 |
| `magpie-reference.md` | 310 KB / 4,714 行 | 完整参考 |

**关键符号索引**

- 写入引擎：`internal/edit`（`GetJSON/SetJSON/GetTOMLTop/SetTOMLTable/EditYAMLNode/SetEnvFile/PatchJSON`）、`edit.WriteAtomic`
- DSH：`dshParse`（行级切割）、`dshWrite`、`dshMark`（`# magpie` 行标记）、`dshStashKey` / `unstash`、`dshCreds`（`.credentials.yaml`，0600）、`dshEnv`、`dshKinds`（路由 → api 映射）、`KeepDshWired`（每 30s 巡检）
- 网关：`serve`、`forwardOnce`、`holdWriter`、`plan`/`planGroup`、`affine`、`passthrough`/`forwardTranslated`、`ir.go`
- 配额：`caller-keys.json`、`usage.jsonl`、`since` overlay、`gateway-key limit`
- 记忆：`internal/memory/store.go`、`digest.go`、`search.go`、`sync.go`、`promote.go`、`prune.go`；`internal/memdistill/dream.go`；`internal/memembed/memembed.go`
- 同步：`internal/davsync`、`memory.Bundle` / `Collect` / `Combine`

**量化数据来源**：GitHub Trees API（`api.github.com/repos/yetone/magpie/git/trees/main?recursive=1`）按 `*_test.go` 与非测试文件分组统计；星数 / issue 数取 Repository API（2026-11-19）。
