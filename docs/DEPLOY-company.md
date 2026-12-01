# 公司环境部署说明

控制台同一套代码支持两个环境，通过不同的配置文件与启动脚本切换，**互不影响**。

## 两个环境的对照

| | 本地 | 公司 |
|---|---|---|
| 启动脚本 | `scripts/start.local.ps1` | `scripts/start.company.ps1` |
| 配置文件 | `config.json` | `config.company.json` |
| 服务端 | `http://localhost:1933` | `https://intra-dev-openviking-memory.exexm.com` |
| 账号 | `demo` | `default` |
| 控制台端口 | 8765 | 8766 |
| 账本库 | 本地 PG（`OV_DB_URL`） | 公司 PG（`OV_DB_URL`） |
| 审计日志 | `audit.log` | `audit.company.log` |
| 密钥环境变量 | `OV_LOCAL_ROOT_KEY` | `OV_COMPANY_ROOT_KEY` |

**两个可以同时跑**，端口和数据库都是分开的，不会串数据。账本在各自的 PostgreSQL 里，靠 `OV_DB_URL` 区分——**没有默认值**，不配就降级启动。

## 启动

```powershell
# 本地
$env:OV_LOCAL_ROOT_KEY = "<本地 root key>"
.\scripts\start.local.ps1

# 公司
$env:OV_COMPANY_ROOT_KEY = "<公司 root key>"
.\start.company.ps1
```

脚本做三件事：把 `OV_*_ROOT_KEY` 映射成 ovclient 认的 `OV_ROOT_KEY`、指定 `OV_CONSOLE_CONFIG`、启动 `app.py`。密钥不写进任何文件。

## 首次使用的环境自检

新增 `GET /api/preflight`，只读检查控制台所需条件：

```json
{
  "ok": false,
  "account": "default",
  "checks": [
    {"name": "账号可解析", "ok": true, "detail": "default", "fatal": true},
    {"name": "能列出用户", "ok": true, "detail": "20 人，管理员 7 个", "fatal": true},
    {"name": "存在管理员账号", "ok": true, "detail": "Lisen_Zhang, ...", "fatal": true},
    {"name": "账号 ACL 已启用", "ok": false, "detail": "未启用，建团队会被拒绝", "fatal": true},
    {"name": "团队根目录可访问", "ok": false, "detail": "目录尚不存在，首次创建团队时会自动建立"},
    {"name": "共享区目录可访问", "ok": false, "detail": "目录尚不存在，首次创建团队时会自动建立"},
    {"name": "能读取组列表", "ok": true, "detail": "1 个组"}
  ]
}
```

前端在空间选择器底部会提示阻塞项，不用等建团队时才发现。

## 公司环境的现状与差异

实测于 2026-11-09：

| 项 | 状态 |
|---|---|
| 用户数 | 20（其中 7 个 admin） |
| `resources` 顶层 | 只有 `org-develop`，其下 152 目录 / 763 文件 |
| `team-memory` | **已删除**（2026-12-01）：团队共享入口下线，不再往这里写 |
| `share` | 存在（`resources/share/<user>`）：**所有共享都只落这里** |
| 账号 ACL | **未启用**，团队隔离无法生效 |
| 已有组 | `test-group`（空组，与团队功能不冲突） |
| `/api/v1/health` | **404**，公司版本无此端点，但控制台的 `/api/health` 是自己的路由，不依赖它 |

## 在公司环境启用团队功能

ACL 未启用时建团队会被拒绝（412）。开启方式：

**方式一（推荐）**：控制台「权限」页点「现在打开」

**方式二**：用 root key 调接口

```http
PATCH /api/v1/admin/accounts/default/settings
X-API-Key: <root key>
{"acl": {"enabled": true}}
```

开启后首次建团队会建组；**共享不再写团队目录**——统一落在
`resources/share/<user>/<category>/`。要共享给团队，进入团队空间点「共享」即可，
落点仍是各自的 `share/<user>` 目录。

## 已知注意事项

1. **`test-group` 是别人建的**，控制台创建的组统一带 `tm-` 前缀，不会冲突，但别手滑删掉它
2. **公司环境有 763 个文件**，首次打开共享清单时孤儿扫描只遍历 `resources/share`（`team-memory` 已删除，扫描会跳过）
3. **请求超时设为 90 秒**（本地 60 秒），公司环境跨网络稍慢
4. **`tls_verify: true`**，公司用 HTTPS；本地是 HTTP 所以关掉
5. 共享登记（`shared_assets`）可以用「共享清单 → 孤儿自愈」从 OV 侧扫盘补登记，所以即使账本丢了也能重建；但团队（`teams`）与记忆代理（`agent_*`）是纯期望态，**必须迁移**，重建等于让同事重新绑一次 App

## 两个环境的验证基线

本地（2026-11-06）：前端 23/23、ACL 6/6、孤儿自愈 7/7、团队隔离 6/6

公司（2026-11-09）：页面渲染 12/12

```
PASS  显示公司账号 default / Lisen_Zhang
PASS  空间卡片渲染
PASS  提示 ACL 未启用
PASS  进入全员共享区
PASS  列出 20 人
PASS  显示连接状态
PASS  共享清单页正常
PASS  团队页正常
PASS  权限页正常
PASS  对账页正常
PASS  权限页提示开关未启用
PASS  权限页有开启按钮
```
