/* Codex 会话索引读取器
 *
 * Codex 把会话存成 `~/.codex/sessions/YYYY/MM/DD/rollout-<时间>-<uuid>.jsonl`
 * （纯 JSONL，不压缩）。每条记录里：
 *   · `session_meta`   → session_id / timestamp / cwd / **model_provider** / originator
 *   · `event_msg/user_message` → 人类原话（会话名来源）
 *   · `event_msg/token_count`  → 用量
 *
 * 关键：`model_provider` 直接告诉我们这个会话走的是哪个 provider，
 * 所以能精确判断「是不是走了 OpenViking 网关」（App 写的 provider id 是 openviking）。
 * Codex 自己不生成会话标题，所以名字取首条用户消息的前 60 字。
 */

"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_LIMIT = 300;
const DEFAULT_MAX_AGE_DAYS = 60;
const PROMPT_MAX = 60;
const HEAD_CHUNKS = [512 * 1024, 2 * 1024 * 1024];
const TAIL_BYTES = 256 * 1024;

/** 最后一个任务有没有完成（task_started 之后没有 task_complete） */
function isInterruptedTail(file, bytes) {
    const size = fs.statSync(file).size;
    if (!size) return false;
    const start = Math.max(0, size - bytes);
    const fd = fs.openSync(file, "r");
    let buffer;
    try {
        buffer = Buffer.alloc(size - start);
        fs.readSync(fd, buffer, 0, buffer.length, start);
    } finally {
        fs.closeSync(fd);
    }
    let last = "";
    for (const line of buffer.toString("utf8").split("\n")) {
        if (!line.includes("task_started") && !line.includes("task_complete")) continue;
        try {
            const record = JSON.parse(line);
            const type = (record.payload && record.payload.type) || "";
            if (type === "task_started" || type === "task_complete") last = type;
        } catch (error) { /* 截断行跳过 */ }
    }
    return last === "task_started";
}
const GATEWAY_PROVIDERS = String(process.env.OV_CODEX_GATEWAY_PROVIDERS || "openviking")
    .split(",").map((item) => item.trim()).filter(Boolean);

function codexRoot() {
    return process.env.CODEX_HOME || path.join(os.homedir(), ".codex");
}

function sessionsDir() {
    return path.join(codexRoot(), "sessions");
}

/** 列出 rollout 文件（按修改时间倒序） */
function listRolloutFiles(limit) {
    const root = sessionsDir();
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
            if (entry.isDirectory()) {
                walk(full);
                continue;
            }
            if (!entry.name.endsWith(".jsonl") || !entry.name.startsWith("rollout-")) continue;
            try {
                const stat = fs.statSync(full);
                out.push({ file: full, size: stat.size, mtimeMs: stat.mtimeMs });
            } catch (error) {
                // 忽略读不到的文件
            }
        }
    };
    walk(root);
    out.sort((a, b) => b.mtimeMs - a.mtimeMs);
    return limit > 0 ? out.slice(0, limit) : out;
}

function readHead(file, bytes) {
    const fd = fs.openSync(file, "r");
    try {
        const buffer = Buffer.alloc(bytes);
        const read = fs.readSync(fd, buffer, 0, bytes, 0);
        return buffer.subarray(0, read);
    } finally {
        fs.closeSync(fd);
    }
}

function parseRecords(text) {
    const records = [];
    for (const line of text.split("\n")) {
        if (!line.trim()) continue;
        try {
            records.push(JSON.parse(line));
        } catch (error) {
            // 行被截断时跳过
        }
    }
    return records;
}

function textOf(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content.map((part) => (part && (part.text || part.content)) || "").filter(Boolean).join("\n");
}

function projectOf(cwd) {
    const clean = String(cwd || "").replace(/\\/g, "/").replace(/\/+$/, "");
    return clean.split("/").filter(Boolean).pop() || "";
}

/** 清理会话名：Codex 自动化会话原文是 "Automation: 每周回顾 Automation ID: automation-xxx" */
function normaliseTitle(text) {
    let value = String(text || "").trim();
    const automation = value.match(/^Automation:\s*(.+?)(\s*Automation ID:.*)?$/i);
    if (automation && automation[1]) return `${automation[1].trim()}（自动化）`;
    return value.replace(/\s*Automation ID:.*$/i, "").trim();
}

