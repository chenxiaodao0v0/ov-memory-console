/* 本机会话目录（「会话」页的数据源）
 *
 * 设计对齐 magpie 的会话页：直接读各 Agent 自己的本地会话文件，
 * 不依赖网关日志——没走网关的会话也能看到标题、模型、token。
 *
 * 覆盖：DSH / Codex / Claude Code / WorkBuddy。
 * 只列「根会话」：DSH 的 parentSession 子会话、Codex 的 subagent 线程、
 * Claude/WorkBuddy 的内部派生都不单列（与 magpie 的计数一致）。
 *
 * 缓存：按 (size, mtimeMs) 存每个文件解析结果，只有变化的文件才重读；
 * DSH 全量解码 460MB 左右，冷扫一次约 25 秒，之后靠缓存秒开。
 */

"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const zlib = require("node:zlib");

const dsh = require("./dshsessions");
const { costOf } = require("./modelpricing");

const CACHE_VERSION = 4;
const DSH_MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
const PROMPT_MAX = 80;
const TITLE_PRIORITY = { fallback: 1, provider: 2, user: 3 };

const DSH_TYPES = [
    '"type":"assistant/message"',
    '"type":"request/header"',
    '"type":"request/context"',
    '"type":"session/title"',
    '"type":"user/message"',
    '"type":"session"',
    '"type":"turn/start"',
    '"type":"turn/end"',
];

/* ---------------- 通用 ---------------- */

function textOf(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content
        .map((part) => {
            if (typeof part === "string") return part;
            return (part && (part.text || part.content)) || "";
        })
        .filter((value) => typeof value === "string" && value)
        .join("\n");
}

function looksInjected(text) {
    const value = String(text || "").trim();
    if (!value) return true;
    return /^</.test(value)
        || /^#\s*AGENTS\.md/i.test(value)
        || /<INSTRUCTIONS>/i.test(value)
        || /^You are running as/i.test(value)
        || /^Caveat:\s*The messages below/i.test(value)
        || /^This session is being continued/i.test(value);
}

function cleanPrompt(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
}

function emptyTokens() {
    return { input_tokens: 0, output_tokens: 0, cache_tokens: 0, cache_write_tokens: 0, total_tokens: 0 };
}

function sumTokens(bucket) {
    bucket.total_tokens = bucket.input_tokens + bucket.output_tokens;
    return bucket;
}

function projectOf(cwd) {
    const clean = String(cwd || "").replace(/\\/g, "/").replace(/\/+$/, "");
    return clean.split("/").filter(Boolean).pop() || "";
}

function num(value) {
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
}

/* ---------------- DSH ---------------- */

function dshHeaderFromFirstFrame(buffer) {
    let end = buffer.indexOf(DSH_MAGIC, 4);
    if (end < 0) end = buffer.length;
    let text = "";
    try {
        text = zlib.zstdDecompressSync(buffer.subarray(0, end)).toString("utf8");
    } catch (error) {
        return null;
    }
    for (const line of text.split("\n")) {
        if (!line || line.indexOf('"type":"session"') < 0) continue;
        try {
            const record = JSON.parse(line);
            if (record && record.type === "session") return record;
        } catch (error) {
            return null;
        }
    }
    return null;
}

/** 按帧解压并按行回调（不拼整段大文本，避免几十 MB 文件的字符串峰值） */
function eachDshLine(buffer, onLine) {
    const offsets = [];
    let index = buffer.indexOf(DSH_MAGIC);
    while (index >= 0) {
        offsets.push(index);
        index = buffer.indexOf(DSH_MAGIC, index + 4);
    }
    for (let i = 0; i < offsets.length; i += 1) {
        const end = i + 1 < offsets.length ? offsets[i + 1] : buffer.length;
        let text;
        try {
            text = zlib.zstdDecompressSync(buffer.subarray(offsets[i], end)).toString("utf8");
        } catch (error) {
            continue;                              // 坏帧跳过
        }
        for (const line of text.split("\n")) {
            if (line) onLine(line);
        }
    }
}

