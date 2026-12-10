# 访问地址

同网段（192.168.10.0/23）可直接打开，无需任何客户端。

| 用途 | 地址 | 说明 |
|---|---|---|
| **本地 Studio** | http://192.168.10.4:1933/studio | 本机 OpenViking 的可视化界面（账号 `demo`）|
| **本地控制台** | http://192.168.10.4:8765/ | 记忆共享控制台 · 本地环境（账号 `demo`）|
| **公司控制台（正式）** | https://intra-t-ov-memory-console.exexm.com | 平台部署，公司环境（账号 `default`），账本在公司 RDS PostgreSQL |
| **公司控制台（本机副本）** | http://192.168.10.4:8766/ | 只在开发机直连公司 OV 时调试用，**不是**对外入口 |
| **公司 Studio** | https://intra-dev-openviking-memory.exexm.com/studio | 公司 OpenViking 的可视化界面（账号 `default`）|

## 两个控制台的区别

同一份代码，跑两份配置（`OV_CONSOLE_CONFIG` 决定）：

| | 本地（联调） | 公司（正式） |
|---|---|---|
| 入口 | `http://192.168.10.4:8765/` | `https://intra-t-ov-memory-console.exexm.com` |
| 部署形态 | 本机进程（登录自启） | 平台部署，域名 + TLS |
| 端口 | 8765 | 由平台接入层决定（容器内 8765） |
| 数据源 | 本机 OpenViking（容器 `openviking`）| `intra-dev-openviking-memory.exexm.com` |
| 账号 | `demo` | `default` |
| 账本 | 本地 PostgreSQL `ov_console` | 公司 RDS PostgreSQL（`pgm-2zep13q239v2qx921o`，库 `ov-memory-console`） |
| 数据 | 演示/测试数据 | 公司真实数据 |

**两边数据完全隔离**，互不影响。账本各自在自己的 PostgreSQL 里，靠 `OV_DB_URL` 区分；
本地开发用 docker 起 PG（见 README「运行」）。

> 本机原来的 `192.168.10.4:8766`（公司控制台副本）**已停用**：它和平台部署连的是同一个
> 公司 OpenViking，但账本在本机，两套入口会各记各的账。确需本机直连公司 OV 调试时，
> 手动用 `config.company.local.json` 起一个临时实例，用完停掉。

## 网络前提

- 访问方与本机需在 `192.168.10.0/23` 网段
- 防火墙已开：TCP 8765（限该网段）、TCP 1933（LocalSubnet）
- 本机 IP 若被 DHCP 改动，地址需同步更新

## 安全提示

四个入口**都没有登录鉴权**。能访问的人可以：

- 切换成任意成员身份（含管理员）
- 查看所有人的私有记忆
- 建/删团队、撤销共享、发起记忆提炼

仅适合在受信内网使用。如需对更大范围开放，应先加访问口令。
