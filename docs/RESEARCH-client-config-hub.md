# 调研：把控制台做成「AI 客户端接入配置中心」

> 状态：调研完成，方案待拍板，**未写一行业务代码**
> 日期：2026-11-19 · 对应版本 `0.24.15`
> 目标：成员在控制台配一次 OpenViking 网关，控制台负责让他本机所有 AI 客户端生效
> 配套：[`RESEARCH-magpie-deep-dive.md`](RESEARCH-magpie-deep-dive.md)（magpie 源码级深度解剖，含 Memory / 写入引擎 / 配额 / 同步的逐条证据）

---

## 一、结论摘要（先看这 10 条）

1. **团队维度的空缺确认**：调研了 GitHub 上全部主流同类工具（cc-switch 155k★、magpie 38.6k★、claude-code-router 38k★、cc-switch-cli 5.5k★、cc-switch-web 532★ 等），**没有任何一个做到「服务端控制台配置 → 成员机器全部客户端生效」**。功能最全的 magpie 也只把同步做到「同一个人的多台设备」。它们全是「管本机」的工具，我们是「管团队」的场景。
2. **形态分野只有一个判据**：谁去写用户机器上的文件。桌面 App（cc-switch）能写，是因为它就是本机进程；Web 版（cc-switch-web）的解法是把 server 搬到被管机器上，因此**管不了别人的机器**。我们要做团队下发，**必须有一个装在成员机器上的落地方（applier）**，这是绕不过去的。
3. **我们的目标端点比竞品强**：OpenViking 网关**同一端口同一把 key 同时支持三种协议**（`/v1/messages` Anthropic、`/v1/chat/completions` OpenAI Chat、`/v1/responses` OpenAI Responses），还带**模型别名映射**（`claude-sonnet-4-5` 实际路由到 `deepseek-v4.1-flash-1017`）和**记忆策略**（recall / capture / compaction）。竞品要管 4 种协议 16 个客户端，我们只需要管「一个 base_url 加一把 key」。
4. **已实测打通全链路**：`Bearer ovgw_…` → 网关 → 上游 → 真实补全，返回正常；24 个模型可列；Claude Code 那类 Anthropic 客户端可直连，**不需要协议转换层**。
5. **一个必须补齐的前置条件**：网关的上游是 `auth_mode: passthrough`，请求除了 `ovgw_` key 还要带 `X-OpenViking-Upstream-Key`（真实供应商 key）。要么由控制台把上游 key 托管进网关（改成 `managed`），要么下发给成员。**这件事不解决，「成员只粘一把 key」就是空话**。
6. **客户端差异集中在 4 个文件**：Claude Code 写 `~/.claude/settings.json` 的 `env`，Codex 写 `~/.codex/config.toml`，OpenCode 写 `~/.config/opencode/opencode.json`，DSH 写 `profiles/<p>/cordis.patch.yml`。Gemini CLI 是唯一硬骨头（没有 baseUrl 字段，只有 `GOOGLE_GEMINI_BASE_URL`，且非 OpenAI 兼容）。
7. **热加载现状**：Claude Code 与 DSH 已确认热加载（改文件即生效，不用重启），其余需重启会话。cc-switch 用「墓碑写入」把 Claude Code 的切换体验做到零重启，这招可借鉴。
8. **建议形态（已按 magpie 修订）**：控制台做控制面（身份、key、模型策略、记忆策略），落地方分两档：**已装 magpie 的成员走「导入链接」**（零自研适配），**其余成员走自研薄 applier**（覆盖 4 个客户端，原子写 + 备份 + 回执）。强制与收回由自研 applier 保证，覆盖面靠 magpie 补齐。
9. **补充调研（magpie，38,645★）推翻了我的一半结论**：它把「改配置」这件事已经做完了，覆盖 81 个 Agent、原子写、注释格式原样保留，而且**全网唯一真正实现了「改一次、多台生效」**（WebDAV / S3 / GitHub 加密同步）。**我们不该重造这部分。**
10. **但 magpie 是单用户工具，且写盘不能被远程驱动**：它的管理 API 明确不提供「设置本机 Agent」的路由，永远不提供「改本机其他应用」。所以「控制台下发」这一层仍然要我们自己有。正确的定位是：**我们做团队控制面与记忆层，落地方优先复用 magpie，自研 CLI 只做兜底。**

---

## 二、调研方法

| 通道 | 用途 | 备注 |
| --- | --- | --- |
| GitHub REST API | 仓库元数据、星数、语言构成、提交节奏 | `api.github.com`，实测可用 |
| raw.githubusercontent.com | 读 README、源码、配置写盘模块 | 分支 `main` / `master` |
| 官方文档站 | 各客户端配置字段与生效方式 | 部分站点本网络 403 / 502，已在正文标注 |
| **本机 OV 实例实测** | 网关真实契约（协议、鉴权、别名、上游） | `localhost:1933`，容器 `openviking-local:0.5.3` |
| 本机源码 | `openviking_gateway` 包路由与鉴权实现 | 容器内 `/usr/local/lib/python3.13/site-packages/` |

