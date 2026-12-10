# 4 个 AI 客户端接入 OpenViking 的标准配方

> **这份文档是什么**：把「一个 AI 客户端要连上 OpenViking，具体要改哪个文件、填哪个字段」写成一张可照抄的表。
> 它是后续小工具（写配置的程序）的唯一实现依据，也是控制台「接入」页要展示的内容。
> 建立日期 2026-11-19 · 环境区分见 [`ENVIRONMENTS.md`](ENVIRONMENTS.md)

---

## 一、先记住三条通用规则

### 规则 1：地址后面要不要加 `/v1`，每个客户端不一样

这是最容易填错的地方。同一个网关，四种客户端要填的地址**不完全相同**：

| 客户端 | 协议 | 要填的地址（本地环境） | 为什么 |
| --- | --- | --- | --- |
| Claude Code | Anthropic | `http://localhost:1933/gateway` | 它自己会接 `/v1/messages` |
| DSH | Anthropic | `http://localhost:1933/gateway` | 同上 |
| DSH | OpenAI 兼容 | `http://localhost:1933/gateway/v1` | 它自己接 `/chat/completions` |
| Codex | Responses | `http://localhost:1933/gateway/v1` | 它自己接 `/responses` |
| OpenCode | OpenAI 兼容 | `http://localhost:1933/gateway/v1` | 同上 |

**记法**：Anthropic 协议填到 `/gateway` 为止；OpenAI 系协议（Chat / Responses）填到 `/gateway/v1`。

### 规则 2：两把钥匙放在不同位置

| 钥匙 | 放在哪 | 作用 |
| --- | --- | --- |
| `ovgw_...`（身份钥匙） | 客户端原本放「API Key」的位置 | 证明"我是谁"，决定记忆进谁的空间 |
| `sk-...`（厂商钥匙） | **自定义请求头**里 | 决定调用真的走哪条上游、花谁的钱 |

自定义请求头统一叫：`X-OpenViking-Upstream-Key`。

### 规则 3：占位符

本文所有样例用这几个占位符，实际写入时替换：

| 占位符 | 本地环境 | 公司环境 |
| --- | --- | --- |
| `<网关>` | `http://localhost:1933/gateway` | `https://intra-dev-openviking-memory.exexm.com/gateway` |
| `<身份钥匙>` | 本地 OV 签发的 `ovgw_...` | 公司 OV 签发的 `ovgw_...` |
| `<厂商钥匙>` | 自己那把 `sk-...` | 自己那把 `sk-...` |
| `<模型>` | `deepseek-v4.1-flash-1017` | 同左 |

---

## 二、Claude Code

### 要改的文件

| 平台 | 路径 |
| --- | --- |
| Windows | `C:\Users\<你>\.claude\settings.json` |
| macOS / Linux | `~/.claude/settings.json` |

（项目级还有 `.claude/settings.json`，但团队接入应该写用户级。）

### 要写的内容