function readDshSession(file) {
    const buffer = fs.readFileSync(file);
    const header = dshHeaderFromFirstFrame(buffer);
    if (!header) return null;
    // 根会话 = delegationDepth 0。不能只看 parentSession：DSH 有些 seeded
    // 根会话带 parentSession 但 depth 仍是 0，magpie 会把它们算进列表。
    if (Number(header.delegationDepth || 0) > 0) return null;   // 子会话不单列

    const titles = [];
    let firstPrompt = "";
    let turns = 0;
    let lastMs = 0;
    let lastTurnType = "";
    let currentModel = "";
    let currentProvider = "";
    const modelTokens = new Map();
    const usageByModel = new Map();
    const tokens = emptyTokens();

    eachDshLine(buffer, (line) => {
        let matched = false;
        for (const needle of DSH_TYPES) {
            if (line.indexOf(needle) >= 0) { matched = true; break; }
        }
        if (!matched) return;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            return;
        }
        if (!record || typeof record !== "object") return;
        const data = record.data || {};
        const at = Number(record.time || 0);
        if (at > lastMs) lastMs = at;
        const type = record.type;
        if (type === "assistant/message") {
            const usage = data.usage;
            if (usage) {
                const input = num(usage.inputTokens);
                const output = num(usage.outputTokens);
                const cache = num(usage.cacheReadTokens);
                tokens.input_tokens += input;
                tokens.output_tokens += output;
                tokens.cache_tokens += cache;
                tokens.cache_write_tokens += num(usage.cacheWriteTokens);
                if (currentModel) {
                    const prev = usageByModel.get(currentModel) || { tokens: 0, input: 0 };
                    prev.tokens += input + output;
                    prev.input += input;
                    usageByModel.set(currentModel, prev);
                }
                modelTokens.set(currentModel || "", (modelTokens.get(currentModel || "") || 0) + input + output);
            }
        } else if (type === "request/header") {
            const config = (data.header && data.header.config) || {};
            if (config.model) currentModel = String(config.model);
            if (config.provider) currentProvider = String(config.provider);
        } else if (type === "request/context") {
            if (data.model) currentModel = String(data.model);
            if (data.provider) currentProvider = String(data.provider);
        } else if (type === "session/title") {
            if (data.title) {
                titles.push({
                    title: String(data.title).trim(),
                    source: String((data.source && data.source.kind) || "fallback"),
                    time: at,
                });
            }
        } else if (type === "user/message") {
            const source = (data.source && data.source.kind) || "";
            if (source && source !== "user") return;
            const value = textOf(data.content).trim();
            if (!value) return;
            turns += 1;
            if (!firstPrompt && !looksInjected(value)) {
                firstPrompt = value.replace(/\s+/g, " ").slice(0, PROMPT_MAX);
            }
        } else if (type === "turn/start" || type === "turn/end") {
            lastTurnType = type;
        }
    });

    let title = "";
    let titleSource = "";
    for (const item of titles) {
        const rank = TITLE_PRIORITY[item.source] || 0;
        const currentRank = TITLE_PRIORITY[titleSource] || 0;
        if (!title || rank > currentRank || (rank === currentRank && item.time >= 0)) {
            if (rank >= currentRank) {
                title = item.title;
                titleSource = item.source;
            }
        }
    }
    sumTokens(tokens);
    let model = currentModel;
    let best = -1;
    for (const [name, total] of modelTokens) {
        if (name && total > best) { best = total; model = name; }
    }
    const cwd = String(header.cwd || "");
    const sessionId = String(header.id || path.basename(path.dirname(file)) || "");
    const started = Number(header.createdAt || 0) || lastMs || 0;
    return {
        client: "dsh",
        session_id: sessionId,
        title: title || firstPrompt,
        title_source: title ? titleSource : (firstPrompt ? "fallback" : ""),
        first_prompt: firstPrompt,
        cwd,
        project: projectOf(cwd),
        started_at_ms: started,
        last_at_ms: lastMs || started,
        turns,
        provider: currentProvider,
        model,
        tokens,
        interrupted: lastTurnType === "turn/start",
        file,
    };
}

/* ---------------- Codex ---------------- */

function codexRoot() {
    return process.env.CODEX_HOME || path.join(os.homedir(), ".codex");
}