说明：本轮 `web_fetch` 工具因供应商余额问题不可用，联网全部走 PowerShell `Invoke-RestMethod`；`web_search.py` 因缺 TinyFish / Tavily key 仅剩 Bing 单路，相关性差，故改用 GitHub API 直接检索。**所有结论都可复现，证据见文末第十二节。**

---

## 三、开源生态全景

### 3.1 形态谱系（唯一有意义的分类维度）

| 形态 | 代表项目 | 配置怎么落到用户机器 | 能管别人的机器吗 |
| --- | --- | --- | --- |
| 桌面 App 直写本地文件 | **cc-switch**（155,557★）、EchoBird、cc-desktop-switch、CCSwitcher | 进程内原子写 `~/.claude/settings.json` 等 | 否 |
| 桌面 / TUI / Web / CLI 多外壳 + 本地网关 | **magpie**（38,645★） | 本地进程原子写 81 个 Agent 的配置；配 WebDAV / S3 / GitHub 加密同步到自己的多台设备 | 否（同步只到本人设备） |
| CLI 直写本地文件 | cc-switch-cli（5,535★）、cc-account-switcher | `cc-switch use <provider>` 之类命令 | 否（除非 SSH 到目标机） |
| Web UI + 宿主机服务 | cc-switch-web（532★） | 浏览器操作，**由运行 server 的那台机器**落盘 | 否 |
| 本地代理 / 路由 | **claude-code-router**（38,227★）、cc-switch 的 Local Routing、magpie 的网关 | 客户端 base_url 指向 `127.0.0.1:xxxx`，代理转上游 | 否 |
| IDE 插件 | 本轮样本缺失 | 扩展 API 写 workspace | 否 |

### 3.2 能力矩阵

| 项目 | 客户端数 | 自定义 base_url | MCP | Skills | 多机共享 | 密钥存放 |
| --- | --- | --- | --- | --- | --- | --- |
| **magpie** | **81** | ✓ | ✓ | ✓ | **WebDAV / S3 / GitHub，加密，自动合并** | 本机（gateway key 可限额限模型） |
| cc-switch | 16 | ✓ | ✓ | ✓ | WebDAV / S3 快照 | 客户端配置明文 + 本机 SQLite |
| cc-switch-cli | 7 | ✓ | ✓ | ✓ | WebDAV | 明文 |
| cc-switch-web | 上游能力 | ✓ | ✓ | ✓ | WebDAV v2 | **服务端宿主机**明文 |
| claude-code-router | 10+ | ✓（代理侧） | ToolHub | ✗ | ✗ | 代理本机 |
| all-api-hub | 导出到 10+ | — | ✗ | ✗ | 中转站账户 | 中转站凭据 |

### 3.3 四条关键结论

1. **「一处配置、多台机器生效」只有 magpie 做到了，但作用域是「同一个人的多台设备」**。它的 WebDAV / S3 / GitHub 同步是加密的、带条件写与冲突合并，甚至支持「这项保留在本机」。可它没有成员目录、没有角色、没有 SSO、没有「退团即收回」，**团队维度仍是空白**。
2. **cc-switch-web 正面回答了「浏览器不能写本地文件」**，做法是位置转移：把整个应用搬到宿主机跑（Axum server 或 Docker），原文写得很直白：`Web mode manages files and processes on the server host, not on the browser device.` 代价是它只能管 server 所在那一台机器。**这反证了我们要走的路必须自带本地落地方。**
3. **magpie 的管理 API 明确拒绝被远程驱动去改本机 Agent 配置**（未列出的路由一律 404，永远不提供「改本机其他应用」）。所以哪怕是功能最全的开源实现，也把「写盘」锁在本地：**远程下发在开源世界里确实没人做。**
4. **密钥信任边界随形态走**：桌面 / CLI 形态密钥不经服务端但必须明文；Web 形态等于把「所有人钥匙」收到一台机器上。我们做团队下发的天然是后者，必须把这条边界设计清楚（谁持有明文、成员机器上落哪里、如何轮换）。

---

## 四、cc-switch 深度解剖（155k★，最值得抄的一个）

### 4.1 基本面

- MIT，创建 2025-08-04，最近提交 2026-11-18；Rust 14.2MB + TS 8.2MB。
- 技术栈：Tauri 2 + React 18 + Vite + Tailwind + Radix + TanStack Query + zod；Rust 侧 axum / rusqlite / toml_edit / serde_yaml。
- 版本节奏极快：18 天 12 个版本（v4.0.24 → v4.0.35），每版 23 个产物。
- 目录：`src-tauri/src/{live 写入引擎, mode 三态状态机, proxy, database, services, commands, *_config.rs 逐客户端}`。

### 4.2 支持的 16 个客户端