function looksInjected(text) {
    const value = String(text || "").trim();
    if (!value) return true;
    return /^</.test(value)                                  // <environment_context> 等
        || /^#\s*AGENTS\.md/i.test(value)                     // 注入的项目指令
        || /<INSTRUCTIONS>/i.test(value)
        || /^You are running as/i.test(value);
}

function extractSession(records, meta) {
    const sessionMeta = (records.find((record) => record.type === "session_meta") || {}).payload || {};
    const provider = String(sessionMeta.model_provider || "");
    const cwd = String(sessionMeta.cwd || "");
    const createdMs = Date.parse(sessionMeta.timestamp || "") || Math.round(meta.mtimeMs);

    let firstPrompt = "";
    let turns = 0;
    let lastMs = 0;
    for (const record of records) {
        const payload = record.payload || {};
        const stamp = Date.parse(record.timestamp || "");
        if (stamp && stamp > lastMs) lastMs = stamp;
        if (record.type === "turn_context" && payload.cwd && !cwd) {
            // session_meta 缺 cwd 时的兜底
        }
        // 人类输入：优先 event_msg/user_message（最干净）
        if (record.type === "event_msg" && payload.type === "user_message") {
            const text = textOf(payload.message || payload.content).trim();
            if (text) {
                turns += 1;
                if (!firstPrompt && !looksInjected(text)) {
                    firstPrompt = normaliseTitle(text.replace(/\s+/g, " ")).slice(0, PROMPT_MAX);
                }
            }
            continue;
        }
        // 兜底：response_item 里 role=user 的消息（要过滤注入上下文）
        if (record.type === "response_item" && payload.type === "message" && payload.role === "user") {
            const text = textOf(payload.content).trim();
            if (!text || looksInjected(text)) continue;
            turns += 1;
            if (!firstPrompt) firstPrompt = normaliseTitle(text.replace(/\s+/g, " ")).slice(0, PROMPT_MAX);
        }
    }

    return {
        client: "codex",
        interrupted: false,
        session_id: String(sessionMeta.session_id || sessionMeta.id || meta.file.split("rollout-").pop() || ""),
        cwd,
        project: projectOf(cwd),
        title: firstPrompt,
        title_source: firstPrompt ? "fallback" : "",
        first_prompt: firstPrompt,
        started_at_ms: createdMs,
        last_at_ms: lastMs || Math.round(meta.mtimeMs),
        turns,
        providers: provider ? [provider] : [],
        via_gateway: Boolean(provider) && GATEWAY_PROVIDERS.includes(provider),
    };
}

/**
 * 扫描本机 Codex 会话（只保留走了网关的）。
 * @param {{limit?: number, maxAgeDays?: number, includeAll?: boolean}} options
 */
function scanCodexSessions(options) {
    const opts = options || {};
    const limit = Number(opts.limit) > 0 ? Number(opts.limit) : DEFAULT_LIMIT;
    const maxAgeDays = Number(opts.maxAgeDays) > 0 ? Number(opts.maxAgeDays) : DEFAULT_MAX_AGE_DAYS;
    const cutoff = Date.now() - maxAgeDays * 86400 * 1000;

    const files = listRolloutFiles(limit * 4).filter((item) => item.mtimeMs >= cutoff);
    const sessions = [];
    let errors = 0;
    let skippedDirect = 0;
    for (const item of files) {
        if (sessions.length >= limit) break;
        try {
            let extracted = null;
            for (const chunk of HEAD_CHUNKS) {
                const buffer = readHead(item.file, Math.min(chunk, item.size));
                const records = parseRecords(buffer.toString("utf8"));
                if (!records.length) continue;
                extracted = extractSession(records, item);
                if (extracted.first_prompt) break;
                if (buffer.length >= item.size) break;
            }
            if (!extracted) {
                errors += 1;
                continue;
            }
            extracted.interrupted = isInterruptedTail(item.file, TAIL_BYTES);
            if (extracted.via_gateway || opts.includeAll) sessions.push(extracted);
            else skippedDirect += 1;
        } catch (error) {
            errors += 1;
        }
    }
    return { sessions, scanned: files.length, errors, skippedDirect, gatewayProviders: GATEWAY_PROVIDERS,
             root: sessionsDir() };
}

module.exports = { scanCodexSessions, extractSession, listRolloutFiles, normaliseTitle,
                   isInterruptedTail, GATEWAY_PROVIDERS };
