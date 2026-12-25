/* 会话索引扫描的 worker 入口。
 *
 * 为什么单开线程：DSH 会话是 zstd 多帧 + 几十 MB 的文件，冷扫一次实测 6 秒
 * （342 个文件 / 610 MB）。这段跑在 Electron 主进程里会**卡住整个界面**
 * （窗口无响应、托盘不响应）。放到 worker_threads 里，主进程照样响应 IPC。
 *
 * 主进程侧见 main.js 的 scanLocalSessions()：worker 失败/超时会退回到
 * 进程内同步扫描，保证功能不因线程问题整体失效。
 */

"use strict";

const { parentPort, workerData } = require("node:worker_threads");

const dshSessions = require("./dshsessions");
const codexSessions = require("./codexsessions");
const claudeSessions = require("./claudesessions");

const options = workerData || {};

const merged = {
    sessions: [],
    scanned: 0,
    errors: 0,
    skippedDirect: 0,
    reused: 0,
    byClient: {},
    worker: true,
};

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

const limit = Number(options.limit) || 300;
const frames = Number(options.frames) || 300;
const maxAgeDays = Number(options.maxAgeDays) || 60;

scan("dsh", () => dshSessions.scanDshSessions({ limit, frames, maxAgeDays }));
scan("codex", () => codexSessions.scanCodexSessions({ limit, maxAgeDays }));
scan("claude", () => claudeSessions.scanClaudeSessions({
    limit,
    maxAgeDays,
    gatewayHosts: options.gatewayHosts || [],
}));

parentPort.postMessage(merged);