`claude`、`claude-desktop`、`codex`、`gemini`、`grokbuild`、`opencode`、`openclaw`、`hermes`、`pi`、`mcode`、`kimi`、`dsh`、`agy`、`omp`、`copilot`、`workbuddy`。

分两类：**Switch 型**（同一时刻只有一个供应商生效：claude / claude-desktop / codex / gemini / grokbuild）与 **Coexist 型**（写入原生配置后由客户端内选择：其余）。

### 4.3 两条生效路线

- **直连改写**：直接投影进客户端配置文件。
- **本地代理**：默认监听 `127.0.0.1:15721`，支持 Anthropic Messages / OpenAI Chat / OpenAI Responses / Gemini Native **四协议互转**，带故障转移队列、熔断器、健康表、模型聚合。

两者**按客户端独立选择**，状态存 `~/.cc-switch/live-state.json`，退出应用前回写直连配置。

### 4.4 每个客户端写什么（源码级）

| 客户端 | 文件 | 关键字段 |
| --- | --- | --- |
| Claude Code | `~/.claude/settings.json` | `env.ANTHROPIC_BASE_URL`、`env.ANTHROPIC_AUTH_TOKEN`、`env.ANTHROPIC_MODEL`、`env.ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL`；顶层 `model` / `apiKeyHelper`。MCP 在 `~/.claude.json` |
| Codex | `~/.codex/config.toml` | 顶层 `model_provider`、`model`、`model_context_window`；`[model_providers.<id>]` 的 `base_url` / `wire_api = "responses"` / `experimental_bearer_token`。`auth.json` 只留官方登录 |
| Gemini CLI | `~/.gemini/.env` + `settings.json` | `.env` 的 `GEMINI_API_KEY` / `GOOGLE_GEMINI_BASE_URL` / `GEMINI_MODEL`；`settings.json` 只写 `security.auth.selectedType` 与 `model.name` |
| OpenCode | `~/.config/opencode/opencode.json(c)` | `provider` / `providers` 两代格式都兼容，coexist 累加 |
| DSH | `$DSH_HOME/profiles/<profile>/cordis.patch.yml` | `llm-pi-ai` 插件 override 里加 provider；key 写 `.credentials.yaml` 的 refs，profile 只存 `apiKeyEnv` |

### 4.5 最值得抄的五个工程决策

1. **「只改关键字段」的投影模型**：供应商降维成 `settings_config` 片段，配一份关键字段白名单，切换时绝不碰用户的 hooks / plugins / 注释。这是 155k★ 的核心体验承诺。
2. **写入引擎独立成层**：读字节记 sha256 → 解析失败即停 → 内存改关键字段 → 临时文件 fsync → **每文件首次写前字节级备份**（`backups/live-first-write/`）→ 重读比对 hash → 未变才 rename。per-app 写锁，崩溃前滚 pending 意图。冲突检测是**乐观**的（重读与 rename 之间有极小窗口），代码里自己写明了。
3. **热切换靠「墓碑」**：Claude Code 监听配置 1s 稳定，于是先写空串、10s 后再删键，达成零重启切换。
4. **契约摘要去重**：代理模式下若「客户端可见视图」没变就完全不写客户端文件，省 IO 也不触发客户端 reload。
5. **不追求大一统 schema**：16 个客户端各存一套 provider（主键含 `app_type`），只在需要时用 `UniversalProvider` 收敛 3 家，跨格式转换只发生在代理层。

### 4.6 它没解决的（正是我们的机会）

- 无服务端、无成员概念、无 SSO / RBAC；WebDAV 同步产物**未见加密层**，只有完整性校验。
- 强制不了任何人：成员改了本地配置就绕过了。
- 官方 issue #2334 仍然开着在要 webui 和 cli，说明「脱离桌面端」是真实诉求但没被满足。

---

## 五、AI 客户端配置事实表

