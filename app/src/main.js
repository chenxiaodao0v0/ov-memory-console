/* 记忆代理桌面端 —— 主进程（Electron 的"后台"这一半）
 *
 * 职责：
 *   - 托盘图标（关掉窗口也常驻）
 *   - 一个设置/状态窗口
 *   - 配置持久化（控制台地址、下发令牌）
 *   - 替界面去访问控制台（绕开浏览器跨域限制）
 *
 * 明确不做的事：
 *   - 不写任何 AI 客户端的配置文件（那是下一步 P3 的活）
 *   - 不开任何本地端口（只用进程内 IPC，减少攻击面）
 *   - 不代理 AI 请求（请求直连 OpenViking 网关，我们不站在链路上）
 */

const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, shell } = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
const { createStore, maskKey } = require("./store");
const claudeCode = require("./clients/claude-code");
const https = require("node:https");

const POLL_MS = 30 * 1000;
const REQUEST_TIMEOUT_MS = 15000;

let store = null;
let tray = null;
let win = null;
let pollTimer = null;
let lastState = { connected: false, text: "未配置", version: 0, detail: "" };

/* ---------- 配置持久化 ---------- */

function configPath() {
    return path.join(app.getPath("userData"), "config.json");
}

function readConfig() {
    try {
        const raw = fs.readFileSync(configPath(), "utf8");
        const parsed = JSON.parse(raw);
        return {
            consoleUrl: String(parsed.consoleUrl || ""),
            applyToken: String(parsed.applyToken || ""),
        };
    } catch (error) {
        return { consoleUrl: "", applyToken: "" };
    }
}

function writeConfig(payload) {
    const next = {
        consoleUrl: String(payload.consoleUrl || "").trim().replace(/\/+$/, ""),
        applyToken: String(payload.applyToken || "").trim(),
    };
    fs.mkdirSync(path.dirname(configPath()), { recursive: true });
    fs.writeFileSync(configPath(), JSON.stringify(next, null, 2), { encoding: "utf8", mode: 0o600 });
    return next;
}

/* ---------- 访问控制台 ---------- */

function requestJson(baseUrl, apiPath) {
    return new Promise((resolve) => {
        let url;
        try {
            url = new URL(apiPath, baseUrl.endsWith("/") ? baseUrl : baseUrl + "/");
        } catch (error) {
            resolve({ ok: false, status: 0, error: `控制台地址不合法：${baseUrl}` });
            return;
        }
        const client = url.protocol === "https:" ? https : http;
        const request = client.request(
            { method: "GET", hostname: url.hostname, port: url.port, path: url.pathname + url.search,
              timeout: REQUEST_TIMEOUT_MS, headers: { Accept: "application/json" } },
            (response) => {
                let body = "";
                response.setEncoding("utf8");
                response.on("data", (chunk) => { body += chunk; });
                response.on("end", () => {
                    let parsed = null;
                    try { parsed = JSON.parse(body); } catch (error) { parsed = null; }
                    resolve({ ok: response.statusCode === 200, status: response.statusCode,
                              body: parsed, raw: parsed ? "" : body.slice(0, 300) });
                });
            });
        request.on("timeout", () => { request.destroy(new Error("请求超时")); });
        request.on("error", (error) => {
            resolve({ ok: false, status: 0, error: `${error.code || error.message}` });
        });
        request.end();
    });
}

/* ---------- 托盘与窗口 ---------- */

function iconPath(name) {
    return path.join(__dirname, "..", "assets", name);
}

function trayImage(connected) {
    const file = connected ? "icon.png" : "icon-idle.png";
    const image = nativeImage.createFromPath(iconPath(file));
    return image.isEmpty() ? nativeImage.createEmpty() : image;
}

function applyState(next) {
    lastState = { ...lastState, ...next };
    if (tray) {
        tray.setImage(trayImage(Boolean(lastState.connected)));
        tray.setToolTip(`记忆代理 · ${lastState.text}`);
    }
    if (win && !win.isDestroyed()) {
        win.webContents.send("ov:state", lastState);
    }
}

