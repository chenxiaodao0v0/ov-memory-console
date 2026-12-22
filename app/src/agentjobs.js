/* App 异步任务跟踪器：统一管理分享原件 / 提炼等后台任务。
 *
 * 职责：
 *   · App 发起 job 后登记 id；
 *   · 定时轮询 /api/agent/jobs/active（在跑的），消失的按 id 取终态；
 *   · 任务状态写入当前快照，供 ballData().tasks 推给 exebao 悬浮球；
 *   · 完成时保留结果（草稿），供用户在球上点开查看；
 *   · 不碰 UI，不假设任何具体任务类型——未来新任务只需登记 id。
 */

const https = require("node:https");
const http = require("node:http");

const POLL_MS = 1500;
const KEEP_FINISHED_MS = 5 * 60 * 1000;   // 完成的任务保留 5 分钟供查看

/** 带 apply_token 的 GET（token 放 query，与 /api/agent/* 一致）。 */
function getJson(base, apiPath, token) {
    return new Promise((resolve) => {
        let url;
        try { url = new URL(base.replace(/\/+$/, "") + apiPath); }
        catch (error) { resolve({ ok: false, error: "控制台地址不合法" }); return; }
        const client = url.protocol === "https:" ? https : http;
        const req = client.request({
            method: "GET", hostname: url.hostname, port: url.port,
            path: url.pathname + url.search, timeout: 15000,
            headers: { Accept: "application/json" },
        }, (res) => {
            let text = "";
            res.setEncoding("utf8");
            res.on("data", (c) => { text += c; });
            res.on("end", () => {
                let body = null;
                try { body = JSON.parse(text); } catch (error) { body = null; }
                resolve({ ok: res.statusCode === 200, status: res.statusCode, body });
            });
        });
        req.on("timeout", () => req.destroy(new Error("请求超时")));
        req.on("error", (error) => resolve({ ok: false, error: error.message }));
        req.end();
    });
}

function createJobTracker({ readConfig, onUpdate }) {
    const tracked = new Map();   // id -> { id, kind, label, status, done, total, current, result, finishedAt }
    let timer = null;

    // 每次请求重新读 config：用户可能启动后才绑定身份（token 那时才写入）
    const request = (method, apiPath) => {
        const config = readConfig();
        const base = config.consoleUrl || "";
        const token = config.applyToken || "";
        const sep = apiPath.includes("?") ? "&" : "?";
        return getJson(base, `${apiPath}${sep}token=${encodeURIComponent(token)}`, token);
    };

    function snapshot() {
        return [...tracked.values()];
    }

    function activeSnapshot() {
        return snapshot().filter((j) => j.status === "running");
    }

    function track(job) {
        if (!job || !job.id) return;
        tracked.set(job.id, {
            id: job.id,
            kind: job.kind || "",
            label: job.label || "",
            status: job.status || "running",
            done: job.done || 0,
            total: job.total || 1,
            current: job.current || "",
            result: null,
            resultTries: 0,
            finishedAt: 0,
        });
        ensurePolling();
        onChange();
    }

    function apply(job) {
        const cur = tracked.get(job.id);
        if (!cur) return;
        cur.status = job.status;
        cur.done = job.done ?? cur.done;
        cur.total = job.total ?? cur.total;
        cur.current = job.current || "";
        if (job.status !== "running") {
            if (!cur.finishedAt) cur.finishedAt = Date.now();
            // result 可能后到（active 不带，get 才带）：只要拿到就更新
            if (job.result && !cur.result) cur.result = job.result;
        }
    }

    function onChange() {
        if (typeof onUpdate === "function") onUpdate(snapshot());
    }

    async function poll() {
        const running = [...tracked.values()].filter((j) => j.status === "running");
        // 完成但还没取到结果的任务也要继续轮询取 result（草稿就在里面）
        const needResult = [...tracked.values()].filter((j) =>
            j.status !== "running" && !j.result && j.resultTries < 5);
        if (!running.length && !needResult.length) {
            stopPolling();
            return;
        }
        try {
            const active = await request("GET", "/api/agent/jobs/active");
            const activeIds = new Set(((active && active.body) || {}).jobs?.map((j) => j.id) || []);
            for (const job of ((active && active.body) || {}).jobs || []) apply(job);
            // 从 active 消失的 running 任务：取终态（含 result）
            for (const j of running) {
                if (activeIds.has(j.id)) continue;
                await fetchResult(j);
            }
            // 完成但 result 为空的：补取一次
            for (const j of needResult) {
                if (j.result) continue;
                await fetchResult(j);
            }
            // 清理过期的已完成任务
            const now = Date.now();
            for (const [id, j] of tracked) {
                if (j.status !== "running" && j.finishedAt && now - j.finishedAt > KEEP_FINISHED_MS) {
                    tracked.delete(id);
                }
            }
            onChange();
        } catch (error) {
            // 网络抖动：下次轮询重试，不打断任务
        }
    }

    /** 取单个任务的终态（含 result）；记录尝试次数，失败多次就放弃 */
    async function fetchResult(job) {
        job.resultTries = (job.resultTries || 0) + 1;
        const one = await request("GET", `/api/agent/jobs/get?id=${encodeURIComponent(job.id)}`);
        if (one && one.ok && one.body) apply(one.body);
    }
    function ensurePolling() {
        if (timer) return;
        poll();
        timer = setInterval(poll, POLL_MS);
    }

    function stopPolling() {
        if (timer) { clearInterval(timer); timer = null; }
    }

    function getResult(id) {
        const j = tracked.get(id);
        return j ? j.result : null;
    }

    return { track, snapshot, activeSnapshot, getResult, stopPolling };
}

module.exports = { createJobTracker };
