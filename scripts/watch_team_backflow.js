/* 等团队回流窗口过去后，验证「团队记忆是否真的扇出到成员的团队目录」。
 *
 * 背景：team_sync 只搬「空闲 >= min_idle_seconds（默认 30 分钟）」的会话，
 * 刚写入的会话会被空闲门槛过滤，所以这里等窗口过去再触发一轮，看三处证据：
 *   1. 团队用户空间提炼出了哪些记忆
 *   2. 回流任务的 sessions / copied / 错误
 *   3. 每个成员的团队目录下有没有文件
 *
 * 环境变量：CONSOLE_TOKEN / LISEN_KEY / TEAM_ID / TEAM_SLUG / WAIT_MS
 */

const https = require("node:https");

const CONSOLE = process.env.CONSOLE_HOST || "intra-t-ov-memory-console.exexm.com";
const OV = process.env.OV_HOST || "intra-dev-openviking-memory.exexm.com";
const TEAM_ID = process.env.TEAM_ID || "";
const TEAM_SLUG = process.env.TEAM_SLUG || "";
const CONSOLE_TOKEN = process.env.CONSOLE_TOKEN || "";
const ADMIN_OV_KEY = process.env.LISEN_KEY || "";
const WAIT_MS = Number(process.env.WAIT_MS || 32 * 60 * 1000);
const MEMBERS = (process.env.MEMBERS || "Jiashuai_Chen,Jingyu_Luo").split(",");

function req(host, method, p, body, key) {
    return new Promise((resolve) => {
        const payload = body ? Buffer.from(JSON.stringify(body)) : null;
        const headers = {};
        if (payload) {
            headers["Content-Type"] = "application/json";
            headers["Content-Length"] = payload.length;
        }
        if (key) headers.Authorization = "Bearer " + key;
        const r = https.request({ method, hostname: host, path: p, timeout: 120000, headers }, (res) => {
            let t = "";
            res.setEncoding("utf8");
            res.on("data", (c) => (t += c));
            res.on("end", () => resolve({ status: res.statusCode, text: t }));
        });
        r.on("error", (e) => resolve({ status: 0, text: String(e && e.message) }));
        if (payload) r.write(payload);
        r.end();
    });
}
const json = (r) => {
    try {
        return JSON.parse(r.text);
    } catch (e) {
        return {};
    }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function tree(uri) {
    const body = json(
        await req(OV, "GET", `/api/v1/fs/tree?uri=${encodeURIComponent(uri)}&level_limit=9&node_limit=500`, null, ADMIN_OV_KEY),
    );
    return Array.isArray(body.result) ? body.result : [];
}

(async () => {
    if (!TEAM_ID) throw new Error("缺少 TEAM_ID");
    console.log(`[backflow] 等待空闲窗口过去，${Math.round(WAIT_MS / 60000)} 分钟后触发`);
    await sleep(WAIT_MS);

    await req(CONSOLE, "POST", "/api/team/sync", { action: "run", team_id: TEAM_ID }, CONSOLE_TOKEN);

    let report = {};
    for (let i = 0; i < 60; i += 1) {
        await sleep(10000);
        const state = json(await req(CONSOLE, "GET", "/api/team/sync", null, CONSOLE_TOKEN));
        if (!state.running) {
            report = state.last_report || {};
            break;
        }
    }
    console.log(
        `[backflow] sessions=${report.sessions} files=${report.files} copied=${report.copied} ` +
            `skipped=${report.skipped} failed=${report.failed} errors=${(report.errors || []).join(";")}`,
    );

    const teams = json(await req(CONSOLE, "GET", "/api/team/sync", null, CONSOLE_TOKEN)).teams || [];
    for (const t of teams) {
        console.log(`[backflow] 团队 ${t.name}: sessions=${t.sessions} done=${t.done} failed=${t.failed}`);
    }

    const memories = json(await req(CONSOLE, "GET", "/api/memories?user=team-console-verify&category=all", null, CONSOLE_TOKEN));
    const list = memories.memories || [];
    console.log(`[backflow] 团队用户记忆 ${list.length} 条`);
    for (const m of list.slice(0, 5)) console.log("   ", m.uri);

    for (const member of MEMBERS) {
        const nodes = await tree(`viking://resources/team-memory/${TEAM_SLUG}/${member}`);
        console.log(`[backflow] ${member} 团队目录节点 ${nodes.length} 个`);
        for (const n of nodes.slice(0, 8)) console.log("   ", (n.isDir ? "[d] " : "") + (n.rel_path || n.uri));
    }
})().catch((e) => console.error("[backflow] ERR", e && e.message));
