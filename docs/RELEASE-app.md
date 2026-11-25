# 记忆代理 App 发版手册

> **读者**：接下来负责给同事发版的**人**或**大模型**。照本文照做即可，不需要先读源码。
> **范围**：只讲桌面端 App（`app/` 目录）。控制台服务端的发版走 [`RELEASE.md`](RELEASE.md)，两者互不影响。

---

## 0. 先分清三个版本号（最容易混）

| 版本 | 存在哪 | 管什么 | 改它的后果 |
|---|---|---|---|
| **App 版本** | `app/package.json` 的 `version` | 安装包文件名、自动更新比对 | 不改 = 同事永远收不到更新 |
| 控制台版本 | 仓库根 `VERSION` | 服务端 `/api/health` 回显 | 见 [`RELEASE.md`](RELEASE.md) |
| schema 版本 | `scripts/schema.pg.sql` | 数据库表结构 | 见 [`DESIGN-pg-storage.md`](DESIGN-pg-storage.md) |

本文只说**第一行**。

---

## 1. 发版前检查（5 条，缺一条就先补）

1. **单测过**
   ```powershell
   cd app; node --test test/*.js
   ```
   期望：`pass` 数量等于 `tests`，`fail 0`。

2. **改动是否影响「写客户端配置」的逻辑？**
   如果改了 `app/src/clients/*.js`、`desired.js`、`gatewaykeys.js` 中任何一个
   —— **发版通知里必须写「升级后进身份页点一次『重新应用』」**。
   原因：App 自身更新不会自动改写同事机器上的 Claude Code / Codex / DSH / WorkBuddy 配置。

3. **是否改了控制台接口契约？**
   如果 App 依赖的控制台接口变了（`/api/agent/*`），控制台必须先发或同步发，
   否则旧控制台配新 App 会 404。

4. **更新源地址是否仍然有效**
   看 `app/electron-builder.yml` 的 `publish.url`。默认是
   `https://intra-t-ov-memory-console.exexm.com/ov-agent`。

5. **有没有别忘了改版本号**（见下一节）。

---

## 2. 改版本号

打开 `app/package.json`：

```json
{
  "version": "0.1.2"
}
```

规则：

- **只递增，不递减**。`electron-updater` 只比大小，传回旧版本不会触发任何更新。
- 修订号 +1 即可（`0.1.1` → `0.1.2`）；加了新功能用 `0.2.0`。
- 产物文件名会自动跟着变，不用手工改名。

---

## 3. 构建

```powershell
cd app
npm install          # 首次，或 package.json 变过
npm run build:win
```

内网拉不到 GitHub 时（脚本没带镜像的话手动加）：

```powershell
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
$env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
npm run build:win
```

### 构建产物的预期（`app/dist/`）

| 文件 | 作用 | 必须上传？ |
|---|---|---|
| `ov-memory-agent-<版本>-x64.exe` | 安装版，自动更新拉的就是它 | ✅ |
| `ov-memory-agent-<版本>-x64.exe.blockmap` | 差量下载用的分块索引 | ✅ **别漏** |
| `latest.yml` | 版本清单，App 靠它判断有没有新版 | ✅ |
| `ov-memory-agent-<版本>-portable.exe` | 免安装版 | ❌ 不参与自动更新 |

> **漏了 `.blockmap` 会退化成全量下载**——同事要等整个 116 MB，而不是几 MB 的差量。

### 构建完自检（30 秒）

```powershell
# ① 版本对得上
Get-Content dist\latest.yml | Select-Object -First 1        # 应为 version: 0.1.2

# ② 更新配置打进了包
Get-Content dist\win-unpacked\resources\app-update.yml      # 应有 provider/url

# ③ 更新器真的在包里（缺了会静默失效）
npx --yes @electron/asar list dist\win-unpacked\resources\app.asar | Select-String 'electron-updater'
```

第 ③ 条最容易翻车：`electron-updater` 必须放在 `package.json` 的 **`dependencies`**
（不是 `devDependencies`），否则不会被打进 asar，App 里 `require` 失败 → 自动更新静默不可用
（代码里是降级处理：不报错，只是永远检查不到更新）。

---

## 4. 上传到更新源

把**三个文件**放到 `publish.url` 指向的同一个目录下：

```
<更新源根目录>/ov-agent/
├── latest.yml
├── ov-memory-agent-0.1.2-x64.exe
└── ov-memory-agent-0.1.2-x64.exe.blockmap
```

要点：

- **三件必须同目录、同一次上传完成**。先传 exe 再传 latest.yml，中间那一刻已经装了旧版的同事
  可能拉到新清单但下不动包。
- 目录必须**匿名可读**（不需要鉴权），`latest.yml` 和 exe 走同一份 HTTP。
- 旧版本文件可以留着（回滚时手动装用得上），也可以删——`latest.yml` 只指向当前版本。

上传方式取决于你们的静态目录是什么，常见两种：

```powershell
# A. Nginx / 任意 HTTP 静态目录（有写权限的共享路径）
Copy-Item dist\latest.yml, dist\ov-memory-agent-0.1.2-x64.exe, `
          dist\ov-memory-agent-0.1.2-x64.exe.blockmap  <目标目录>\ov-agent\