在 `settings.json` 顶层的 `env` 块里加这几项：

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://localhost:1933/gateway",
    "ANTHROPIC_AUTH_TOKEN": "<身份钥匙>",
    "ANTHROPIC_CUSTOM_HEADERS": "X-OpenViking-Upstream-Key: <厂商钥匙>",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "claude-sonnet-4-5",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus-4",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "claude-haiku-4-5"
  }
}
```

### 字段说明

| 字段 | 说明 |
| --- | --- |
| `ANTHROPIC_BASE_URL` | 网关地址，**不带 `/v1`** |
| `ANTHROPIC_AUTH_TOKEN` | 放身份钥匙 `ovgw_` |
| `ANTHROPIC_CUSTOM_HEADERS` | **关键**：把厂商钥匙挂成请求头。格式是 `名字: 值`，多个头用换行分隔 |
| `ANTHROPIC_DEFAULT_*_MODEL` | 告诉 Claude Code 用哪些模型名。这几个名字会被网关的**别名表**翻译成真实模型 |

### 关于模型名：别名机制怎么用

网关里配了一张别名表（本地实例实测）：

```
claude-sonnet-4-5  →  deepseek-v4.1-flash-1017
claude-haiku-4-5   →  deepseek-v4.1-flash
claude-opus-4      →  gpt-6.1-sol
```

意思是：Claude Code 里写着 `claude-sonnet-4-5`，实际跑的是 `deepseek-v4.1-flash-1017`。

**好处**：客户端不用改，管理员只改网关的别名表，就能统一换模型。
**风险**：`claude-opus-4` 现在映射到 `gpt-6.1-sol`，这个模型在厂商中转上可能没有可用通道（会报 503）。所以推荐 `SONNET` 和 `HAIKU` 用默认值，`OPUS` 先观察。

### 生效方式

**不需要手动重启。** 官方明确说 Claude Code 会监听 settings 文件变化并重载。但 `env` 块属于"会话启动时读一次"的那类，**保险做法是开个新会话/新窗口验证**。

### 怎么验证

```powershell
claude -p "只回复 OK 两个字"
```
能回 `OK` 就通了。若报 401，检查身份钥匙；若报 `Upstream API key is missing`，检查 `ANTHROPIC_CUSTOM_HEADERS` 那行。

---

## 三、DSH（DeepSeek Harness）

### 要改的文件

| 文件 | 作用 |
| --- | --- |
| `%USERPROFILE%\.dsh\profiles\<profile>\cordis.patch.yml` | 主配置，声明 provider |
| `%USERPROFILE%\.dsh\.env` | 命令行版读的钥匙 |
| `%USERPROFILE%\.dsh\.credentials.yaml` | 桌面版读的钥匙（**桌面版优先读这里**） |

`<profile>` 常见是 `desktop`（桌面版）或 `web`（`dsh web`）。

### 要写的内容（cordis.patch.yml）

在这份 YAML 数组里加一段（或改已有那段）：

```yaml
- id: llm-pi-ai
  name: "@deepseek-ai/dsh-llm-pi-ai"
  config:
    providers:
      openviking:
        displayName: OpenViking
        apiKeyEnv: OPENVIKING_GATEWAY_KEY
        api: anthropic-messages
        baseURL: http://localhost:1933/gateway
        headers:
          X-OpenViking-Upstream-Key: "<厂商钥匙>"
        models:
          - id: claude-sonnet-4-5
            name: Sonnet（团队）
            contextWindow: 1000000
            maxTokens: 32000
          - id: deepseek-v4.1-flash-1017
            name: DeepSeek V4.1 Flash
```

想用 OpenAI 兼容协议就把这两行换掉：

```yaml
        api: openai-completions
        baseURL: http://localhost:1933/gateway/v1
```

### 要写的内容（钥匙两处）

`.env`：

```
OPENVIKING_GATEWAY_KEY=<身份钥匙>
```

`.credentials.yaml`（必须是这个结构）：

```yaml
version: 1
refs:
  OPENVIKING_GATEWAY_KEY: "<身份钥匙>"
```

### 字段说明

| 字段 | 说明 |
| --- | --- |
| `apiKeyEnv` | **只是钥匙的"名字"**，不是钥匙本身。实际值在 `.env` / `.credentials.yaml` 里 |
| `api` | `anthropic-messages` 或 `openai-completions`，决定填哪个地址 |
| `baseURL` | 看 `api` 的值，见上方规则 1 |
| `headers` | **关键**：厂商钥匙挂这里 |
| `models` | 这决定 DSH 模型选择器里能看到哪些模型 |

### 五个坑（都是实测踩出来的）

1. **只写 `.env` 不写 `.credentials.yaml`** → 桌面版找不到钥匙，报"no credential for provider route"。**两处必须都写。**
2. **`.credentials.yaml` 权限不是 0600** → DSH 拒绝使用，ACP 直接起不来。Windows 上要收 ACL，WSL 里经 `\\wsl.localhost` 写入会固定成 0644，必须在 WSL 内部执行 chmod。
3. **profile 目录不存在就写** → 会写进 DSH 根本不读的 `config.yaml`，白写。
4. **DSH 会覆写 `cordis.patch.yml`**（启动时导入 `settings.yaml`、Models 页保存都会重写）。**写一次不保险**，需要定期重写或逐字段合并保留。
5. **`settings.yaml` 里没有 `llm-pi-ai`** → ACP 场景下插件根本不加载。

### 与现有「小药丸」插件的关系

现有 `dsh-gateway-switch` 插件管的是 `OPENVIKING_GATEWAY_KEY` 这个引用，**和这里的配置是同一个引用名**。

所以：**小药丸继续用，不冲突。** 用户在小药丸里切个人/团队身份，切的就是这里 `apiKeyEnv` 指向的那把钥匙。我们的小工具只负责写 `headers` 里的厂商钥匙和 provider 声明，**不去碰身份钥匙**，避免两边打架。

### 生效方式

下一次请求即生效，不用重启 DSH。

### 怎么验证

DSH 里新建一个会话，模型选择器里应能看到 `OpenViking` 分组和上面列的模型，选一个发一句话。

---

## 四、Codex

### 要改的文件

| 平台 | 路径 |
| --- | --- |
| Windows | `C:\Users\<你>\.codex\config.toml` |
| macOS / Linux | `~/.codex/config.toml` |

### 要写的内容

```toml
model = "deepseek-v4.1-flash-1017"
model_provider = "openviking"

