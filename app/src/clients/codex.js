/* Codex 配置写入器（config.toml）
 *
 * 为什么不用 TOML 解析库：解析后再序列化会把**注释和段落顺序**全部重排，
 * 用户那 140 多行配置（MCP、插件、项目信任等）会被搅乱。这里采用"按行手术"：
 * 只改目标段落里的目标键，其余行逐字节保留（magpie 处理 YAML 用的也是这招）。
 *
 * 我们要写的东西：
 *   顶层  model_provider = "openviking"
 *   顶层  model          = <控制台下发的模型>
 *   段落  [model_providers.openviking]
 *           name = "OpenViking"
 *           base_url = "<网关>/v1"          ← Codex 只吃 Responses 协议，地址要带 /v1
 *           wire_api = "responses"
 *           requires_openai_auth = true
 *           experimental_bearer_token = "<身份钥匙 ovgw_>"
 *           http_headers = { "X-OpenViking-Upstream-Key" = "<厂商钥匙 sk-…>" }
 *
 * 用户原有的 [model_providers.custom] 等段落一律不动，想回退改一行 model_provider 即可。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const PROVIDER_ID = "openviking";
// 自建模型目录：只列网关支持的模型。字段是实测出来的"最小必填集"（少一个 Codex 就拒绝）。
const CATALOG_DIR = "model-catalogs";
const CATALOG_PREFIX = "openviking-";
const REASONING_LEVELS = [
    { effort: "low", description: "Fast responses with lighter reasoning" },
    { effort: "medium", description: "Balances speed and reasoning depth" },
    { effort: "high", description: "Greater reasoning depth for complex problems" },
];
const PROVIDER_SECTION = `model_providers.${PROVIDER_ID}`;
const HEADER_NAME = "X-OpenViking-Upstream-Key";
const KEEP_BACKUPS = 10;

const CLIENT = {
    id: "codex",
    name: "Codex",
    restart: "required",
    hint: "必须重启 Codex 才会读到新配置",
};

function settingsPath() {
    const override = process.env.OV_CODEX_CONFIG;
    if (override) return override;
    return path.join(os.homedir(), ".codex", "config.toml");
}

function backupsDir(baseDir) { return path.join(baseDir, "snapshots"); }

/** 接管前的原始快照：每个客户端固定一份，首次接管时写，之后不再新增。 */
function snapshotPath(baseDir) { return path.join(backupsDir(baseDir), "codex-config.toml"); }

function looksOurs(text) {
    return String(text || "").includes(`[${PROVIDER_SECTION}]`);
}

/**
 * 快照必须是"我们改之前"的干净原件：
 * 已有就复用；文件已含我们的痕迹则从旧 backups/ 里找最早的干净一份；都找不到就返回空串。
 */
function ensureSnapshot(baseDir, text) {
    const file = snapshotPath(baseDir);
    if (fs.existsSync(file)) return file;

    let source = text;
    let dirty = false;
    if (looksOurs(text)) {
        const legacy = findLegacyOriginal(baseDir);
        if (legacy) source = legacy;
        else dirty = true;
    }
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, source, "utf8");
    if (dirty) fs.writeFileSync(file + ".dirty", "dirty\n", "utf8");
    return file;
}

function findLegacyOriginal(baseDir) {
    const dir = path.join(baseDir, "backups");
    try {
        const candidates = fs.readdirSync(dir)
            .filter((name) => name.startsWith("codex-config-") && name.endsWith(".toml"))
            .sort();
        for (const name of candidates) {
            const text = fs.readFileSync(path.join(dir, name), "utf8");
            if (!looksOurs(text)) return text;
        }
    } catch (error) { /* 没有旧备份 */ }
    return "";
}
function statePath(baseDir) { return path.join(baseDir, "state", "codex.json"); }

function nowStamp() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-` +
        `${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
}

function sha(text) { return crypto.createHash("sha256").update(text).digest("hex"); }

function mask(value, keep = 8) {
    const text = String(value || "");
    if (!text) return "";
    if (text.length <= keep + 4) return text.slice(0, 4) + "…";
    return text.slice(0, keep) + "…" + text.slice(-4);
}

/* ---------- TOML 值的写法 ---------- */

