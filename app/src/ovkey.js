/* OpenViking 用户钥匙的换取
 *
 * 为什么需要它：WorkBuddy 走 MCP 接记忆，而 MCP 端点和网关端点认的不是同一套凭证
 *   网关 /gateway/v1/*  认 ovgw_ 网关钥匙
 *   MCP   /mcp          认 OpenViking 用户钥匙（形如 ZGVtbw.YWxpY2U…，点分 base64）
 * 用 ovgw_ 去调 /mcp 会 401，所以绑定身份之后还要来换这一把。
 *
 * 钥匙由控制台按人查好下发（它持有 root key），App 只负责存本机。
 */

/**
 * 拉一次 OV 用户钥匙并写进本机凭据。
 *
 * deps: { readConfig, postJson, store, maskKey, builtinConsoleUrl }
 */
async function syncOvUserKey(deps) {
    const { readConfig, postJson, store, maskKey, builtinConsoleUrl } = deps;
    const config = readConfig();
    if (!config.applyToken) return { ok: false, error: "还没绑定身份" };
    const base = String(config.consoleUrl || builtinConsoleUrl).replace(/\/+$/, "");
    const result = await postJson(`${base}/api/agent/ovkey`, { token: config.applyToken });
    if (!result.ok) {
        return {
            ok: false,
            error: (result.body && result.body.error) || result.error || "拉取 OV 用户钥匙失败",
        };
    }
    const key = String((result.body && result.body.key) || "");
    if (!key) return { ok: false, error: "控制台没有返回 OV 用户钥匙" };
    store.writeCredentials({ ovUserKey: key });
    return { ok: true, masked: maskKey(key) };
}

module.exports = { syncOvUserKey };
