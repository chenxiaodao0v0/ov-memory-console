/* 读本机会话的完整对话（正文只在本机显示，绝不上传控制台）。
 *
 * 为什么在 App 侧读：magpie 的 transcript.go 也是直接读 agent 自己的会话文件
 * （"The file is only read; magpie keeps no copy"）。我们只把会话「标题」上报
 * 控制台，正文留在本机，隐私边界不变。
 *
 * 支持：DSH（zstd 多帧 JSONL）、Codex（rollout JSONL）。
 */

const fs = require("fs");
const path = require("path");

const dsh = require("./dshsessions");
const codex = require("./codexsessions");
const claude = require("./claudesessions");

// 与 magpie 的 transcriptMax 对齐：一次最多读 40 万字符，超出标记 cut
const MAX_CHARS = 400_000;
// 单条消息最多留这么多字符（工具输出常常几十万字符）
const PART_MAX = 20_000;

function clip(text, limit) {
    const value = String(text || "");
    if (value.length <= limit) return { text: value, cut: 0 };
    return { text: value.slice(0, limit), cut: value.length - limit };
}

/** 把 content 数组拼成纯文本（DSH / Codex 都是这个形状） */
function textOfContent(content) {
    if (typeof content === "string") return content;
    if (!Array.isArray(content)) return "";
    return content
        .map((part) => {
            if (!part) return "";
            if (typeof part === "string") return part;
            return part.text || part.content || "";
        })
        .filter((value) => typeof value === "string" && value)
        .join("\n");
}

function pushPart(box, part) {
    const { text, cut } = clip(part.text, PART_MAX);
    if (!text.trim()) return;
    box.size += text.length;
    box.parts.push({
        role: part.role || "",
        kind: part.kind || "text",
        name: part.name || "",
        text,
        cut,
        at: part.at || 0,
    });
}

/** DSH 记录 → parts */
function dshParts(text, box) {
    for (const line of text.split("\n")) {
        if (!line) continue;
        if (box.size >= MAX_CHARS) { box.cut = true; return; }
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;
        }
        if (!record || typeof record !== "object") continue;
        const data = record.data || {};
        const at = Number(record.time || 0);
        if (record.type === "user/message") {
            const source = (data.source && data.source.kind) || "user";
            if (source !== "user" && source !== "system") continue;
            pushPart(box, { role: source === "user" ? "user" : "system",
                            kind: "text", text: textOfContent(data.content), at });
        } else if (record.type === "assistant/message") {
            const message = data.message || {};
            for (const part of message.content || []) {
                const type = String((part && part.type) || "");
                if (type === "text") {
                    pushPart(box, { role: "assistant", kind: "text",
                                    text: part.text || "", at, model: message.model });
                } else if (type === "reasoning") {
                    pushPart(box, { role: "assistant", kind: "thinking",
                                    text: part.text || "", at, model: message.model });
                }
            }
        } else if (record.type === "tool/call") {
            pushPart(box, {
                role: "tool", kind: "tool_call", name: String(data.name || ""),
                text: typeof data.arguments === "string"
                    ? data.arguments : JSON.stringify(data.arguments || {}), at,
            });
        } else if (record.type === "tool/result") {
            const message = data.message || {};
            pushPart(box, { role: "tool", kind: "tool_result",
                            text: textOfContent(message.content), at });
        }
    }
}

/** Codex rollout 记录 → parts */
function codexParts(text, box) {
    for (const line of text.split("\n")) {
        if (!line) continue;
        if (box.size >= MAX_CHARS) { box.cut = true; return; }
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;
        }
        if (!record || record.type !== "response_item") continue;
        const payload = record.payload || {};
        const at = Number(record.timestamp ? Date.parse(record.timestamp) : 0) || 0;
        if (payload.type === "message") {
            const role = String(payload.role || "");
            if (role !== "user" && role !== "assistant" && role !== "system") continue;
            pushPart(box, { role, kind: "text",
                            text: textOfContent(payload.content), at, model: payload.model });
        } else if (payload.type === "reasoning") {
            const summary = (payload.summary || []).map((item) => item && item.text).filter(Boolean);
            pushPart(box, { role: "assistant", kind: "thinking",
                            text: summary.join("\n") || payload.content || "", at });
        } else if (payload.type === "function_call") {
            pushPart(box, { role: "tool", kind: "tool_call",
                            name: String(payload.name || ""),
                            text: String(payload.arguments || ""), at });
        } else if (payload.type === "function_call_output") {
            pushPart(box, { role: "tool", kind: "tool_result",
                            text: String(payload.output || ""), at });
        }
    }
}

