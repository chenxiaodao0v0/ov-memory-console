# 记忆代理桌面端（骨架）

> 状态：**已可写入**。能接管 Claude Code / Codex / DSH / WorkBuddy 四个客户端的配置，支持回滚与撤销。
> 上层说明见 [`../docs/DESIGN-memory-agent.md`](../docs/DESIGN-memory-agent.md)

## 它是什么

一个装在同事电脑上的托盘小应用。它做两件事：

1. 向控制台问「我该配成什么样」（网关地址、记忆归属、可用模型、要配哪些客户端）；
2. （下一步）照着这个结果去改本机 AI 客户端的配置文件。

## 它不是什么

- **不是请求中转站**。AI 请求直连 OpenViking 网关，不经过它。所以它崩了、没开、被退出，AI 照常能用，只是配置不会自动更新。
- **不开本地端口**。只用进程内 IPC，局域网里别的程序访问不到它。
- **不存厂商钥匙**（下一步也只在**本机**存，绝不上传控制台）。

## 三层结构

```
src/main.js            主进程：托盘、窗口、配置持久化、代界面访问控制台
src/preload.js         安全桥：只暴露 6 个方法，界面拿不到 Node
src/renderer/          界面：index.html + shell.js + shell.css
assets/                托盘图标（已连接=品牌蓝，未连接=灰）
```

## 怎么跑

```powershell
cd app
npm install            # 首次；国内网络若下载失败，见下方
npm start
```

国内网络装 Electron 二进制失败时：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
npm install
```

### 一个必踩的坑：`ELECTRON_RUN_AS_NODE`

如果这个进程的父环境设了 `ELECTRON_RUN_AS_NODE=1`（DSH 这类 Electron 应用会给子进程设），
Electron 会被当成普通 Node 跑，于是 `require("electron").app` 是 `undefined`，启动即崩：

```
TypeError: Cannot read properties of undefined (reading 'requestSingleInstanceLock')
```

启动前清掉它：

```powershell
Remove-Item Env:\ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
npm start
```

## 当前实现范围（P1）

| 能力 | 状态 |
| --- | --- |
| 托盘图标常驻、点开面板 | ✅ |
| 关窗口不退出（收进托盘） | ✅ |
| 填控制台地址 + 下发令牌，保存到本机（0600） | ✅ |
| 每 30 秒问一次控制台，显示连接状态 | ✅ |
| 展示控制台下发的：网关地址、记忆归属、配置版本、可用模型 | ✅ |
| 展示待接管的客户端清单（只读） | ✅ |
| 读本机客户端配置、判断当前状态 | ✅ |
| 写客户端配置（备份 / 只改关键字段 / 回滚） | ✅ |
| 切记忆归属、漂移提示 | ✅（开机自启未做） |
| 打包成 Windows 安装包 | ✅ 见下方「打包给同事」 |

## 打包给同事

```powershell
cd app
npm install
npm run build:win
```

产物在 `app/dist/`（只发这两个 exe，别发 `node_modules` / `dist/win-unpacked`）：

| 文件 | 用途 |
| --- | --- |
| `ov-memory-agent-<版本>-x64.exe` | **安装版**：向导式，可选安装目录、建桌面/开始菜单快捷方式；装到当前用户，不需要管理员 |
| `ov-memory-agent-<版本>-portable.exe` | **免安装版**：双击即用，拷 U 盘也能跑 |

内网拉不到 GitHub 时（脚本已默认走 npmmirror，手动跑的话自己带上）：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
$env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
npm run build:win
```

发版前改一下 `package.json` 里的 `version`，产物文件名会跟着变。

### 同事那边怎么用

1. 装（或直接双击 portable 版），首次启动默认**已经指向公司控制台** `https://intra-t-ov-memory-console.exexm.com` 和公司网关 —— 不用填地址。
2. 在面板里贴自己的网关 key（`ovgw_...`）绑定身份即可。
3. 升级直接覆盖安装：卸载时**不删配置**（`deleteAppDataOnUninstall: false`），身份和偏好都保留。