function listCodexFiles() {
    const root = path.join(codexRoot(), "sessions");
    const out = [];
    const walk = (dir) => {
        let entries;
        try {
            entries = fs.readdirSync(dir, { withFileTypes: true });
        } catch (error) {
            return;
        }
        for (const entry of entries) {
            const full = path.join(dir, entry.name);
            if (entry.isDirectory()) { walk(full); continue; }
            if (!entry.name.startsWith("rollout-")) continue;
            if (!entry.name.endsWith(".jsonl") && !entry.name.endsWith(".jsonl.zst")) continue;
            try {
                const stat = fs.statSync(full);
                out.push({ file: full, size: stat.size, mtimeMs: stat.mtimeMs });
            } catch (error) { /* 忽略 */ }
        }
    };
    walk(root);
    out.sort((a, b) => b.mtimeMs - a.mtimeMs);
    return out;
}

function normaliseCodexTitle(text) {
    let value = String(text || "").trim();
    const automation = value.match(/^Automation:\s*(.+?)(\s*Automation ID:.*)?$/i);
    if (automation && automation[1]) return `${automation[1].trim()}（自动化）`;
    return value.replace(/\s*Automation ID:.*$/i, "").trim();
}

function isCodexSubagent(meta) {
    const payload = meta || {};
    if (String(payload.thread_source || "") === "subagent") return true;
    const source = payload.source;
    if (source && typeof source === "object" && source.subagent) return true;
    return false;
}

function readCodexSession(file, compressed) {
    const raw = fs.readFileSync(file);
    let text;
    if (compressed) {
        try {
            text = zlib.zstdDecompressSync(raw).toString("utf8");
        } catch (error) {
            return null;
        }
    } else {
        text = raw.toString("utf8");
    }
    let meta = null;
    let cwd = "";
    let title = "";
    let turns = 0;
    let model = "";
    let lastMs = 0;
    let startedMs = 0;
    let totals = null;
    let sawEventUser = false;

    for (const line of text.split("\n")) {
        if (!line) continue;
        let wanted = false;
        for (const needle of ('"type":"session_meta"', '"type":"turn_context"', '"type":"event_msg"', '"type":"token_usage_record"', '"type":"response_item"')) {
            if (line.indexOf(needle) >= 0) { wanted = true; break; }
        }
        if (!wanted) continue;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;
        }
        if (!record || typeof record !== "object") continue;
        const stamp = Date.parse(record.timestamp || "");
        if (stamp) {
            if (!startedMs || stamp < startedMs) startedMs = stamp;
            if (stamp > lastMs) lastMs = stamp;
        }
        const payload = record.payload || {};
        if (record.type === "session_meta") {
            meta = payload;
            cwd = String(payload.cwd || cwd);
            if (payload.timestamp) {
                const at = Date.parse(payload.timestamp);
                if (at && (!startedMs || at < startedMs)) startedMs = at;
            }
            continue;
        }
        if (isCodexSubagent(meta) && meta) return null;
        if (record.type === "turn_context") {
            if (payload.model) model = String(payload.model);
            if (payload.cwd && !cwd) cwd = String(payload.cwd);
        } else if (record.type === "event_msg") {
            const kind = payload.type;
            if (kind === "user_message") {
                const value = cleanPrompt(textOf(payload.message || payload.content));
                if (value) {
                    turns += 1;
                    sawEventUser = true;
                    if (!title && !looksInjected(value)) title = normaliseCodexTitle(value).slice(0, PROMPT_MAX);
                }
            } else if (kind === "thread_settings_applied") {
                const settings = payload.thread_settings || {};
                if (settings.model) model = String(settings.model);
            } else if (kind === "token_count") {
                const info = payload.info || {};
                if (info.total_token_usage) totals = info.total_token_usage;
            }
        } else if (record.type === "token_usage_record" && payload.total_token_usage) {
            totals = payload.total_token_usage;
        } else if (record.type === "response_item" && !sawEventUser
            && payload.type === "message" && payload.role === "user") {
            // Codex 真实的人类输入在 response_item/message（role=user），
            // 而不是 event_msg/user_message；注入的 AGENTS.md 等要过滤掉
            const value = cleanPrompt(textOf(payload.content));
            if (value && !looksInjected(value)) {
                turns += 1;
                if (!title) title = normaliseCodexTitle(value).slice(0, PROMPT_MAX);
            }
        }
    }
    if (meta && isCodexSubagent(meta)) return null;
    if (!meta) return null;

    const tokens = emptyTokens();
    if (totals) {
        const rawInput = num(totals.input_tokens);
        const cached = num(totals.cached_input_tokens);
        tokens.input_tokens = Math.max(rawInput - cached, 0);
        tokens.output_tokens = num(totals.output_tokens);
        tokens.cache_tokens = cached;
        tokens.cache_write_tokens = num(totals.cache_write_input_tokens || totals.cache_creation_input_tokens);
    }
    sumTokens(tokens);
    const sessionId = String(
        (meta && (meta.session_id || meta.id))
        || (path.basename(file).match(/rollout-[^-]+(?:-[^-]+)*?-([0-9a-f-]{36})\.jsonl/i) || [])[1]
        || path.basename(file).replace(/\.jsonl(\.zst)?$/, "")
    );
    return {
        client: "codex",
        session_id: sessionId,
        title,
        title_source: title ? "fallback" : "",
        first_prompt: title,
        cwd,
        project: projectOf(cwd),
        started_at_ms: startedMs || 0,
        last_at_ms: lastMs || startedMs || 0,
        turns,
        provider: String((meta && meta.model_provider) || ""),
        model,
        tokens,
        interrupted: false,
        file,
    };
}