function showWindow() {
    if (!win || win.isDestroyed()) {
        createWindow();
        return;
    }
    win.show();
    win.focus();
}

function createWindow() {
    win = new BrowserWindow({
        width: 460,
        height: 620,
        show: false,
        resizable: true,
        title: "记忆代理",
        icon: iconPath("icon.png"),
        webPreferences: {
            preload: path.join(__dirname, "preload.js"),
            contextIsolation: true,
            nodeIntegration: false,
            sandbox: true,
        },
    });
    win.setMenuBarVisibility(false);
    win.loadFile(path.join(__dirname, "renderer", "index.html"));
    win.once("ready-to-show", () => win.show());
    // 关窗口 = 收进托盘，不退出
    win.on("close", (event) => {
        if (!app.isQuitting) {
            event.preventDefault();
            win.hide();
        }
    });
    win.webContents.setWindowOpenHandler(({ url }) => {
        shell.openExternal(url);
        return { action: "deny" };
    });
}

function createTray() {
    tray = new Tray(trayImage(false));
    tray.setToolTip("记忆代理 · 未配置");
    const menu = Menu.buildFromTemplate([
        { label: "打开面板", click: () => showWindow() },
        { label: "立即检查配置", click: () => { poll(); showWindow(); } },
        { type: "separator" },
        { label: "退出", click: () => { app.isQuitting = true; app.quit(); } },
    ]);
    tray.setContextMenu(menu);
    tray.on("click", () => showWindow());
}

/* ---------- 轮询：只问"配置该变了没" ---------- */

async function poll() {
    const config = readConfig();
    if (!config.consoleUrl || !config.applyToken) {
        applyState({ connected: false, text: "未配置", version: 0, detail: "" });
        return;
    }
    const result = await requestJson(config.consoleUrl, `api/agent/bundle?token=${encodeURIComponent(config.applyToken)}`);
    if (!result.ok) {
        const reason = result.status === 401 ? "令牌无效或已重签"
            : result.error ? `连不上：${result.error}` : `HTTP ${result.status}`;
        applyState({ connected: false, text: "连接异常", detail: reason });
        return;
    }
    const bundle = result.body || {};
    applyState({
        connected: true,
        text: `已连接 · v${bundle.config_version ?? "?"}`,
        version: bundle.config_version ?? 0,
        detail: "",
        bundle,
        clients: inspectClients(bundle),
    });
}

/* ---------- 期望态 -> 本机目标配置 ---------- */

/** 把控制台下发的期望状态，翻译成 Claude Code 需要的三个值。
 *  身份钥匙：团队归属时控制台会给；个人归属时控制台没有，用本机存的那把。 */
function buildDesired(bundle) {
    if (!bundle || !bundle.gateway_url) return null;
    const creds = store.readCredentials();
    const authToken = String(bundle.identity_key || "") || creds.personalGatewayKey;
    // 模型映射由控制台下发（团队策略），App 不自己发明模型名
    const mapping = (bundle.client_models || {})["claude-code"] || {};
    const models = {};
    for (const slot of ["default", "sonnet", "opus", "haiku"]) {
        const value = String(mapping[slot] || "").trim();
        if (value) models[slot] = value;
    }
    return {
        baseUrl: String(bundle.gateway_url),
        authToken,
        upstreamKey: creds.vendorKey,
        models,
        missing: [
            authToken ? "" : "个人身份钥匙 ovgw_（控制台不持有，需要你本机填一次）",
            creds.vendorKey ? "" : "厂商钥匙 sk-",
        ].filter(Boolean),
    };
}

