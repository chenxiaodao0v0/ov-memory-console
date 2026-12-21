/* 本机会话目录扫描的 worker 入口。
 *
 * 冷扫要解码几百 MB 的 DSH/Codex 会话文件（实测 25~30 秒），
 * 放主进程会卡死界面；worker 里跑，主进程用事件循环等待。
 */

"use strict";

const { parentPort, workerData } = require("node:worker_threads");

const { scanCatalog } = require("./sessioncatalog");

try {
    parentPort.postMessage(scanCatalog(workerData || {}));
} catch (error) {
    parentPort.postMessage({ error: String((error && error.message) || error) });
}