function tomlString(value) {
    const text = String(value ?? "");
    return `"${text.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
}

/** 从 TOML 行里取出值（够用即可：本工具只处理自己写的简单值）。 */
function readValue(rawLine) {
    const line = String(rawLine || "").trim();
    const eq = line.indexOf("=");
    if (eq < 0) return "";
    let value = line.slice(eq + 1).trim();
    if (value.startsWith("#")) return "";
    // 去掉行尾注释（引号内的 # 不算）
    let inString = false;
    let out = "";
    for (let i = 0; i < value.length; i += 1) {
        const ch = value[i];
        if (ch === '"' && value[i - 1] !== "\\") inString = !inString;
        if (ch === "#" && !inString) break;
        out += ch;
    }
    value = out.trim();
    if (value.startsWith('"') && value.endsWith('"')) {
        return value.slice(1, -1).replace(/\\"/g, '"').replace(/\\\\/g, "\\");
    }
    return value;
}

/* ---------- 按行手术 ---------- */

function isSectionHeader(line) { return /^\s*\[/.test(line); }
function isEmptyOrComment(line) { const t = line.trim(); return !t || t.startsWith("#"); }

/** 把文件切成：顶层行 + 若干段落。段落保持原始行，便于逐字节保留。 */
function parse(lines) {
    const top = [];
    const sections = [];
    let current = null;
    for (const line of lines) {
        if (isSectionHeader(line)) {
            current = { header: line, name: line.trim().replace(/^\[+|\]+$/g, ""), lines: [line] };
            sections.push(current);
            continue;
        }
        if (current) current.lines.push(line);
        else top.push(line);
    }
    return { top, sections };
}

function findSection(parsed, name) {
    return parsed.sections.find((item) => item.name === name) || null;
}

/** 在"键值行"里找某个键（允许带空格），返回行号或 -1。 */
function findKeyLine(lines, key) {
    for (let i = 0; i < lines.length; i += 1) {
        const t = lines[i].trim();
        if (!t || t.startsWith("#")) continue;
        const eq = t.indexOf("=");
        if (eq < 0) continue;
        if (t.slice(0, eq).trim() === key) return i;
    }
    return -1;
}

function setKeyInLines(lines, key, rawValue) {
    const out = lines.slice();
    const index = findKeyLine(out, key);
    if (index >= 0) out[index] = `${key} = ${rawValue}`;
    else {
        // 插到段落最后一个非空行之后，避免把结尾空行挤乱
        let lastContent = out.length - 1;
        while (lastContent > 0 && !out[lastContent].trim()) lastContent -= 1;
        out.splice(lastContent + 1, 0, `${key} = ${rawValue}`);
    }
    return out;
}

function render(parsed) {
    const out = parsed.top.slice();
    for (const section of parsed.sections) out.push(...section.lines);
    // 保证文件以单个换行结尾
    while (out.length && !out[out.length - 1].trim()) out.pop();
    return out.join("\n") + "\n";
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
            .filter((n) => n.startsWith("codex-config-") && n.endsWith(".toml"))
            .sort().reverse()
            .map((n) => ({ name: n, path: path.join(dir, n) }));
    } catch (error) { return []; }
}

function pruneBackups(baseDir) {
    const list = listBackups(baseDir).filter((i) => !i.name.includes("before-rollback"));
    for (const item of list.slice(KEEP_BACKUPS)) {
        try { fs.unlinkSync(item.path); } catch (error) { /* 忽略 */ }
    }
}

/* ---------- 期望值 ---------- */

function codexBaseUrl(gatewayUrl) {
    const base = String(gatewayUrl || "").replace(/\/+$/, "");
    return base.endsWith("/v1") ? base : base + "/v1";
}

/** 把选中的模型渲染成 Codex 认的 catalog 条目。 */
function catalogEntry(modelId) {
    return {
        slug: modelId,
        display_name: modelId,
        description: `OpenViking gateway model ${modelId}`,
        supported_reasoning_levels: REASONING_LEVELS,
        shell_type: "shell_command",
        visibility: "list",
        supported_in_api: true,
        priority: 1000,
        support_verbosity: false,
        truncation_policy: { mode: "tokens", limit: 10000 },
        experimental_supported_tools: [],
        base_instructions: "You are a coding agent. You and the user share one workspace.",
    };
}

function catalogPath() {
    return path.join(path.dirname(settingsPath()), CATALOG_DIR);
}

function listCatalogs() {
    try {
        return fs.readdirSync(catalogPath())
            .filter((name) => name.startsWith(CATALOG_PREFIX) && name.endsWith(".json"))
            .sort().reverse()
            .map((name) => path.join(catalogPath(), name));
    } catch (error) { return []; }
}

/**
 * 写一份只含"选中模型"的 catalog，返回相对 config.toml 的路径。
 * 旧的 OV catalog 顺手清掉，避免越攒越多。
 */
function writeCatalog(modelIds) {
    if (!Array.isArray(modelIds) || !modelIds.length) return "";
    const dir = catalogPath();
    fs.mkdirSync(dir, { recursive: true });
    const name = `${CATALOG_PREFIX}${Date.now().toString(36)}.json`;
    fs.writeFileSync(path.join(dir, name),
        JSON.stringify({ models: modelIds.map(catalogEntry) }, null, 2) + "\n", "utf8");
    for (const old of listCatalogs().filter((item) => path.basename(item) !== name)) {
        try { fs.unlinkSync(old); } catch (error) { /* 忽略 */ }
    }
    return `${CATALOG_DIR}/${name}`;
}

function desiredValues(desired) {
    const model = (desired.models && desired.models.default) || "";
    return {
        top: {
            model_provider: tomlString(PROVIDER_ID),
            ...(model ? { model: tomlString(model) } : {}),
        },
        section: {
            name: tomlString("OpenViking"),
            base_url: tomlString(codexBaseUrl(desired.baseUrl)),
            wire_api: tomlString("responses"),
            requires_openai_auth: "true",
            experimental_bearer_token: tomlString(desired.authToken),
            http_headers: `{ ${tomlString(HEADER_NAME)} = ${tomlString(desired.upstreamKey)} }`,
        },
    };
}

/* ---------- 只看不改 ---------- */

function readFile(file) {
    try {
        return { exists: true, text: fs.readFileSync(file, "utf8") };
    } catch (error) {
        if (error.code === "ENOENT") return { exists: false, text: "" };
        throw new Error(`读不到配置文件：${error.message}`);
    }
}

function inspect(desired) {
    const file = settingsPath();
    let loaded;
    try { loaded = readFile(file); }
    catch (error) { return { ...CLIENT, file, ok: false, error: error.message, exists: false }; }

    const parsed = parse(loaded.text.split(/\r?\n/));
    const want = desiredValues(desired);
    const current = {
        modelProvider: "", model: "",
        sectionExists: Boolean(findSection(parsed, PROVIDER_SECTION)),
        baseUrl: "", wireApi: "", upstreamKey: mask(""), hasToken: false,
    };
    current.modelProvider = readValue((parsed.top.find((l) => /^\s*model_provider\s*=/.test(l)) || ""));
    current.model = readValue((parsed.top.find((l) => /^\s*model\s*=/.test(l)) || ""));

    const section = findSection(parsed, PROVIDER_SECTION);
    if (section) {
        const get = (key) => readValue(section.lines[findKeyLine(section.lines, key)] || "");
        current.baseUrl = get("base_url");
        current.wireApi = get("wire_api");
        current.hasToken = Boolean(get("experimental_bearer_token"));
        const headerLine = section.lines[findKeyLine(section.lines, "http_headers")] || "";
        const m = headerLine.match(/"[^"]*"\s*=\s*"([^"]*)"/g);
        // 取我们那条头的值（可能不在第一个）
        for (const pair of m || []) {
            if (pair.toLowerCase().includes(HEADER_NAME.toLowerCase())) {
                current.upstreamKey = mask(pair.split("=").pop().replace(/"/g, "").trim());
            }
        }
    }

    const changes = [];
    const push = (label, key, from, to) => changes.push({ label, key, from: from || "（未设置）", to });
    if (current.modelProvider !== PROVIDER_ID) {
        push("模型供应商", "model_provider", current.modelProvider, PROVIDER_ID);
    }
    const model = desired.models && desired.models.default;
    if (model && current.model !== model) push("默认模型", "model", current.model, model);
    if (!current.sectionExists) push("供应商段落", PROVIDER_SECTION, "（不存在）", "新建");
    else {
        const wantBase = codexBaseUrl(desired.baseUrl);
        if (current.baseUrl !== wantBase) push("网关地址", "base_url", current.baseUrl, wantBase);
        if (current.wireApi !== "responses") push("协议", "wire_api", current.wireApi, "responses");
        if (!current.hasToken) push("身份钥匙", "experimental_bearer_token", "（未设置）", mask(desired.authToken));
        if (!current.upstreamKey) push("厂商钥匙", "http_headers", "（未设置）", mask(desired.upstreamKey));
    }

    // 模型目录：控制台选中了模型就要有一份对应的 catalog
    const wantModels = desired.models && desired.models.models;
    if (Array.isArray(wantModels) && wantModels.length) {
        let haveSlugs = [];
        try {
            const rel = (function () {
                const line = parsed.top.find((l) => /^\s*model_catalog_json\s*=/.test(l)) || "";
                return readValue(line);
            })();
            if (rel) {
                const file = path.join(path.dirname(settingsPath()), rel);
                const parsedCat = JSON.parse(fs.readFileSync(file, "utf8"));
                haveSlugs = (parsedCat.models || []).map((m) => m.slug);
            }
        } catch (error) { haveSlugs = []; }
        const same = haveSlugs.length === wantModels.length
            && wantModels.every((id) => haveSlugs.includes(id));
        if (!same) {
            push("模型目录", "model_catalog_json",
                 haveSlugs.length ? `${haveSlugs.length} 个` : "（无）", `${wantModels.length} 个`);
        }
    }

    return { ...CLIENT, file, ok: true, exists: loaded.exists, current, changes,
             matches: changes.length === 0 };
}

/* ---------- 写入 ---------- */

function apply(desired, baseDir, options) {
    const opts = options || {};
    // opts.target：显式目标文件，测试与非默认安装路径用（默认 ~/.codex/config.toml）
    const file = opts.target || settingsPath();
    if (!desired || !desired.baseUrl) throw new Error("缺少网关地址，无法写入");
    if (!desired.authToken) throw new Error("缺少身份钥匙（ovgw_），无法写入");
    // 没装过 Codex 的机器上 ~/.codex 可能不存在，先建出来再写
    fs.mkdirSync(path.dirname(file), { recursive: true });

    const loaded = readFile(file);
    const beforeText = loaded.text;
    const parsed = parse(beforeText.split(/\r?\n/));
    const want = desiredValues(desired);

    const beforeTop = {};
    for (const key of Object.keys(want.top)) {
        const line = parsed.top.find((l) => new RegExp(`^\\s*${key}\\s*=`).test(l)) || "";
        beforeTop[key] = line ? line.slice(line.indexOf("=") + 1).trim() : null;
    }
    const beforeSection = findSection(parsed, PROVIDER_SECTION);
    const beforeSectionKeys = {};
    if (beforeSection) {
        for (const key of Object.keys(want.section)) {
            const idx = findKeyLine(beforeSection.lines, key);
            beforeSectionKeys[key] = idx >= 0 ? beforeSection.lines[idx].slice(
                beforeSection.lines[idx].indexOf("=") + 1).trim() : null;
        }
    }

    // 改顶层
    for (const [key, raw] of Object.entries(want.top)) {
        const idx = parsed.top.findIndex((l) => new RegExp(`^\\s*${key}\\s*=`).test(l));
        const cleaned = raw;
        if (idx >= 0) parsed.top[idx] = `${key} = ${cleaned}`;
        else {
            // 插到顶层最后一个非空行之后
            let last = parsed.top.length - 1;
            while (last >= 0 && !parsed.top[last].trim()) last -= 1;
            parsed.top.splice(last + 1, 0, `${key} = ${cleaned}`);
        }
    }

    // 改（或新建）供应商段落
    let section = findSection(parsed, PROVIDER_SECTION);
    if (!section) {
        section = { header: `[${PROVIDER_SECTION}]`,
                    name: PROVIDER_SECTION,
                    lines: [`[${PROVIDER_SECTION}]`] };
        parsed.sections.push(section);
    }
    for (const [key, raw] of Object.entries(want.section)) {
        section.lines = setKeyInLines(section.lines, key, raw);
    }

    // 选中了模型 → 生成 OV 专属 catalog，并让顶层 model_catalog_json 指向它
    const selected = desired.models && desired.models.models;
    let catalogRel = "";
    if (Array.isArray(selected) && selected.length) {
        catalogRel = writeCatalog(selected);
        if (catalogRel) {
            const idx = parsed.top.findIndex((line) => /^\s*model_catalog_json\s*=/.test(line));
            if (idx >= 0) parsed.top[idx] = `model_catalog_json = ${tomlString(catalogRel)}`;
            else parsed.top.push(`model_catalog_json = ${tomlString(catalogRel)}`);
        }
    }

    const nextText = render(parsed);
    if (nextText === beforeText) {
        return { changed: false, file, backupPath: "" };
    }

    if (typeof opts._beforeWrite === "function") opts._beforeWrite();

    // 写前重读：防并发覆盖
    const reread = readFile(file);
    if (sha(reread.text) !== sha(beforeText)) {
        throw new Error("配置文件在你确认之后被改动过，为安全起见已放弃写入，请重新预览");
    }

    // 只在首次接管时存一份原始快照，之后不再产生新备份
    const backupPath = loaded.exists ? ensureSnapshot(baseDir, beforeText) : "";

    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, nextText, "utf8");
    fs.renameSync(temp, file);

    // 写后校验：重新解析一遍确认目标键都在
    const check = parse(fs.readFileSync(file, "utf8").split(/\r?\n/));
    const checkSection = findSection(check, PROVIDER_SECTION);
    const problems = [];
    const topOf = (key) => readValue(check.top.find((l) => new RegExp(`^\\s*${key}\\s*=`).test(l)) || "");
    if (topOf("model_provider") !== PROVIDER_ID) problems.push("model_provider");
    for (const key of Object.keys(want.top)) {
        if (key === "model_provider") continue;
        if (topOf(key) !== readValue(`${key} = ${want.top[key]}`)) problems.push(key);
    }
    if (!checkSection) problems.push(`[${PROVIDER_SECTION}]`);
    else {
        for (const [key, raw] of Object.entries(want.section)) {
            const idx = findKeyLine(checkSection.lines, key);
            if (idx < 0 || checkSection.lines[idx].slice(checkSection.lines[idx].indexOf("=") + 1).trim()
                !== raw) problems.push(key);
        }
    }
    if (problems.length) {
        if (backupPath) {
            try {
                const tempBack = file + ".ovagent-restore";
                fs.writeFileSync(tempBack, beforeText, "utf8");
                fs.renameSync(tempBack, file);
            } catch (error) { /* 尽力而为 */ }
        }
        throw new Error(`写入后校验失败（${problems.join("、")}），已自动还原`);
    }

    writeState(baseDir, {
        file,
        appliedAt: new Date().toISOString(),
        backupPath,
        sectionExisted: Boolean(beforeSection),
        top: beforeTop,
        sectionKeys: beforeSectionKeys,
    });
    return { changed: true, file, backupPath };
}

/* ---------- 还原 ---------- */

function rollback(baseDir, backupPath) {
    const file = settingsPath();
    const state = readState(baseDir);

    // 精确回填：把顶层键与段落键还原成原值；段落是我们新建的就整段删掉
    if (!backupPath && state.appliedAt) {
        const loaded = readFile(file);
        if (loaded.exists) {
            const parsed = parse(loaded.text.split(/\r?\n/));
            for (const [key, raw] of Object.entries(state.top || {})) {
                const regex = new RegExp(`^\\s*${key}\\s*=`);
                const idx = parsed.top.findIndex((l) => regex.test(l));
                if (raw === null) {
                    if (idx >= 0) parsed.top.splice(idx, 1);
                } else if (idx >= 0) {
                    parsed.top[idx] = `${key} = ${raw}`;
                } else {
                    parsed.top.push(`${key} = ${raw}`);
                }
            }
            let section = findSection(parsed, PROVIDER_SECTION);
            if (section && state.sectionExisted === false) {
                parsed.sections = parsed.sections.filter((s) => s.name !== PROVIDER_SECTION);
            } else if (section) {
                for (const [key, raw] of Object.entries(state.sectionKeys || {})) {
                    if (raw === null) {
                        const idx = findKeyLine(section.lines, key);
                        if (idx >= 0) section.lines.splice(idx, 1);
                    } else {
                        section.lines = setKeyInLines(section.lines, key, raw);
                    }
                }
            }
            const temp = file + ".ovagent-tmp";
            fs.writeFileSync(temp, render(parsed), "utf8");
            fs.renameSync(temp, file);
            writeState(baseDir, {});
            return { restored: true, file, mode: "keys" };
        }
    }

    // 没有可回填的记录时：整文件回到最初那份干净快照
    const snap = snapshotPath(baseDir);
    if (!backupPath && fs.existsSync(snap)) {
        const temp = file + ".ovagent-tmp";
        fs.writeFileSync(temp, fs.readFileSync(snap, "utf8"), "utf8");
        fs.renameSync(temp, file);
        writeState(baseDir, {});
        return { restored: true, file, mode: "snapshot", from: snap };
    }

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

/** 读出当前配置里的默认模型名（Codex 只有一个 model 键）。 */
function modelRefs() {
    let loaded;
    try { loaded = readFile(settingsPath()); } catch (error) { return []; }
    const parsed = parse(loaded.text.split(/\r?\n/));
    const line = parsed.top.find((l) => /^\s*model\s*=/.test(l)) || "";
    const value = readValue(line);
    return value ? [value] : [];
}

module.exports = {
    id: CLIENT.id, name: CLIENT.name, restart: CLIENT.restart, hint: CLIENT.hint, settingsPath,
    modelRefs,
    detectInstalled, inspect, apply, rollback, listBackups, codexBaseUrl,
};
