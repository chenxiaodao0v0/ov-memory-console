/* DSH（DeepSeek Harness）配置写入器
 *
 * 比 Claude Code / Codex 复杂，因为它要改**两个文件**，而且第一个是嵌套 YAML：
 *
 *   1. $DSH_HOME/profiles/<profile>/cordis.patch.yml
 *      找到 `- id: llm-pi-ai` 且 name 是 "@deepseek-ai/dsh-llm-pi-ai" 的那一条，
 *      改它 config.providers.openviking 里的四个键：
 *        displayName / apiKeyEnv / api / baseURL / headers（挂厂商钥匙）
 *
 *   2. $DSH_HOME/.credentials.yaml
 *      只动 refs.OPENVIKING_GATEWAY_KEY，其余 refs 与整段 records 原样保留。
 *      **桌面版只读这里**（不读 .env），所以这把钥匙必须写在这里。
 *
 * 刻意不碰的东西（都有理由）：
 *   - 模型列表（models）：用户自己挑的，动它容易让 DSH 启动报"模型不存在"
 *   - agent-default-model：默认模型由用户在 DSH 界面里选，写错会导致启动即失败
 *   - api 协议：已有值就沿用，不擅自把 openai-completions 改成 anthropic-messages
 *   - 其它 patch 条目、其它 refs、records 段
 *
 * 已知限制：DSH 启动和保存设置时会**重写** cordis.patch.yml，可能把我们写的
 * 条目覆盖掉。彻底解决要常驻监听 + 定期回写（见 docs/MAGPIE-ADOPTION.md #15/#9）。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const dshwithdraw = require("./dsh-withdraw");
const crypto = require("node:crypto");

const PLUGIN_ID = "llm-pi-ai";
const PLUGIN_NAME = "@deepseek-ai/dsh-llm-pi-ai";
const PROVIDER_KEY = "openviking";
const CRED_REF = "OPENVIKING_GATEWAY_KEY";
const HEADER_NAME = "X-OpenViking-Upstream-Key";
const DEFAULT_PROFILE = "desktop";
const KEEP_BACKUPS = 10;

const CLIENT = {
    id: "dsh",
    name: "DSH",
    // DSH 对 patch 与 credentials 都有 watch（凭据 watch 默认 100ms），
    // 外部改完配置后下一次请求即生效，不需要重启。
    restart: "none",
    hint: "下一次请求即生效；DSH 重写配置后再点一次「应用」补回",
};

/* ---------- 路径 ---------- */

function dshHome() {
    return process.env.DSH_HOME || path.join(os.homedir(), ".dsh");
}

function profileName() {
    return process.env.OV_DSH_PROFILE || DEFAULT_PROFILE;
}

function patchPath() {
    // 与 claude-code / codex 对齐：给一条环境变量覆盖，测试和非默认安装路径都用它。
    // 没有这条时，改 DSH 配置的代码在测试里会**写到真实的 ~/.dsh**。
    const override = process.env.OV_DSH_PATCH;
    if (override) return override;
    return path.join(dshHome(), "profiles", profileName(), "cordis.patch.yml");
}

function credPath() {
    return path.join(dshHome(), ".credentials.yaml");
}

function envPath() {
    return path.join(dshHome(), ".env");
}

function backupsDir(baseDir) { return path.join(baseDir, "snapshots"); }

/** 接管前的原始快照：每个文件固定一份，首次接管时写，之后不再新增。 */
function patchSnapshot(baseDir) { return path.join(backupsDir(baseDir), "dsh-patch.yml"); }
function credSnapshot(baseDir) { return path.join(backupsDir(baseDir), "dsh-credentials.yaml"); }

function looksOurs(text) {
    const body = String(text || "");
    // patch：有我们的供应商块；凭据库：有我们写的那条 ref（但原始文件本来也可能有，
    // 所以凭据库只认"值是我们写的"无法判断，按"存在 ref 就算干净"处理）
    return body.includes(`      ${PROVIDER_KEY}:`) || body.includes(`${PROVIDER_KEY}:\n`);
}

/**
 * 快照必须是"我们改之前"的干净原件。
 * patch 文件：含我们的供应商块就说明改过 → 从旧 backups/ 找最早干净一份。
 * 凭据库：本来就有 OPENVIKING_GATEWAY_KEY，无法区分，直接存（还原时按 stash 精确回填）。
 */
function ensureSnapshot(file, text, looksClean) {
    if (fs.existsSync(file)) return file;

    let source = text;
    let dirty = false;
    if (looksClean === "dsh-patch" && looksOurs(text)) {
        const legacy = findLegacyOriginal(file, "dsh-patch-");
        if (legacy) source = legacy;
        else dirty = true;
    }
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, source, "utf8");
    if (dirty) fs.writeFileSync(file + ".dirty", "dirty\n", "utf8");
    return file;
}