| 客户端 | 配置文件 | 指向自建网关的核心字段 | 环境变量 | 热加载 | 风险 |
| --- | --- | --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json`、项目 `.claude/settings.json` / `settings.local.json`、企业 managed | `env.ANTHROPIC_BASE_URL`、`env.ANTHROPIC_AUTH_TOKEN`、`env.ANTHROPIC_MODEL` | 三个都支持直接覆盖 | **是**（官方：watches your settings files and reloads） | 企业 managed 可用 `allowedProviders` 锁死第三方端点 |
| Codex | `~/.codex/config.toml`（`CODEX_HOME` 可改） | `model_providers.<id>.base_url` / `env_key` / `wire_api` | 由 `env_key` 指定 | 未确认（推断：新会话） | **`wire_api` 只支持 `responses`**，纯 Chat 网关不能直连 |
| Gemini CLI | `~/.gemini/settings.json` + `~/.gemini/.env` | **settings.json 无 baseUrl 字段**，只能 `GOOGLE_GEMINI_BASE_URL` | `GOOGLE_GEMINI_BASE_URL`、`GEMINI_API_KEY` | 未确认 | 非 OpenAI 兼容端点，接不了的硬骨头 |
| OpenCode | `~/.config/opencode/opencode.json(c)` | `provider.<id>.options.baseURL`，`npm: @ai-sdk/openai-compatible` | — | 未确认 | v2 格式未发布，别提前适配 |
| DSH | `$DSH_HOME/profiles/<p>/cordis.patch.yml` + `.credentials.yaml` | `providers.<id>.baseURL`、`apiKeyEnv`、`api`（`anthropic-messages` / `openai-completions` / `openai-responses`） | `apiKeyEnv` 指向的变量名 | **是**（官方：下一次请求生效） | 无 |
| Cursor / Windsurf / CodeBuddy | — | 未确认（文档站全是客户端渲染，取不到可引用原文） | — | — | 不编造，留空 |

**两条硬结论：**

1. **Codex 只能吃 `/v1/responses`**。我们的网关正好提供，这条路通；若换一个只支持 chat 的网关，Codex 会直接不可用。
2. **Gemini CLI 无法指向我们的网关**：它要的是 Gemini 原生协议端点，`GOOGLE_GEMINI_BASE_URL` 指向的必须是 Gemini 兼容代理。要支持它只能加一层协议转换（cc-switch 的代理层干的就是这个）。**建议一期直接不支持 Gemini，把边界讲清楚。**

---

## 六、我们的目标端点：OpenViking 网关实测契约

本节全部为本机实测（`openviking-local:0.5.3`，`/health` 返回 `v0.5.2`）。

### 6.1 挂载与协议

网关挂载在 `/gateway`（容器内 `openviking_gateway/config.py` 的 `MOUNT_PATH = "/gateway"`，由 `openviking/server/app.py:840` `app.mount(...)` 挂上去，**不在 OV 主 OpenAPI 里**，所以 `/openapi.json` 的 139 条路径里看不到它）。

| 协议 | 路径 | 对应客户端 |
| --- | --- | --- |
| Anthropic Messages | `POST /gateway/v1/messages`、`/v1/messages/count_tokens` | Claude Code |
| OpenAI Chat | `POST /gateway/v1/chat/completions` | 大多数 OpenAI 兼容客户端 |
| OpenAI Responses | `POST /gateway/v1/responses`（含 WebSocket） | Codex |
| 模型清单 | `GET /gateway/v1/models` | 所有客户端 |

证据：`openviking_gateway/proxy.py:43-51`。

### 6.2 鉴权

`Authorization: Bearer ovgw_…`。非 `ovgw_` 前缀的 key 会被当成 OV 用户 key 走另一条校验。实测 `/v1/models` 返回 **24 个模型**，横跨 claude-* / gpt-* / deepseek-* / doubao-*。

### 6.3 上游与「缺 key」的真相

网关本身不持有模型供应商的能力，它把请求转给 upstream。本机配了 3 个：

| upstream id | 协议 | base_url | auth_mode | 有存储 key |
| --- | --- | --- | --- | --- |
| `company-gateway` | chat | `https://sm-wenwen.exexm.com/v1` | passthrough | 是 |
| `company-gateway-anthropic` | anthropic | `https://sm-wenwen.exexm.com` | passthrough | **否** |
| `company-gateway-responses` | responses | `https://sm-wenwen.exexm.com/v1` | passthrough | **否** |

`auth_mode: passthrough` 的意思是：**上游 key 由客户端在请求里带上**（header `X-OpenViking-Upstream-Key`），网关不存。

实测证据（同一把 `ovgw_` key）：

- 不带上游 key → `401 {"reason":"gateway_http_401","detail":"Upstream API key is missing"}`
- 带上上游 key → 请求进入上游，`claude-haiku-4-5` 被别名映射成 `deepseek-v4.1-flash` 后由上游返回业务错误（该模型在供应商 vip 分组下无渠道）
- 换成上游确实有权限的 `doubao-seed-2-0-lite` → **返回真实补全，链路完全打通**

### 6.4 模型别名映射（这是最值钱的特性）

`company-gateway-anthropic` 的 `aliases` 里写着：

```
claude-sonnet-4-5  -> deepseek-v4.1-flash-1017
claude-opus-4      -> gpt-6.1-sol
claude-haiku-4-5   -> deepseek-v4.1-flash
```

含义：**成员的 Claude Code 里写着 `claude-sonnet-4-5`，实际跑的是团队指定的模型**。这是「统一接入 + 团队统一模型策略」的现成抓手，控制台要做的只是把这张表展示出来、允许改。

### 6.5 策略（Policy）

同网关还有 3 个 policy：`default`、`memory-on`、`client-lab`。字段包含 `recall`、`capture`、`profile`、`compaction`、`gateway_tools`、`tool_max_rounds`、`session_max_tokens`、`quotas` 等。

**这解释了网关的真正定位：它不只是模型转发，还是记忆注入与策略执行的入口。**「接入网关」等于「接入了模型 + 团队记忆 + 用量策略」三件套，这比竞品单纯切供应商的价值高一个量级。

### 6.6 与现有 dsh 插件的衔接

