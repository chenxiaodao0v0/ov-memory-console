# 环境区分：本地 OpenViking vs 公司 OpenViking

> **本文件的地位：开发与测试的唯一环境依据。动任何代码、跑任何验证之前先看这里。**
> 建立日期 2026-11-19 · 对应控制台版本 `0.24.15`

---

## 一、两个环境，一套代码

控制台是同一份代码，靠不同的配置文件连不同环境。**默认（不带环境变量）跑的是本地。**

| | **本地环境**（开发测试只用这个） | **公司环境**（只读观察，不动手） |
| --- | --- | --- |
| OpenViking 服务 | `http://localhost:1933` | `https://intra-dev-openviking-memory.exexm.com` |
| OV 部署方式 | 本机 Docker 容器 `openviking-local:0.5.3` | 公司服务器 |
| OV 版本 | `v0.5.2`（`/health` 报） | 同名但独立部署 |
| 账号 id | `demo` | `default` |
| 管理员用户 | `alice` | `Lisen_Zhang` |
| 控制台配置文件 | `config.json` | `config.company.local.json`（本机）<br>`config.company.json`（容器内） |
| 控制台端口 | **8765** | **8766** |
| 数据文件 | `data/shares.db`、`data/audit.log` | `data/shares.company.db`、`data/audit.company.log` |
| TLS 校验 | `false`（自签证书） | `true` |
| 启动脚本 | `scripts\start.local.ps1` | `start.company.ps1` |
| 根密钥环境变量 | `OV_LOCAL_ROOT_KEY` | `OV_COMPANY_ROOT_KEY` |

**注意一个容易搞混的点**：两个环境的 `config*.json` 里都有 `team_key_upstreams: ["company-gateway"]`，这里的 `company-gateway` 是**本地 OV 实例里那个上游的名字**，不代表"连到公司"。判断连的是谁，只看 `server_url`。

---

## 二、当前运行状态（2026-11-19 实测）

```
1933  → 监听中（Docker: openviking-local:0.5.3，已运行 43 小时）
8765  → 监听中（控制台 → 本地 OV，account=demo，admin=alice）
8766  → 监听中（控制台 → 公司 OV，account=default，admin=Lisen_Zhang）
```

**两个控制台同时在跑。** 这是最容易出事故的地方：改完代码刷新页面，可能刷的是 8766。

自查命令：

```powershell
curl.exe -s http://127.0.0.1:8765/api/health   # 期望 "server":"http://localhost:1933"
curl.exe -s http://127.0.0.1:8766/api/health   # 期望 "server":"https://intra-dev-openviking-memory.exexm.com"
```

看返回里的 `server` 字段，一眼分辨。

---

## 三、开发红线（必须遵守）

1. **所有代码改动、接口调试、界面验证，一律打在 8765 + `localhost:1933` 上。**
2. **绝不在 8766 上做写操作**：不发布共享、不建团队、不改 ACL、不跑回流、不改网关配置。
3. **绝不用公司环境的密钥做探测**（包括"只看行不行"的只读探测）。公司环境只允许「看一眼状态」这一级别。
4. **测试完成后清理现场**：临时团队、临时共享、临时文件一律删掉。

### 为什么这条红线不能松

公司 dev 实例在 2026-11-17 做过一次压测，结论是：**16 到 24 个并发模型请求就会让服务雪崩**（进程没崩，但请求全挂）。这个实例还有同事在用。拿它做开发测试，等于把别人正在用的服务当试验田。

---

## 四、一个容易忽略的事实：本地测试也会花真钱

本地 OV 不是完全隔离的沙箱。它自己的"上游"配置指向 **真实的厂商中转**（`sm-wenwen.exexm.com`）。所以：

- 在本地发一次模型请求，**会真的调用厂商接口、真的消耗 token**；
- 只是消耗记在那把上游钥匙上，不吃公司 OV 的账。

因此本地测试也要克制：

| 做法 | 要求 |
| --- | --- |
| 验证连通性 | `max_tokens` 压到 1 到 8，别让模型长篇输出 |
| 批量测试 | 加间隔，不要并发轰炸（本地 OV 同样是单实例） |
| 反复重跑 | 用本地模型（`ollama` 那类）或干脆只验证 HTTP 状态码 |

---

## 五、怎么启动 / 停止

```powershell
# 本地（开发用）
$env:OV_LOCAL_ROOT_KEY = "<本地 root key，见本机 ~/.openviking/ov.conf 的 server.root_api_key>"
.\scripts\start.local.ps1

# 公司（只观察，不要用来开发）
$env:OV_COMPANY_ROOT_KEY = "<公司 root key>"
.\start.company.ps1
```

密钥一律走环境变量，**不写进任何文件、不进仓库、不进日志**。

`OV_CONSOLE_CONFIG` 这个环境变量可以指定别的配置文件。新写的测试脚本如果要连本地，**显式把 `OV_CONSOLE_CONFIG` 指向 `config.json`**，不要依赖默认值——默认值以后可能会变。

---

## 六、后续功能开发对环境的要求

本次要做的「一次配置，多客户端接入」功能，按阶段拆分后的环境要求：

| 阶段 | 允许碰的环境 | 说明 |
| --- | --- | --- |
| 写「4 客户端标准配方」文档 | 本地读配置，不调接口 | 纯文档工作，零风险 |
| 控制台「接入」页 | 只在 8765 开发与验证 | |
| 小工具（写本机配置） | 只写**自己这台机器**的配置文件 | 写前必须备份 |
| 常驻小工具 + 切身份 | 只在 8765 + 本地 OV 验证 | 绝不连公司 OV 测切换 |

**上公司环境是最后一步，而且必须单独申请、单独确认。** 到那一步我会先列出「会影响哪些人、怎么回滚」，等长官点头。

---

## 七、如果发现自己在公司环境上动了手

立即停止，按顺序做：

1. 记录你做了什么（命令、时间、对象）；
2. 看 `data/audit.company.log` 确认实际影响面；
3. 通知长官，不要自己试图"悄悄改回去"；
4. 共享副本类的操作可以撤销（删副本即可），但只在长官确认后进行。
