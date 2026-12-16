/* Claude Code 会话索引读取器
 *
 * 格式：~/.claude/projects/<编码后的 cwd>/<sessionId>.jsonl
 *   每行一条记录，关键字段：type(user/assistant/summary/…)、message、timestamp、
 *   cwd、sessionId、isSidechain、promptSource。
 *
 * 和 DSH 不同，Claude Code **不生成会话标题**，所以标题取「第一条真人类输入」：
 *   promptSource=typed（人打的）> ""（老版本）> sdk（SDK 程序化发起）
 * 注入的系统提示（"You are running as…"、<system-reminder> 等）要跳过，
 * 否则标题会变成一段说明文。
 *
 * 只有走了 OpenViking 网关的会话才计入统计：判定依据是
 * ~/.claude/settings.json 的 env.ANTHROPIC_BASE_URL 是否指向我们的网关。
 * 没配或指向官方 → 直连会话，不属于网关用量。
 */

"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const PROMPT_MAX = 60;
const DEFAULT_LIMIT = 500;
const READ_CHUNKS = [256 * 1024, 1024 * 1024];

// 明显是注入内容/系统提示，不能当会话名
const INJECTED = [
    /^<(system-reminder|local-command|command-name|command-message|environment|user-prompt-submit-hook|INSTRUCTIONS)/i,
    /^You are running as/i,
    /^Caveat:\s*The messages below/i,
    /^#\s+AGENTS\.md/i,
    /^This session is being continued/i,
];

function claudeRoot() {
    return process.env.CLAUDE_CONFIG_DIR || path.join(os.homedir(), ".claude");
}

function projectsDir() {
    return path.join(claudeRoot(), "projects");
}

/** 读 settings.json 里的 ANTHROPIC_BASE_URL（判断是否走网关的唯一依据） */
function gatewayBaseUrl() {
    try {
        const raw = JSON.parse(fs.readFileSync(path.join(claudeRoot(), "settings.json"), "utf8"));
        const env = (raw && raw.env) || {};
        return String(env.ANTHROPIC_BASE_URL || "");
    } catch (error) {
        return "";
    }
}

function hostOf(url) {
    try {
        return new URL(url).host.toLowerCase();
    } catch (error) {
        return "";
    }
}

/** 这把配置是不是指着我们的网关：host 命中传入列表，或名字里带 openviking */
function viaGateway(baseUrl, gatewayHosts) {
    if (!baseUrl) return false;
    const host = hostOf(baseUrl);
    if (!host) return false;
    if (/openviking/i.test(host)) return true;
    return (gatewayHosts || []).some((item) => {
        const target = hostOf(item);
        return target && target === host;
    });
}

