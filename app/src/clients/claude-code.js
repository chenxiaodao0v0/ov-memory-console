/* Claude Code 配置写入器
 *
 * 安全铁律（借鉴 magpie 的写入引擎）：
 *   1. 原文件解析失败 → 立刻停，绝不覆盖
 *   2. 没有任何字段需要变 → 不写（避免无意义触发客户端重载）
 *   3. 写前按字节备份；备份保留最近 N 份
 *   4. 「写前重读比对」：读到写之间文件被别人改过，放弃写入（防并发覆盖）
 *   5. 临时文件 + 改名（原子写）；软链解析到真实目标；权限沿用原文件
 *   6. 写完回读校验；对不上自动把备份放回去
 *   7. stash 记录"我们改了哪些键、原值是什么"，还原只回填这些键
 *
 * 写哪些键（全部来自控制台下发的期望态，App 不自己发明）：
 *   env.ANTHROPIC_BASE_URL              网关地址
 *   env.ANTHROPIC_AUTH_TOKEN            身份钥匙 ovgw_
 *   env.ANTHROPIC_CUSTOM_HEADERS        里面挂 X-OpenViking-Upstream-Key: 厂商钥匙
 *   env.ANTHROPIC_MODEL                 默认模型（可选）
 *   env.ANTHROPIC_DEFAULT_SONNET_MODEL  sonnet 档模型（可选）
 *   env.ANTHROPIC_DEFAULT_OPUS_MODEL    opus 档模型（可选）
 *   env.ANTHROPIC_DEFAULT_HAIKU_MODEL   haiku 档模型（可选）
 *
 * 模型为什么要显式写：客户端默认会请求 `claude-sonnet-4-5` 这类名字，
 * 只能靠网关的别名表翻译；别名表里没有的名字（用户自己填的）会直接失败，
 * 而失败现场在成员机器上极难排查。写成网关真实存在的模型 id 更可靠。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const HEADER_NAME = "X-OpenViking-Upstream-Key";
const KEEP_BACKUPS = 10;

/** 模型档位 → Claude Code 的环境变量名 */
const SLOT_TO_ENV = {
    default: "ANTHROPIC_MODEL",
    sonnet: "ANTHROPIC_DEFAULT_SONNET_MODEL",
    opus: "ANTHROPIC_DEFAULT_OPUS_MODEL",
    haiku: "ANTHROPIC_DEFAULT_HAIKU_MODEL",
};

const SLOT_LABEL = {
    default: "默认模型",
    sonnet: "sonnet 档",
    opus: "opus 档",
    haiku: "haiku 档",
};

const CLIENT = {
    id: "claude-code",
    name: "Claude Code",
    restart: "new-session",
    hint: "改完开一个新会话即可，不用重启",
};

function settingsPath() {
    const override = process.env.OV_CLAUDE_SETTINGS;
    if (override) return override;
    return path.join(os.homedir(), ".claude", "settings.json");
}

function backupsDir(baseDir) {
    return path.join(baseDir, "snapshots");
}

/** 接管前的原始快照：每个客户端固定一份，首次接管时写，之后不再新增。 */
function snapshotPath(baseDir) {
    return path.join(backupsDir(baseDir), "claude-settings.json");
}

/** 这份内容里有没有我们写入过的痕迹？ */
function looksOurs(text) {
    return String(text || "").includes(HEADER_NAME) || String(text || "").includes("ANTHROPIC_CUSTOM_HEADERS");
}

/**
 * 确保快照存在（只建一次），且快照必须是"我们改之前"的干净原件。
 *
 * 三种情况：
 *   1. 已有快照 → 直接用（原件永不被覆盖）
 *   2. 文件干净（没有我们的痕迹）→ 存一份
 *   3. 文件已含我们的改动、又没快照 → 从旧版 backups/ 里找最早的一份当原件；
 *      找不到就返回空串，表示"这个客户端已经无法还原到原始状态"
 */
function ensureSnapshot(baseDir, text) {
    const file = snapshotPath(baseDir);
    if (fs.existsSync(file)) return file;

    let source = text;
    let dirty = false;
    if (looksOurs(text)) {
        const legacy = findLegacyOriginal(baseDir);
        if (legacy) source = legacy;      // 旧备份里有干净原件，优先用
        else dirty = true;                // 找不到就只能存当前内容，并诚实标记
    }
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, source, "utf8");
    if (dirty) {
        // 标记：这份快照可能已含我们的改动，还原后未必等于最初状态
        fs.writeFileSync(file + ".dirty", "此快照在建立时已包含本 App 的改动，可能不是最初配置\n", "utf8");
    }
    return file;
}

