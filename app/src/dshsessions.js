/* DSH 会话索引读取器
 *
 * 为什么需要它：DSH 把会话存在本机 `.zstd` 文件里，但**不是**普通 zstd —— 是
 * 「多个 zstd 帧拼接」的 JSONL。标准解压只能拿到第一帧，后面会报
 * `Unknown frame descriptor`（实测）。所以要按帧魔数切开、逐帧解压。
 *
 * 好消息：DSH 自己已经生成并保存了会话标题（`session/title` 事件），有三种来源：
 *   user（用户手动改名） > provider（DSH 让模型起的名） > fallback（首条消息截断）
 * 我们只需要读标题，不需要读正文。
 *
 * 读取策略：只解前 N 帧（默认 300）就能拿到 session 头 + 标题 + 首条用户消息；
 * 再用 (mtime, size) 缓存跳过没变化的文件，避免每次全量扫 600+ MB。
 */

"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const zlib = require("node:zlib");

const ZSTD_MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
// 只读文件头部：标题通常在前几十帧，没必要读完整 30MB
const READ_CHUNKS = [256 * 1024, 1024 * 1024, 4 * 1024 * 1024];
// 增量缓存：扫描 600+MB 太慢，用 (size, mtime) 跳过没变化的文件
const CACHE_FILE = "session-index-cache.json";
// 判断「最后一个回合有没有结束」要读文件尾部（只读头部会误判成未闭合）
const TAIL_BYTES = 256 * 1024;

/** 从文件尾部解码记录（起点可能落在帧中间，从第一个完整魔数开始） */
function readTailRecords(file, bytes) {
    const size = fs.statSync(file).size;
    if (!size) return [];
    const start = Math.max(0, size - bytes);
    const fd = fs.openSync(file, "r");
    let buffer;
    try {
        buffer = Buffer.alloc(size - start);
        fs.readSync(fd, buffer, 0, buffer.length, start);
    } finally {
        fs.closeSync(fd);
    }
    let offset = buffer.indexOf(ZSTD_MAGIC);
    if (offset < 0) return [];
    if (start > 0) offset = buffer.indexOf(ZSTD_MAGIC, offset + 4);
    if (offset < 0) return [];
    const slice = buffer.subarray(offset);
    const offsets = [];
    let index = slice.indexOf(ZSTD_MAGIC);
    while (index >= 0) { offsets.push(index); index = slice.indexOf(ZSTD_MAGIC, index + 4); }
    const records = [];
    for (let i = 0; i < offsets.length; i += 1) {
        const end = i + 1 < offsets.length ? offsets[i + 1] : slice.length;
        try {
            const text = zlib.zstdDecompressSync(slice.subarray(offsets[i], end)).toString("utf8");
            for (const line of text.split("\n")) {
                if (!line) continue;
                try { records.push(JSON.parse(line)); } catch (error) { /* 坏行跳过 */ }
            }
        } catch (error) { /* 坏帧跳过 */ }
    }
    return records;
}

/** 最后一个 turn 没有 end = 真中断 */
function isInterrupted(records) {
    let last = "";
    for (const record of records) {
        if (record.type === "turn/start" || record.type === "turn/end") last = record.type;
    }
    return last === "turn/start";
}
const DEFAULT_FRAMES = 300;
/** 最多上报多少个指纹时间戳（assistant/message 时间，控制台按它匹配网关会话） */
const STEP_ENDS_MAX = 60;
const DEFAULT_LIMIT = 500;
const TITLE_PRIORITY = { fallback: 1, provider: 2, user: 3 };
const PROMPT_MAX = 60;
// 只有走 OpenViking 网关的会话才算我们的统计对象；其余（exexm/com/company…）
// 是直连厂商的本地会话，不属于网关用量，必须排除。
// App 写的 DSH provider id 是 openviking，可用环境变量覆盖（逗号分隔）。
const GATEWAY_PROVIDERS = String(process.env.OV_DSH_GATEWAY_PROVIDERS || "openviking")
    .split(",").map((item) => item.trim()).filter(Boolean);