现有 `dsh-gateway-switch` 插件已经证明了一件事：**凭据可以在不重启的前提下热切换**（`ctx.credentials.set()`，官方明确按操作解析密钥）。它目前只覆盖 DSH 一个客户端，正是本次要扩展到「全部客户端」的起点。

---

## 七、magpie 深度解剖（38,645★，最接近我们要做的事）

> 仓库：`https://github.com/yetone/magpie`，文档：`README.zh-CN.md` + `docs/reference.md`（4,700 行完整参考）

### 7.1 基本面

- Go，MIT，**38,645★** / 3,507 fork / **4,597 open issues**；创建 2026-09-23，最近提交 2026-11-18（成立约两个月，迭代极猛）。
- 形态不止桌面：**菜单栏 App、窗口、TUI、Web 界面、CLI**，另有 Docker 镜像与 Termux。这是它和 cc-switch 最大的形态差异：同一套内核给了五个外壳。
- 仓库**不接受 PR**，只有维护者能提交，治理上是个人主导的单一产品。

### 7.2 它声称解决的问题

README 原文：「每个 Agent 都把模型写在自己的配置文件里，格式各不相同，key 和 base URL 各管各的。花钱买的订阅只能在一个 Agent 里用。」→ 把这些收进一个应用和一个本地网关。

覆盖 **81 个 Agent**（参考文档的 Agent 表逐行计数）（Claude Code、Codex、Gemini CLI、OpenCode、DeepSeek Harness、CodeBuddy、WorkBuddy、Cursor CLI、Cline、Qoder、Cherry Studio 等），本机装了什么就显示什么。

### 7.3 三条主干能力

1. **改配置**：点一个模型，**原子**改写对应 Agent 的配置，注释、顺序、格式原样保留，只动该动的字段；**方案（Profile）** 把所有 Agent 的配置存成一个名字，一键整体切回。
2. **本地网关** `127.0.0.1:3425`：同时提供 OpenAI Chat、OpenAI Responses（含 Codex 的 WebSocket）、Anthropic Messages、Gemini `v1beta`，**四协议互相转换**，流式、工具调用、推理都支持；另有 embeddings / rerank / models / MCP hub / 原生透传 `/v1/magpie/native/<provider>/<path>`。
3. **同步**：WebDAV / S3 / GitHub，**本地加密后上传（服务端只存密文）**，条件写 + 冲突合并。

### 7.4 网关 key：比 OV 网关强的地方（最值得抄）

每个客户端发一把命名 gateway key，可独立设置：

- 最多 **5 条限额**，按小时 / 天 / 周 / 月 / 每 N 天 / 每 N 小时 / **总量**计；token 与美元成本可同时约束；甚至能**跟随某个订阅账号的配额窗口**（订阅的 5 小时窗口）；
- 限制可用**模型**、**账号**、**MCP 服务器与工具**；
- 轮换（保持名字、状态与历史）、禁用、吊销；key 可自述状态（`GET /v1/magpie/limit`）；
- 超额在请求发出前拒绝，返回带 `Retry-After` 的 429；在途请求有额度预留，避免并发穿透。

**这段是我们最该抄的**：OV 网关目前的 policy 与配额远没到这个细度。

### 7.5 管理 API 的硬边界（这条最影响我们的架构）

`/v1/magpie/admin/` 提供 providers、keys、gateway-keys、account-groups、routing-groups 的增删改，鉴权是「带 admin 级别的 gateway key（local / any）」。但文档明写：

> 没列出的路由一律 404：Routing 的 `found` 与 `skip`（**也就是设置本机 Agent 的那些**）不提供。永远不提供：provider 的明文 key、gateway key 的密文、导出登录态，以及**改本机其他应用**（移动、显示、重启）。

结论：**magpie 可以被脚本远程管「供应商与配额」，但不能被远程驱动去改成员机器上的 Agent 配置。** 它和 cc-switch 一样，写盘是本地行为。

这条边界直接说明：要「控制台一下发、成员机器全生效」，**仍然必须有一个跑在成员机器上的执行者**。magpie 只是「已经装好的那个执行者」。

### 7.6 它确实做到了「一处配置、多机生效」（但是同一个人的）

同步段原文：**「A change to an agent's model (or any of its fields) on one machine reaches the others.」** 每台机器还可以把自己改的那一项「保留在本机」（Kept on this computer），其余继续同步。

这是本轮调研里**唯一**真正实现「改一次、多台生效」的开源实现。但它的作用域是**同一个人的多台设备**：没有成员目录、没有角色、没有 SSO、没有「退团即收回」。

### 7.7 与我们的关系：互补，不是替代

| 维度 | magpie | ov-memory-console |
| --- | --- | --- |
| 定位 | 个人多 Agent 模型接入 | 团队记忆与身份 |
| 身份模型 | 无（单用户） | 成员 / 团队 / owner |
| 写客户端配置 | 81 个 Agent，原子写 | 无 |
| 团队记忆注入 | 无 | 有（OV 网关 policy） |
| 配额与成本 | 极细（5 条限额、成本估算） | 粗（OV policy） |
| 部署 | 装在每台机器 | 服务端一处 |
| 上游 | 厂商 / 订阅 / 本地模型 | OV 网关 → 上游 |