/** 旧版备份目录里最早的一份 = 最接近原始配置。 */
function findLegacyOriginal(baseDir) {
    const dir = path.join(baseDir, "backups");
    try {
        const candidates = fs.readdirSync(dir)
            .filter((name) => name.startsWith("claude-settings-") && name.endsWith(".json"))
            .sort();                                  // 文件名带时间戳，升序=最早
        for (const name of candidates) {
            const text = fs.readFileSync(path.join(dir, name), "utf8");
            if (!looksOurs(text)) return text;         // 只接受干净的
        }
    } catch (error) { /* 没有旧备份 */ }
    return "";
}

function statePath(baseDir) {
    return path.join(baseDir, "state", "claude-code.json");
}

function nowStamp() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-` +
        `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

function sha(text) {
    return crypto.createHash("sha256").update(text).digest("hex");
}

function mask(value, keep = 8) {
    const text = String(value || "");
    if (!text) return "";
    if (text.length <= keep + 4) return text.slice(0, 4) + "…";
    return text.slice(0, keep) + "…" + text.slice(-4);
}

function resolveTarget(file) {
    try { return fs.realpathSync(file); } catch (error) { return file; }
}

function parseHeaderLines(text) {
    return String(text || "")
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line) => {
            const index = line.indexOf(":");
            if (index <= 0) return [line, ""];
            return [line.slice(0, index).trim(), line.slice(index + 1).trim()];
        });
}

function buildHeaderText(existing, upstreamKey) {
    const entries = parseHeaderLines(existing);
    // 先无条件删掉我们那条旧的，再加新的（有就加、没有就不加）。
    // 之前 upstreamKey 为空时直接返回原文，导致换绑后旧钥匙残留 -> 401。
    const kept = entries.filter(([name]) => name.toLowerCase() !== HEADER_NAME.toLowerCase());
    if (upstreamKey) kept.push([HEADER_NAME, upstreamKey]);
    return kept.map(([name, value]) => `${name}: ${value}`).join("\n");
}

/** 这次要动哪些 env 键（模型档位按实际下发的来，没下发的不碰）。 */
function targetEnvKeys(desired) {
    // HEADER 必须无条件纳入比对：换绑/重开时若新凭据没有 upstreamKey，
    // 旧的那条 X-OpenViking-Upstream-Key 会留在文件里，导致网关 401。
    const keys = ["ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS"];
    for (const slot of Object.keys(desired.models || {})) {
        const envKey = SLOT_TO_ENV[slot];
        if (envKey && desired.models[slot]) keys.push(envKey);
    }
    return keys;
}

function readRaw(file) {
    try {
        const text = fs.readFileSync(file, "utf8");
        let mode = null;
        try { mode = fs.statSync(file).mode; } catch (error) { mode = null; }
        return { exists: true, text, mode };
    } catch (error) {
        if (error.code === "ENOENT") return { exists: false, text: "", mode: null };
        throw new Error(`读不到配置文件：${error.message}`);
    }
}

function parseRoot(text) {
    if (!text.trim()) return {};
    let root;
    try { root = JSON.parse(text); } catch (error) {
        throw new Error("配置文件不是合法 JSON，已停止写入（不会覆盖原文件）");
    }
    if (!root || typeof root !== "object" || Array.isArray(root)) {
        throw new Error("配置文件顶层不是对象，已停止写入");
    }
    return root;
}

function readRawOrThrow(file) {
    const raw = readRaw(file);
    return { ...raw, root: parseRoot(raw.text) };
}

/* ---------- stash ---------- */

function readState(baseDir) {
    try { return JSON.parse(fs.readFileSync(statePath(baseDir), "utf8")) || {}; }
    catch (error) { return {}; }
}

function writeState(baseDir, payload) {
    const file = statePath(baseDir);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const temp = file + ".tmp";
    fs.writeFileSync(temp, JSON.stringify(payload, null, 2), "utf8");
    fs.renameSync(temp, file);
}

/* ---------- 备份 ---------- */

function listBackups(baseDir) {
    const dir = backupsDir(baseDir);
    try {
        return fs.readdirSync(dir)
            .filter((name) => name.startsWith("claude-settings-") && name.endsWith(".json"))
            .sort().reverse()
            .map((name) => ({ name, path: path.join(dir, name) }));
    } catch (error) { return []; }
}

function pruneBackups(baseDir) {
    const list = listBackups(baseDir).filter((item) => !item.name.includes("before-rollback"));
    for (const item of list.slice(KEEP_BACKUPS)) {
        try { fs.unlinkSync(item.path); } catch (error) { /* 删不掉就算了 */ }
    }
}

/* ---------- 只看不改 ---------- */