/* ---------------- Claude Code ---------------- */

function claudeRoot() {
    return process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude");
}

function listClaudeFiles() {
    const root = path.join(claudeRoot(), "projects");
    const out = [];
    let projects;
    try {
        projects = fs.readdirSync(root, { withFileTypes: true });
    } catch (error) {
        return out;
    }
    for (const project of projects) {
        if (!project.isDirectory()) continue;
        const dir = path.join(root, project.name);
        let entries;
        try {
            entries = fs.readdirSync(dir, { withFileTypes: true });
        } catch (error) { continue; }
        for (const entry of entries) {
            if (!entry.isFile() || !entry.name.endsWith(".jsonl")) continue;
            const file = path.join(dir, entry.name);
            try {
                const stat = fs.statSync(file);
                if (!stat.size) continue;
                out.push({ file, sessionId: entry.name.replace(/\.jsonl$/, ""), size: stat.size, mtimeMs: stat.mtimeMs });
            } catch (error) { /* 忽略 */ }
        }
    }
    out.sort((a, b) => b.mtimeMs - a.mtimeMs);
    return out;
}

const CLAUDE_SOURCE_RANK = { typed: 3, "": 2, sdk: 1 };

function claudeTextOf(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content
        .filter((part) => part && (part.type === "text" || typeof part.text === "string"))
        .map((part) => String(part.text || ""))
        .join("\n");
}

function readClaudeSession(file, meta) {
    const text = fs.readFileSync(file, "utf8");
    let sessionId = meta.sessionId || "";
    let cwd = "";
    let startedMs = 0;
    let lastMs = 0;
    let turns = 0;
    let title = "";
    let titleRank = 0;
    let model = "";
    const tokens = emptyTokens();

    for (const line of text.split("\n")) {
        if (!line) continue;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) { continue; }
        if (!record || typeof record !== "object") continue;
        if (record.sessionId) sessionId = String(record.sessionId);
        if (!cwd && record.cwd) cwd = String(record.cwd);
        const at = Date.parse(record.timestamp || "");
        if (at) {
            if (!startedMs || at < startedMs) startedMs = at;
            if (at > lastMs) lastMs = at;
        }
        if (record.type === "assistant") {
            const message = record.message || {};
            if (message.model && message.model !== "<synthetic>") model = String(message.model);
            const usage = message.usage;
            if (usage && typeof usage === "object") {
                tokens.input_tokens += num(usage.input_tokens);
                tokens.output_tokens += num(usage.output_tokens);
                tokens.cache_tokens += num(usage.cache_read_input_tokens);
                tokens.cache_write_tokens += num(usage.cache_creation_input_tokens);
            }
            continue;
        }
        if (record.type !== "user" || record.isSidechain) continue;
        const message = record.message || {};
        if (message.role && message.role !== "user") continue;
        const content = message.content;
        if (Array.isArray(content) && content.length && content.every((p) => p && p.type === "tool_result")) continue;
        const value = claudeTextOf(content).trim();
        if (!value) continue;
        turns += 1;
        if (looksInjected(value)) continue;
        const rank = CLAUDE_SOURCE_RANK[String(record.promptSource || "")] || 1;
        if (rank > titleRank) {
            titleRank = rank;
            title = value.replace(/\s+/g, " ").slice(0, PROMPT_MAX);
        }
    }
    sumTokens(tokens);
    if (!sessionId) return null;
    return {
        client: "claude",
        session_id: sessionId,
        title,
        title_source: title ? "fallback" : "",
        first_prompt: title,
        cwd,
        project: projectOf(cwd),
        started_at_ms: startedMs || Math.round(meta.mtimeMs || 0),
        last_at_ms: lastMs || startedMs || Math.round(meta.mtimeMs || 0),
        turns,
        provider: "claude-code",
        model,
        tokens,
        interrupted: false,
        file,
    };
}