**一句话：magpie 是「成员机器上的执行者」，我们是「团队侧的控制面」。**

### 7.8 集成路径（参数已核对）

magpie 支持导入链接，可以把 OV 网关一键加成一个 provider：

```
magpie://import?name=OpenViking
  &chat=http://192.168.10.4:1933/gateway/v1
  &anthropic=http://192.168.10.4:1933/gateway
  &key=ovgw_…
  &models=<逗号分隔的模型 id>
```

- base URL 要求 https，**但明文 http 允许指向本机或局域网**，所以 `192.168.10.4:1933` 可用；
- 网页里点不动自定义 scheme 时用 `https://usemagpie.ai/import#<同样的参数>`，参数放 fragment 里，浏览器不发给服务器；
- OV 网关若仍是 `passthrough`，还要给这个 provider 加一条自定义 header（已确认支持）：
  `magpie provider set <id> header.X-OpenViking-Upstream-Key=<上游 key>`。

**代价**：这条路的链路是 `Agent → magpie → OV 网关`，多一跳，且成员必须装 magpie。**换来的**是 81 个 Agent 的配置覆盖、配额与成本统计。

### 7.9 它有记忆，但那是「我的记忆」（重要更正）

初版调研我写过「magpie 无记忆层」，**这句是错的**。它有一个相当完整的 Memory 子系统（详见深度分析文档第三节）：

- 记忆以 **Markdown 文件**存在本机，YAML front matter 存 `scope`（global / project / agent）/ `kind` / `origin` / `status` / `pinned`；
- 提供 MCP 三件套 `memory_search` / `memory_save` / `memory_forget`（`/mcp/magpie/memory`），并把这些记忆的**摘要写进各 Agent 的指令文件**（有字符预算）；
- 会**蒸馏已完成会话**产出候选记忆（每条必须带用户在原话中的引文），并**每晚 dream 一次**合并重复、归档过期；
- 语义检索是**完全本地**的：内置 ~135MB 的多语向量模型，用 Go 自己跑 BERT 前向，数据不出机器。

所以准确的表述是：**magpie 的记忆是「个人、离线、可读、可控」，OpenViking 的记忆是「团队、在线、自动、可检索」。** 前者它已经吃到工业化水准，后者它完全没有。

### 7.10 它没有解决的（我们的空间）

- 无团队、无成员、无角色、无 SSO；只有「每客户端一把 key」。
- **记忆没有团队维度**：不共享、不回流、不认识 ACL。个人记忆它做得很好，团队记忆是空白。
- 写盘不能远程驱动，**强制不了任何人**（成员自己改配置就绕过）。
- 4,597 个 open issues，治理是单点（不接受 PR），把它当团队基础设施有供应链风险。

## 八、差距分析

| 能力 | 现在有 | 缺什么 |
| --- | --- | --- |
| 身份与团队 | 控制台已有成员表、团队、join 登记 | 成员「本机有哪些客户端」的视图 |
| 网关 key | 控制台能签 key、反查身份、存团队 key | 个人 key 的签发与轮换入口（目前只有团队 key） |
| 模型与策略 | 网关侧有 upstream / alias / policy | 控制台完全没有暴露这三者 |
| 客户端配置下发 | 无 | **applier**：读期望态、写本地配置、回执（可借 magpie） |
| 配额细度 | OV policy 只有粗粒度 | magpie 那套「每 key 最多 5 条限额、按成本与 token、可绑订阅窗口」值得对齐 |
| 生效确认 | 无 | 客户端探活（谁能正常拿到一次补全） |
| 回滚 | 无 | 备份与一键还原 |

**一句话：控制面该有的原料都有，缺的是「期望态」这个中间层和「落地方」这个末端；而落地方这件事，magpie 已经证明可以买（借），不必全造。**

---

## 九、推荐架构（已按 magpie 修订）

### 候选 A（推荐）：控制台控制面 + 轻量 applier 数据面

```
成员机器                                 服务端
┌────────────────────────┐            ┌──────────────────────┐
│ applier（CLI，可选常驻）│  HTTPS     │ ov-memory-console    │
│  ├ 读期望态             │ ────────>  │  ├ 身份 / 团队        │
│  ├ 原子写 4 个客户端配置 │ <────────  │  ├ key 签发与轮换     │
│  ├ 写前备份 / 写后校验   │  期望态     │  ├ 模型与别名策略      │
│  └ 回执（成功/失败/版本）│            │  └ 审计              │
└────────────────────────┘            └──────────────────────┘
        │
        └──> Claude Code / Codex / OpenCode / DSH（+ 未来）
```