[model_providers.openviking]
name = "OpenViking"
base_url = "http://localhost:1933/gateway/v1"
wire_api = "responses"
experimental_bearer_token = "<身份钥匙>"
requires_openai_auth = true
http_headers = { "X-OpenViking-Upstream-Key" = "<厂商钥匙>" }
```

### 字段说明

| 字段 | 说明 |
| --- | --- |
| `wire_api` | **必须 `responses`**。Codex 只支持这一种协议，不支持老的 chat |
| `base_url` | 填到 `/gateway/v1` |
| `experimental_bearer_token` | 放身份钥匙 `ovgw_` |
| `http_headers` | **关键**：厂商钥匙挂这里 |
| `requires_openai_auth` | 保持 `true` |

### 这个 `http_headers` 是真能用的（我做了实验验证）

方法：起一个本地假服务器，让 Codex 指向它，然后看它实际发出的请求里有没有这个头。实测抓到的请求：

```
PATH=/v1/responses
  x-openviking-upstream-key: PROBE-SECRET-123
  authorization: Bearer dummy-token
  accept: text/event-stream
```

**结论：头确实发了，身份钥匙进了 `authorization`，两者正交，互不干扰。** 这个实验不花钱、不碰任何真实服务。

### 生效方式

**需要重启 Codex**（新会话读取配置）。命令行版重开终端即可；桌面版要退出重进。

### 怎么验证

```powershell
codex exec "只回复 OK"
```

### 一个已知的坑

如果 `base_url` 少了 `/v1`，Codex 会报 `stream disconnected before completion`，看起来像网络问题，实际是地址拼错了。这台机器上曾经因为这个排查过一轮。

---

## 五、OpenCode

> 本机没装 OpenCode，本节依据官方文档，**写入前需要在装了的环境上实测一次**。

### 要改的文件

| 平台 | 路径 |
| --- | --- |
| Windows | `%USERPROFILE%\.config\opencode\opencode.json`（或 `.jsonc`） |
| macOS / Linux | `~/.config/opencode/opencode.json` |

项目里也可以放一份 `opencode.json`，优先级更高。

### 要写的内容（新版格式，`providers` 复数）

```json
{
  "$schema": "https://opencode.ai/config.json",
  "providers": {
    "openviking": {
      "name": "OpenViking",
      "package": "@opencode/ai/providers/openai-compatible",
      "settings": {
        "baseURL": "http://localhost:1933/gateway/v1"
      },
      "headers": {
        "Authorization": "Bearer <身份钥匙>",
        "X-OpenViking-Upstream-Key": "<厂商钥匙>"
      },
      "models": {
        "deepseek-v4.1-flash-1017": { "name": "DeepSeek V4.1 Flash" }
      }
    }
  }
}
```

### 旧版格式（`provider` 单数）

如果装的是旧版，写法是：

```json
{
  "provider": {
    "openviking": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "OpenViking",
      "options": {
        "baseURL": "http://localhost:1933/gateway/v1",
        "apiKey": "<身份钥匙>",
        "headers": { "X-OpenViking-Upstream-Key": "<厂商钥匙>" }
      },
      "models": { "deepseek-v4.1-flash-1017": { "name": "DeepSeek V4.1 Flash" } }
    }
  }
}
```

### 待确认项

1. 新版还是旧版格式：装好后看 `opencode --version` 和实际配置文件里是 `provider` 还是 `providers`。
2. 钥匙放 `headers.Authorization` 还是走 `options.apiKey`：旧版文档说凭据存 `~/.local/share/opencode/auth.json`，两者可能都要。
3. 是否支持热加载，还是必须重启。

---

## 六、汇总表（这就是小工具要写的东西）

| 客户端 | 文件 | 身份钥匙放哪 | 厂商钥匙放哪 | 地址后缀 | 要重启吗 |
| --- | --- | --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json` | `env.ANTHROPIC_AUTH_TOKEN` | `env.ANTHROPIC_CUSTOM_HEADERS` | `/gateway` | 建议新开会话 |
| DSH | `profiles/<p>/cordis.patch.yml` + `.env` + `.credentials.yaml` | `apiKeyEnv` 指向的引用，值在另一处 | `providers.openviking.headers` | `/gateway` 或 `/gateway/v1` | 否 |
| Codex | `~/.codex/config.toml` | `experimental_bearer_token` | `http_headers` | `/gateway/v1` | 是 |
| OpenCode | `~/.config/opencode/opencode.json` | `headers.Authorization` 或 `apiKey` | `headers` | `/gateway/v1` | 待实测 |