/** 只看不改：本机各客户端现在是什么状态。 */
function inspectClients(bundle) {
    const desired = buildDesired(bundle);
    const rows = [];
    if (!desired) {
        rows.push({ id: "claude-code", name: "Claude Code", state: "unconfigured",
                    detail: "还没连上控制台" });
        return rows;
    }
    try {
        if (!claudeCode.detectInstalled()) {
            rows.push({ id: "claude-code", name: "Claude Code", state: "unconfigured",
                        detail: "这台电脑上没找到 Claude Code 的配置目录" });
            return rows;
        }
        const info = claudeCode.inspect(desired);
        if (!info.ok) {
            rows.push({ id: "claude-code", name: "Claude Code", state: "error", detail: info.error });
        } else if (desired.missing.length) {
            rows.push({ id: "claude-code", name: "Claude Code", state: "unconfigured",
                        detail: "缺：" + desired.missing.join("、") });
        } else if (info.matches) {
            rows.push({ id: "claude-code", name: "Claude Code", state: "configured",
                        detail: "已按控制台配置", file: info.file });
        } else {
            rows.push({ id: "claude-code", name: "Claude Code", state: "drift",
                        detail: `有 ${info.changes.length} 处需要更新`, file: info.file,
                        changes: info.changes });
        }
    } catch (error) {
        rows.push({ id: "claude-code", name: "Claude Code", state: "error", detail: error.message });
    }
    return rows;
}

/* ---------- 启动 ---------- */

if (!app.requestSingleInstanceLock()) {
    app.quit();
} else {
    app.on("second-instance", () => showWindow());

    app.whenReady().then(() => {
        store = createStore(app.getPath("userData"));

        ipcMain.handle("ov:config:get", () => readConfig());
        ipcMain.handle("ov:config:save", (_event, payload) => store.writeConfig(payload || {}));
        ipcMain.handle("ov:app:info", () => ({
            version: app.getVersion(),
            configPath: configPath(),
            platform: process.platform,
        }));
        ipcMain.handle("ov:state:get", () => lastState);
        ipcMain.handle("ov:check", async () => { await poll(); return lastState; });
        // ---- 本机凭据：只回掩码，明文不进界面 ----
        ipcMain.handle("ov:cred:get", () => {
            const creds = store.readCredentials();
            return {
                personalGatewayKey: maskKey(creds.personalGatewayKey),
                vendorKey: maskKey(creds.vendorKey),
                hasPersonalGatewayKey: Boolean(creds.personalGatewayKey),
                hasVendorKey: Boolean(creds.vendorKey),
                path: store.credPath,
            };
        });
        ipcMain.handle("ov:cred:set", async (_event, payload) => {
            const result = store.writeCredentials(payload || {});
            await poll();
            return result;
        });

        // ---- Claude Code：预览 / 应用 / 还原 ----
        ipcMain.handle("ov:claude:preview", () => {
            const desired = buildDesired(lastState.bundle);
            if (!desired) return { ok: false, error: "还没连上控制台" };
            if (desired.missing.length) return { ok: false, error: "缺：" + desired.missing.join("、") };
            try {
                return { ok: true, info: claudeCode.inspect(desired) };
            } catch (error) {
                return { ok: false, error: error.message };
            }
        });
        ipcMain.handle("ov:claude:apply", async () => {
            const desired = buildDesired(lastState.bundle);
            if (!desired) return { ok: false, error: "还没连上控制台" };
            if (desired.missing.length) return { ok: false, error: "缺：" + desired.missing.join("、") };
            try {
                const result = claudeCode.apply(desired, app.getPath("userData"));
                await poll();
                return { ok: true, result };
            } catch (error) {
                return { ok: false, error: error.message };
            }
        });
        ipcMain.handle("ov:claude:rollback", async () => {
            try {
                const result = claudeCode.rollback(app.getPath("userData"));
                await poll();
                return { ok: true, result };
            } catch (error) {
                return { ok: false, error: error.message };
            }
        });
        ipcMain.handle("ov:claude:backups", () => claudeCode.listBackups(app.getPath("userData")));

        createTray();
        createWindow();
        poll();
        pollTimer = setInterval(poll, POLL_MS);
    });

    app.on("window-all-closed", () => {
        // 有托盘常驻，不因为窗口关了就退出
    });

    app.on("before-quit", () => {
        app.isQuitting = true;
        if (pollTimer) clearInterval(pollTimer);
    });
}