function inspect(desired) {
    const file = settingsPath();
    let loaded;
    try { loaded = readRawOrThrow(file); }
    catch (error) { return { ...CLIENT, file, ok: false, error: error.message, exists: false }; }

    const env = (loaded.root.env && typeof loaded.root.env === "object") ? loaded.root.env : {};
    const headerEntries = parseHeaderLines(env.ANTHROPIC_CUSTOM_HEADERS);
    const upstreamEntry = headerEntries.find(
        ([name]) => name.toLowerCase() === HEADER_NAME.toLowerCase());

    const current = {
        baseUrl: String(env.ANTHROPIC_BASE_URL || ""),
        authToken: mask(env.ANTHROPIC_AUTH_TOKEN),
        hasAuthToken: Boolean(env.ANTHROPIC_AUTH_TOKEN),
        upstreamKey: mask(upstreamEntry ? upstreamEntry[1] : ""),
        hasUpstreamKey: Boolean(upstreamEntry && upstreamEntry[1]),
        otherHeaderCount: headerEntries.filter(
            ([name]) => name.toLowerCase() !== HEADER_NAME.toLowerCase()).length,
        models: {},
    };
    for (const [slot, envKey] of Object.entries(SLOT_TO_ENV)) {
        current.models[slot] = String(env[envKey] || "");
    }

    const changes = [];
    if (desired.baseUrl && current.baseUrl !== desired.baseUrl) {
        changes.push({ key: "ANTHROPIC_BASE_URL", label: "网关地址",
                       from: current.baseUrl || "（未设置）", to: desired.baseUrl });
    }
    if (desired.authToken && env.ANTHROPIC_AUTH_TOKEN !== desired.authToken) {
        changes.push({ key: "ANTHROPIC_AUTH_TOKEN", label: "身份钥匙",
                       from: current.authToken || "（未设置）", to: mask(desired.authToken) });
    }
    if (desired.upstreamKey) {
        const existingValue = upstreamEntry ? upstreamEntry[1] : "";
        if (existingValue !== desired.upstreamKey) {
            changes.push({ key: HEADER_NAME, label: "厂商钥匙",
                           from: mask(existingValue) || "（未设置）", to: mask(desired.upstreamKey) });
        }
    }
    for (const [slot, model] of Object.entries(desired.models || {})) {
        const envKey = SLOT_TO_ENV[slot];
        if (!envKey || !model) continue;
        const before = String(env[envKey] || "");
        if (before !== model) {
            changes.push({ key: envKey, label: SLOT_LABEL[slot] || slot,
                           from: before || "（未设置）", to: model });
        }
    }

    return {
        ...CLIENT, file, ok: true, exists: loaded.exists, current, changes,
        matches: changes.length === 0,
    };
}

/* ---------- 写入 ---------- */

function apply(desired, baseDir, options) {
    const opts = options || {};
    // opts.target 是给测试/非默认安装路径用的显式出口；
    // 没有它，测试只能去改真实的 ~/.claude/settings.json。
    const file = opts.target || resolveTarget(settingsPath());
    if (!desired || !desired.baseUrl) throw new Error("缺少网关地址，无法写入");
    if (!desired.authToken) throw new Error("缺少身份钥匙（ovgw_），无法写入");
    // 同事机器上若从没装过 Claude Code，~/.claude 可能不存在；
    // 不建父目录会抛裸 ENOENT，看不出是"目录没有"还是"没权限"。
    fs.mkdirSync(path.dirname(file), { recursive: true });

    const loaded = readRawOrThrow(file);
    const root = JSON.parse(JSON.stringify(loaded.root));
    const beforeEnv = Object.assign({}, loaded.root.env || {});
    if (!root.env || typeof root.env !== "object" || Array.isArray(root.env)) root.env = {};

    root.env.ANTHROPIC_BASE_URL = desired.baseUrl;
    root.env.ANTHROPIC_AUTH_TOKEN = desired.authToken;
    // 无条件重写 header：有新的就替换那条、保留其它；没有就删掉那条，
    // 避免换绑后旧 upstream key 残留（网关会 401 Upstream API key is missing）。
    root.env.ANTHROPIC_CUSTOM_HEADERS = buildHeaderText(
        root.env.ANTHROPIC_CUSTOM_HEADERS, desired.upstreamKey || "");
    for (const [slot, model] of Object.entries(desired.models || {})) {
        const envKey = SLOT_TO_ENV[slot];
        if (envKey && model) root.env[envKey] = model;
    }

    const keys = targetEnvKeys(desired);
    const unchanged = keys.every((key) => beforeEnv[key] === root.env[key]);
    if (unchanged && loaded.exists) {
        return { changed: false, file, backupPath: "" };
    }

    if (typeof opts._beforeWrite === "function") opts._beforeWrite();

    // 写前重读：确认这期间没人动过
    const reread = readRaw(file);
    if (sha(reread.text) !== sha(loaded.text)) {
        throw new Error("配置文件在你确认之后被改动过，为安全起见已放弃写入，请重新预览");
    }

    // 只在首次接管时存一份原始快照，之后不再产生新备份
    const backupPath = loaded.exists ? ensureSnapshot(baseDir, loaded.text) : "";

    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, JSON.stringify(root, null, 2) + "\n", "utf8");
    if (loaded.mode != null) {
        try { fs.chmodSync(temp, loaded.mode); } catch (error) { /* Windows 上忽略 */ }
    }
    fs.renameSync(temp, file);

    // 写后校验；失败自动还原
    let problems = [];
    try {
        const verify = JSON.parse(fs.readFileSync(file, "utf8")).env || {};
        problems = keys.filter((key) => verify[key] !== root.env[key]);
    } catch (error) {
        problems = ["配置文件写入后无法解析"];
    }
    if (problems.length) {
        if (backupPath) {
            try {
                const tempBack = file + ".ovagent-restore";
                fs.writeFileSync(tempBack, loaded.text, "utf8");
                fs.renameSync(tempBack, file);
            } catch (error) { /* 尽力而为 */ }
        }
        throw new Error(`写入后校验失败（${problems.join("、")}），已自动还原` +
            (backupPath ? `，备份：${backupPath}` : ""));
    }

    // stash：只记我们动过的键的原值
    const state = readState(baseDir);
    const applied = Object.assign({}, state.applied || {});
    for (const key of keys) {
        if (!applied[key]) applied[key] = { before: beforeEnv[key] ?? null };
        applied[key].after = root.env[key];
    }
    writeState(baseDir, Object.assign({}, state, {
        file, appliedAt: new Date().toISOString(), backupPath, applied,
    }));

    return { changed: true, file, backupPath };
}