function dshRoot() {
    return process.env.DSH_HOME || path.join(os.homedir(), ".dsh");
}

function sessionsDir() {
    return path.join(dshRoot(), "sessions");
}

/* 会话文件名是**带格式版本**的：session.jsonl.zstd（v0）、session.v1..vN.jsonl.zstd。
 * DSH 自己的代码是 `generation === 0 ? "session.jsonl" : \`session.v${generation}.jsonl\``，
 * 也就是版本会随 DSH 升级变化。写死 v4 的后果：老版本会话读不到、DSH 升到 v5 后
 * 全部会话静默消失。所以这里按目录实际存在的文件挑**版本最高**的那个。 */
const SESSION_FILE_RE = /^session(?:\.v(\d+))?\.jsonl\.zstd$/;

/** 从目录里挑版本最高的会话文件名（v4 > v3 > ... > v0/none），没有就返回 "" */
function pickSessionFile(dir) {
    let names;
    try {
        names = fs.readdirSync(dir);
    } catch (error) {
        return "";
    }
    let best = "";
    let bestVersion = -1;
    for (const name of names) {
        const match = SESSION_FILE_RE.exec(name);
        if (!match) continue;
        const version = match[1] ? Number(match[1]) : 0;
        if (version > bestVersion) {
            best = name;
            bestVersion = version;
        }
    }
    return best;
}

