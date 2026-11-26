/* 轮询式观察团队回流：每 5 分钟触发一轮，直到有会话被选中（sessions>0）或超时。
 *
 * 为什么不是"睡够 30 分钟再跑一次"：空闲门槛刚好卡在边界上，早一分钟还是
 * sessions=0。轮询能把「被选中」的那一刻连同结果一起抓住。
 *
 * 环境变量：CONSOLE_TOKEN / LISEN_KEY / TEAM_ID / TEAM_SLUG / MEMBERS / MAX_ROUNDS
 */

const https = require("node:https");

const CONSOLE = process.env.CONSOLE_HOST || "intra-t-ov-memory-console.exexm.com";
const OV = process.env.OV_HOST || "intra-dev-openviking-memory.exexm.com";
const TEAM_ID = process.env.TEAM_ID || "";
const TEAM_SLUG = process.env.TEAM_SLUG || "";
const CONSOLE_TOKEN = process.env.CONSOLE_TOKEN || "";
const ADMIN_OV_KEY = process.env.LISEN_KEY || "";
const MEMBERS = (process.env.MEMBERS || "Jiashuai_Chen,Jingyu_Luo").split(",").filter(Boolean);
const MAX_ROUNDS = Number(process.env.MAX_ROUNDS || 10);
const ROUND_MS = Number(process.env.ROUND_MS || 5 * 60 * 1000);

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

async function state() {
    return json(await req(CONSOLE, "GET", "/api/team/sync", null, CONSOLE_TOKEN));
}

(async () => {
    if (!TEAM_ID) throw new Error("缺少 TEAM_ID");

    let hit = false;
    for (let round = 1; round <= MAX_ROUNDS; round += 1) {
        await req(CONSOLE, "POST", "/api/team/sync", { action: "run", team_id: TEAM_ID }, CONSOLE_TOKEN);
        let report = {};
        for (let i = 0; i < 24; i += 1) {
            await sleep(10000);
            const s = await state();
            if (!s.running) {
                report = s.last_report || {};
                break;
            }
        }
        const sessions = Number(report.sessions || 0);
        console.log(
            `[backflow] 第 ${round} 轮 sessions=${sessions} copied=${report.copied} ` +
                `skipped=${report.skipped} failed=${report.failed} errors=${(report.errors || []).join(";")}`,
        );
        if (sessions > 0) {
            hit = true;
            break;
        }
        if (round < MAX_ROUNDS) await sleep(ROUND_MS);
    }

    if (!hit) {
        console.log("[backflow] 窗口内没有会话被选中，放弃");
        return;
    }

    const s = await state();
    for (const t of s.teams || []) {
        console.log(`[backflow] 团队 ${t.name}: sessions=${t.sessions} done=${t.done} failed=${t.failed}`);
    }
    const memories = json(await req(CONSOLE, "GET", "/api/memories?user=team-console-verify&category=all", null, CONSOLE_TOKEN));
    const list = memories.memories || [];
    console.log(`[backflow] 团队用户记忆 ${list.length} 条`);
    for (const m of list.slice(0, 8)) console.log("   ", m.uri);

    for (const member of MEMBERS) {
        const nodes = await tree(`viking://resources/team-memory/${TEAM_SLUG}/${member}`);
        console.log(`[backflow] ${member} 团队目录节点 ${nodes.length} 个`);
        for (const n of nodes.slice(0, 8)) console.log("   ", (n.isDir ? "[d] " : "") + (n.rel_path || n.uri));
    }
})().catch((e) => console.error("[backflow] ERR", e && e.message));
