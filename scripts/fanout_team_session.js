/* 手工扇出一轮「团队会话 → 成员团队目录」，用来立刻验证目的地是否可用。
 *
 * 为什么手工做：产品里的 team_sync 只搬「空闲 ≥ team_sync_min_idle_seconds（默认 1800 秒）」
 * 的会话，`POST /api/team/sync` 是唯一触发器且不接受跳过门槛的参数。刚写入的会话
 * 一定被过滤掉（实测 sessions=0）。这里按产品 `_run_one` 的同样步骤手工跑一次：
 *   读团队会话消息 → 清洗成 specs → 写进成员空间的 team-sync-* 会话 → commit → 等提炼
 * 用的是同一批接口、同一套目标会话命名，所以结果能说明「团队目录这条目的地是通的」；
 * 但它绕过了调度与水位，不能替代「定时回流」本身的验证（那个由后台任务等窗口）。
 */

const https = require("node:https");

const CONSOLE = process.env.CONSOLE_HOST || "intra-t-ov-memory-console.exexm.com";
const OV = process.env.OV_HOST || "intra-dev-openviking-memory.exexm.com";
const TEAM_ID = process.env.TEAM_ID || "";
const TEAM_SLUG = process.env.TEAM_SLUG || "";
const SOURCE_SESSION = process.env.SOURCE_SESSION || "";
const ADMIN_OV_KEY = process.env.LISEN_KEY || "";
const MEMBERS = (process.env.MEMBERS || "")
    .split(",")
    .filter(Boolean)
    .map((item) => {
        const [user, key] = item.split("=");
        return { user, gatewayKey: key };
    });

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

/**
 * 读团队会话的全部消息：live 的 messages.jsonl + history 下的 archive。
 *
 * 不能用 `/api/v1/sessions/{sid}/context`：commit 之后消息就归档了，context 只剩
 * 未提交的增量（实测返回 0 条）。产品里 `read_session_messages` 也是直读这两个位置。
 */
async function readSessionMessages(teamUser, sessionId, key) {
    const base = `viking://user/${teamUser}/sessions/${sessionId}`;
    const rows = [];
    const push = (text) => {
        for (const line of String(text || "").split("\n")) {
            const trimmed = line.trim();
            if (!trimmed) continue;
            try {
                rows.push(JSON.parse(trimmed));
            } catch (e) {
                /* 跳过坏行 */
            }
        }
    };

    const live = await req(OV, "GET", `/api/v1/content/read?uri=${encodeURIComponent(base + "/messages.jsonl")}`, null, key);
    // 空文件在对象存储上会变成 500（Range Not Satisfiable），按空处理即可
    if (live.status === 200) push(live.text);

    const tree = json(await req(OV, "GET",
        `/api/v1/fs/tree?uri=${encodeURIComponent(base + "/history")}&level_limit=9&node_limit=2000`, null, key));
    const nodes = Array.isArray(tree.result) ? tree.result : [];
    for (const node of nodes) {
        const uri = String(node.uri || node.path || "");
        if (!uri.endsWith("messages.jsonl")) continue;
        const got = await req(OV, "GET", `/api/v1/content/read?uri=${encodeURIComponent(uri)}`, null, key);
        if (got.status === 200) push(got.text);
    }

    rows.sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || "")));
    const seen = new Set();
    return rows.filter((row) => {
        const id = String(row.id || "");
        if (id && seen.has(id)) return false;
        if (id) seen.add(id);
        return true;
    });
}

/** 把 OV 的会话消息洗成可重放的 specs（只保留文本，工具调用压成一行）。 */
function toSpecs(messages) {
    const specs = [];
    for (const m of messages || []) {
        const role = String(m.role || "user");
        if (role !== "user" && role !== "assistant") continue;
        const texts = [];
        for (const part of m.parts || m.content || []) {
            if (typeof part === "string") {
                texts.push(part);
                continue;
            }
            if (!part || typeof part !== "object") continue;
            if (part.type === "text" && part.text) texts.push(String(part.text));
            else if (part.type === "tool_use" || part.tool_name) {
                const name = part.tool_name || part.name || "tool";
                texts.push(`[工具] ${name}`);
            }
        }
        const text = texts.join("\n").trim();
        if (text) specs.push({ role, parts: [{ type: "text", text }] });
    }
    return specs;
}