/* ---------------- WorkBuddy ---------------- */

function workbuddyRoot() {
    return process.env.WORKBUDDY_HOME || path.join(os.homedir(), ".workbuddy");
}

function listWorkbuddyFiles() {
    const root = path.join(workbuddyRoot(), "projects");
    const out = [];
    let dirs;
    try {
        dirs = fs.readdirSync(root, { withFileTypes: true });
    } catch (error) {
        return out;
    }
    for (const dir of dirs) {
        if (!dir.isDirectory()) continue;
        const base = path.join(root, dir.name);
        let files;
        try {
            files = fs.readdirSync(base, { withFileTypes: true });
        } catch (error) { continue; }
        for (const entry of files) {
            if (!entry.isFile() || !entry.name.endsWith(".jsonl") || entry.name.includes(".file-rollback.")) continue;
            const file = path.join(base, entry.name);
            try {
                const stat = fs.statSync(file);
                if (!stat.size) continue;
                out.push({ file, size: stat.size, mtimeMs: stat.mtimeMs });
            } catch (error) { /* 忽略 */ }
        }
    }
    out.sort((a, b) => b.mtimeMs - a.mtimeMs);
    return out;
}

function stripReminder(text) {
    return String(text || "")
        .replace(/<system-reminder[\s\S]*?<\/system-reminder>/gi, "")
        .replace(/<identity_context[\s\S]*?<\/identity_context>/gi, "")
        .trim();
}

function readWorkbuddySession(file) {
    const text = fs.readFileSync(file, "utf8");
    let sessionId = "";
    let cwd = "";
    let title = "";
    let firstPrompt = "";
    let turns = 0;
    let startedMs = 0;
    let lastMs = 0;
    const modelCount = new Map();
    const seenUsage = new Set();
    const tokens = emptyTokens();

    for (const line of text.split("\n")) {
        if (!line) continue;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) { continue; }
        if (!record || typeof record !== "object") continue;
        if (record.sessionId) sessionId = String(record.sessionId);
        if (record.cwd && !cwd) cwd = String(record.cwd);
        const at = Number(record.timestamp || 0);
        if (at) {
            if (!startedMs || at < startedMs) startedMs = at;
            if (at > lastMs) lastMs = at;
        }
        if (record.type === "ai-title" && record.aiTitle && !title) {
            title = String(record.aiTitle).trim().slice(0, PROMPT_MAX);
        }
        if (record.type === "message" && record.role === "user" && !firstPrompt) {
            const value = stripReminder(textOf(record.content));
            if (value && !looksInjected(value)) firstPrompt = value.replace(/\s+/g, " ").slice(0, PROMPT_MAX);
        }
        if (record.type === "message" && record.role === "user") turns += 1;
        const provider = record.providerData || {};
        if (provider.model) modelCount.set(String(provider.model), (modelCount.get(String(provider.model)) || 0) + 1);
        const raw = provider.rawUsage;
        if (raw && typeof raw === "object") {
            const key = String(provider.messageId || provider.conversationRequestId || `${record.id || line.length}`);
            if (!seenUsage.has(key)) {
                seenUsage.add(key);
                const prompt = num(raw.prompt_tokens);
                const completion = num(raw.completion_tokens);
                const hit = num(raw.prompt_cache_hit_tokens) || num(raw.cache_read_input_tokens)
                    || num(raw.prompt_tokens_details && raw.prompt_tokens_details.cached_tokens);
                const miss = raw.prompt_cache_miss_tokens !== undefined
                    ? num(raw.prompt_cache_miss_tokens)
                    : Math.max(prompt - hit, 0);
                tokens.input_tokens += miss;
                tokens.output_tokens += completion;
                tokens.cache_tokens += hit;
                tokens.cache_write_tokens += num(raw.cache_creation_input_tokens);
            }
        }
    }
    sumTokens(tokens);
    let model = "";
    let best = -1;
    for (const [name, count] of modelCount) {
        if (count > best) { best = count; model = name; }
    }
    if (!sessionId) sessionId = path.basename(file).replace(/\.jsonl$/, "");
    return {
        client: "workbuddy",
        session_id: sessionId,
        title: title || firstPrompt,
        title_source: title ? "provider" : (firstPrompt ? "fallback" : ""),
        first_prompt: firstPrompt,
        cwd,
        project: projectOf(cwd),
        started_at_ms: startedMs || 0,
        last_at_ms: lastMs || startedMs || 0,
        turns,
        provider: "workbuddy",
        model,
        tokens,
        interrupted: false,
        file,
    };
}

