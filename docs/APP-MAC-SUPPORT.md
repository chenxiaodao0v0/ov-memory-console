# App Mac 支持方案与实施记录

> 目标：让团队里有 Mac 的同事也能装「记忆代理 App」，享受与 Windows 一致的能力
> （开关接管客户端、切记忆归属、技能管理、悬浮球）。
> 状态：**进行中**；负责人：本仓库维护者；最后更新：2026-12-02。

---

## 1. 硬约束

- `.dmg` / `.app` 只能在 **macOS** 上构建（`electron-builder --mac` 不支持 Windows 交叉编译）。
- 本机（Windows）负责：改代码 + 单元测试 + 提交；Mac 同事负责：打包 + 真机验证。
- Electron 版本 `^45.4.1`，electron-builder `^26.18.0`。

---

## 2. 改动清单

### 2.1 构建配置

| 文件 | 改动 | 状态 |
|---|---|---|
| `app/electron-builder.yml` | 加 `mac` target（dmg + zip，x64 + arm64）+ `.icns` 图标 | ✅ 已完成 |
| `app/package.json` | 加 `build:mac` / `build:mac:dmg` 脚本 | ✅ 已完成 |
| `app/assets/icon.icns` | Mac 图标（从 `icon-512.png` 转换） | 待做（Mac 侧） |

### 2.2 客户端路径适配

| 客户端 | 当前路径 | Mac 适配 | 状态 |
|---|---|---|---|
| Claude Code | `~/.claude/settings.json` | 无需改，天然跨平台 | ✅ |
| Codex | `~/.codex/config.toml` | 无需改 | ✅ |
| DSH | `~/.dsh`（`DSH_HOME` 可覆盖） | 无需改 | ✅ |
| WorkBuddy | `~/.workbuddy/mcp.json` | ✅ 改为候选探测（.workbuddy/.codebuddy/Library），并修 Mac 安装检测 |
| Trae CN | 原写死 `%APPDATA%...` | ✅ 改为**候选路径探测**：按平台优先 + 跨版本兼容（Library/AppData/.trae-cn/.trae），命中实际存在的 mcp.json；都没有才回落平台默认 |

### 2.3 TeamAI 一键安装

- 当前：`installState.supported = process.platform === "win32"`，Mac 显示「仅支持 Windows」。
- 方案：`installSteps()` / `runInstall()` / `buildInstallScript()` 增加 bash 分支：

```bash
#!/bin/bash
export GITLAB_URL=https://git.exexm.com
npm install -g teamai-cli@latest
teamai init https://git.exexm.com/org-develop/team-ai \
  --provider git --scope user --agent claude --agent codex --agent dsh --agent workbuddy --agent trae-cn
teamai pull
```

- 状态：✅ 已完成（`installState.supported` 放开 darwin；`buildInstallScript()` 生成 bash 版；`runInstall()` 用 `/bin/bash` 跑）。

### 2.4 其它

- [ ] 悬浮球在 macOS 上的窗口行为（`BrowserWindow` 的 `alwaysOnTop`、`setIgnoreMouseEvents`）需真机验证。
- [ ] 托盘图标格式（macOS 菜单栏对模板图标有特殊要求）。
- [ ] 应用签名/公证：内网分发可先跳过（用户需右键打开），后续再补。

---

## 3. 验证计划

### Windows 侧（本机）
- [ ] 单元测试覆盖：`trae.js` 路径函数按平台返回、`teamai.js` Mac 脚本生成正确。
- [ ] 全套测试通过。

### Mac 侧（Mac 同事）
```bash
cd ov-memory-console/app
npm install
# 图标转换（如需要）
npm run build:mac
```
- [ ] 装包后能绑定身份。
- [ ] Claude Code / Codex / DSH 开关能正常写入配置。
- [ ] Trae CN 开关能写入 `mcp.json`。
- [ ] 切记忆归属正常。
- [ ] TeamAI 一键安装能跑通（如做了 2.3）。
- [ ] 悬浮球行为正常。

---

## 4. 已知风险

1. **TeamAI 在 Mac 上的行为未经实测**：`teamai init` 的 `--agent` 名称、`toolPaths` 路径在 macOS 上可能不同（比如 `~/Library/Application Support/` 下的路径）。
2. **Trae CN Mac 配置路径待确认**：`~/Library/Application Support/Trae CN/User/mcp.json` 是按 Electron 应用常见约定推断，需 Mac 同事实测。
3. **macOS 权限**：App 写 `~/.claude`、`~/.codex` 等目录通常无需授权；写 `~/Library/Application Support/` 也无需。悬浮球需要「辅助功能」权限才可能正常（真机验证）。
4. **签名/公证**：未签名 App 在 macOS 上会触发 Gatekeeper 拦截，初期需告知同事「右键 → 打开」，或后续配开发者签名。

---

## 5. 实施记录

| 时间 | 动作 | 结果 |
|---|---|---|
| 2026-12-02 | 调研现状、写本方案 | 方案确认 |\n| 2026-12-02 | 实现 Trae/WorkBuddy 路径分支、TeamAI bash 脚本、mac 构建配置、5 条 Mac 测试 | Windows 侧全部完成，82 测试全过 |\n| 2026-12-02 | 按反馈把 Trae/WorkBuddy 从写死路径改为**候选路径探测**（实际存在优先，环境变量最高） | 5 条测试全过，本机探测命中真实 mcp.json |

---

## 6. GitHub Actions 自动构建（推荐长期方案）

Windows 上无法构建 Mac 包（electron-builder 在 Windows 把 `mac` 配置强制视为 null，
实测 `--mac --dir` 都被拒绝）。GitHub Actions 的 `macos-latest` runner 是免费/低成本的解决方式。

### 前提

代码需要在 GitHub 上（当前仓库只有 `git.exexm.com` 的 remote）。两种做法：
1. 把仓库镜像/同步到 GitHub（私有仓库每月 2000 分钟免费额度，够用）
2. 或在 GitLab CI 上申请 macOS runner（如果平台支持）

### Workflow

已提供 `.github/workflows/build-mac.yml`：
- 触发：手动 `workflow_dispatch` 或打 `v*` tag
- runner：`macos-latest`
- 步骤：checkout → setup-node(20) → `sips`+`iconutil` 从 `icon-512.png` 生成 `icon.icns` → `npm ci` → `npm run build:mac` → 上传 dmg/zip 为 artifact
- 产物在 Actions 页下载，保留 30 天

### 使用

```
打 tag: git tag v0.2.8 && git push origin v0.2.8
或 Actions 页手动点 Run workflow
→ 约 10 分钟后下载 ov-memory-agent-macos artifact
```