/* ---------- 还原 ---------- */

function rollback(baseDir, backupPath) {
    const state = readState(baseDir);
    const file = resolveTarget(settingsPath());

    // 优先精确回填：只还原我们动过的键，用户后来改的其它键保留
    const applied = state.applied || {};
    if (!backupPath && Object.keys(applied).length) {
        let loaded = null;
        try { loaded = readRawOrThrow(file); } catch (error) { loaded = null; }
        if (loaded) {
            const root = JSON.parse(JSON.stringify(loaded.root));
            if (!root.env || typeof root.env !== "object") root.env = {};
            for (const key of Object.keys(applied)) {
                const record = applied[key];
                if (!record) continue;
                if (record.before === null || record.before === undefined) delete root.env[key];
                else root.env[key] = record.before;
            }
            const temp = file + ".ovagent-tmp";
            fs.writeFileSync(temp, JSON.stringify(root, null, 2) + "\n", "utf8");
            fs.renameSync(temp, file);
            writeState(baseDir, {});
            return { restored: true, file, mode: "keys", keys: Object.keys(applied) };
        }
    }

    // 没有可回填的记录时：整文件回到最初那份干净快照（快照只在接管前拍一次，永不覆盖）
    const snap = snapshotPath(baseDir);
    if (!backupPath && fs.existsSync(snap)) {
        const temp = file + ".ovagent-tmp";
        fs.writeFileSync(temp, fs.readFileSync(snap, "utf8"), "utf8");
        fs.renameSync(temp, file);
        writeState(baseDir, {});
        return { restored: true, file, mode: "snapshot", from: snap };
    }

    // 再兜底：整文件回滚到某份备份
    let target = backupPath;
    if (!target) {
        const list = listBackups(baseDir);
        if (!list.length) throw new Error("没有可用的备份，也没有可回填的记录");
        target = list[0].path;
    }
    if (!fs.existsSync(target)) throw new Error(`备份不存在：${target}`);

    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, fs.readFileSync(target, "utf8"), "utf8");
    fs.renameSync(temp, file);
    writeState(baseDir, {});
    return { restored: true, file, mode: "file", from: target };
}

function detectInstalled() {
    const file = settingsPath();
    if (fs.existsSync(file)) return true;
    try { return fs.statSync(path.dirname(file)).isDirectory(); }
    catch (error) { return false; }
}

/** 读出当前配置里用了哪些模型名（用于和网关模型表对照）。 */
function modelRefs() {
    let loaded;
    try { loaded = readRawOrThrow(settingsPath()); } catch (error) { return []; }
    const env = (loaded.root.env && typeof loaded.root.env === "object") ? loaded.root.env : {};
    const names = new Set();
    for (const key of Object.values(SLOT_TO_ENV)) {
        const value = String(env[key] || "").trim();
        if (value) names.add(value);
    }
    return [...names];
}

module.exports = {
    id: CLIENT.id, name: CLIENT.name, restart: CLIENT.restart, hint: CLIENT.hint, settingsPath,
    modelRefs,
    detectInstalled, inspect, apply, rollback, listBackups,
};