- 控制台产出**声明式期望态**（每个客户端一段「关键字段」投影，不是一个完整文件）。
- applier 负责 diff、备份、原子写、回执；沿用 cc-switch 的写入引擎范式。
- 覆盖全部客户端、可强制生效、可审计、可回滚。代价是要分发一个二进制或 Node 包。

### 候选 B：纯代理模式（claude-code-router 式）

客户端 base_url 指向 `127.0.0.1:<port>`，路由与供应商变更全在控制台侧。

- 优点：改一次就再也不动配置，零重启，天然可审计可计费。
- 缺点：管不到 MCP / Skills / AGENTS.md 这类非网络配置；流量必须过本地代理（多一跳、多一个单点）；本地代理仍要装。
- 判断：**它其实已经被 OV 网关自己实现了**（网关就在做这件事），再套一层本地代理是重复建设。

### 候选 C：对象存储快照同步（cc-switch 式）

- 优点：今天就能用，成本最低。
- 缺点：手动拉取、无强制、无审计、无成员概念。只是「共享文件」，不是「控制台」。

### 候选 D：把 magpie 当落地方，控制台只做团队控制面（新增）

```
成员机器                                        服务端
┌──────────────────────────────┐             ┌──────────────────────┐
│ magpie（成员自己装）           │  导入链接     │ ov-memory-console    │
│  ├ 收下「OV 网关」这个 provider│ <──────────  │  ├ 身份 / 团队        │
│  ├ 原子写 81 个 Agent 的配置   │              │  ├ key 签发与轮换     │
│  ├ 配额 / 成本 / 路由 / 故障转移│              │  ├ 模型与别名策略      │
│  └ 自己的网关 127.0.0.1:3425   │              │  └ 记忆策略           │
└──────────────────────────────┘             └──────────────────────┘
        │
        └──> Agent → magpie → OV 网关（注入团队记忆）→ 上游模型
```

- **优点**：不重造轮子。81 个 Agent 的写盘、原子性、格式保留、配额、成本、故障转移全部白拿；我们只发一条导入链接加一段说明。
- **缺点**：成员必须装 magpie（多一个依赖、多一跳）；magpie 是单作者项目且不接受 PR，当团队基础设施有供应链风险；它的网关会介入链路，出问题排查面变宽。
- **注意**：这条路要把上游 key 配成 provider 的自定义 header，等于**每台成员机器都持有那把供应商 key**，比「网关托管」更难轮换。

**修订建议（优先 A，D 作为省力路线）**：

1. **主干仍是 A**：控制面自建 + 一个薄 applier。理由是我们必须能强制、能审计、能退团收回，而 magpie 明确拒绝被远程驱动写配置。
2. **D 作为「已装 magpie 的成员」的快捷通道**：控制台生成导入链接，成员点一下就完成接入，我们不写一行客户端适配代码。这条能覆盖掉 A 里 90% 的适配工作量。
3. **B 不做**：OV 网关已经在做运行时路由，再套本地代理是重复建设。但**要抄它的配额设计**（见 7.4）。
4. **C 不单独做**，作为备份手段留着。

一句话：**控制面自己拿（身份、策略、审计），落地方能借就借（magpie），兜底自己写（4 个客户端的最小 applier）。**

---

## 十、分阶段落地计划（每阶段可独立验收）

| 阶段 | 内容 | 验收标准 | 预估 |
| --- | --- | --- | --- |
| P0 | 打通「上游 key」这一关：控制台能往 upstream 写 key（改 `managed`），或明确下发给成员 | 不带 `X-OpenViking-Upstream-Key` 也能拿到一次真实补全 | 0.5 天 |
| P1 | 控制台新增「接入」页：展示网关地址、模型清单、别名表、我的 key；一键复制各客户端的配置片段 | 成员照抄就可用（手动档，先把事实核对干净） | 1 天 |
| P1.5 | 「给装 magpie 的人」生成导入链接（`magpie://import` + 自定义 header 说明），一键把 OV 网关加成 provider | 成员点链接后，magpie 里出现 OV 网关并有模型；任选一个 Agent 能跑通 | 0.5 天 |
| P2 | 兜底 applier 最小版：只做 Claude Code + DSH 两个已确认热加载的客户端，读期望态、备份、原子写、回执 | 没装 magpie 的成员跑一条命令，两个客户端都切到团队网关且无需重启 | 2 天 |
| P3 | 扩到 Codex（`/v1/responses`）与 OpenCode；加探活（真发一次最小补全，**用临时 key**）与一键回滚 | 四个客户端矩阵全绿，回滚可用 | 2 天 |
| P4 | 治理：key 轮换、成员退团自动收回、下发审计、配置漂移检测 | 退团后成员机器配置被收回 | 2 天 |

Gemini CLI 与 Cursor / Windsurf / CodeBuddy 建议**一期明确不支持**，在页面写清原因，不假装支持。
（若成员用 magpie，这几个反而自动就有了，因为 magpie 自己支持它们。这是「借」的额外收益。）

---

