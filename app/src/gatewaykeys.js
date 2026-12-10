/* 团队钥匙与身份校验
 *
 * 记忆归属可以在「个人」和「各团队」之间切换。团队钥匙由控制台代管，
 * 绑定/切换时拉到本机存起来（store.keyForIdentity 负责取用），
 * 这样切换不再依赖控制台在线，App 自己管得住。
 *
 * 切换前必须校验两件事：
 *   1. 目标钥匙还能连上网关（可能已被吊销）；
 *   2. 我们准备写进客户端的模型，这把钥匙认不认。
 * 第 2 点是血泪教训：钥匙能列模型 ≠ 它被允许调这些模型，
 * 团队钥匙权限通常比个人钥匙窄，写进去客户端只表现为"密钥无效"，极难排查。
 */

const http = require("node:http");
const https = require("node:https");

/* 没拿到 bundle 时的兜底网关地址。
 *
 * 以前这里回落到"控制台地址 + /gateway"——本地联调时两者同机，看不出问题；
 * 公司环境里控制台（intra-t-ov-memory-console）和网关（intra-dev-openviking-memory）
 * 是两台不同的主机，回落过去必然 404，还会被误报成"这把身份钥匙连不上网关"。
 */
const DEFAULT_GATEWAY_BASE = process.env.OV_AGENT_GATEWAY_URL
    || "https://intra-dev-openviking-memory.exexm.com/gateway";

/** 用某把网关钥匙问一次模型列表，返回允许的模型名（失败返回 null）。 */
function fetchGatewayModels(url, key, timeoutMs = 15000) {
    return new Promise((resolve) => {
        let target;
        try { target = new URL(url); } catch (error) { resolve(null); return; }
        const client = target.protocol === "https:" ? https : http;
        const request = client.request(
            { method: "GET", hostname: target.hostname, port: target.port,
              path: target.pathname + target.search, timeout: timeoutMs,
              headers: { Authorization: `Bearer ${key}`, Accept: "application/json" } },
            (response) => {
                let text = "";
                response.setEncoding("utf8");
                response.on("data", (chunk) => { text += chunk; });
                response.on("end", () => {
                    if (response.statusCode !== 200) { resolve(null); return; }
                    try {
                        const parsed = JSON.parse(text);
                        const data = Array.isArray(parsed && parsed.data) ? parsed.data : [];
                        resolve(data.map((item) => String(item && item.id)).filter(Boolean));
                    } catch (error) { resolve(null); }
                });
            });
        request.on("timeout", () => request.destroy(new Error("请求超时")));
        request.on("error", () => resolve(null));
        request.end();
    });
}

/** 网关的模型列表地址：…/gateway → …/gateway/v1/models。 */
function gatewayModelsUrl(gatewayUrl, consoleUrl) {
    const url = String(gatewayUrl || "").trim();
    if (url) return url.replace(/\/+$/, "") + "/v1/models";
    // 控制台地址不再参与推断：公司环境里两者不同主机
    return DEFAULT_GATEWAY_BASE.replace(/\/+$/, "") + "/v1/models";
}

/**
 * 切到 identity 之后，已开启的客户端会被写入这些模型——目标钥匙认不认？
 *
 * 返回值：
 *   { ok: false, error }                     没有该身份的钥匙，或钥匙连不上网关
 *   { ok: true, allowed, conflicts }          conflicts 非空表示有模型不被允许
 */
async function checkIdentityModels({ identity, keyFor, clients, bundle, gatewayUrl, consoleUrl }) {
    const key = keyFor(identity);
    if (!key) return { ok: false, error: "本机没有这把身份钥匙，请重新绑定身份" };

    const allowed = await fetchGatewayModels(gatewayModelsUrl(gatewayUrl, consoleUrl), key);
    if (!allowed) return { ok: false, error: "这把身份钥匙连不上网关（可能已失效）" };

    const allowedSet = new Set(allowed);
    const conflicts = [];
    for (const client of clients || []) {
        if (!client.enabled) continue;
        const mapping = ((bundle && bundle.client_models) || {})[client.id] || {};
        const wanted = new Set();
        for (const [slot, value] of Object.entries(mapping)) {
            if (slot === "_missing") continue;
            for (const item of (Array.isArray(value) ? value : [value])) {
                const name = String(item || "").trim();
                if (name) wanted.add(name);
            }
        }
        const missing = [...wanted].filter((name) => !allowedSet.has(name));
        if (missing.length) conflicts.push({ id: client.id, name: client.name, missing });
    }
    return { ok: true, allowed, conflicts };
}

module.exports = { fetchGatewayModels, gatewayModelsUrl, checkIdentityModels };