/** Claude Code 记录 → parts（user / assistant / 工具调用与结果） */
function claudeParts(text, box) {
    for (const line of text.split("\n")) {
        if (!line) continue;
        if (box.size >= MAX_CHARS) { box.cut = true; return; }
        let record;
        try {
            record = JSON.parse(line);
        } catch (error) {
            continue;
        }
        if (!record || record.isSidechain) continue;
        const message = record.message || {};
        const at = record.timestamp ? Date.parse(record.timestamp) : 0;
        const content = message.content;
        if (record.type === "user") {
            const parts = Array.isArray(content) ? content : [];
            const toolResults = parts.filter((part) => part && part.type === "tool_result");
            if (toolResults.length) {
                for (const part of toolResults) {
                    pushPart(box, { role: "tool", kind: "tool_result",
                                    text: textOfContent(part.content), at });
                }
                continue;
            }
            pushPart(box, { role: "user", kind: "text", text: textOfContent(content), at });
        } else if (record.type === "assistant") {
            const parts = Array.isArray(content) ? content : [];
            for (const part of parts) {
                if (!part) continue;
                if (part.type === "text") {
                    pushPart(box, { role: "assistant", kind: "text", text: part.text || "", at, model: message.model });
                } else if (part.type === "thinking") {
                    pushPart(box, { role: "assistant", kind: "thinking", text: part.thinking || "", at });
                } else if (part.type === "tool_use") {
                    pushPart(box, { role: "tool", kind: "tool_call", name: String(part.name || ""),
                                    text: typeof part.input === "string" ? part.input : JSON.stringify(part.input || {}), at });
                }
            }
        }
    }
}

/** DSH 会话文件：目录名就是 session id，找它不用读文件 */
function findDshFile(sessionId) {
    const target = String(sessionId || "");
    if (!target) return "";
    for (const item of dsh.listSessionFiles(0) || []) {
        if (item.sessionDir === target) return item.file;
    }
    return "";
}

/** Codex 会话文件：文件名带 session id（rollout-<date>-<id>.jsonl） */
function findCodexFile(sessionId) {
    const target = String(sessionId || "");
    if (!target) return "";
    for (const item of codex.listRolloutFiles(0) || []) {
        const file = typeof item === "string" ? item : item.file;
        if (file && path.basename(file).includes(target)) return file;
    }
    return "";
}

/** Claude Code 会话文件：<projects>/<编码cwd>/<sessionId>.jsonl */
function findClaudeFile(sessionId) {
    const target = String(sessionId || "");
    if (!target) return "";
    for (const item of claude.listSessionFiles(0) || []) {
        if (item.sessionId === target) return item.file;
    }
    return "";
}

/**
 * 读一个会话的完整对话。
 *
 * @param {{client: string, sessionId: string}} payload
 * @returns {{found: boolean, client: string, parts: Array, cut: boolean, file: string}}
 */
function readTranscript(payload) {
    const client = String((payload && payload.client) || "");
    const sessionId = String((payload && payload.sessionId) || "");
    const box = { parts: [], size: 0, cut: false };
    if (!client || !sessionId) return { found: false, client, parts: [], cut: false, file: "" };

    let file = "";
    if (client === "dsh") {
        file = findDshFile(sessionId);
        if (!file) return { found: false, client, parts: [], cut: false, file: "" };
        const { text } = dsh.decodeFrames(fs.readFileSync(file), 200_000);
        dshParts(text, box);
    } else if (client === "codex") {
        file = findCodexFile(sessionId);
        if (!file) return { found: false, client, parts: [], cut: false, file: "" };
        codexParts(fs.readFileSync(file, "utf8"), box);
    } else if (client === "claude") {
        file = findClaudeFile(sessionId);
        if (!file) return { found: false, client, parts: [], cut: false, file: "" };
        claudeParts(fs.readFileSync(file, "utf8"), box);
    } else {
        return { found: false, client, parts: [], cut: false, file: "" };
    }
    // 只留最近的部分（对话通常看尾部），并标记前面被省略了多少
    const total = box.parts.length;
    const kept = box.parts.slice(-400);
    return {
        found: true,
        client,
        file: path.basename(file),
        parts: kept,
        cut: box.cut || kept.length < total,
        omitted: Math.max(total - kept.length, 0),
        chars: box.size,
    };
}

module.exports = { readTranscript, textOfContent, MAX_CHARS };
