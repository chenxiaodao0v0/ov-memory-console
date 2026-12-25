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

const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, shell,
        net } = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const { createStore, maskKey } = require("./store");
const gatewaykeys = require("./gatewaykeys");
const transcript = require("./transcript");
const ovkey = require("./ovkey");
const desired = require("./desired");
const { createFloatball, registerBallIpc } = require("./floatball");
const { createJobTracker } = require("./agentjobs");
const dshSessions = require("./dshsessions");
const codexSessions = require("./codexsessions");
const claudeSessions = require("./claudesessions");
const { scanCatalog } = require("./sessioncatalog");
const { Worker } = require("node:worker_threads");
const claudeCode = require("./clients/claude-code");
const codexClient = require("./clients/codex");

// 已支持的客户端。加 DSH 时这里加一行就行，其余逻辑通用。
const dshClient = require("./clients/dsh");

const workbuddyClient = require("./clients/workbuddy");
const traeClient = require("./clients/trae");

const CLIENTS = [claudeCode, codexClient, dshClient, workbuddyClient, traeClient];


function clientModule(id) {
    return CLIENTS.find((item) => item.id === id) || null;
}

/* 内置控制台地址：默认指向公司环境，本地联调用 OV_AGENT_CONSOLE_URL 覆盖。
 * 控制台已并入 OV 域名的 /admin 子路径（网关转发，API 仍在控制台根路径），
 * 所以这里带 /admin；所有 API 都是 ${base}/api/... 拼出来的，自动跟着走。 */
const DEFAULT_CONSOLE_URL = "https://intra-dev-openviking-memory.exexm.com/admin";
// 本地联调：设了 OV_AGENT_CONSOLE_URL 就强制用它（优先级高于配置文件），
// 不写回 config，避免把临时地址固化进 userData。
const ENV_CONSOLE_URL = (process.env.OV_AGENT_CONSOLE_URL || "").replace(/\/+$/, "") || "";
const BUILTIN_CONSOLE_URL = (ENV_CONSOLE_URL || DEFAULT_CONSOLE_URL).replace(/\/+$/, "");

/* 历史版本把默认地址写进了 userData/config.json 并长期保留。
 * 环境迁移后这些机器升级上来仍会去连旧地址，界面只显示"连接异常"，
 * 看不出是地址过期。启动时命中这张表就迁移，并清掉属于旧控制台的令牌。 */
const LEGACY_CONSOLE_URLS = new Set([
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://192.168.10.4:8765",
    "http://192.168.10.4:8766",
    "https://intra-t-ov-memory-console.exexm.com",
    // OV 域名下的旧控制台入口（还没有 /admin 前缀时）
    "https://intra-dev-openviking-memory.exexm.com",
]);

/* 两种导航布局各自的最小窗口尺寸。
 * 侧边栏要占 212px，再给内容留够宽度，否则供应商行会被挤扁。 */
const MIN_WINDOW = {
    topbar: { width: 420, height: 520 },
    sidebar: { width: 880, height: 560 },
};

const POLL_MS = 30 * 1000;
const REQUEST_TIMEOUT_MS = 15000;

let store = null;
let tray = null;
let win = null;
let pollTimer = null;
let ovKeyTried = false;
let lastState = { connected: false, text: "未配置", version: 0, detail: "" };

/* ---------- 配置持久化 ---------- */

function configPath() {
    return path.join(app.getPath("userData"), "config.json");
}

/** 配置读写统一走 store（只有一份实现，悬浮球的偏好也在这里）。 */
function readConfig() {
    const config = store.readConfig();
    // 本地联调时 env 优先，且不写回磁盘；否则用配置里的地址，空则回退默认
    config.consoleUrl = ENV_CONSOLE_URL || config.consoleUrl || DEFAULT_CONSOLE_URL;
    return config;
}

/**
 * 把指向旧控制台的配置迁到内置地址。
 *
 * 只在启动时跑一次。令牌是旧控制台签的，留着只会让新地址报 401，所以一并清掉，
 * 让用户重新绑定——比"连上了但认不出身份"更容易理解。
 */
function migrateLegacyConsoleUrl() {
    // env 显式指定地址（本地联调）时不迁移：那是用户主动选的，不是遗留旧地址
    if (ENV_CONSOLE_URL) return false;
    const config = store.readConfig();
    const url = String(config.consoleUrl || "").replace(/\/+$/, "");
    if (!LEGACY_CONSOLE_URLS.has(url)) return false;
    store.writeConfig({ consoleUrl: BUILTIN_CONSOLE_URL, applyToken: "", userId: "" });
    return true;
}

function writeConfig(payload) {
    return store.writeConfig(payload || {});
}

/* ---------- 访问控制台 ---------- */

/**
 * 把请求结果翻成可排障的错误文案。
 *
 * HTTP 0 = 连 HTTP 响应都没拿到（DNS / 连接被拒 / 证书 / 超时），
 * 只显示「HTTP 0」等于没说，所以这里必须带上真实 error 码和请求地址。
 */
function requestFailureText(result, base, what) {
  const detail = (result.body && result.body.error) || result.error || `HTTP ${result.status}`;
  if (result.status === 0) {
    const hint = /CERT|SSL|TLS/i.test(String(detail))
      ? "证书校验失败（内网自签证书请把控制台地址换成 http 或配 NODE_EXTRA_CA_CERTS）"
      : /ENOTFOUND|EAI_AGAIN/i.test(String(detail))
        ? "域名解析失败（检查网络 / 控制台地址是否写错）"
        : /ECONNREFUSED/i.test(String(detail))
          ? "连接被拒绝（控制台没起，或端口不对）"
          : /ETIMEDOUT|timeout/i.test(String(detail))
            ? "连接超时（网络不通或控制台无响应）"
            : "连不上控制台";
    return `${what}失败：${hint}｜${detail}｜地址 ${base}`;
  }
  return `${what}失败（HTTP ${result.status}）：${detail}`;
}

/**
 * 统一走 Electron 的 net（Chromium 网络栈）：认**系统证书库**与**系统代理**。
 *
 * 为什么不用 node:http(s)：它只认 Node 自带的 CA 列表，公司内网证书（或装着
 * TLS 拦截代理的机器）会直接 TLS 失败，表现就是 status 0 —— 连响应都拿不到，
 * 前端只能显示「读取失败（HTTP 0）」。Chromium 栈没这个问题。
 */