async function ovkeyOf(gatewayKey, identity) {
    const bind = json(await req(CONSOLE, "POST", "/api/agent/bind", { key: gatewayKey }));
    if (!bind.apply_token) return "";
    if (identity) {
        await req(CONSOLE, "POST", "/api/agent/identity", { token: bind.apply_token, identity });
    }
    const ok = json(await req(CONSOLE, "POST", "/api/agent/ovkey", { token: bind.apply_token }));
    if (identity) {
        await req(CONSOLE, "POST", "/api/agent/identity", { token: bind.apply_token, identity: "personal" });
    }
    return String(ok.key || "");
}

async function waitTask(taskId, key) {
    for (let i = 0; i < 40; i += 1) {
        await sleep(5000);
        const t = json(await req(OV, "GET", `/api/v1/tasks/${taskId}`, null, key));
        const status = String(t.status || "").toLowerCase();
        if (["completed", "done", "success", "failed", "completed_with_errors"].includes(status)) {
            return status;
        }
    }
    return "timeout";
}

async function tree(uri) {
    const body = json(
        await req(OV, "GET", `/api/v1/fs/tree?uri=${encodeURIComponent(uri)}&level_limit=9&node_limit=500`, null, ADMIN_OV_KEY),
    );
    return Array.isArray(body.result) ? body.result : [];
}

(async () => {
    if (!SOURCE_SESSION || !TEAM_SLUG || !MEMBERS.length) {
        throw new Error("缺少 SOURCE_SESSION / TEAM_SLUG / MEMBERS");
    }

    // 团队用户的 OV 钥匙：用「归属切到团队」的那个成员身份去取（控制台按身份下发）
    const ownerKey = process.env.TEAM_OV_KEY || (MEMBERS[0] && (await ovkeyOf(MEMBERS[0].gatewayKey, `team:${TEAM_ID}`)));
    if (!ownerKey) throw new Error("拿不到团队用户的 OV 钥匙");
    const teamOvKey = ownerKey;

    const messages = await readSessionMessages(process.env.TEAM_USER || "team-console-verify", SOURCE_SESSION, teamOvKey);
    const specs = toSpecs(messages);
    console.log(`[fanout] 源会话 ${SOURCE_SESSION}: 原始消息 ${messages.length} 条 → 可重放 ${specs.length} 条`);
    if (!specs.length) {
        console.log("[fanout] 没有可重放的消息，先确认源会话里真有内容");
        return;
    }

    for (const member of MEMBERS) {
        const key = await ovkeyOf(member.gatewayKey);
        if (!key) {
            console.log(`[fanout] ${member.user}: 拿不到 OV 钥匙，跳过`);
            continue;
        }
        const target = `team-sync-manual-${Date.now().toString(36)}-${member.user}`;
        const head = {
            role: "user",
            parts: [{ type: "text", text: `[来自团队「控制台联调验证」的会话 ${SOURCE_SESSION}]` }],
        };
        const payload = [head, ...specs];
        const wrote = await req(OV, "POST", `/api/v1/sessions/${target}/messages/batch`, { messages: payload }, key);
        console.log(`[fanout] ${member.user}: 写 ${payload.length} 条 -> ${wrote.status}`);
        if (wrote.status !== 200) {
            console.log("    ", wrote.text.slice(0, 160));
            continue;
        }
        const commit = json(await req(OV, "POST", `/api/v1/sessions/${target}/commit`, { keep_recent_count: 0 }, key));
        const taskId = String(commit.task_id || "");
        console.log(`[fanout] ${member.user}: commit task=${taskId || "(无)"}`);
        if (taskId) {
            const status = await waitTask(taskId, key);
            console.log(`[fanout] ${member.user}: 提炼 ${status}`);
        }
    }

    for (const member of MEMBERS) {
        const nodes = await tree(`viking://resources/team-memory/${TEAM_SLUG}/${member.user}`);
        console.log(`[fanout] ${member.user} 团队目录节点 ${nodes.length} 个`);
        for (const n of nodes.slice(0, 8)) console.log("   ", (n.isDir ? "[d] " : "") + (n.rel_path || n.uri));
    }
    console.log(`[fanout] team_id=${TEAM_ID}`);
})().catch((e) => console.error("[fanout] ERR", e && e.message));