/* ---------------- 缓存与总入口 ---------------- */

function loadCache(cacheFile) {
    if (!cacheFile) return { version: CACHE_VERSION, files: {} };
    try {
        const raw = JSON.parse(fs.readFileSync(cacheFile, "utf8"));
        if (raw && raw.version === CACHE_VERSION && raw.files && typeof raw.files === "object") return raw;
    } catch (error) { /* 没缓存/坏缓存都重扫 */ }
    return { version: CACHE_VERSION, files: {} };
}

function saveCache(cacheFile, cache) {
    if (!cacheFile) return;
    try {
        fs.mkdirSync(path.dirname(cacheFile), { recursive: true });
        fs.writeFileSync(cacheFile, JSON.stringify(cache), "utf8");
    } catch (error) { /* 写不了缓存不影响列表 */ }
}

/**
 * 扫描本机全部根会话。
 * @param {{cacheFile?: string}} [options]
 */
function scanCatalog(options) {
    const opts = options || {};
    const cache = loadCache(opts.cacheFile);
    const files = cache.files;
    const seen = new Set();
    const sessions = [];
    const counts = { dsh: 0, codex: 0, claude: 0, workbuddy: 0 };
    const errors = [];

    const cached = (client, item, reader) => {
        const key = `${client}:${item.file}`;
        seen.add(key);
        const hit = files[key];
        if (hit && hit.size === item.size && hit.mtimeMs === item.mtimeMs) {
            if (hit.session) { sessions.push(hit.session); counts[client] += 1; }
            return;
        }
        let session = null;
        try {
            session = reader(item);
        } catch (error) {
            errors.push(`${client} ${path.basename(item.file)}: ${String((error && error.message) || error).slice(0, 100)}`);
        }
        files[key] = { size: item.size, mtimeMs: item.mtimeMs, session: session || null };
        if (session) { sessions.push(session); counts[client] += 1; }
    };

    for (const item of dsh.listSessionFiles(0)) cached("dsh", item, (it) => readDshSession(it.file));
    for (const item of listCodexFiles()) cached("codex", item, (it) => readCodexSession(it.file, it.file.endsWith(".zst")));
    for (const item of listClaudeFiles()) cached("claude", item, (it) => readClaudeSession(it.file, it));
    for (const item of listWorkbuddyFiles()) cached("workbuddy", item, (it) => readWorkbuddySession(it.file));

    // 清掉已经不存在的文件
    for (const key of Object.keys(files)) {
        if (!seen.has(key)) delete files[key];
    }
    for (const session of sessions) {
        session.cost_usd = costOf(session.model, session.tokens);
    }
    sessions.sort((a, b) => (b.last_at_ms || 0) - (a.last_at_ms || 0));
    saveCache(opts.cacheFile, cache);
    return {
        sessions,
        counts,
        total: sessions.length,
        errors: errors.slice(0, 20),
        scanned_at_ms: Date.now(),
    };
}

module.exports = { scanCatalog };
