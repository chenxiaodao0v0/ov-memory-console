# WorkBuddy 接入公司 OpenViking 记忆

> 适用对象：使用 WorkBuddy 的团队成员
> 目标：配置一次，让 WorkBuddy 能读写团队在 OpenViking 里的记忆
> 前置：还没有使用「记忆代理」桌面应用时，先按本文手动配置

---

## 一、配好之后是什么效果

在 WorkBuddy 里直接问：

> “星巴克课程通过状态那个问题的排查结论是什么？”
> “我们之前是怎么配 OpenViking 网关的？”

它能从 OpenViking 里检索出相关记忆来回答，而不是凭空编。

**不需要**改变你现在用的模型，也不影响 WorkBuddy 原有的任何功能。

---

## 二、底层逻辑（这一段决定你配置时不会配错）

### 2.1 OpenViking 有两条完全不同的通道

| | **网关通道** | **MCP 通道** |
|---|---|---|
| 干什么用 | 把模型的请求转发到上游 | 给 AI 工具提供记忆读写能力 |
| 地址 | `/gateway/v1/*` | `/mcp` |
| 认什么钥匙 | `ovgw_` 网关钥匙 **+ 厂商钥匙** | **OpenViking 用户钥匙** |
| WorkBuddy 能用吗 | ❌ | ✅ |

### 2.2 为什么 WorkBuddy 只能走 MCP

**网关这条路走不通，有两个硬原因：**

1. **WorkBuddy 的自定义模型不支持自定义请求头。**
   它的模型配置（`models.json`）只有 `id / name / url / apiKey` 这些字段，
   没有“添加 HTTP header”的能力。

2. **公司网关是 passthrough 模式，必须带厂商钥匙。**
   网关自己是把请求转给上游厂商的，它需要客户端带上
   `X-OpenViking-Upstream-Key: sk-xxx`（厂商钥匙）才能路由。

   没有自定义 header 能力 → 带不了这把钥匙 → 网关直接返回 **401**。

**实测对照：**

| 请求 | 结果 |
|---|---|
| `ovgw_` + 厂商钥匙 header | ✅ 成功 |
| 只有 `ovgw_`（WorkBuddy 能做到的上限） | ❌ 401 |

**而 MCP 只需要一把钥匙，且 MCP 支持 headers。** 所以走这条路。

### 2.3 一定要知道：MCP 接的是「记忆」，不是「模型」

这一步最容易误解，请务必看完：

```
WorkBuddy 的模型请求  ──→ 你自己的模型服务商（不经过 OpenViking 网关）
WorkBuddy 的记忆读写  ──→ OpenViking（通过 MCP）
```

带来的两个结果：

- ✅ 记忆能力生效：能查团队记忆、能沉淀新经验
- ⚠️ **模型 token 不会计入 OpenViking 网关的用量统计**
  （因为模型流量根本没走网关）

如果你需要网关侧的 token 统计，要用「记忆代理」应用去配 Claude Code / Codex / DSH，
那三个才是走网关的。

### 2.4 为什么必须用「OpenViking 用户钥匙」

OpenViking 有两套凭证，长得完全不一样：

| 类型 | 长相 | 用途 |
|---|---|---|
| 网关钥匙 | `ovgw_Ee-VE_fNHv...` | 网关通道 |
| **OpenViking 用户钥匙** | `ZGVmYXVsdA.Smlhc2h1YWlfQ2hlbg.NzZj...` | **MCP 通道** |

MCP 端点**只认**第二种。拿网关钥匙去调 `/mcp`，会直接返回 401（实测确认）。

---

## 三、准备工作：拿到你自己的用户钥匙

**找管理员要**，说明是“WorkBuddy 接 MCP 用的 OpenViking 用户钥匙”。

拿到后长这样（**这是示例，不是真实钥匙**）：

```
ZGVmYXVsdA.Tmlja25hbWU.OWFiY2RlZjAxMjM0NTY3ODkwYWJjZGVmMDEyMzQ1Njc4OTBhYmNkZWYwMTIzNDU2Nzg5MA
```

### ⚠️ 安全提醒

这把钥匙**等同你的账号**，用它能读你名下的全部记忆。

- 不要发到群里、不要提交到代码仓库
- 只填在本机的 WorkBuddy 配置文件里
- 如果怀疑泄露，找管理员重新签发

---

## 四、配置步骤

### 4.1 找到配置文件

| WorkBuddy 版本 | 路径 |
|---|---|
| 国内版（默认） | `C:\Users\<你的用户名>\.workbuddy\mcp.json` |
| 国际版 | `C:\Users\<你的用户名>\.workbuddy-ai\mcp.json` |

如果文件不存在，**直接新建**一个。

### 4.2 写入配置

把下面内容粘进去，**只改 `<你的钥匙>` 这一处**：