/** 列出会话文件：<root>/projects/<编码cwd>/<sessionId>.jsonl */
function listSessionFiles(limit) {
    const root = projectsDir();
    const out = [];
    let projects;
    try {
        projects = fs.readdirSync(root, { withFileTypes: true });
    } catch (error) {
        return out;                       // 没装 Claude Code / 没跑过会话
    }
    for (const project of projects) {
        if (!project.isDirectory()) continue;
        const dir = path.join(root, project.name);
        let entries;
        try {
            entries = fs.readdirSync(dir, { withFileTypes: true });
        } catch (error) {
            continue;
        }
        for (const entry of entries) {
            if (!entry.isFile() || !entry.name.endsWith(".jsonl")) continue;
            const file = path.join(dir, entry.name);
            try {
                const stat = fs.statSync(file);
                if (!stat.size) continue;
                out.push({ file, sessionId: entry.name.replace(/\.jsonl$/, ""),
                           project: project.name, size: stat.size, mtimeMs: stat.mtimeMs });
            } catch (error) {
                continue;
            }
        }
    }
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

/** message.content 可能是字符串，也可能是 [{type:"text",text}, {type:"tool_result"}] 数组 */
function textOf(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content
        .filter((part) => part && (part.type === "text" || typeof part.text === "string"))
        .map((part) => String(part.text || ""))
        .join("\n");
}

function isToolResultOnly(content) {
    if (!Array.isArray(content) || !content.length) return false;
    return content.every((part) => part && part.type === "tool_result");
}

function looksInjected(text) {
    const value = String(text || "").trim();
    if (!value) return true;
    return INJECTED.some((pattern) => pattern.test(value));
}

/** 时间戳解析：ISO 字符串 → 毫秒 */
function parseTime(value) {
    if (!value) return 0;
    const stamp = Date.parse(String(value));
    return Number.isFinite(stamp) ? stamp : 0;
}

/** promptSource 的优先级：人打的最高 */
const SOURCE_RANK = { typed: 3, "": 2, sdk: 1 };

/** 从文本里提取一条会话的元数据（标题 / 轮数 / 起止时间 / cwd） */
function extractSession(text, meta) {
    let sessionId = meta.sessionId || "";
    let cwd = "";
    let startedMs = 0;
    let lastMs = 0;
    let turns = 0;
    let title = "";
    let titleRank = 0;

    for (const line of text.split("\n")) {
        if (!line) continue;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;                     // 半行/坏行跳过（文件可能正在写）
        }
        if (!record || typeof record !== "object") continue;
        if (record.sessionId) sessionId = String(record.sessionId);
        if (!cwd && record.cwd) cwd = String(record.cwd);
        const at = parseTime(record.timestamp);
        if (at) {
            if (!startedMs || at < startedMs) startedMs = at;
            if (at > lastMs) lastMs = at;
        }
        if (record.type !== "user" || record.isSidechain) continue;
        const message = record.message || {};
        if (message.role && message.role !== "user") continue;
        if (isToolResultOnly(message.content)) continue;   // 工具结果不是人说的话
        const value = textOf(message.content).trim();
        if (!value) continue;
        turns += 1;
        if (looksInjected(value)) continue;
        const rank = SOURCE_RANK[String(record.promptSource || "")] || 1;
        if (rank > titleRank) {
            titleRank = rank;
            title = value.replace(/\s+/g, " ").slice(0, PROMPT_MAX);
        }
    }

    return {
        client: "claude",
        interrupted: 0,
        session_id: sessionId,
        cwd,
        project: cwd ? path.basename(cwd.replace(/[\\/]+$/, "")) : "",
        title,
        title_source: title ? "fallback" : "",
        first_prompt: title,
        started_at_ms: startedMs || Math.round(meta.mtimeMs),
        last_at_ms: lastMs || Math.round(meta.mtimeMs),
        turns,
        providers: ["claude-code"],
        via_gateway: true,                // 由调用方按 settings 判定后才调用这里
    };
}

/**
 * 扫描本机 Claude Code 会话。
 * @param {{limit?: number, maxAgeDays?: number, gatewayHosts?: string[]}} options
 */
function scanClaudeSessions(options) {
    const opts = options || {};
    const limit = Number(opts.limit) > 0 ? Number(opts.limit) : DEFAULT_LIMIT;
    const maxAgeDays = Number(opts.maxAgeDays) > 0 ? Number(opts.maxAgeDays) : 60;
    const cutoff = Date.now() - maxAgeDays * 86400 * 1000;

    const baseUrl = gatewayBaseUrl();
    if (!viaGateway(baseUrl, opts.gatewayHosts)) {
        // 直连官方（或没装）：没有网关会话可统计
        return { sessions: [], scanned: 0, errors: 0, root: projectsDir(), viaGateway: false };
    }

    const files = listSessionFiles(limit * 2).filter((item) => item.mtimeMs >= cutoff);
    const sessions = [];
    let errors = 0;
    for (const item of files) {
        if (sessions.length >= limit) break;
        try {
            let extracted = null;
            for (const chunk of READ_CHUNKS) {
                const buffer = readHead(item.file, Math.min(chunk, item.size));
                const text = buffer.toString("utf8");
                // 末尾那个半行 JSON 解析失败会自动跳过，不用特殊处理
                extracted = extractSession(text, item);
                if (extracted.title && extracted.started_at_ms) break;
                if (buffer.length >= item.size) break;
            }
            if (extracted && extracted.session_id) sessions.push(extracted);
        } catch (error) {
            errors += 1;
        }
    }
    return { sessions, scanned: files.length, errors, root: projectsDir(), viaGateway: true };
}

module.exports = { scanClaudeSessions, extractSession, listSessionFiles, gatewayBaseUrl, viaGateway };