function findLegacyOriginal(snapshotFile, prefix) {
    const baseDir = path.dirname(path.dirname(snapshotFile));   // snapshots/ 的上一级
    const dir = path.join(baseDir, "backups");
    try {
        const candidates = fs.readdirSync(dir).filter((n) => n.startsWith(prefix)).sort();
        for (const name of candidates) {
            const text = fs.readFileSync(path.join(dir, name), "utf8");
            if (prefix === "dsh-patch-" && looksOurs(text)) continue;
            return text;
        }
    } catch (error) { /* 忽略 */ }
    return "";
}
function statePath(baseDir) { return path.join(baseDir, "state", "dsh.json"); }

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

/* ---------- YAML 行工具（够用即可，不追求完整 YAML 语义） ---------- */

const indentOf = (line) => /^(\s*)/.exec(line)[1].length;
const isBlankOrComment = (line) => {
    const t = String(line).trim();
    return !t || t.startsWith("#");
};

/** 找到指定插件那一条 patch 的行范围 [start, end)。 */
function findPatchEntry(lines, id, pluginName) {
    for (let i = 0; i < lines.length; i += 1) {
        const m = /^(\s*)-\s*id:\s*(.+?)\s*$/.exec(lines[i]);
        if (!m || m[2] !== id) continue;
        const dashIndent = m[1].length;
        // 找这一条的结束：下一个同缩进的 "- id:" 或文件尾
        let end = lines.length;
        for (let j = i + 1; j < lines.length; j += 1) {
            if (new RegExp(`^\\s{${dashIndent}}-\\s*id:`).test(lines[j])) { end = j; break; }
        }
        // 检查 name 是否匹配
        const nameLine = lines.slice(i, end).find((l) => /^\s*name:/.test(l));
        const name = nameLine ? nameLine.slice(nameLine.indexOf(":") + 1).trim().replace(/^["']|["']$/g, "") : "";
        if (name === pluginName) return { start: i, end };
    }
    return null;
}

/** 在 [start,end) 里找某个缩进的 key 行（如 providers:），返回行号。 */
function findKeyLineIn(lines, start, end, key, indent) {
    for (let i = start; i < end; i += 1) {
        const t = lines[i].trim();
        if (!t || t.startsWith("#")) continue;
        if (indentOf(lines[i]) !== indent) continue;
        if (t === `${key}:` || t.startsWith(`${key}: `)) return i;
    }
    return -1;
}

/** 某个 key 行管辖的子块范围 [line+1, childEnd)。 */
function childRange(lines, keyLine, end) {
    const parentIndent = indentOf(lines[keyLine]);
    let stop = keyLine + 1;
    for (let i = keyLine + 1; i < end; i += 1) {
        if (isBlankOrComment(lines[i])) { stop = i + 1; continue; }
        if (indentOf(lines[i]) <= parentIndent) break;
        stop = i + 1;
    }
    return { start: keyLine + 1, end: stop };
}

/** 在子块里设置一个标量键（存在就替换，不存在就追加到子块末尾）。 */
function setScalar(lines, rangeStart, rangeEnd, key, value) {
    for (let i = rangeStart; i < rangeEnd; i += 1) {
        const t = lines[i].trim();
        if (!t || t.startsWith("#")) continue;
        const m = /^([\w.\-]+):\s*(.*)$/.exec(t);
        if (m && m[1] === key) {
            const indent = indentOf(lines[i]);
            lines[i] = `${" ".repeat(indent)}${key}: ${value}`;
            return;
        }
    }
    // 追加：找到子块最后一个非空行
    let last = rangeEnd - 1;
    while (last >= rangeStart && isBlankOrComment(lines[last])) last -= 1;
    const indent = " ".repeat(indentOf(lines[Math.max(last, rangeStart - 1)] || "") + 2);
    lines.splice(last + 1, 0, `${indent}${key}: ${value}`);
}

/* ---------- 期望值 ---------- */

function desiredValues(desired) {
    // 协议：沿用已有值（不擅自改协议），没有才用 openai-completions
    const currentApi = String(desired.currentApi || "").trim();
    const api = currentApi === "anthropic-messages" ? "anthropic-messages" : "openai-completions";
    const base = String(desired.baseUrl || "").replace(/\/+$/, "");
    const baseURL = api === "anthropic-messages" ? base : (base.endsWith("/v1") ? base : base + "/v1");
    const single = String((desired.models && desired.models.default) || "").trim();
    const explicit = Array.isArray(desired.models && desired.models.models)
        ? desired.models.models.map((item) => String(item).trim()).filter(Boolean) : [];
    // 新建供应商时的初始模型列表：控制台钉死的列表 > 网关模型目录 > 单个默认模型。
    // 只用单个默认模型会让选择器里只有一个选项，而 DSH 记住的旧选择不在里面，
    // 于是出现"显示已选一个模型、但选择器里没有勾选"。
    const catalog = Array.isArray(desired.catalog) ? desired.catalog.filter(Boolean) : [];
    const seedModels = explicit.length ? explicit : (catalog.length ? catalog : (single ? [single] : []));
    return { api, baseURL, model: single, seedModels };
}

/* ---------- 从零搭建（新人第一次接入） ----------
 *
 * 老同事的配置里早就有 openviking provider，我们只需改几行。
 * 但**新装 DSH 的人**可能：
 *   - 根本没有 cordis.patch.yml（还没启动过）
 *   - 文件是空的 `[]`
 *   - 有文件但没有 `@deepseek-ai/dsh-llm-pi-ai` 这个条目
 *   - 有条目但没写 providers
 * 这四种都要能自己长出来，否则"一次配置"对新人不成立。
 */

/** 生成 openviking provider 块（缩进由调用方给）。 */
function providerBlockLines(indent, api, baseURL, upstreamKey, models) {
    const i0 = " ".repeat(indent);
    const i1 = " ".repeat(indent + 2);
    const i2 = " ".repeat(indent + 4);
    const lines = [
        `${i0}${PROVIDER_KEY}:`,
        `${i1}displayName: OpenViking`,
        `${i1}apiKeyEnv: ${CRED_REF}`,
        `${i1}api: ${api}`,
        `${i1}baseURL: ${baseURL}`,
        `${i1}headers:`,
        `${i2}${HEADER_NAME}: ${upstreamKey}`,
    ];
    const list = Array.isArray(models) ? models.filter(Boolean) : (models ? [models] : []);
    if (list.length) {
        lines.push(`${i1}models:`);
        for (const id of list) lines.push(`${i2}- id: ${id}`, `${i2}  name: ${id}`);
    }
    return lines;
}

/** 生成整条 patch 条目（含 providers 与 openviking 块）。 */
function entryLines(api, baseURL, upstreamKey, models) {
    return [
        `- id: ${PLUGIN_ID}`,
        `  name: "${PLUGIN_NAME}"`,
        `  config:`,
        `    providers:`,
        ...providerBlockLines(6, api, baseURL, upstreamKey, models),
    ];
}

/**
 * 替换 openviking 供应商下的 models 列表。
 * 模型列表是"这个客户端能选哪些"，由控制台按人选好后下发。
 */
function replaceModelsList(lines, providerLine, entryEnd, modelIds) {
    const keyIndent = " ".repeat(indentOf(lines[providerLine]) + 2);
    const itemIndent = " ".repeat(indentOf(lines[providerLine]) + 4);
    const block = childRange(lines, providerLine, entryEnd);
    const modelsLine = findKeyLineIn(lines, block.start, block.end, "models", 8);
    const rendered = modelIds.flatMap((id) => [`${itemIndent}- id: ${id}`, `${itemIndent}  name: ${id}`]);
    if (modelsLine >= 0) {
        const range = childRange(lines, modelsLine, entryEnd);
        lines.splice(range.start, range.end - range.start, ...rendered);
    } else {
        const tail = childRange(lines, providerLine, entryEnd);
        lines.splice(tail.end, 0, `${keyIndent}models:`, ...rendered);
    }
}

/**
 * 确保模型列表里**有**这个模型：已有就不动，没有就追加一条。
 *
 * 与 replaceModelsList 的区别是"只加不删"——同事手工挑过几十个模型时，
 * 整块替换会把它们冲掉，而 DSH 的模型选择器是他们日常在用的东西。
 */
function ensureModelInList(lines, providerLine, entryEnd, modelId) {
    const itemIndent = " ".repeat(indentOf(lines[providerLine]) + 4);
    const block = childRange(lines, providerLine, entryEnd);
    const modelsLine = findKeyLineIn(lines, block.start, block.end, "models", 8);
    const entry = [`${itemIndent}- id: ${modelId}`, `${itemIndent}  name: ${modelId}`];
    if (modelsLine < 0) {
        const keyIndent = " ".repeat(indentOf(lines[providerLine]) + 2);
        const tail = childRange(lines, providerLine, entryEnd);
        lines.splice(tail.end, 0, `${keyIndent}models:`, ...entry);
        return;
    }
    const range = childRange(lines, modelsLine, entryEnd);
    const pattern = new RegExp(`^\\s*-\\s*id:\\s*${modelId.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*$`);
    if (lines.slice(range.start, range.end).some((line) => pattern.test(line))) return;
    // 插在最后一条模型之后，不要插到列表尾部的空行后面（会留一个突兀的空行）
    let tail = range.end;
    while (tail > range.start && !lines[tail - 1].trim()) tail -= 1;
    lines.splice(tail, 0, ...entry);
}

/**
 * 把行数组整理成"一定含有 llm-pi-ai 条目"的样子。
 * 返回新的行数组；不做写入（写不写由调用方判断）。
 */
function ensureEntryLines(lines, want, upstreamKey) {
    const existing = findPatchEntry(lines, PLUGIN_ID, PLUGIN_NAME);
    if (existing) {
        // 有条目：看有没有 providers:
        if (findKeyLineIn(lines, existing.start, existing.end, "providers", 4) >= 0) return lines;
        // 找 config: 插 providers
        const configLine = findKeyLineIn(lines, existing.start, existing.end, "config", 2);
        const out = lines.slice();
        const block = [`    providers:`, ...providerBlockLines(6, want.api, want.baseURL, upstreamKey, want.seedModels)];
        if (configLine >= 0) out.splice(configLine + 1, 0, ...block);
        else out.splice(existing.end, 0, `  config:`, ...block);
        return out;
    }

    const out = lines.slice();
    const block = entryLines(want.api, want.baseURL, upstreamKey, want.seedModels);

    // 空数组 `[]`：直接替换
    const emptyIdx = out.findIndex((l) => l.trim() === "[]");
    if (emptyIdx >= 0) {
        out.splice(emptyIdx, 1, ...block);
        return out;
    }

    // 追加到末尾（前面补空行，YAML 里更清楚）
    let last = out.length - 1;
    while (last >= 0 && !out[last].trim()) last -= 1;
    if (last < 0) {
        out.splice(0, out.length, ...block);
    } else {
        out.splice(last + 1, 0, "", ...block);
    }
    return out;
}

/* ---------- 读取现状 ---------- */

function readFileSafe(file) {
    try { return { exists: true, text: fs.readFileSync(file, "utf8") }; }
    catch (error) {
        if (error.code === "ENOENT") return { exists: false, text: "" };
        throw new Error(`读不到 ${path.basename(file)}：${error.message}`);
    }
}

function parseProviderBlock(lines) {
    const entry = findPatchEntry(lines, PLUGIN_ID, PLUGIN_NAME);
    if (!entry) return { entry: null, providersLine: -1, providerLine: -1, api: "", baseURL: "", hasHeaders: false, upstreamKey: "" };
    const providersLine = findKeyLineIn(lines, entry.start, entry.end, "providers", 4);
    if (providersLine < 0) return { entry, providersLine: -1, providerLine: -1, api: "", baseURL: "", hasHeaders: false, upstreamKey: "" };
    const provLine = findKeyLineIn(lines, providersLine + 1, entry.end, PROVIDER_KEY, 6);
    if (provLine < 0) return { entry, providersLine, providerLine: -1, api: "", baseURL: "", hasHeaders: false, upstreamKey: "" };

    const block = childRange(lines, provLine, entry.end);
    const get = (key) => {
        for (let i = block.start; i < block.end; i += 1) {
            const m = /^([\w.\-]+):\s*(.*)$/.exec(lines[i].trim());
            if (m && m[1] === key) return m[2];
        }
        return "";
    };
    const headersLine = findKeyLineIn(lines, block.start, block.end, "headers", 8);
    let upstreamKey = "";
    if (headersLine >= 0) {
        const hr = childRange(lines, headersLine, block.end);
        for (let i = hr.start; i < hr.end; i += 1) {
            if (lines[i].trim().toLowerCase().startsWith(HEADER_NAME.toLowerCase() + ":")) {
                upstreamKey = lines[i].slice(lines[i].indexOf(":") + 1).trim().replace(/^["']|["']$/g, "");
            }
        }
    }
    return { entry, providersLine, providerLine: provLine, api: get("api"), baseURL: get("baseURL"),
             hasHeaders: headersLine >= 0, upstreamKey };
}

function readCredRef() {
    const loaded = readFileSafe(credPath());
    if (!loaded.exists) return { exists: false, value: "", hasRefs: false };
    const lines = loaded.text.split(/\r?\n/);
    const refsLine = lines.findIndex((l) => /^refs:\s*$/.test(l.trim()));
    if (refsLine < 0) return { exists: true, value: "", hasRefs: false };
    for (let i = refsLine + 1; i < lines.length; i += 1) {
        if (!lines[i].trim()) continue;
        if (indentOf(lines[i]) <= indentOf(lines[refsLine])) break;
        const m = /^([\w.\-/]+):\s*(.*)$/.exec(lines[i].trim());
        if (m && m[1] === CRED_REF) return { exists: true, value: m[2].replace(/^["']|["']$/g, ""), hasRefs: true };
    }
    return { exists: true, value: "", hasRefs: true };
}

/* ---------- 只看不改 ---------- */

function inspect(desired) {
    const file = patchPath();
    let loaded;
    try { loaded = readFileSafe(file); }
    catch (error) { return { ...CLIENT, file, ok: false, error: error.message, exists: false }; }

    const lines = loaded.text.split(/\r?\n/);
    const parsed = parseProviderBlock(lines);
    const want = desiredValues({ ...desired, currentApi: parsed.api });
    const cred = readCredRef();

    const changes = [];
    const push = (label, key, from, to) => changes.push({ label, key, from: from || "（未设置）", to });

    if (!parsed.entry) push("插件条目", "llm-pi-ai", "（不存在）", "将新建");
    else if (parsed.providerLine < 0) push("供应商段落", `providers.${PROVIDER_KEY}`, "（不存在）", "新建");
    else {
        if (parsed.api !== want.api) push("协议", "api", parsed.api, want.api);
        if (parsed.baseURL !== want.baseURL) push("网关地址", "baseURL", parsed.baseURL, want.baseURL);
        if (!parsed.hasHeaders || parsed.upstreamKey !== desired.upstreamKey) {
            push("厂商钥匙", HEADER_NAME, mask(parsed.upstreamKey), mask(desired.upstreamKey));
        }
        const wantModels = desired.models && desired.models.models;
        if (Array.isArray(wantModels) && wantModels.length) {
            const have = modelRefs();
            const same = have.length === wantModels.length
                && wantModels.every((id) => have.includes(id));
            if (!same) {
                push("模型列表", "models", `${have.length} 个`, `${wantModels.length} 个`);
            }
        }
    }
    if (!cred.value) push("凭据库", CRED_REF, "（未设置）", mask(desired.authToken));
    else if (cred.value !== desired.authToken) push("凭据库", CRED_REF, mask(cred.value), mask(desired.authToken));

    return { ...CLIENT, file, credFile: credPath(), ok: true, exists: loaded.exists,
             current: { api: parsed.api, baseURL: parsed.baseURL, upstreamKey: mask(parsed.upstreamKey),
                        hasCred: Boolean(cred.value) },
             changes, matches: changes.length === 0 };
}

/* ---------- 写入 ---------- */

function applyPatch(desired, baseDir, options) {
    const opts = options || {};
    const file = opts.target || patchPath();
    const loaded = readFileSafe(file);
    // 新人还没启动过 DSH 时文件可能不存在：当作空数组，我们自己长出来
    const before = loaded.exists ? loaded.text : "[]\n";
    let lines = before.split(/\r?\n/);

    const parsed0 = parseProviderBlock(lines);
    const want = desiredValues({ ...desired, currentApi: parsed0.api });
    // 控制台只给了"默认模型"时用它补列表；给了整份列表就按列表替换
    const wantModel = String((desired.models && desired.models.default) || "").trim();

    // 1) 先保证「插件条目 + providers 段」存在（缺哪层补哪层）
    lines = ensureEntryLines(lines, want, desired.upstreamKey);

    // 2) 重新定位，再补/改 openviking 块
    const parsed = parseProviderBlock(lines);
    if (!parsed.entry) {
        throw new Error(`无法在 ${path.basename(file)} 里创建插件条目：文件结构不是预期的 YAML 数组`);
    }

    if (parsed.providerLine < 0) {
        // 有 providers 段但没有 openviking：整块插进去
        lines.splice(parsed.providersLine + 1, 0,
            ...providerBlockLines(6, want.api, want.baseURL, desired.upstreamKey, want.seedModels));
    } else {
        const block = childRange(lines, parsed.providerLine, parsed.entry.end);
        // 只改这几个键；models 等其它键原样保留
        setScalar(lines, block.start, block.end, "displayName", "OpenViking");
        setScalar(lines, block.start, block.end, "apiKeyEnv", CRED_REF);
        setScalar(lines, block.start, block.end, "api", want.api);
        setScalar(lines, block.start, block.end, "baseURL", want.baseURL);

        // headers 段单独处理：有就替换/新增那一条头，没有就建
        let refreshed = childRange(lines, parsed.providerLine, parsed.entry.end);
        const headersLine = findKeyLineIn(lines, refreshed.start, refreshed.end, "headers", 8);
        if (headersLine >= 0) {
            const hr = childRange(lines, headersLine, parsed.entry.end);
            let found = false;
            for (let i = hr.start; i < hr.end; i += 1) {
                if (lines[i].trim().toLowerCase().startsWith(HEADER_NAME.toLowerCase() + ":")) {
                    lines[i] = `${" ".repeat(indentOf(lines[i]))}${HEADER_NAME}: ${desired.upstreamKey}`;
                    found = true;
                    break;
                }
            }
            if (!found) {
                const indent = " ".repeat(indentOf(lines[headersLine]) + 2);
                lines.splice(headersLine + 1, 0, `${indent}${HEADER_NAME}: ${desired.upstreamKey}`);
            }
        } else {
            refreshed = childRange(lines, parsed.providerLine, parsed.entry.end);
            const indent = " ".repeat(indentOf(lines[parsed.providerLine]) + 2);
            lines.splice(refreshed.end, 0,
                `${indent}headers:`, `${indent}  ${HEADER_NAME}: ${desired.upstreamKey}`);
        }

        // 模型列表：控制台按人下发后用新的替换（空数组视为"没下发"，保持原样）
        const selected = desired.models && desired.models.models;
        if (Array.isArray(selected) && selected.length) {
            replaceModelsList(lines, parsed.providerLine, parsed.entry.end, selected);
        } else if (wantModel) {
            // 只在**还没有 models 段**时补一个，避免把用户已有的列表撑成两个。
            // 曾经的写法是无条件追加默认模型：用户在 DSH 里明明只勾了一个，
            // 重写后文件里却变成两个（实测反馈）。默认模型本来也不靠这里生效——
            // agent-default-model 由用户在 DSH 里自己选，我们不写。
            const block = childRange(lines, parsed.providerLine, parsed.entry.end);
            const hasModels = findKeyLineIn(lines, block.start, block.end, "models", 8) >= 0;
            if (!hasModels) {
                ensureModelInList(lines, parsed.providerLine, parsed.entry.end, wantModel);
            }
        }
    }

    const next = lines.join("\n");
    if (next === before) {
        return { changed: false, file, backupPath: "", created: false,
                 providerCreated: false };
    }

    const backupPath = loaded.exists ? ensureSnapshot(patchSnapshot(baseDir), before, "dsh-patch") : "";

    fs.mkdirSync(path.dirname(file), { recursive: true });
    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, next, "utf8");
    fs.renameSync(temp, file);
    // parsed0 是写入前的状态：没有 openviking 块说明这条是我们新建的。
    // 原文必须从 before 里取——lines 已经被改过了，取出来的是改后的内容。
    const beforeLines = before.split(/\r?\n/);
    let providerOriginal = "";
    if (parsed0.providerLine >= 0) {
        const beforeEnd = childRange(beforeLines, parsed0.providerLine, parsed0.entry.end).end;
        providerOriginal = beforeLines.slice(parsed0.providerLine, beforeEnd).join("\n");
    }
    return { changed: true, file, backupPath, created: !loaded.exists,
             providerCreated: parsed0.providerLine < 0,
             providerOriginal };
}

/** 把撤销模块需要的依赖打包过去（避免模块间循环 require）。 */
function withdrawDeps() {
    return {
        patchPath, credPath, credSnapshot, readFileSafe, readState, writeState,
        parseProviderBlock, childRange, indentOf,
        credRef: CRED_REF,
        exists: (p) => fs.existsSync(p),
        writeFileSafe: (file, text, isSecret) => {
            const temp = file + ".ovagent-tmp";
            if (isSecret) {
                fs.writeFileSync(temp, text, { encoding: "utf8", mode: 0o600 });
                fs.renameSync(temp, file);
                try { fs.chmodSync(file, 0o600); } catch (error) { /* Windows 上尽力而为 */ }
            } else {
                fs.writeFileSync(temp, text, "utf8");
                fs.renameSync(temp, file);
            }
        },
    };
}

/** 关闭开关：精确撤销我们加的那部分（实现见 dsh-withdraw.js）。 */
function withdraw(baseDir) {
    return dshwithdraw.withdraw(withdrawDeps(), baseDir);
}

function applyCredentials(key, baseDir) {
    const file = credPath();
    const loaded = readFileSafe(file);
    const before = loaded.text;
    let lines = before ? before.split(/\r?\n/) : ["version: 1", "refs:"];

    const refsLine = lines.findIndex((l) => /^refs:\s*$/.test(l.trim()));
    if (refsLine < 0) {
        // 没 refs 段：补在 version 之后
        lines.splice(1, 0, "refs:");
        lines = lines.filter((l, i) => l !== undefined);
    }
    const useRefs = lines.findIndex((l) => /^refs:\s*$/.test(l.trim()));
    let replaced = false;
    let oldValue = "";
    let stop = lines.length;
    for (let i = useRefs + 1; i < lines.length; i += 1) {
        if (!lines[i].trim()) continue;
        if (indentOf(lines[i]) <= indentOf(lines[useRefs])) { stop = i; break; }
        const m = /^([\w.\-/]+):\s*(.*)$/.exec(lines[i].trim());
        if (m && m[1] === CRED_REF) {
            oldValue = m[2].trim();          // 写入前的值，撤销时用它还原
            lines[i] = `${" ".repeat(indentOf(lines[i]))}${CRED_REF}: ${key}`;
            replaced = true;
            break;
        }
    }
    if (!replaced) {
        let insertAt = useRefs + 1;
        while (insertAt < stop && !isBlankOrComment(lines[insertAt])) insertAt += 1;
        lines.splice(insertAt, 0, `  ${CRED_REF}: ${key}`);
    }

    const next = lines.join("\n");
    if (next === before) return { changed: false, file, created: false };

    const backupPath = loaded.exists ? ensureSnapshot(credSnapshot(baseDir), before, "dsh-credentials") : "";

    const temp = file + ".ovagent-tmp";
    fs.writeFileSync(temp, next, { encoding: "utf8", mode: 0o600 });
    fs.renameSync(temp, file);
    try { fs.chmodSync(file, 0o600); } catch (error) { /* Windows 上尽力而为 */ }
    // refExisted：这条 key 是我们新建的还是原本就有（撤销时据此决定删还是还原）
    return { changed: true, file, backupPath, created: !loaded.exists,
             refExisted: replaced, previousValue: oldValue };
}

/**
 * 只切换身份钥匙：改凭据库里的 OPENVIKING_GATEWAY_KEY，**不动 cordis.patch.yml**。
 *
 * 为什么可以只改凭据：patch 里写的是 `apiKeyEnv: OPENVIKING_GATEWAY_KEY`（引用，不是明文），
 * 供应商定义在个人/团队之间没有区别，变的只有这把钥匙。
 *
 * 为什么不碰 patch：DSH 监听 patch 并重载插件组合，切换身份时去重写它属于多余动作，
 * 而且会让运行中的会话受扰动。凭据文件则不同——官方明确支持外部编辑并自动热重载
 * （dsh-credentials-local 的 watch，默认 100ms），改完下一次请求就生效，不用重启。
 */
function applyIdentity(identity, key, baseDir) {
    const text = String(key || "").trim();
    if (!text) throw new Error("缺少身份钥匙（ovgw_），无法切换");
    const result = applyCredentials(text, baseDir);
    return { changed: result.changed, file: result.file, mode: "credentials-only" };
}

function apply(desired, baseDir, options) {
    const opts = options || {};
    if (!desired || !desired.baseUrl) throw new Error("缺少网关地址，无法写入");
    if (!desired.authToken) throw new Error("缺少身份钥匙（ovgw_），无法写入");
    if (!desired.upstreamKey) throw new Error("缺少厂商钥匙（sk-），无法写入");

    if (typeof opts._beforeWrite === "function") opts._beforeWrite();

    const patchResult = applyPatch(desired, baseDir, opts);
    const credResult = applyCredentials(desired.authToken, baseDir);

    // 写后校验：重新解析**刚写入的那个文件**。
    // 必须是 patchResult.file 而不是 patchPath()：调用方用 opts.target 指定了
    // 别的目标时，读真实路径会校验失败，随后还会把备份"还原"到真实路径上 ——
    // 这正是把用户真实配置覆盖成测试夹具的那条路径。
    const written = patchResult.file;
    const check = parseProviderBlock(readFileSafe(written).text.split(/\r?\n/));
    const want = desiredValues({ ...desired, currentApi: check.api });
    const problems = [];
    if (check.api !== want.api) problems.push("api");
    if (check.baseURL !== want.baseURL) problems.push("baseURL");
    if (check.upstreamKey !== desired.upstreamKey) problems.push(HEADER_NAME);
    if (readCredRef().value !== desired.authToken) problems.push(CRED_REF);
    if (problems.length) {
        if (patchResult.backupPath) {
            try { fs.copyFileSync(patchResult.backupPath, written); } catch (error) { /* 尽力 */ }
        }
        if (credResult.backupPath) {
            try { fs.copyFileSync(credResult.backupPath, credPath()); } catch (error) { /* 尽力 */ }
        }
        throw new Error(`写入后校验失败（${problems.join("、")}），已尝试还原`);
    }

    // 两边都没变：不写状态，否则会把上一次的备份记录清空（连点两次应用就没法回滚了）
    if (!patchResult.changed && !credResult.changed) {
        return { changed: false, file: patchResult.file, backupPath: "" };
    }

    // 只更新真正变过的那一边，另一边的备份记录原样保留
    const prev = readState(baseDir);
    writeState(baseDir, {
        appliedAt: new Date().toISOString(),
        patchBackup: patchResult.changed ? patchResult.backupPath : (prev.patchBackup || ""),
        credBackup: credResult.changed ? credResult.backupPath : (prev.credBackup || ""),
        patchCreated: patchResult.changed ? Boolean(patchResult.created) : Boolean(prev.patchCreated),
        credCreated: credResult.changed ? Boolean(credResult.created) : Boolean(prev.credCreated),
        // 这条供应商块是"我们新建的"还是"原本就有、我们改的"——撤销时据此决定删还是还原
        providerCreated: patchResult.providerCreated,
        providerOriginal: patchResult.providerOriginal || prev.providerOriginal || "",
        credRefExisted: credResult.changed ? Boolean(credResult.refExisted) : Boolean(prev.credRefExisted),
        previousCred: credResult.changed
            ? (credResult.previousValue || "")
            : (prev.previousCred || readCredRef().value),
    });
    return { changed: patchResult.changed || credResult.changed,
             file: patchResult.file, backupPath: patchResult.backupPath };
}

/* ---------- 备份 / 状态 ---------- */

function listBackups(baseDir, prefix) {
    const dir = backupsDir(baseDir);
    try {
        return fs.readdirSync(dir)
            .filter((n) => n.startsWith(prefix || "") && (n.endsWith(".yml") || n.endsWith(".yaml")))
            .sort().reverse()
            .map((n) => ({ name: n, path: path.join(dir, n) }));
    } catch (error) { return []; }
}

function pruneBackups(baseDir, prefix) {
    for (const item of listBackups(baseDir, prefix).slice(KEEP_BACKUPS)) {
        try { fs.unlinkSync(item.path); } catch (error) { /* 忽略 */ }
    }
}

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

function rollback(baseDir) {
    const state = readState(baseDir);

    const hasBackup = Boolean(state.patchBackup || state.credBackup);
    const hasCreated = Boolean(state.patchCreated || state.credCreated);
    if (!hasBackup && !hasCreated) {
        // 没有记录：先用最开始那份干净快照整文件还原
        const snapPatch = patchSnapshot(baseDir);
        const snapCred = credSnapshot(baseDir);
        if (fs.existsSync(snapPatch) && fs.existsSync(snapCred)) {
            const tempP = patchPath() + ".ovagent-restore";
            fs.writeFileSync(tempP, fs.readFileSync(snapPatch, "utf8"), "utf8");
            fs.renameSync(tempP, patchPath());
            const tempC = credPath() + ".ovagent-restore";
            fs.writeFileSync(tempC, fs.readFileSync(snapCred, "utf8"), { encoding: "utf8", mode: 0o600 });
            fs.renameSync(tempC, credPath());
            try { fs.chmodSync(credPath(), 0o600); } catch (error) { /* 忽略 */ }
            writeState(baseDir, {});
            return { restored: true, mode: "snapshot", files: ["cordis.patch.yml", ".credentials.yaml"] };
        }
        // 再兜底：从旧 backups/ 里找最早一份原件
        const legacyPatch = findLegacyOriginal(patchSnapshot(baseDir), "dsh-patch-");
        const legacyCred = findLegacyOriginal(credSnapshot(baseDir), "dsh-credentials-");
        if (!legacyPatch && !legacyCred) throw new Error("没有可用的快照，也没有可回填的记录");
        if (legacyPatch) fs.writeFileSync(patchPath(), legacyPatch, "utf8");
        if (legacyCred) {
            fs.writeFileSync(credPath(), legacyCred, { encoding: "utf8", mode: 0o600 });
            try { fs.chmodSync(credPath(), 0o600); } catch (error) { /* 忽略 */ }
        }
        writeState(baseDir, {});
        return { restored: true, mode: "legacy", files: [legacyPatch ? "cordis.patch.yml" : "", legacyCred ? ".credentials.yaml" : ""].filter(Boolean) };
    }

    const done = [];

    // 新人场景：文件是我们新建的 → 删掉就等于回到"从没配过"
    if (state.patchCreated) {
        try { fs.unlinkSync(patchPath()); done.push("cordis.patch.yml（删除新建文件）"); } catch (error) { /* 已不存在 */ }
    } else if (state.patchBackup && fs.existsSync(state.patchBackup)) {
        const temp = patchPath() + ".ovagent-restore";
        fs.writeFileSync(temp, fs.readFileSync(state.patchBackup, "utf8"), "utf8");
        fs.renameSync(temp, patchPath());
        done.push("cordis.patch.yml");
    }

    if (state.credCreated) {
        try { fs.unlinkSync(credPath()); done.push(".credentials.yaml（删除新建文件）"); } catch (error) { /* 已不存在 */ }
    } else if (state.credBackup && fs.existsSync(state.credBackup)) {
        const temp = credPath() + ".ovagent-restore";
        fs.writeFileSync(temp, fs.readFileSync(state.credBackup, "utf8"), { encoding: "utf8", mode: 0o600 });
        fs.renameSync(temp, credPath());
        done.push(".credentials.yaml");
    }

    writeState(baseDir, {});
    for (const file of [patchSnapshot(baseDir), credSnapshot(baseDir)]) {
        try { fs.unlinkSync(file); } catch (error) { /* 已不存在 */ }
    }
    return { restored: true, mode: hasCreated && !hasBackup ? "delete" : "file", files: done };
}

function detectInstalled() {
    return fs.existsSync(path.join(dshHome(), "profiles", profileName()));
}

/** 读出 openviking 供应商下配置的模型 id 列表。 */
function modelRefs() {
    let loaded;
    try { loaded = readFileSafe(patchPath()); } catch (error) { return []; }
    const lines = loaded.text.split(/\r?\n/);
    const parsed = parseProviderBlock(lines);
    if (!parsed.entry || parsed.providerLine < 0) return [];
    const block = childRange(lines, parsed.providerLine, parsed.entry.end);
    const modelsLine = findKeyLineIn(lines, block.start, block.end, "models", 8);
    if (modelsLine < 0) return [];
    const end = parsed.entry.end;
    const items = [];
    for (let i = modelsLine + 1; i < end; i += 1) {
        if (!lines[i].trim()) continue;
        if (indentOf(lines[i]) <= indentOf(lines[modelsLine])) break;
        const m = /^\s*-\s*id:\s*(.+)$/.exec(lines[i]);
        if (m) items.push(m[1].trim().replace(/^["']|["']$/g, ""));
    }
    return items;
}

module.exports = {
    id: CLIENT.id, name: CLIENT.name, restart: CLIENT.restart, hint: CLIENT.hint,
    // 关闭开关时做"精确撤销"：只删我们加的供应商块和那把钥匙，
    // 不整文件回滚——这个文件里还有用户的插件清单，整文件还原会误伤。
    rollbackPolicy: "withdraw",
    // 记忆归属切换：App 只改凭据库里的那把网关钥匙，不动 patch。
    // DSH 官方支持凭据文件外部编辑并自动热重载，所以下一次请求即生效，无需重启。
    identitySwitch: "credentials",
    modelRefs,
    patchPath, credPath, settingsPath: patchPath,
    detectInstalled, inspect, apply, rollback, applyIdentity, withdraw,
    listBackups: (baseDir) => listBackups(baseDir, "dsh-"),
};