**四行的共同点**：身份钥匙填"客户端本来放 key 的地方"，厂商钥匙一律填"自定义请求头"，头名都是 `X-OpenViking-Upstream-Key`。

---

## 七、验证进度（诚实标注）

| 客户端 | 证据强度 | 依据 |
| --- | --- | --- |
| Claude Code | ✅ **已实测** | 本机 `~/.claude/settings.json` 就是这套配置且能正常用 |
| DSH | ✅ **已实测** | 本机 `profiles/desktop/cordis.patch.yml` 就是这套配置 |
| Codex | ✅ **已实测** | 本次用假服务器抓到 Codex 实际发出的 `x-openviking-upstream-key` 请求头 |
| OpenCode | 🟡 **仅文档** | 官方文档确认有 `headers` 字段；本机未装，待实测 |

---

## 八、实验记录（可复现）

### Codex 请求头验证（2026-11-19）

目的：确认 Codex 的 `[model_providers.*.http_headers]` 会把自定义头发出去。

做法：

1. 本机起一个假 HTTP 服务（`127.0.0.1:18080`），收到请求就记录所有请求头并返回 400；
2. 临时把 `CODEX_HOME` 指到空目录，写一份只指向假服务器的 `config.toml`，其中加 `http_headers = { "X-OpenViking-Upstream-Key" = "PROBE-SECRET-123" }`；
3. 跑 `codex exec --skip-git-repo-check "hi"`；
4. 读假服务器的记录。

结果：抓到 `x-openviking-upstream-key: PROBE-SECRET-123` 与 `authorization: Bearer dummy-token` 两行并存。

代价：**零成本**（没有调用任何真实模型），实验目录与临时配置已删除，假服务器已关闭。

### 环境事实（同一天核对）

- 本地：`http://localhost:1933`，Docker 容器 `openviking-local:0.5.3`，账号 `demo`，控制台 `8765`
- 公司：`https://intra-dev-openviking-memory.exexm.com`，账号 `default`，控制台 `8766`
- 两个控制台**同时在跑**，改动验证时务必确认打的是 8765

---

## 九、下一步

这份配方确认后，小工具的实现就是「按第六节的表，把四个文件写对」。实现时要遵守的顺序：

1. 读原文件 → 2. 备份 → 3. 只改该改的字段（其他原样保留）→ 4. 原子写入 → 5. 回报结果

其中第 3 步是最容易出事的：不能整文件覆盖，否则会把用户自己的 hooks、MCP 配置、注释全冲掉。
