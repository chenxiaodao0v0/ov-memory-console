/* Trae CN 接入写入器（MCP 方式）
 *
 * 与 WorkBuddy 同构：Trae 的自定义模型不支持自定义请求头，而 OpenViking
 * 网关 passthrough 必须带 X-OpenViking-Upstream-Key，所以走 MCP。
 * MCP 端点 /mcp 认的是 OV 用户钥匙（不是网关的 ovgw_），由控制台按人下发。
 *
 * 实测（Trae CN 桌面版，2026-11-26）：
 *   配置路径 = %APPDATA%\Trae CN\User\mcp.json
 *   条目字段 = { url, headers }  ← 没有 type/timeout/disabled，
 *              多写会被 Trae 保存时抹掉，导致每轮都被判为"有差异"。
 *
 * 写入目标：$TRAE_CONFIG_DIR/mcp.json
 * 文件格式：{"mcpServers": {"OpenViking": {url, headers}}}
 *
 * 安全铁律与其它写入器一致：解析失败即停、无变化不写、写前备份、
 * 写前重读比对、原子写、写后校验、只动我们自己那一条。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const SERVER_KEY = "OpenViking";      // 我们在 mcpServers 里占的名字
const KEEP_BACKUPS = 10;

const CLIENT = {
    id: "trae",
    name: "Trae",
    // MCP 是 Trae 启动时连的，改完要重开它才生效
    restart: "required",
    hint: "改完需要重开 Trae；首次还需要在它自己的 MCP 设置里点一下信任",
};

/* ---------- 路径 ---------- */

/**
 * Trae CN 的 mcp.json 可能在多个位置（版本/平台/安装方式不同）：
 *   Windows: %APPDATA%\Trae CN\User\mcp.json
 *   macOS:   ~/Library/Application Support/Trae CN/User/mcp.json
 *   兼容旧版/国际版: ~/.trae-cn/... 或 ~/.trae/...
 * 优先返回**实际存在 mcp.json** 的那个目录；都不存在时回落到平台默认
 * （让 apply 能创建配置文件）。环境变量 TRAE_CONFIG_DIR 始终最高优先级。
 */
function configDir() {
    const override = process.env.TRAE_CONFIG_DIR;
    if (override) return override;

    const home = os.homedir();
    const candidates = [
        ...(process.platform === "darwin"
            ? [path.join(home, "Library", "Application Support", "Trae CN", "User")]
            : [path.join(home, "AppData", "Roaming", "Trae CN", "User")]),
        path.join(home, "Library", "Application Support", "Trae CN", "User"),  // 跨平台兼容
        path.join(home, "AppData", "Roaming", "Trae CN", "User"),              // 跨平台兼容
        path.join(home, ".trae-cn"),
        path.join(home, ".trae", "User"),
    ];
    for (const dir of candidates) {
        if (fs.existsSync(path.join(dir, "mcp.json"))) return dir;
    }
    // 没找到现成配置：返回平台默认，apply 会在那里创建
    return candidates[0];
}

function settingsPath() {
    return path.join(configDir(), "mcp.json");
}

function backupsDir(baseDir) {
    return path.join(baseDir, "backups");
}

function snapshotPath(baseDir) {
    return path.join(backupsDir(baseDir), "trae-mcp.json");
}

function statePath(baseDir) {
    return path.join(baseDir, "state", "trae.json");
}

/* ---------- 小工具 ---------- */

function nowStamp() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}`
        + `-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

function sha(text) {
    return crypto.createHash("sha256").update(String(text)).digest("hex");
}

function mask(value, keep = 8) {
    const text = String(value || "");
    if (!text) return "";
    if (text.length <= keep + 4) return text.slice(0, 4) + "…";
    return text.slice(0, keep) + "…" + text.slice(-4);
}

/** 软链解析到真实目标：直接 rename 会把软链替换成普通文件。 */
function resolveTarget(file) {
    try {
        const stat = fs.lstatSync(file);
        if (stat.isSymbolicLink()) return fs.realpathSync(file);
    } catch (error) { /* 不存在就按原路径 */ }
    return file;
}

function readFileSafe(file) {
    try {
        return { exists: true, text: fs.readFileSync(file, "utf8"), mode: fs.statSync(file).mode };
    } catch (error) {
        if (error.code === "ENOENT") return { exists: false, text: "", mode: 0o644 };
        throw error;
    }
}

/** 解析 mcp.json；解析失败直接抛错（绝不覆盖读不懂的文件）。 */
function parseRoot(text) {
    const raw = String(text || "").trim();
    if (!raw) return { mcpServers: {} };
    let parsed;
    try {
        parsed = JSON.parse(raw);
    } catch (error) {
        throw new Error(`${path.basename(settingsPath())} 不是合法 JSON，已停止：${error.message}`);
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error(`${path.basename(settingsPath())} 顶层不是对象，已停止`);
    }
    if (parsed.mcpServers !== undefined
        && (typeof parsed.mcpServers !== "object" || parsed.mcpServers === null
            || Array.isArray(parsed.mcpServers))) {
        throw new Error(`${path.basename(settingsPath())} 的 mcpServers 不是对象，已停止`);
    }
    return parsed;
}

