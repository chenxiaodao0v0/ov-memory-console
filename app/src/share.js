/* 案例分享：记忆代理 App 与控制台 /api/agent/share/* 的桥接。
 *
 * 安全边界：App 只持有 apply_token（绑定时控制台下发），不持有控制台登录 token。
 * 服务端从 token 反查 user，且只接受 viking://user/<自己>/memories/ 下的 URI，
 * 所以这里不传 user、也不能操作团队空间或别人的记忆。
 */

const https = require("node:https");
const http = require("node:http");

const CONSOLE_PATHS = {
    cases: "/api/agent/share/cases",
    content: "/api/agent/share/content",
    original: "/api/agent/share/original",
    distill: "/api/agent/share/distill",
    publish: "/api/agent/share/publish",
};

function request(base, path, { method = "GET", token, body } = {}) {
    return new Promise((resolve) => {
        let target;
        try { target = new URL(base.replace(/\/+$/, "") + path); }
        catch (error) { resolve({ ok: false, error: "控制台地址不合法" }); return; }
        const payload = body ? Buffer.from(JSON.stringify(body)) : null;
        const headers = { Accept: "application/json" };
        if (payload) { headers["Content-Type"] = "application/json"; headers["Content-Length"] = payload.length; }
        // 避免和控制台 token 的头语义混淆。
        const client = target.protocol === "https:" ? https : http;
        const req = client.request({
            method, hostname: target.hostname, port: target.port,
            path: target.pathname + target.search, timeout: 60000, headers,
        }, (res) => {
            let text = "";
            res.setEncoding("utf8");
            res.on("data", (chunk) => { text += chunk; });
            res.on("end", () => {
                let parsed = null;
                try { parsed = JSON.parse(text); } catch (error) { parsed = null; }
                let error = parsed && parsed.error;
                if (res.statusCode === 404) {
                    error = "控制台还没部署案例详情接口，请让管理员重新部署服务端";
                } else if (res.statusCode === 401) {
                    // 老版本控制台没有 /api/agent/share/* 白名单，会误报"控制台 token 缺失"。
                    // 绑定时已经验过身份，这里提示部署问题而不是让用户去找 token。
                    error = "控制台尚未部署案例分享接口，请让管理员重新部署后再试（不需要控制台 token）";
                }
                resolve({ ok: res.statusCode === 200, status: res.statusCode, body: parsed, error });
            });
        });
        req.on("timeout", () => req.destroy(new Error("请求超时")));
        req.on("error", (error) => resolve({ ok: false, error: error.message }));
        if (payload) req.write(payload);
        req.end();
    });
}

function createShareService({ readConfig, postJson }) {
    // 关键：不能在这里缓存 config —— 用户可能启动 App 后才绑定身份，
    // 那时 token 才写进配置。每次请求都重新读，才能拿到最新的 applyToken。
    const current = () => {
        const config = readConfig();
        return { base: config.consoleUrl || "", token: config.applyToken || "" };
    };

    return {
        /** 列出本人个人空间的案例（分页 + 缓存由服务端负责） */
        async listCases({ page = 1, size = 10, q = "", refresh = false, prefix = "" } = {}) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            const query = new URLSearchParams({ page: String(page), size: String(size) });
            if (q) query.set("q", q);
            if (refresh) query.set("refresh", "1");
            if (prefix) query.set("prefix", prefix);
            query.set("token", token);
            return request(base, `${CONSOLE_PATHS.cases}?${query}`, { token });
        },

        /** 检测案例是否已被同团队其他人分享过（不执行分享） */
        async checkDuplicate({ uri }) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            return request(base, CONSOLE_PATHS.original, {
                method: "POST", token,
                body: { token, uris: [uri], check_only: true },
            });
        },
        /** 确认分享提炼草稿 */
        async publish({ title, content, caseUri }) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            return request(base, CONSOLE_PATHS.publish, {
                method: "POST", token,
                body: { token, title, content, case_uri: caseUri },
            });
        },
        /** 案例详情：正文 + 关联经验名 */
        async getContent({ uri }) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            if (!uri) return { ok: false, error: "没有选中案例" };
            return request(base, CONSOLE_PATHS.content, {
                method: "POST", token, body: { token, uri },
            });
        },
        /** 分享原件：案例/经验副本写到共享区 */
        async shareOriginal({ uris }) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            const clean = (uris || []).map((u) => String(u).trim()).filter(Boolean);
            if (!clean.length) return { ok: false, error: "没有选中的记忆" };
            return request(base, CONSOLE_PATHS.original, { method: "POST", token, body: { token, uris: clean } });
        },

        /** 提炼并分享：案例 + 关联 experience 交给大模型，返回 job_id */
        async distill({ caseUri }) {
            const { base, token } = current();
            if (!token) return { ok: false, error: "还没绑定身份" };
            if (!caseUri) return { ok: false, error: "没有选中的案例" };
            return request(base, CONSOLE_PATHS.distill, {
                method: "POST", token, body: { token, case_uri: caseUri },
            });
        },
    };
}

function registerIpc(ipcMain, { readConfig, postJson, onJob, getJobResult }) {
    const service = createShareService({ readConfig, postJson });
    // 异步任务：服务端返回 job_id 后交给 tracker 跟踪，进度走 exebao 悬浮球
    const trackJob = (result) => {
        if (result && result.ok && result.body && result.body.id && typeof onJob === "function") {
            onJob(result.body);
        }
        return result;
    };
    ipcMain.handle("ov:share:cases", (_event, payload) => service.listCases(payload || {}));
    ipcMain.handle("ov:share:content", (_event, payload) => service.getContent(payload || {}));
    ipcMain.handle("ov:share:checkDuplicate", (_event, payload) => service.checkDuplicate(payload || {}));
    ipcMain.handle("ov:share:publish", (_event, payload) => service.publish(payload || {}));
    ipcMain.handle("ov:share:original", (_event, payload) =>
        service.shareOriginal(payload || {}).then(trackJob));
    ipcMain.handle("ov:share:distill", (_event, payload) =>
        service.distill(payload || {}).then(trackJob));
    // 已完成任务的结果（提炼草稿）供点开查看
    ipcMain.handle("ov:share:jobResult", (_event, payload) => {
        const id = payload && payload.id;
        return { ok: true, result: typeof getJobResult === "function" ? getJobResult(id) : null };
    });
}

module.exports = { createShareService, registerIpc };