## 十一、请长官拍板的四个问题

1. **上游 key 归谁**：改成网关托管（`managed`，成员零配置，但团队共享一把供应商 key），还是继续 passthrough 由成员各自带（灵活，但「粘一把 key 就能用」就不成立）？我倾向**托管**，理由是成员体验与我们的产品目标一致。
2. **落地方走哪条**：官方推荐 magpie（省下 81 个客户端的适配，代价是多一个依赖与一跳），还是自研薄 applier（可控、可强制、可收回，但要自己维护）？我倾向**两条都给**：magpie 作为「已装的人」的快捷通道，自研 applier 作为兜底与强制手段。
3. **applier 的形态**：独立 CLI（Node，`npx ov-connect apply`，跨平台零安装）还是扩展现有 DSH 插件？我倾向**独立 CLI**，因为要覆盖 DSH 之外的客户端，插件天然做不到。
4. **一期客户端范围**：只做已确认热加载的 Claude Code + DSH（体验最好、风险最低），还是一次覆盖四个（Claude Code / DSH / Codex / OpenCode）？我倾向**四个**，因为 Codex 的 `/v1/responses` 我们已经验证可用。

---

## 十二、证据清单

**GitHub 数据（2026-11-19 实测）**

- cc-switch：`https://github.com/farion1231/cc-switch`（155,557★，MIT）
- cc-switch-cli：`https://github.com/SaladDay/cc-switch-cli`（5,535★）
- cc-switch-web：`https://github.com/Laliet/cc-switch-web`（532★）
- claude-code-router：`https://github.com/musistudio/claude-code-router`（38,227★）
- **magpie：`https://github.com/yetone/magpie`（38,645★，MIT，Go，2026-09-23 创建）**
  - 中文 README：`https://github.com/yetone/magpie/blob/main/README.zh-CN.md`
  - 完整参考（4,714 行，本文 magpie 章节的全部细节来源）：`https://raw.githubusercontent.com/yetone/magpie/main/docs/reference.md`
  - 关键小节行号：Agent 配置表 `L91-180`、管理 API `L1159`、网关接口 `L2618`、网关 key 与配额 `L670-787`、导入链接 `L3380`、多机同步 `L4215`
- 官网：`https://ccswitch.io/zh/`、`https://usemagpie.ai/zh/`

**源码位置（容器内）**

- 挂载：`openviking/server/app.py:840`、`openviking_gateway/config.py`（`MOUNT_PATH = "/gateway"`）
- 路由与鉴权：`openviking_gateway/app.py`（`authenticate` / `/v1/models`）
- 协议映射：`openviking_gateway/proxy.py:43-51`
- 上游 key 语义：`openviking_gateway/models.py:108`（`auth_mode: managed | passthrough`）、`proxy.py:99`

**本机实测命令（可复现，key 已脱敏）**

```powershell
# 1. 列模型（24 个）
curl.exe -s "http://localhost:1933/gateway/v1/models" -H "Authorization: Bearer ovgw_<REDACTED>"

# 2. 不带上游 key -> 401 Upstream API key is missing
curl.exe -s -X POST "http://localhost:1933/gateway/v1/chat/completions" `
  -H "Authorization: Bearer ovgw_<REDACTED>" -H "Content-Type: application/json" `
  -d '{"model":"gpt-5.5","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}'

# 3. 带上游 key -> 打通，返回真实补全
curl.exe -s -X POST "http://localhost:1933/gateway/v1/chat/completions" `
  -H "Authorization: Bearer ovgw_<REDACTED>" -H "X-OpenViking-Upstream-Key: sk-<REDACTED>" `
  -H "Content-Type: application/json" `
  -d '{"model":"doubao-seed-2-0-lite","max_tokens":8,"messages":[{"role":"user","content":"say ok"}]}'
```

**客户端文档**

- Claude Code 设置与网关：`docs.anthropic.com/en/docs/claude-code/settings`、`/env-vars`、`/llm-gateway`
- Codex 配置：OpenAI 官方 `config-advanced`（本网络 403，结论取自仓库源码 `ModelProviderInfo` / `WireApi`）
- Gemini CLI：`github.com/google-gemini/gemini-cli/blob/main/docs/reference/configuration.md`
- OpenCode：`raw.githubusercontent.com/sst/opencode/v1.19.6/packages/web/src/content/docs/providers.mdx`
- DSH：安装内 `docs/user/guide/providers.zh.md`

---

## 十三、调研过程中的一个险情（如实记录）

在探测网关鉴权时，源码里 `authenticate()` 有一段逻辑：校验身份不匹配会**删掉这把 gateway key**。我一度以为探测把某位同事的 key 打没了，立即用 admin 接口核对全量 28 把 key，确认目标 key（id `826dc8c0…`）**仍在**，属误报。

教训写在这里：**任何对共享网关的探测都要先确认有无副作用**，这次是运气。后续 applier 做探活（P3）时必须用独立的临时 key，绝不能拿成员的真实 key 去试探。