/* ---------- 备份 / 状态 ---------- */

function writeFileAtomic(file, text, mode) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, text, { encoding: "utf8", mode: mode || 0o644 });
    fs.renameSync(temp, file);
    try { fs.chmodSync(file, mode || 0o644); } catch (error) { /* Windows 上忽略 */ }
}

function listBackups(baseDir) {
    const dir = backupsDir(baseDir);
    try {
        return fs.readdirSync(dir)
            .filter((name) => name.startsWith("trae-mcp-") && name.endsWith(".json"))
            .sort()
            .map((name) => ({ name, path: path.join(dir, name) }));
    } catch (error) {
        return [];
    }
}

function pruneBackups(baseDir) {
    const list = listBackups(baseDir);
    for (const item of list.slice(0, Math.max(0, list.length - KEEP_BACKUPS))) {
        try { fs.unlinkSync(item.path); } catch (error) { /* 忽略 */ }
    }
}

function backupOnce(baseDir, text) {
    const file = path.join(backupsDir(baseDir), `trae-mcp-${nowStamp()}.json`);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text, "utf8");
    pruneBackups(baseDir);
    return file;
}

function readState(baseDir) {
    try {
        return JSON.parse(fs.readFileSync(statePath(baseDir), "utf8")) || {};
    } catch (error) {
        return {};
    }
}

function writeState(baseDir, payload) {
    const file = statePath(baseDir);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(payload || {}, null, 2), "utf8");
}

/** 不管有没有回填记录，都留一份"接管前"的干净原件。 */
function ensureSnapshot(baseDir, text) {
    const file = snapshotPath(baseDir);
    if (fs.existsSync(file)) return file;
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text, "utf8");
    return file;
}

/* ---------- 期望态 ---------- */

/** 我们那条 MCP server 应有的样子。 */
function desiredServer(desired) {
    // Trae CN 的 mcp.json 条目只认 url + headers：
    // 实测它自己写的 OpenViking 条目就没有 type/timeout/disabled，
    // 多写字段会被 Trae 在保存时抹掉，造成每轮都判定"有差异"反复重写。
    return {
        url: String(desired.mcpUrl || ""),
        headers: {
            Authorization: `Bearer ${String(desired.authToken || "")}`,
            Accept: "application/json, text/event-stream",
        },
    };
}

/** 两条 server 配置是否等价（顺序无关）。 */
function sameServer(a, b) {
    return JSON.stringify(normalize(a)) === JSON.stringify(normalize(b));
}

function normalize(value) {
    if (Array.isArray(value)) return value.map(normalize);
    if (value && typeof value === "object") {
        const out = {};
        for (const key of Object.keys(value).sort()) out[key] = normalize(value[key]);
        return out;
    }
    return value;
}

/* ---------- 接口 ---------- */

/**
 * Trae 装没装。
 *
 * 优先看它的配置目录；没有的话再看几个常见安装位置——
 * 有人装了但还没启动过，配置目录就还不存在，可我们照样应该能帮他配好 MCP。
 */
function detectInstalled() {
    const dir = configDir();
    if (fs.existsSync(dir)) return true;
    const candidates = process.platform === "darwin"
        ? [
            "/Applications/Trae CN.app",
            path.join(os.homedir(), "Applications", "Trae CN.app"),
        ]
        : [
            "C:\\Program Files\\Trae CN",
            "C:\\Program Files (x86)\\Trae CN",
            path.join(os.homedir(), "AppData", "Local", "Programs", "Trae CN"),
            "D:\\install\\Trae CN",
        ];
    return candidates.some((item) => {
        try { return fs.existsSync(item); } catch (error) { return false; }
    });
}

/** 只看不改：当前配置和我们期望的差在哪。 */
function inspect(desired) {
    const file = resolveTarget(settingsPath());
    const loaded = readFileSafe(file);
    if (!loaded.exists) {
        const want0 = desiredServer(desired);
        return {
            ok: true, matches: false, file, changes: ["文件不存在，开启时会自动创建"],
            mcp: { url: want0.url, server: SERVER_KEY, hasFile: false, currentUrl: "" },
        };
    }
    let root;
    try {
        root = parseRoot(loaded.text);
    } catch (error) {
        return { ok: false, error: error.message, file };
    }
    const servers = root.mcpServers || {};
    const ours = servers[SERVER_KEY];
    const want = desiredServer(desired);
    const changes = [];
    if (!ours) {
        changes.push(`mcpServers.${SERVER_KEY}（不存在）`);
    } else if (!sameServer(ours, want)) {
        if (String(ours.url || "") !== want.url) changes.push("MCP 地址");
        if (String((ours.headers || {}).Authorization || "") !== want.headers.Authorization) {
            changes.push("MCP 凭据");
        }
        // Trae 条目没有 type 字段，不做传输类型比对
        if (ours.disabled === true) changes.push("当前是禁用状态");
        if (!changes.length) changes.push("配置细节不一致");
    }
    return {
        ok: true, matches: changes.length === 0, file, changes,
        mcp: {
            url: want.url,
            server: SERVER_KEY,
            hasFile: loaded.exists,
            currentUrl: ours ? String(ours.url || "") : "",
        },
    };
}