function netRequest(options) {
  const { method, url, headers, body, timeout } = options || {};
  return new Promise((resolve) => {
    let target;
    try {
      target = new URL(url);
    } catch (error) {
      resolve({ ok: false, status: 0, error: `地址不合法：${url}` });
      return;
    }
    let settled = false;
    let timer = null;
    const done = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      resolve(value);
    };
    let request;
    try {
      request = net.request({ method: method || "GET", url: target.toString(),
                              useSessionCookies: false, redirect: "follow" });
    } catch (error) {
      resolve({ ok: false, status: 0, error: error.message || String(error) });
      return;
    }
    request.on("response", (response) => {
      let text = "";
      response.on("data", (chunk) => { text += chunk.toString(); });
      response.on("end", () => {
        let parsed = null;
        try { parsed = JSON.parse(text); } catch (error) { parsed = null; }
        done({ ok: response.statusCode === 200, status: response.statusCode,
               body: parsed, raw: parsed ? "" : text.slice(0, 300),
               error: parsed && parsed.error ? parsed.error : "" });
      });
      response.on("error", (error) => {
        done({ ok: false, status: 0, error: error.message || "响应中断" });
      });
    });
    request.on("error", (error) => {
      done({ ok: false, status: 0, error: error.message || String(error) });
    });
    for (const [key, value] of Object.entries(headers || {})) {
      try { request.setHeader(key, value); } catch (error) { /* 非法头忽略 */ }
    }
    timer = setTimeout(() => {
      try { request.abort(); } catch (error) { /* 已结束 */ }
      done({ ok: false, status: 0, error: `ETIMEDOUT 请求超时（${timeout || REQUEST_TIMEOUT_MS}ms）` });
    }, Math.max(1000, Number(timeout) || REQUEST_TIMEOUT_MS));
    if (body) request.write(body);
    request.end();
  });
}

function requestJson(baseUrl, apiPath) {
  let url;
  try {
    url = new URL(apiPath, baseUrl.endsWith("/") ? baseUrl : baseUrl + "/");
  } catch (error) {
    return Promise.resolve({ ok: false, status: 0, error: `控制台地址不合法：${baseUrl}` });
  }
  return netRequest({ method: "GET", url: url.toString(),
                      headers: { Accept: "application/json" } });
}

/* ---------- 团队钥匙与校验 ---------- */

/** 从控制台把"本人所在团队的网关钥匙"拉到本机存起来（App 本地代管）。 */
async function syncTeamKeys() {
    const config = readConfig();
    if (!config.applyToken) return { ok: false, error: "还没绑定身份" };
    const base = (config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
    const result = await postJson(`${base}/api/agent/teamkeys`, { token: config.applyToken });
    if (!result.ok) {
        return { ok: false, error: (result.body && result.body.error) || result.error || "拉取团队钥匙失败" };
    }
    const teams = (result.body && result.body.teams) || [];
    const saved = store.writeTeamKeys(teams);
    return { ok: true, teamCount: saved.teamCount, teams };
}

/** 切换前校验：目标钥匙能不能连上、认不认我们要写的模型。 */
function checkModelsForIdentity(identity) {
    const config = readConfig();
    return gatewaykeys.checkIdentityModels({
        identity,
        keyFor: (name) => store.keyForIdentity(name),
        clients: lastState.clients || [],
        bundle: lastState.bundle,
        gatewayUrl: lastState.bundle && lastState.bundle.gateway_url,
        consoleUrl: config.consoleUrl || BUILTIN_CONSOLE_URL,
    });
}


/* ---------- 托盘与窗口 ---------- */

function iconPath(name) {
    return path.join(__dirname, "..", "assets", name);
}

function trayImage(connected) {
    if (process.platform === "darwin") {
        // macOS 菜单栏按图片**实际像素**显示：直接给 256px 的 icon.png 会占满一大块。
        // 用 16pt 专用小图（tray.png 16px + 同目录 tray@2x.png 32px，自动组成 1x/2x）。
        const image = nativeImage.createFromPath(iconPath(connected ? "tray.png" : "tray-idle.png"));
        return image.isEmpty() ? nativeImage.createEmpty() : image;
    }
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
    // 悬浮球与面板跟着状态走（不重启、不重建）
    if (ball) {
        syncFloatVisibility();
        ball.pushData();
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
        // 顶栏布局允许窄窗；切到侧边栏布局时会把最小宽度抬高（见 ov:window:layout）
        minWidth: MIN_WINDOW.topbar.width,
        minHeight: MIN_WINDOW.topbar.height,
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
        { label: "检查更新", click: () => { checkForUpdates({ manual: true }); } },
        { type: "separator" },
        { label: "退出", click: () => { app.isQuitting = true; app.quit(); } },
    ]);
    tray.setContextMenu(menu);
    tray.on("click", () => showWindow());
}

/* ---------- 自动更新 ----------
 *
 * 发布通道是内网静态目录（electron-builder 的 generic provider）：把 latest.yml 与
 * 安装包一起放到同一个 URL 下，App 启动时比对版本、后台下载、提示重启。
 *
 * 两个约束：
 *   1. 只有 NSIS 安装版能自动更新。portable 版（PORTABLE_EXECUTABLE_DIR 非空）跳过，
 *      否则会在临时解包目录里尝试替换自己。
 *   2. 版本号必须递增（package.json 的 version），否则不会被识别成新版本。
 *
 * 内网地址在构建时写进 app-update.yml；运行时可用 OV_AGENT_UPDATE_URL 覆盖，方便联调。
 */
let updater = null;
let updateState = { status: "idle", text: "" };

function isPortable() {
    return Boolean(process.env.PORTABLE_EXECUTABLE_DIR);
}

function updaterModule() {
    if (updater !== null) return updater;
    try {
        updater = require("electron-updater");
    } catch (error) {
        updater = false;   // 未安装或被打包裁剪：静默降级，不影响主流程
    }
    return updater;
}

function setUpdateState(status, text) {
    updateState = { status, text };
    if (status === "downloaded" || status === "error") {
        applyState({});
    }
}