> 未做代码签名，首次运行会弹 SmartScreen「未知发布者」→「更多信息」→「仍要运行」。要消掉得买签名证书，内部分发可以先这样。

本地联调指回本机控制台：`$env:OV_AGENT_CONSOLE_URL = "http://127.0.0.1:8765"`。

---

## 发版与更新

> 完整发版操作清单（版本号、构建、上传、验证、回滚、常见错误）见
> [`../docs/RELEASE-app.md`](../docs/RELEASE-app.md)。本节只讲原理与要点。

### 一、自动更新怎么工作

走 `electron-builder` 的 **generic provider**：把一个静态目录当成更新源。App 启动 15 秒后
拉该目录下的 `latest.yml`，版本号比当前新就在后台下载，下完弹「立即重启 / 稍后」。
托盘菜单里也有「检查更新」，随时可手动触发。

更新源地址写在 `electron-builder.yml` 的 `publish.url`，构建时会打进包里的
`resources/app-update.yml`：

```yaml
publish:
  provider: generic
  url: https://intra-t-ov-memory-console.exexm.com/ov-agent
```

> 换地址时改这一行重新构建；联调不想重建时可用 `$env:OV_AGENT_UPDATE_URL` 临时覆盖。

### 二、一次发版的完整步骤

```powershell
cd app
# 1. 改版本号（必须递增，否则不会被识别成新版本）
#    package.json → "version": "0.1.2"

# 2. 构建
npm run build:win

# 3. 把这三样上传到更新目录（同一个目录下）
#    dist/latest.yml
#    dist/ov-memory-agent-0.1.2-x64.exe
#    dist/ov-memory-agent-0.1.2-x64.exe.blockmap
```

**只上传 `latest.yml` + exe 不够**——缺 `.blockmap` 会退化成全量下载，同事要等整个 116MB。

上传完成后，已装旧版的同事下次启动（或点托盘「检查更新」）就会收到提示。

### 三、两种分发包的差别

| | 安装版 `-x64.exe` | 免安装版 `-portable.exe` |
| --- | --- | --- |
| 自动更新 | ✅ 支持 | ❌ **不支持**（`electron-updater` 只认 NSIS 安装版） |
| 共享同一份配置 | 是（都在 `%APPDATA%`） | 是 |
| 适用 | 长期使用、希望自动升级 | 临时试用、拷 U 盘 |

想让同事都能自动更新，就统一发**安装版**；发免安装版等于放弃自动更新。

### 四、更新后要按一下「重新应用」

App 自身更新（改了写配置的逻辑）**不会**自动重写同事机器上的 Claude Code / Codex / DSH /
WorkBuddy 配置——唯一的自动入口是「切换记忆归属」，而只有个人身份时切到个人会被跳过（代码里
`identity === bundle.identity` 直接 return）。

所以身份页加了「客户端配置 → 重新应用」按钮：把已开启的客户端按当前期望态重写一遍，
结果会显示“已更新 N 个”或具体失败原因。

**发版时记得在通知里带上这一句**：升级后进「身份」页点一次「重新应用」。

### 五、已知限制

- **免签名**：自动更新能跑，但新版本 exe 首次启动仍可能触发 SmartScreen。企业内部分发建议
  申请一张内网代码签名证书，或在通知里说明「点更多信息 → 仍要运行」。
- **版本号单调递增**：`electron-updater` 只比版本号大小，回退版本不会触发更新。
- **更新源必须可匿名读**：`latest.yml` 与 exe 走同一份 HTTP 静态目录，不需要鉴权。

## 安全约定

- 渲染进程：`contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`，并带 CSP（只允许本地脚本与样式）。
- 配置文件写到 Electron 的 `userData` 目录，权限 0600。
- 界面无法发起任意网络请求，只能通过主进程那几个固定方法。