/** 写入（或更新）我们那一条 MCP server，其它 server 原样保留。 */
function apply(desired, baseDir) {
    const file = resolveTarget(settingsPath());
    const loaded = readFileSafe(file);
    const before = loaded.exists ? loaded.text : "{\n  \"mcpServers\": {}\n}\n";
    const root = parseRoot(before);
    const servers = { ...(root.mcpServers || {}) };
    const prev = servers[SERVER_KEY];
    const want = desiredServer(desired);

    if (prev && sameServer(prev, want)) {
        return { changed: false, file, backupPath: "" };
    }

    servers[SERVER_KEY] = want;
    const next = JSON.stringify({ ...root, mcpServers: servers }, null, 2) + "\n";
    if (next === before) return { changed: false, file, backupPath: "" };

    // 1) 写前重读比对：读到写之间别人改过就放弃
    const again = readFileSafe(file);
    if ((again.text || "") !== (loaded.text || "")) {
        throw new Error("配置文件在这期间被改动过，已放弃写入，请重试");
    }

    // 2) 备份（首次接管时同时留一份干净快照）
    const backupPath = loaded.exists ? backupOnce(baseDir, before) : "";
    if (loaded.exists) ensureSnapshot(baseDir, before);

    // 3) 原子写
    writeFileAtomic(file, next, loaded.mode || 0o644);

    // 4) 写后校验
    const check = parseRoot(readFileSafe(file).text);
    if (!sameServer((check.mcpServers || {})[SERVER_KEY], want)) {
        if (backupPath) {
            try { writeFileAtomic(file, before, loaded.mode || 0o644); } catch (error) { /* 尽力 */ }
        }
        throw new Error("写入后回读对不上，已回滚，请重试");
    }

    // 5) 记录"我们加了什么、原来是什么"
    const prevState = readState(baseDir);
    writeState(baseDir, {
        appliedAt: new Date().toISOString(),
        file,
        backupPath,
        serverExistedBefore: Boolean(prev),
        previousServer: prev || null,
        wroteHash: sha(next),
        keyMasked: mask(desired.authToken),
    });
    return { changed: true, file, backupPath };
}

/**
 * 撤销：把我们那一条精确摘掉。
 *
 * 原本就有同名的（用户自己配过 OpenViking）→ 还原成接管前的那一条；
 * 原本没有 → 整条删除。其它 server 一律不动。
 */
function rollback(baseDir) {
    const file = resolveTarget(settingsPath());
    const loaded = readFileSafe(file);
    if (!loaded.exists) throw new Error("没有可用的配置，也没记录过写入");

    const before = loaded.text;
    const root = parseRoot(before);
    const servers = { ...(root.mcpServers || {}) };
    if (!servers[SERVER_KEY]) {
        writeState(baseDir, {});
        return { restored: true, file, mode: "nothing" };
    }

    const state = readState(baseDir);
    // 没接管过就什么都不做——配置里若已有同名条目，那是用户自己的
    if (!state.appliedAt) {
        return { restored: true, file, mode: "nothing" };
    }
    if (state.serverExistedBefore && state.previousServer) {
        servers[SERVER_KEY] = state.previousServer;      // 还原成用户原来那条
    } else {
        delete servers[SERVER_KEY];                       // 我们加的，删掉
    }
    const next = JSON.stringify({ ...root, mcpServers: servers }, null, 2) + "\n";
    if (next === before) {
        writeState(baseDir, {});
        return { restored: true, file, mode: "withdraw", changed: false };
    }
    writeFileAtomic(file, next, loaded.mode || 0o644);
    writeState(baseDir, {});
    return { restored: true, file, mode: "withdraw", changed: true };
}

function modelRefs() {
    return [];
}

module.exports = {
    id: CLIENT.id, name: CLIENT.name, restart: CLIENT.restart, hint: CLIENT.hint,
    // 这个客户端管的是 MCP 配置，不是模型配置
    kind: "mcp",
    // 切记忆归属时 MCP 的钥匙也要换：团队归属要换成团队记忆用户的 OV 钥匙，
    // 否则记忆会继续写进个人空间（实测确认过的坑）
    identitySwitch: "app",
    settingsPath, configDir, detectInstalled, inspect, apply, rollback, modelRefs,
    listBackups: (baseDir) => listBackups(baseDir),
};