/** 检查更新。manual=true 时把结果直接弹给用户，否则只在拿到新版本时提示。 */
async function checkForUpdates(options) {
    const manual = Boolean(options && options.manual);
    if (isPortable()) {
        if (manual) showWindow(), notifyUpdate("当前是免安装版，无法自动更新。请下载新的 exe 覆盖。");
        return { ok: false, reason: "portable" };
    }
    const mod = updaterModule();
    if (!mod) {
        if (manual) notifyUpdate("这个版本没有内置更新能力。");
        return { ok: false, reason: "no-updater" };
    }
    const { autoUpdater } = mod;
    // 没配置更新源（既没有 app-update.yml，也没有 OV_AGENT_UPDATE_URL）时不要真去请求：
    // 会得到一个 404 或者 ERR_UPDATER_CHANNEL_FILE_NOT_FOUND，界面上却只能看到一句"更新失败"。
    if (!hasUpdateFeed()) {
        setUpdateState("disabled", "未配置更新源");
        if (manual) {
            notifyUpdate("当前版本没有配置更新源，更新方式为「下载新的安装包覆盖安装」。");
        }
        return { ok: false, reason: "no-feed" };
    }
    try {
        const overrideUrl = String(process.env.OV_AGENT_UPDATE_URL || "").trim();
        if (overrideUrl) autoUpdater.setFeedURL({ provider: "generic", url: overrideUrl });
        autoUpdater.autoDownload = true;
        autoUpdater.autoInstallOnAppQuit = true;
        const result = await autoUpdater.checkForUpdates();
        const latest = result && result.updateInfo ? result.updateInfo.version : "";
        const current = app.getVersion();
        if (latest && latest !== current) {
            setUpdateState("downloading", `正在下载 ${latest}…`);
            return { ok: true, update: latest, current };
        }
        setUpdateState("idle", "已是最新版本");
        if (manual) notifyUpdate(`已是最新版本（v${current}）。`);
        return { ok: true, update: "", current };
    } catch (error) {
        setUpdateState("error", `更新检查失败：${error.message}`);
        if (manual) notifyUpdate(`更新检查失败：${error.message}`);
        return { ok: false, error: error.message };
    }
}

/** 是否配置了更新源：构建时打进 app-update.yml，或运行时用环境变量覆盖。 */
function hasUpdateFeed() {
    if (String(process.env.OV_AGENT_UPDATE_URL || "").trim()) return true;
    try {
        const path = require("node:path");
        const fs = require("node:fs");
        return fs.existsSync(path.join(process.resourcesPath || "", "app-update.yml"));
    } catch (error) {
        return false;
    }
}

function notifyUpdate(text) {
    try {
        const { dialog } = require("electron");
        dialog.showMessageBox({ type: "info", title: "记忆代理", message: text, buttons: ["好"] });
    } catch (error) { /* 无界面环境忽略 */ }
}

function startUpdater() {
    const mod = updaterModule();
    if (!mod || isPortable()) return;
    const { autoUpdater } = mod;
    autoUpdater.on("update-available", (info) => setUpdateState("available", `发现新版本 ${info.version}`));
    autoUpdater.on("update-not-available", () => setUpdateState("idle", "已是最新版本"));
    autoUpdater.on("download-progress", (progress) => {
        setUpdateState("downloading", `下载中 ${Math.round(progress.percent || 0)}%`);
    });
    autoUpdater.on("update-downloaded", (info) => {
        setUpdateState("downloaded", `v${info.version} 已下载`);
        const { dialog } = require("electron");
        dialog.showMessageBox({
            type: "info", title: "记忆代理", buttons: ["立即重启", "稍后"],
            defaultId: 0, cancelId: 1,
            message: `新版本 v${info.version} 已下载完成。`,
            detail: "重启后会换上新版本。配置、钥匙与已接管的客户端不会受影响。",
        }).then((choice) => {
            if (choice.response === 0) {
                app.isQuitting = true;
                autoUpdater.quitAndInstall();
            }
        }).catch(() => { /* 用户关掉对话框就下次再说 */ });
    });
    autoUpdater.on("error", (error) => setUpdateState("error", `更新失败：${error.message}`));
    // 启动后缓一会儿再查，先让控制台轮询与界面就绪
    setTimeout(() => { checkForUpdates({ manual: false }).catch(() => {}); }, 15000);
}

/* ---------- 轮询：只问"配置该变了没" ---------- */

async function poll() {
    const config = readConfig();
    // WorkBuddy 的 MCP 需要 OV 用户钥匙；本地缺就先补一次（失败不阻塞主流程）
    if (config.applyToken && !store.readCredentials().ovUserKey && !ovKeyTried) {
        ovKeyTried = true;
        syncOvUserKey().catch(() => { /* 下次再说 */ });
    }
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
        text: "已连接",
        detail: "",
        bundle,
        clients: inspectClients(bundle),
    });
}

/**
 * 切换记忆归属（主窗口与悬浮球共用同一套校验）。
 *
 * 顺序：同步团队钥匙 → 校验目标钥匙能否连网关、认不认要写的模型 → 改控制台 → 重写已开启客户端。
 * 任何一步不通过都不动本机文件。
 */
/**
 * 切换记忆归属：只改控制台期望态 + 重写**当前已开启**的客户端。
 *
 * 不再自动接管未开启的客户端（原 ensureAll）：开关代表用户意图，
 * 切个归属不应该把没开的客户端一起打开并改文件。
 */