# B. 服务器（scp）
scp dist/latest.yml dist/ov-memory-agent-0.1.2-x64.exe `
    dist/ov-memory-agent-0.1.2-x64.exe.blockmap user@host:/srv/ov-agent/
```

---

## 5. 验证（必做，4 步）

**① 清单可达且版本正确**

```powershell
(Invoke-WebRequest "https://intra-t-ov-memory-console.exexm.com/ov-agent/latest.yml").Content
```
第一行应是 `version: 0.1.2`。

**② 包能下载且大小一致**

```powershell
$h = Invoke-WebRequest "https://.../ov-agent/ov-memory-agent-0.1.2-x64.exe" -Method Head
$h.Headers['Content-Length']       # 与本地 Get-Item dist\*.exe 的 Length 比对
```

**③ 旧版 App 能发现更新**

在一台装着旧版的机器上：托盘右键 →「检查更新」→ 应弹出「正在下载」或「已是最新版本」。
若提示「已是最新版本」，先查 §7 第 1 条。

**④ 升级完成后确认**

- 界面版本号变成新版本
- 进「身份」页 →「重新应用」可点、提示「已按当前期望态重写 N 个客户端」

---

## 6. 发版通知模板（发给同事）

改动**不影响**客户端配置时：

```
记忆代理已更新到 v0.1.2。
下次打开 App 会自动提示升级，点「立即重启」即可；不用重装、配置和钥匙都在。
```

改动**影响**客户端配置时（多了这一句）：

```
记忆代理已更新到 v0.1.2。
升级后请进「身份」页点一次「重新应用」，让 Claude Code / Codex / DSH 的配置跟上新版本。
```

---

## 7. 常见错误对照表

| 现象 | 最可能的原因 | 怎么查 / 怎么修 |
|---|---|---|
| 同事点「检查更新」提示「已是最新版本」 | `latest.yml` 里的版本没变（忘了改 `package.json` 或上传了旧文件） | 直接抓 `latest.yml` 看第一行 |
| 提示发现新版本但下载失败 | 少了 `.blockmap`，或 exe 与 latest.yml 不是同一次上传 | 三个文件时间戳应一致 |
| 更新后版本号没变 | 装的是免安装版（portable 不支持自动更新） | 让同事换安装版 |
| 更新后客户端配置还是旧的 | 没点「重新应用」 | 见 §1 第 2 条、§6 模板 |
| App 起不来 / 托盘没图标 | asar 里缺 `electron-updater`（放错到 devDependencies） | §3 自检第 ③ 条 |
| 弹「未知发布者」 | 未做代码签名 | 接受提示，或申请内网签名证书 |
| 本地 `npm start` 起不来，报 `requestSingleInstanceLock` | 父进程带了 `ELECTRON_RUN_AS_NODE=1` | `Remove-Item Env:\ELECTRON_RUN_AS_NODE` 后重跑（只影响本地调试，不影响安装版） |

---

## 8. 回滚

**不能靠「把旧版本传回更新源」**——`electron-updater` 只比版本号大小，旧版本号更小，不会触发更新。

正确做法二选一：

1. **发一个更高版本号**（如 `0.1.3`）但代码回到旧逻辑 —— 全体自动降级到该逻辑。
2. **让同事手动装旧的安装包**（旧的 exe 要留着，见 §4）。

---

## 9. 别踩的坑（2026-11-25 实测）

| 坑 | 后果 | 规避 |
|---|---|---|
| `electron-updater` 放 `devDependencies` | 不进 asar，自动更新静默失效 | 必须在 `dependencies` |
| 只传 exe 不传 `.blockmap` | 全量下载，慢几十倍 | 三件一起传 |
| 版本号没变 | 永远收不到更新 | 每次发版第一件事就是改它 |
| 以为 portable 也能自动更新 | 免安装版永远停在旧版 | 统一发安装版 |
| 更新完不点「重新应用」 | 客户端配置停在旧逻辑 | 通知里带上这句话 |
| 更新源需要鉴权 | App 拉不到 `latest.yml`，静默无更新 | 目录匿名可读 |

---

## 10. 速查卡

```powershell
# 版本
Get-Content app\package.json | Select-String '"version"'

# 构建（内网镜像 + 清掉会干扰打包的环境变量）
cd app
Remove-Item Env:\ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
$env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
npm run build:win

# 三件产物
Get-ChildItem dist\latest.yml, dist\*.exe, dist\*.blockmap | Select-Object Name, Length

# 上传源地址
Get-Content app\electron-builder.yml | Select-String -Pattern 'url:' -Context 1,0
```

---

## 附：本文涉及的文件

| 文件 | 作用 |
|---|---|
| `app/package.json` | App 版本号、依赖（`electron-updater` 必须在 `dependencies`） |
| `app/electron-builder.yml` | 打包配置、更新源地址（`publish.url`）、两种分发包 |
| `app/src/main.js` | 自动更新逻辑（`startUpdater` / `checkForUpdates`）、托盘「检查更新」 |
| `app/src/renderer/shell.js` | 身份页「重新应用」按钮（`reapplyClients`） |
| `app/README.md` | 面向使用者的打包与更新说明 |