/** 列出所有会话文件：<root>/sessions/<编码cwd>/<session-id>/session[.vN].jsonl.zstd */
function listSessionFiles(limit) {
    const root = sessionsDir();
    const out = [];
    let workspaces;
    try {
        workspaces = fs.readdirSync(root, { withFileTypes: true });
    } catch (error) {
        return out;                       // 没装 DSH / 没跑过会话
    }
    for (const workspace of workspaces) {
        if (!workspace.isDirectory()) continue;
        const dir = path.join(root, workspace.name);
        let entries;
        try {
            entries = fs.readdirSync(dir, { withFileTypes: true });
        } catch (error) {
            continue;
        }
        for (const entry of entries) {
            if (!entry.isDirectory()) continue;
            const dirPath = path.join(dir, entry.name);
            const name = pickSessionFile(dirPath);
            if (!name) continue;          // 目录在但没有会话文件（空会话）
            const file = path.join(dirPath, name);
            try {
                const stat = fs.statSync(file);
                out.push({ file, sessionDir: entry.name, workspace: workspace.name,
                           size: stat.size, mtimeMs: stat.mtimeMs });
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

function cachePath() {
    return path.join(dshRoot(), CACHE_FILE);
}

function readCache() {
    try {
        return JSON.parse(fs.readFileSync(cachePath(), "utf8")) || {};
    } catch (error) {
        return {};
    }
}

function writeCache(cache) {
    try {
        fs.writeFileSync(cachePath(), JSON.stringify(cache));
    } catch (error) {
        // 缓存写不了不影响功能
    }
}

/** 按帧魔数切开并逐帧解压；坏帧跳过不抛错（宁可少读，不能让扫描失败） */
function decodeFrames(buffer, maxFrames) {
    const offsets = [];
    let index = buffer.indexOf(ZSTD_MAGIC);
    while (index >= 0 && offsets.length <= maxFrames) {
        offsets.push(index);
        index = buffer.indexOf(ZSTD_MAGIC, index + 4);
    }
    if (!offsets.length) return { text: "", frames: 0 };
    const chunks = [];
    let frames = 0;
    for (let i = 0; i < offsets.length && frames < maxFrames; i += 1) {
        const start = offsets[i];
        const end = i + 1 < offsets.length ? offsets[i + 1] : buffer.length;
        try {
            chunks.push(zlib.zstdDecompressSync(buffer.subarray(start, end)).toString("utf8"));
            frames += 1;
        } catch (error) {
            // 帧尾可能被截断；跳过继续
        }
    }
    return { text: chunks.join(""), frames };
}

function textOf(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content
        .map((part) => (part && (part.text || part.content)) || "")
        .filter(Boolean)
        .join("\n");
}

function normaliseCwd(cwd) {
    return String(cwd || "").replace(/\\/g, "/").replace(/\/+$/, "");
}

function projectOf(cwd) {
    const clean = normaliseCwd(cwd);
    if (!clean) return "";
    return clean.split("/").filter(Boolean).pop() || "";
}

/** 收集这个会话用过的 provider（决定它是不是走了网关） */
function collectProviders(records) {
    const found = new Set();
    for (const record of records) {
        const config = record && record.data && record.data.header && record.data.header.config;
        if (config && config.provider) found.add(String(config.provider));
        if (record.type === "model/selection" && record.data && record.data.provider) {
            found.add(String(record.data.provider));
        }
    }
    return [...found];
}

/** 从解出来的 JSONL 文本里提取会话元数据 */
function extractSession(text, meta) {
    let header = null;
    const records = [];
    const titles = [];
    let firstPrompt = "";
    let turns = 0;
    let lastMs = 0;
    // 时间戳指纹：assistant/message 的时间（≈ 网关请求时间，实测命中 98~100%）。
    // 不能用 step/end：带工具调用的 step 要等工具跑完才 end，比网关请求时间晚几十秒。
    const stepEnds = [];
    let steps = 0;

    for (const line of text.split("\n")) {
        if (!line) continue;
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;
        }
        if (!record || typeof record !== "object") continue;
        records.push(record);
        if (record.time && record.time > lastMs) lastMs = record.time;
        if (record.type === "assistant/message" && record.time) {
            if (stepEnds.length < STEP_ENDS_MAX) stepEnds.push(Number(record.time));
            steps += 1;
        }

        if (record.type === "session" && !header) {
            header = record;
            continue;
        }
        if (record.type === "session/title" && record.data && record.data.title) {
            titles.push({
                title: String(record.data.title).trim(),
                source: String((record.data.source && record.data.source.kind) || "fallback"),
                time: Number(record.time || 0),
            });
            continue;
        }
        if (record.type === "user/message" && record.data) {
            const source = (record.data.source && record.data.source.kind) || "";
            // 只认人类输入：子代理 / 系统注入的不算会话名
            if (source && source !== "user") continue;
            const value = textOf(record.data.content).trim();
            if (!value) continue;
            turns += 1;
            if (!firstPrompt) {
                // 跳过明显是注入的上下文（以 XML 标签/系统提示开头）
                const looksInjected = /^<(system-reminder|local-command|environment|command)/i.test(value)
                    || /^You are running as/i.test(value);
                if (!looksInjected) firstPrompt = value.replace(/\s+/g, " ").slice(0, PROMPT_MAX);
            }
        }
    }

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

    const providers = collectProviders(records);
    const sessionId = (header && header.id) || meta.sessionDir;
    const cwd = (header && header.cwd) || "";
    const createdMs = Number((header && header.createdAt) || 0) || Math.round(meta.mtimeMs);
    return {
        client: "dsh",
        interrupted: false,
        session_id: sessionId,
        cwd,
        project: projectOf(cwd),
        title: title || firstPrompt,
        title_source: title ? titleSource : (firstPrompt ? "fallback" : ""),
        first_prompt: firstPrompt,
        started_at_ms: createdMs,
        last_at_ms: lastMs || Math.round(meta.mtimeMs),
        turns,
        steps,
        step_ends: stepEnds,
        // 指纹语义版本：缓存里没有这个标记（旧缓存存的是 step/end 且被截断）就重扫
        stamp_kind: "assistant",
        providers,
        // 走了网关才纳入统计（混合会话也算：它确实用过网关）
        via_gateway: providers.some((name) => GATEWAY_PROVIDERS.includes(name)),
    };
}

/**
 * 扫描本机 DSH 会话。
 * @param {{limit?: number, frames?: number, maxAgeDays?: number}} options
 * @returns {{sessions: Array, scanned: number, errors: number, root: string}}
 */
function scanDshSessions(options) {
    const opts = options || {};
    const limit = Number(opts.limit) > 0 ? Number(opts.limit) : DEFAULT_LIMIT;
    const frames = Number(opts.frames) > 0 ? Number(opts.frames) : DEFAULT_FRAMES;
    const maxAgeDays = Number(opts.maxAgeDays) > 0 ? Number(opts.maxAgeDays) : 60;
    const cutoff = Date.now() - maxAgeDays * 86400 * 1000;

    const files = listSessionFiles(limit * 4).filter((item) => item.mtimeMs >= cutoff);
    const cache = opts.useCache === false ? {} : readCache();
    const nextCache = {};
    const sessions = [];
    let errors = 0;
    let reused = 0;
    let skippedDirect = 0;
    for (const item of files) {
        if (sessions.length >= limit) break;
        const key = item.file;
        const hit = cache[key];
        // 缓存条目必须带 assistant 指纹（step_ends）；旧缓存存的是 step/end 且截断过，
        // 直接复用会让指纹匹配失败（0.95.0 后「会话全空」就是它）
        if (hit && hit.size === item.size && hit.mtimeMs === item.mtimeMs && hit.session
                && Array.isArray(hit.session.step_ends)
                && hit.session.stamp_kind === "assistant") {
            if (hit.session.via_gateway || opts.includeAll) {
                sessions.push(hit.session);
                nextCache[key] = hit;
                reused += 1;
            } else {
                skippedDirect += 1;
            }
            continue;
        }
        try {
            let extracted = null;
            for (const chunk of READ_CHUNKS) {
                const buffer = readHead(item.file, Math.min(chunk, item.size));
                const { text, frames: decoded } = decodeFrames(buffer, frames);
                if (!decoded) continue;
                extracted = extractSession(text, item);
                // 标题和首条消息拿到还不够：指纹要凑满 STEP_ENDS_MAX 个
                // （只读第一块时 81 轮的会话只拿到 31 个，匹配率被拉低到 35%）
                const enough = extracted.title && extracted.first_prompt
                    && extracted.step_ends.length >= STEP_ENDS_MAX;
                if (enough) break;
                if (buffer.length >= item.size) break;
            }
            if (!extracted) {
                errors += 1;
                continue;
            }
            // 缓存里存全部（含直连会话），但只上报走了网关的
            const tail = readTailRecords(item.file, TAIL_BYTES);
            extracted.interrupted = isInterrupted(tail);
            // last_at_ms 用尾部记录修正：只读头部的 lastMs 对长会话是旧的，
            // 会影响「开始/结束时间」展示与几何匹配
            for (const record of tail) {
                if (record && record.time && record.time > extracted.last_at_ms) {
                    extracted.last_at_ms = Number(record.time);
                }
            }
            nextCache[key] = { size: item.size, mtimeMs: item.mtimeMs, session: extracted };
            if (extracted.via_gateway || opts.includeAll) {
                sessions.push(extracted);
            } else {
                skippedDirect += 1;
            }
        } catch (error) {
            errors += 1;
        }
    }
    if (opts.useCache !== false) writeCache(nextCache);
    return { sessions, scanned: files.length, errors, reused, skippedDirect,
             gatewayProviders: GATEWAY_PROVIDERS, root: sessionsDir() };
}

module.exports = { scanDshSessions, decodeFrames, extractSession, listSessionFiles,
                   pickSessionFile,
                   collectProviders, isInterrupted, GATEWAY_PROVIDERS };