async function applyIdentitySwitch(identity) {
    const config = readConfig();
    if (!config.applyToken) return { ok: false, error: "还没绑定身份" };

    // 团队钥匙统一由 App 本地代管：切之前先跟控制台对齐一次。
    // 拉失败不能静默继续——否则会用本地残留的旧团队钥匙去校验/写入，
    // 结果是切完身份后客户端拿着一把无效钥匙（"API 密钥无效"）。
    const teamSync = await syncTeamKeys();
    if (!teamSync.ok) {
        return { ok: false, error: `同步团队钥匙失败，已取消切换：${teamSync.error}` };
    }
    await poll();

    // 钥匙能不能连上、认不认我们要写的模型——不通过就不动任何东西
    const check = await checkModelsForIdentity(identity);
    if (!check.ok) return { ok: false, error: check.error };
    if (check.conflicts.length) {
        return {
            ok: false,
            error: "这把身份钥匙不允许调用以下模型，切换会让客户端报错："
                + check.conflicts
                    .map((item) => `${item.name}（${item.missing.join("、")}）`)
                    .join("；")
                + "。请先在这些客户端的详情页改选它支持的模型。",
            conflicts: check.conflicts,
        };
    }

    const base = (config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
    const saved = await postJson(`${base}/api/agent/identity`, {
        token: config.applyToken, identity,
    });
    const body = saved.body || {};
    if (!saved.ok) {
        return { ok: false, error: body.error || saved.error || `控制台返回 ${saved.status}` };
    }
    await poll();

    // OV 用户钥匙是按归属给的（团队归属给团队记忆用户的钥匙），先刷新再重写客户端，
    // 否则 WorkBuddy 的 MCP 会继续用个人钥匙把记忆写进个人空间
    await syncOvUserKey();
    await poll();

    // 只重写当前已开启的客户端（reapplyEnabledClients 内部已按 enabled 过滤）
    const applied = reapplyEnabledClients();
    await poll();
    return { ok: true, identity, config_version: body.config_version ?? null, applied };
}

/* ---------- 桌面悬浮球 ---------- */

let ball = null;

/** 悬浮球与面板要的数据：当前是谁、能切到哪。 */
let jobTracker = null;   // App 异步任务跟踪器（初始化见 registerIpc 前）

function ballData() {
    const bundle = lastState.bundle || null;
    const options = (bundle && bundle.identity_options) || [];
    const creds = store.readCredentials();
    return {
        connected: Boolean(lastState.connected),
        userId: (bundle && bundle.user_id) || "",
        active: (bundle && bundle.identity) || "personal",
        activeLabel: (bundle && (bundle.active_label || bundle.identity_label)) || "个人",
        teams: options.filter((item) => item.team_id).length,
        isTeam: String((bundle && bundle.identity) || "").startsWith("team:"),
        clients: (lastState.clients || []).length,
        tasks: jobTracker ? jobTracker.snapshot() : [],
        options: options.map((item) => ({
            identity: item.identity,
            label: item.label,
            team_id: item.team_id || "",
            key_available: Boolean(item.team_id
                ? (creds.teamKeys[item.team_id] || item.key_available)
                : true),
        })),
    };
}

/** 绑定过身份才显示悬浮球；没绑定时它是一个没有意义的球。 */
function syncFloatVisibility() {
    if (!ball) return;
    const config = readConfig();
    const shouldShow = Boolean(config.applyToken && config.floatVisible);
    if (shouldShow && !ball.isVisible()) ball.show();
    if (!shouldShow && ball.isVisible()) ball.hide();
}

/** 拉 OV 用户钥匙（WorkBuddy 的 MCP 用，实现见 ovkey.js）。 */
function syncOvUserKey() {
    return ovkey.syncOvUserKey({
        readConfig, postJson, store, maskKey, builtinConsoleUrl: BUILTIN_CONSOLE_URL,
    });
}

/* ---------- 期望态（实现在 desired.js） ---------- */

function buildDesired(clientId, bundle) {
    const module = clientModule(clientId);
    return desired.buildDesired(store, clientId, bundle, {
        ovUserKey: store.readCredentials().ovUserKey,
        // 探测到的网关模型目录：只在"新建供应商"时用来填初始列表，不覆盖用户已有的选择
        catalog: lastState.models || [],
        // MCP 类客户端（WorkBuddy / Trae）要用 mcpUrl + OV 用户钥匙
        kind: module ? module.kind : "",
    });
}

function reapplyEnabledClients() {
    return desired.reapplyEnabledClients({
        store, clientModule, lastState, userDataDir: () => app.getPath("userData"),
    });
}

function inspectClients(bundle) {
    return desired.inspectClients({
        store, clients: CLIENTS, bundle,
        options: { ovUserKey: store.readCredentials().ovUserKey },
    });
}

/* ---------- 上游模型探测 ---------- */

/**
 * 问网关「你支持哪些模型」，再逐个客户端核对「你配的模型在不在这张表里」。
 *
 * 为什么要做：模型名写错了在客户端只表现为"连不上"或"模型不存在"，
 * 报错现场在同事机器上极难排查。这里主动查一次，把问题提前暴露。
 *
 * 用哪把钥匙：优先控制台下发的身份钥匙（团队归属时），否则用本机存的个人钥匙。
 * 网关 /v1/models 只认 ovgw_ 这种网关钥匙（OV 的 root/user key 都会 401，实测）。
 */
/**
 * 一次性迁移：老版本没有"开关"这个概念，配置写过但 enabled 还是 0。
 * 启动时若发现"配置已经符合期望"但开关是关的，就在控制台补认领，
 * 避免界面显示"未接管"而实际配置已经写了。
 */
// 已移除「启动时自动认领客户端」：开关代表用户意图，App 不替用户打开任何代理。
// 老版升级后若某客户端显示"未接管"但配置已存在，需要用户显式点一次开关。

async function probeModels() {
    const bundle = lastState.bundle;
    if (!bundle || !bundle.gateway_url) {
        return { ok: false, error: "还没连上控制台" };
    }
    const creds = store.readCredentials();
    const identityKey = String(bundle.identity_key || "") || creds.personalGatewayKey;
    if (!identityKey) {
        return { ok: false, error: "缺少身份钥匙（ovgw_），先在 ③ 区填一次" };
    }

    // 网关地址形如 http://host:1933/gateway，模型端点是 /gateway/v1/models
    const base = String(bundle.gateway_url).replace(/\/+$/, "");
    const url = base.endsWith("/v1") ? `${base}/models` : `${base}/v1/models`;
    const result = await requestJsonAbsolute(url, identityKey);
    if (!result.ok) {
        const reason = result.status === 401
            ? "网关拒绝了这把身份钥匙（可能已失效或被重签）"
            : (result.error ? `连不上网关：${result.error}` : `HTTP ${result.status}`);
        return { ok: false, error: reason };
    }

    const list = Array.isArray(result.body && result.body.data) ? result.body.data : [];
    const models = list.map((item) => ({
        id: String(item.id || ""),
        owned_by: String(item.owned_by || ""),
        created: item.created || 0,
    })).filter((item) => item.id);

    // 逐个客户端核对
    const perClient = CLIENTS.map((module) => {
        let refs = [];
        try { refs = module.modelRefs ? module.modelRefs() : []; } catch (error) { refs = []; }
        const missing = refs.filter((name) => !models.some((m) => m.id === name));
        return {
            id: module.id,
            name: module.name,
            configured: refs,
            missing,
            ok: refs.length > 0 && missing.length === 0,
        };
    });

    // 存一份到 lastState：DSH 这类客户端在"新建供应商"时需要一份可选模型列表，
    // 否则新机器上供应商建出来是空的，选择器里没东西可选。
    lastState = { ...lastState, models: models.map((item) => item.id), probedAt: new Date().toISOString() };
    return { ok: true, total: models.length, models, perClient, probedAt: new Date().toISOString() };
}

/** POST 一个 JSON 到控制台（App 用自己的下发令牌鉴权）。 */
function postJson(url, payload) {
  const body = Buffer.from(JSON.stringify(payload || {}), "utf8");
  // 不要手动设 Content-Length：Chromium 自己会算，手动设会报
  // net::ERR_INVALID_ARGUMENT（这是从 node:http 迁过来最容易踩的坑）。
  return netRequest({ method: "POST", url,
                      headers: { Accept: "application/json",
                                 "Content-Type": "application/json" },
                      body });
}

/** 用 Authorization: Bearer 请求一个绝对地址（网关的模型路由只认这个头）。 */
function requestJsonAbsolute(url, bearer) {
  return netRequest({ method: "GET", url,
                      headers: { Accept: "application/json",
                                 Authorization: `Bearer ${bearer}` } });
}

/* ---------- 启动 ---------- */

if (!app.requestSingleInstanceLock()) {
    app.quit();
} else {
    app.on("second-instance", () => showWindow());

    app.whenReady().then(() => {
        // macOS：显式设置 Dock 图标为记忆代理 logo。
        // 不设置的话 Dock 会显示一大块默认图形（窗口缩略图/Electron 图标），不好看。
        if (process.platform === "darwin" && app.dock && app.dock.setIcon) {
            const dockIcon = nativeImage.createFromPath(iconPath("icon-512.png"));
            if (!dockIcon.isEmpty()) app.dock.setIcon(dockIcon);
        }
        store = createStore(app.getPath("userData"));
        // 老机器上可能还存着本机 8765 / 内网 IP 的旧地址，迁到内置的公司控制台
        if (migrateLegacyConsoleUrl()) {
            console.log("[启动] 旧版控制台地址已迁移到", BUILTIN_CONSOLE_URL, "，需要重新绑定身份");
        }

        ipcMain.handle("ov:config:get", () => readConfig());

        // 桌面悬浮球：独立小窗口，主窗口关到托盘也能用
        ball = createFloatball({
            preloadPath: path.join(__dirname, "float-preload.js"),
            rendererDir: path.join(__dirname, "renderer"),
            getData: ballData,
            switchIdentity: applyIdentitySwitch,
            showMain: () => showWindow(),
            readPrefs: () => readConfig(),
            writePrefs: (payload) => writeConfig(payload),
        });
        ball.create();

        // 绑定身份：只凭网关钥匙认人，不要求先知道令牌
        ipcMain.handle("ov:agent:bind", async (_event, payload) => {
            const gatewayKey = String((payload && payload.gatewayKey) || "").trim();
            const vendorKey = String((payload && payload.vendorKey) || "").trim();
            if (!gatewayKey) return { ok: false, error: "请填网关钥匙（ovgw_ 开头）" };
            if (!vendorKey) return { ok: false, error: "请填厂商钥匙（sk- 开头）" };

            const consoleUrl = readConfig().consoleUrl.replace(/\/+$/, "");
            const result = await postJson(`${consoleUrl}/api/agent/bind`, { key: gatewayKey });
            const body = result.body || {};
            if (!result.ok) {
                return { ok: false, error: body.error || result.error || `控制台返回 ${result.status || "无响应"}` };
            }
            if (!body.apply_token) return { ok: false, error: "控制台没有下发令牌" };

            // env 联调时不把临时地址写回磁盘，保留配置文件里的原值
            const savedUrl = ENV_CONSOLE_URL ? store.readConfig().consoleUrl || BUILTIN_CONSOLE_URL : consoleUrl;
            writeConfig({ consoleUrl: savedUrl, applyToken: body.apply_token, userId: body.user_id || "" });
            // 换绑 = 换了一个身份：先清掉上一个身份派生出来的团队钥匙与 OV 用户钥匙，
            // 再按新身份重新拉。否则旧的团队钥匙会残留，切到团队归属时写进客户端
            // 就是一把无效钥匙（DSH 报"API 密钥无效"，实测踩过）。
            store.writeCredentials({
                personalGatewayKey: gatewayKey, vendorKey,
                ovUserKey: "", teamKeys: {},
            });
            await poll();
            // 绑定完顺手把团队钥匙、OV 用户钥匙拉到本地
            const teams = await syncTeamKeys();
            const ovKey = await syncOvUserKey();
            return {
                ok: true,
                user_id: body.user_id || "",
                active_label: body.active_label || "",
                teams: (body.teams || []).map((item) => item.label),
                teamKeys: teams.ok ? teams.teamCount : 0,
                teamKeysError: teams.ok ? "" : teams.error,
                ovKey: ovKey.ok,
                ovKeyError: ovKey.ok ? "" : ovKey.error,
            };
        });

        // 切换记忆归属（实现见 applyIdentitySwitch，悬浮球也走这里）
        ipcMain.handle("ov:agent:identity", async (_event, payload) => {
            const identity = String((payload && payload.identity) || "").trim();
            if (!identity) return { ok: false, error: "缺少 identity" };
            return applyIdentitySwitch(identity);
        });

        // 悬浮球相关 IPC 在 floatball 模块里注册（见 floatball.registerIpc）
        registerBallIpc({
            ipcMain, getBall: () => ball, ballData, applyIdentitySwitch,
            showMain: () => showWindow(),
            getJobResult: (id) => jobTracker && jobTracker.getResult(id),
            showDraft: (payload) => {
                const target = win;
                if (target && !target.isDestroyed()) target.webContents.send("ov:showDraft", payload);
            },
        });

        // 团队钥匙：拉取 / 查看本机代管情况
        // 个人用量：控制台按下发令牌反查 user，只回本人数据（App 拿不到管理 key）
// 会话监控要走三条只读接口，用白名单挡掉任意路径
const AGENT_GET_PATHS = new Set([
  "api/agent/usage", "api/agent/sessions", "api/agent/sessions/clients",
  "api/agent/session", "api/agent/load", "api/agent/diagnostics",
  "api/agent/usage/scopes",          // 可切换的身份视角（个人 / 团队）
  "api/agent/memory-metrics",        // 记忆指标（召回率 / 检索质量 / 准确性代理）
]);

// ---------------- 客户端会话索引（DSH 等本机会话标题） ----------------

const SESSION_SYNC_MS = 10 * 60 * 1000;

/** 扫本机会话（只读标题/项目/时间，不读正文）：DSH + Codex 合并 */
/** 扫描要用的网关主机：用来判定 Claude Code 是不是走我们的网关 */
function gatewayHostsForScan() {
  const hosts = [];
  const bundle = lastState && lastState.bundle;
  if (bundle && bundle.gateway_url) hosts.push(String(bundle.gateway_url));
  const config = readConfig();
  if (config && config.consoleUrl) hosts.push(String(config.consoleUrl));
  return hosts;
}

/** 进程内同步扫描（worker 不可用时的兜底，会阻塞主进程） */
function scanLocalSessionsInProcess() {
  const merged = { sessions: [], scanned: 0, errors: 0, skippedDirect: 0, reused: 0, byClient: {} };
  const scan = (client, fn) => {
    try {
      const result = fn();
      merged.sessions.push(...(result.sessions || []));
      merged.scanned += result.scanned || 0;
      merged.errors += result.errors || 0;
      merged.skippedDirect += result.skippedDirect || 0;
      merged.reused += result.reused || 0;
      merged.byClient[client] = (result.sessions || []).length;
    } catch (error) {
      merged.errors += 1;
      merged.byClient[client] = 0;
    }
  };
  const gatewayHosts = gatewayHostsForScan();
  scan("dsh", () => dshSessions.scanDshSessions({ limit: 300, frames: 300, maxAgeDays: 60 }));
  scan("codex", () => codexSessions.scanCodexSessions({ limit: 300, maxAgeDays: 60 }));
  scan("claude", () => claudeSessions.scanClaudeSessions({ limit: 300, maxAgeDays: 60, gatewayHosts }));
  return merged;
}

/** 扫描超时：超过就退回进程内扫描（宁可卡一下，也不要没数据） */
const SCAN_WORKER_TIMEOUT_MS = 90 * 1000;

/**
 * 扫本机会话索引。
 *
 * 放到 worker_threads 里跑：DSH 是 zstd 多帧 + 几十 MB 文件，冷扫实测 6 秒，
 * 留在主进程会让窗口卡死。worker 出错/超时则退回进程内同步扫描。
 */
function scanLocalSessions() {
  const options = { limit: 300, frames: 300, maxAgeDays: 60, gatewayHosts: gatewayHostsForScan() };
  return new Promise((resolve) => {
    let settled = false;
    let worker = null;
    let timer = null;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      try { if (worker) worker.terminate(); } catch (error) { /* 已退出 */ }
      resolve(value);
    };
    try {
      worker = new Worker(path.join(__dirname, "sessionwork.js"), { workerData: options });
    } catch (error) {
      finish(scanLocalSessionsInProcess());
      return;
    }
    timer = setTimeout(() => finish(scanLocalSessionsInProcess()), SCAN_WORKER_TIMEOUT_MS);
    worker.once("message", (result) => finish(result || scanLocalSessionsInProcess()));
    worker.once("error", () => finish(scanLocalSessionsInProcess()));
    worker.once("exit", (code) => {
      if (!settled) finish(scanLocalSessionsInProcess());
    });
  });
}

/**
 * 扫本机全部根会话（magpie 式「会话」页）。
 *
 * 冷扫要全量解码 DSH（约 25 秒），放 worker 里；并发调用复用同一次扫描。
 * 结果按文件 (size, mtimeMs) 缓存在 userData/session-catalog-cache.json。
 */
let catalogInflight = null;
function scanLocalCatalog() {
    if (catalogInflight) return catalogInflight;
    const options = { cacheFile: path.join(app.getPath("userData"), "session-catalog-cache.json") };
    catalogInflight = new Promise((resolve) => {
        let worker = null;
        let timer = null;
        let settled = false;
        const done = (value) => {
            if (settled) return;
            settled = true;
            if (timer) clearTimeout(timer);
            try { if (worker) worker.terminate(); } catch (error) { /* 已退出 */ }
            resolve(value);
        };
        const fallback = (reason) => {
            if (settled) return;
            try {
                done(scanCatalog(options));
            } catch (error) {
                done({ error: reason || String((error && error.message) || error), sessions: [], counts: {} });
            }
        };
        try {
            worker = new Worker(path.join(__dirname, "catalogwork.js"), { workerData: options });
        } catch (error) {
            fallback();
            return;
        }
        timer = setTimeout(() => done({ error: "扫描超时", sessions: [], counts: {} }), 180 * 1000);
        worker.once("message", (result) => done(result || { error: "扫描无结果", sessions: [], counts: {} }));
        worker.once("error", () => fallback());
        worker.once("exit", (code) => { if (!settled) fallback(`扫描进程退出（${code}）`); });
    }).finally(() => { catalogInflight = null; });
    return catalogInflight;
}

/** 把本机会话索引上报控制台；失败不打扰用户（下次再试） */
async function syncSessionIndex() {
  const config = readConfig();
  if (!config.consoleUrl || !config.applyToken) {
    return { ok: false, reason: "not-bound" };
  }
  const scan = await scanLocalSessions();
  const rows = scan.sessions.map((item) => ({
    client: item.client,
    session_id: item.session_id,
    title: item.title,
    title_source: item.title_source,
    first_prompt: item.first_prompt,
    cwd: item.cwd,
    project: item.project,
    started_at_ms: item.started_at_ms,
    last_at_ms: item.last_at_ms,
    turns: item.turns,
    // 时间戳指纹：step 结束时间（毫秒），控制台用它精确匹配网关会话
    steps: item.steps || 0,
    step_ends: item.step_ends || [],
    // 网关归属指纹：只含走网关的 step 起止，团队视角用它把请求归属回本人
    ov_steps: item.ov_steps || [],
    fp_version: 1,
    providers: item.providers || [],
    interrupted: item.interrupted ? 1 : 0,
  }));
  if (!rows.length) return { ok: true, sent: 0, scanned: scan.scanned };
  const base = String(config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
  const result = await postJson(`${base}/api/agent/session-index`, {
    token: config.applyToken,
    sessions: rows,
  });
  return { ok: result.ok, sent: rows.length, scanned: scan.scanned,
           reused: scan.reused || 0, skippedDirect: scan.skippedDirect || 0,
           error: result.error || "" };
}

// 使用向导：凭姓名查自己的网关钥匙（登录页未绑定状态下用）
ipcMain.handle("ov:key:lookup", async (_event, payload) => {
  const name = String((payload && payload.name) || "").trim();
  if (!name) throw new Error("请输入姓名");
  const config = readConfig();
  const base = String(config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
  const result = await requestJson(base + "/",
      `api/key/lookup?name=${encodeURIComponent(name)}`);
  if (!result.ok) {
    const msg = (result.body && result.body.error) || `查询失败（HTTP ${result.status}）`;
    throw new Error(msg);
  }
  return result.body || {};
});

// 读本机会话的完整对话（只在 App 里显示，不上传控制台）
ipcMain.handle("ov:sessions:transcript", async (_event, payload) => {
  const client = String((payload && payload.client) || "").toLowerCase();
  const sessionId = String((payload && payload.sessionId) || "");
  if (!client || !sessionId) throw new Error("缺少 client 或 sessionId");
  return transcript.readTranscript({ client, sessionId });
});

ipcMain.handle("ov:sessions:dsh", async () => scanLocalSessions());
ipcMain.handle("ov:sessions:sync", async () => syncSessionIndex());
ipcMain.handle("ov:sessions:catalog", async () => scanLocalCatalog());

ipcMain.handle("ov:agent:get", async (_event, payload) => {
  const config = readConfig();
  if (!config.consoleUrl || !config.applyToken) {
    throw new Error("还没绑定控制台：请先在「身份」页完成绑定");
  }
  const apiPath = String((payload && payload.path) || "").replace(/^\/+/, "");
  if (!AGENT_GET_PATHS.has(apiPath)) throw new Error(`不允许的接口：${apiPath}`);
  const params = new URLSearchParams({ token: config.applyToken });
  for (const [key, value] of Object.entries((payload && payload.params) || {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const base = String(config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
  const result = await requestJson(base + "/", `${apiPath}?${params.toString()}`);
  if (!result.ok) {
    throw new Error(requestFailureText(result, base, "读取"));
  }
  return result.body || {};
});

ipcMain.handle("ov:usage:get", async (_event, payload) => {
  const config = readConfig();
  if (!config.consoleUrl || !config.applyToken) {
    throw new Error("还没绑定控制台：请先在「身份」页完成绑定");
  }
  const days = Math.max(1, Math.min(Number((payload && payload.days) || 7), 90));
  const scope = String((payload && payload.scope) || "");
  const base = String(config.consoleUrl || BUILTIN_CONSOLE_URL).replace(/\/+$/, "");
  const result = await requestJson(
    base + "/",
    `api/agent/usage?token=${encodeURIComponent(config.applyToken)}&days=${days}`
      + (payload && payload.refresh ? "&refresh=1" : "")
      + (scope ? `&scope=${encodeURIComponent(scope)}` : ""),
  );
  if (!result.ok) {
    throw new Error(requestFailureText(result, base, "读取用量"));
  }
  return result.body || {};
});

ipcMain.handle("ov:agent:teamkeys", async () => {
            const synced = await syncTeamKeys();
            const creds = store.readCredentials();
            const rows = Object.entries(creds.teamKeys).map(([teamId, item]) => ({
                team_id: teamId, label: item.label, hasKey: Boolean(item.key), masked: maskKey(item.key),
            }));
            return { ok: synced.ok, error: synced.error || "", teams: rows };
        });

        // 换绑：清掉令牌和两把钥匙，回到绑定页
        ipcMain.handle("ov:agent:unbind", async () => {
            writeConfig({ applyToken: "", userId: "" });
            // 解绑要连团队钥匙和 OV 用户钥匙一起清干净，避免下次绑定时残留
            store.writeCredentials({
                personalGatewayKey: "", vendorKey: "", ovUserKey: "", teamKeys: {},
            });
            await poll();
            return { ok: true };
        });
        ipcMain.handle("ov:config:save", (_event, payload) => store.writeConfig(payload || {}));
        ipcMain.handle("ov:app:info", () => ({
            version: app.getVersion(),
            configPath: configPath(),
            platform: process.platform,
        }));
        ipcMain.handle("ov:state:get", () => lastState);
        ipcMain.handle("ov:update:check", () => checkForUpdates({ manual: true }));
        ipcMain.handle("ov:update:state", () => updateState);
        // App 异步任务跟踪器：状态推给 exebao 悬浮球，结果留给用户点开查看
        jobTracker = createJobTracker({
            readConfig,
            onUpdate: () => { if (ball && typeof ball.pushData === "function") ball.pushData(); },
        });        require("./teamai").registerIpc(ipcMain);   // 技能页（teamai skill 管理）
        // 案例分享页：用 apply_token 调控制台 /api/agent/share/*
        require("./share").registerIpc(ipcMain, {
            readConfig, postJson,
            onJob: (job) => jobTracker && jobTracker.track(job),
            getJobResult: (id) => jobTracker && jobTracker.getResult(id),
            showDraft: (payload) => {
                const target = win;
                if (target && !target.isDestroyed()) target.webContents.send("ov:showDraft", payload);
            },
        });
        startUpdater();                              // 自动更新（安装版才有）

        // 布局切换时同步最小窗口尺寸：侧边栏窄窗会把内容压扁
        ipcMain.handle("ov:window:layout", (_event, payload) => {
            if (!win || win.isDestroyed()) return { ok: false };
            const sidebar = Boolean(payload && payload.sidebar);
            const limit = sidebar ? MIN_WINDOW.sidebar : MIN_WINDOW.topbar;
            win.setMinimumSize(limit.width, limit.height);
            const [width, height] = win.getSize();
            // 当前窗口比新下限还小时，直接撑到下限（不主动缩小，尊重用户当前尺寸）
            if (width < limit.width || height < limit.height) {
                win.setSize(Math.max(width, limit.width), Math.max(height, limit.height));
            }
            return { ok: true, width: win.getSize()[0], height: win.getSize()[1] };
        });
        ipcMain.handle("ov:check", async () => { await poll(); return lastState; });
        // ---- 本机凭据：只回掩码，明文不进界面 ----
        ipcMain.handle("ov:probe:models", () => probeModels());

        // 把已开启的客户端按当前期望态重写一遍。
        // App 自身更新后（写配置的逻辑变了），这是唯一能让客户端跟上来的显式入口——
        // 自动入口只有"切换记忆归属"，而只有个人身份时切到个人会被直接跳过。
        ipcMain.handle("ov:clients:reapply", async () => {
            const config = readConfig();
            if (!config.applyToken) return { ok: false, error: "还没绑定身份" };
            if (!lastState.bundle) await poll();
            const results = reapplyEnabledClients();
            await poll();
            return { ok: true, results };
        });

        // 保存某客户端挑的模型（存控制台，按人）
        // 接管开关：开=写入配置，关=还原成接管前的样子
        ipcMain.handle("ov:client:setEnabled", async (_event, payload) => {
            const clientId = String((payload && payload.client) || "");
            const wanted = Boolean(payload && payload.enabled);
            const module = clientModule(clientId);
            if (!module) return { ok: false, error: `不支持的客户端：${clientId}` };
            const config = readConfig();
            if (!config.consoleUrl || !config.applyToken) {
                return { ok: false, error: "还没配置控制台地址或令牌" };
            }

            // 先在控制台记下开关状态（期望态），再动本机文件
            const base = config.consoleUrl.replace(/\/+$/, "");
            const saved = await postJson(`${base}/api/agent/enabled`, {
                token: config.applyToken, client: clientId, enabled: wanted,
            });
            if (!saved.ok) return { ok: false, error: saved.error || `HTTP ${saved.status}` };
            await poll();

            try {
                if (wanted) {
                    const desired = buildDesired(clientId, lastState.bundle);
                    if (!desired) throw new Error("还没连上控制台");
                    if (desired.missing.length) throw new Error("缺：" + desired.missing.join("、"));
                    const result = module.apply(desired, app.getPath("userData"));
                    await poll();
                    return { ok: true, action: "applied", changed: result.changed };
                }
                // 精确撤销（DSH）：只删我们加的那条供应商和那把钥匙，不整文件回滚
                if (module.rollbackPolicy === "withdraw" && typeof module.withdraw === "function") {
                    try {
                        const result = module.withdraw(app.getPath("userData"));
                        await poll();
                        return { ok: true, action: result.changed ? "withdrawn" : "nothing" };
                    } catch (error) {
                        return { ok: false, error: error.message || "撤销失败" };
                    }
                }
                // 兜底：仍然标记为不回滚的客户端，只停管控不动文件
                if (module.rollbackPolicy === "keep") {
                    await poll();
                    return { ok: true, action: "kept" };
                }
                try {
                    const result = module.rollback(app.getPath("userData"));
                    await poll();
                    return { ok: true, action: "restored", mode: result.mode };
                } catch (error) {
                    // 只有"确实没有可还原的东西"才算正常；其它错误要如实报出来
                    const message = String(error && error.message || "");
                    if (message.includes("没有可用")) {
                        await poll();
                        return { ok: true, action: "nothing" };
                    }
                    return { ok: false, error: message || "还原失败" };
                }
            } catch (error) {
                return { ok: false, error: error.message };
            }
        });

        ipcMain.handle("ov:models:save", async (_event, payload) => {
            const config = readConfig();
            if (!config.consoleUrl || !config.applyToken) {
                return { ok: false, error: "还没配置控制台地址或令牌" };
            }
            const base = config.consoleUrl.replace(/\/+$/, "");
            const result = await postJson(`${base}/api/agent/models`, {
                token: config.applyToken,
                client: String((payload && payload.client) || ""),
                models: (payload && payload.models) || {},
            });
            if (!result.ok) {
                return { ok: false, error: result.error || `HTTP ${result.status}` };
            }
            await poll();
            return { ok: true, result: result.body };
        });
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

        // ---- 各客户端：预览 / 应用 / 还原（按 id 分发，新增客户端只需改 CLIENTS） ----
        const guard = (id) => {
            const module = clientModule(id);
            if (!module) throw new Error(`不支持的客户端：${id}`);
            const desired = buildDesired(id, lastState.bundle);
            if (!desired) throw new Error("还没连上控制台");
            if (desired.missing.length) throw new Error("缺：" + desired.missing.join("、"));
            return { module, desired };
        };

        ipcMain.handle("ov:client:preview", (_event, id) => {
            try {
                const { module, desired } = guard(id);
                return { ok: true, info: module.inspect(desired) };
            } catch (error) { return { ok: false, error: error.message }; }
        });
        ipcMain.handle("ov:client:apply", async (_event, id) => {
            try {
                const { module, desired } = guard(id);
                const result = module.apply(desired, app.getPath("userData"));
                await poll();
                return { ok: true, result };
            } catch (error) { return { ok: false, error: error.message }; }
        });
        ipcMain.handle("ov:client:rollback", async (_event, id) => {
            try {
                const module = clientModule(id);
                if (!module) throw new Error(`不支持的客户端：${id}`);
                const result = module.rollback(app.getPath("userData"));
                await poll();
                return { ok: true, result };
            } catch (error) { return { ok: false, error: error.message }; }
        });
        ipcMain.handle("ov:client:backups", (_event, id) => {
            const module = clientModule(id);
            return module ? module.listBackups(app.getPath("userData")) : [];
        });

        createTray();

  // 会话标题上报：启动 15 秒后一次，之后每 10 分钟一次（失败静默）
  setTimeout(() => { syncSessionIndex().catch(() => {}); }, 15 * 1000);
  // 会话页预扫：启动 8 秒后在 worker 里建缓存，首次点开「会话」不用等 25 秒
  setTimeout(() => { scanLocalCatalog().catch(() => {}); }, 8 * 1000);
  setInterval(() => { syncSessionIndex().catch(() => {}); }, SESSION_SYNC_MS);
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