```json
{
  "mcpServers": {
    "OpenViking": {
      "type": "http",
      "url": "https://intra-dev-openviking-memory.exexm.com/mcp",
      "headers": {
        "Authorization": "Bearer <你的钥匙>",
        "Accept": "application/json, text/event-stream"
      },
      "timeout": 30000,
      "disabled": false
    }
  }
}
```

### 4.3 如果你已经有这个文件（里面配过别的 MCP）

**不要整个覆盖**，只在 `mcpServers` 里加一项，别把同事配的其它服务删了：

```json
{
  "mcpServers": {
    "别人配的服务": { "...": "保持不动" },
    "OpenViking": {
      "type": "http",
      "url": "https://intra-dev-openviking-memory.exexm.com/mcp",
      "headers": {
        "Authorization": "Bearer <你的钥匙>",
        "Accept": "application/json, text/event-stream"
      },
      "timeout": 30000,
      "disabled": false
    }
  }
}
```

### 4.4 各字段为什么这么填

| 字段 | 值 | 说明 |
|---|---|---|
| `type` | `http` | 远程 MCP 服务（不是本地 stdio） |
| `url` | 公司 OV 地址 + `/mcp` | **必须是 `/mcp`**，不是 `/gateway/v1` |
| `Authorization` | `Bearer <钥匙>` | 注意 `Bearer` 后面有个空格 |
| `Accept` | `application/json, text/event-stream` | MCP 用 SSE 返回，不加会解析失败 |
| `timeout` | `30000` | 毫秒。检索偶尔慢，给足 30 秒 |
| `disabled` | `false` | 没写或写 true 都不会启用 |

---

## 五、让配置生效

### 5.1 完全退出 WorkBuddy，再打开

**不是关窗口，要退出进程**（托盘图标右键退出，或任务管理器结束）。
WorkBuddy 只在启动时读一次 MCP 配置。

### 5.2 首次要手动「信任」一次

打开 WorkBuddy → **设置 → MCP** → 找到 `OpenViking` → 点开关信任。

**这一步是 WorkBuddy 的安全机制，必须先做一次**，否则它不会连接。
审批记在它自己的配置里，按 MCP 地址判定——**地址变了就要重新信任一次**。

### 5.3 确认成功

在 MCP 设置页里，`OpenViking` 应显示为已连接、工具数量 20+ 个。

然后随便问一句记忆相关的问题，看它能不能答出具体结论。

---

## 六、配好之后能查到什么

| 范围 | 内容 |
|---|---|
| **你自己的记忆** | 你的经验、案例、事件、偏好 |
| **团队记忆** | `viking://resources/share/<user>/` 下的共享沉淀（原 `team-memory` 目录已删除；团队共享入口已下线，共享统一落 share） |
| **成员共享区** | `viking://resources/share/<成员>` 里各人主动分享的经验 |
| **团队 AI 资产** | `viking://resources/org-develop/team-ai` 下的 skills / docs |

实测确认：普通成员和管理员在这些共享区域看到的内容一致。

---

## 七、常见问题

### 连不上，返回 401

九成是钥匙用错了。检查两点：

1. 是不是拿成了 `ovgw_` 开头的**网关钥匙**？→ 必须换成 `ZGVmYXVsdA.` 开头的用户钥匙
2. `Bearer` 后面有没有空格？`Bearer ZGVm...` ✅ / `BearerZGVm...` ❌

### 401 之外还可能是 `Accept` 少了

`Accept` 必须同时包含 `application/json` 和 `text/event-stream`，两个都要。

### 改完配置没反应

- 没退出进程（只是关了窗口）→ 完全退出再开
- 没点「信任」→ 去 MCP 设置页点一下
- 之前配过别的 OpenViking 地址，两条同时存在 → 只留一条

### 之前能连，突然不行了

可能是地址变了（比如从局域网 IP 换成了公司域名）。**地址变了必须重新信任一次**，
因为 WorkBuddy 的审批是按地址的 origin 记的。

### 能连上但搜不到内容

- 团队记忆本身可能是空的（新团队还没沉淀）
- 换个更具体的问法：用记忆里出现过的业务词、表名、需求号

---

## 八、后续：让应用帮你配

上面这些步骤以后都可以一键完成——「记忆代理」桌面应用里把 WorkBuddy 开关打开，
它会自动写好 `mcp.json`、自动换好钥匙。

本文保留下来，是因为**出问题时你需要知道它底下到底做了什么**，
以及在没有应用的机器上也能自己配。

---

## 附：最小排错命令

想自己确认钥匙和地址对不对，在任意一台能访问公司内网的机器上跑：

```bash
curl -sS -X POST https://intra-dev-openviking-memory.exexm.com/mcp \
  -H "Authorization: Bearer <你的钥匙>" \
  -H "Accept: application/json, text/event-stream" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

- 返回一长串工具定义 → 钥匙和地址都对，问题在 WorkBuddy 配置里
- 返回 `401` → 钥匙不对
- 返回别的 → 把返回内容发给管理员
