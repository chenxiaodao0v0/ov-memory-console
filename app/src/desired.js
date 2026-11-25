/* 期望态翻译：控制台说什么 → 本机各客户端该写什么
 *
 * 这里是"策略"集中的地方：钥匙怎么选、哪些模型写进去、每个客户端当前处于什么状态。
 * 顶层依赖由 createDesired({ store, clients, userDataDir() }) 注入，模块本身不碰 Electron。
 */

/** 把控制台下发的期望状态，翻译成某个客户端需要的值。
 *  身份钥匙：优先用 App 本地代管的（个人走本机钥匙、团队走代管的团队钥匙），
 *  再退回控制台下发的 identity_key，最后退回本机个人钥匙。 */
function buildDesired(store, clientId, bundle, options) {
    if (!bundle || !bundle.gateway_url) return null;
    const creds = store.readCredentials();

    // WorkBuddy 走 MCP：写的是 mcp.json，用的是 OpenViking 用户钥匙（不是 ovgw_）
    if (clientId === "workbuddy") {
        // 归属对应的 OV 钥匙：个人用个人的，团队用团队的（主进程切换时已刷新到 creds）
        const ovKey = String((options && options.ovUserKey) || creds.ovUserKey || "");
        const gateway = String(bundle.gateway_url || "");
        return {
            mcpUrl: gateway.replace(/\/+$/, "").replace(/\/gateway$/, "") + "/mcp",
            authToken: ovKey,
            missing: [ovKey ? "" : "OpenViking 用户钥匙（控制台按人下发，需要先绑定身份）"].filter(Boolean),
        };
    }

    const authToken = store.keyForIdentity(bundle.identity)
        || String(bundle.identity_key || "")
        || creds.personalGatewayKey;
    // 模型映射由控制台下发（团队策略），App 不自己发明模型名
    const mapping = (bundle.client_models || {})[clientId] || {};
    const models = {};
    for (const slot of ["default", "sonnet", "opus", "haiku"]) {
        const value = String(mapping[slot] || "").trim();
        if (value) models[slot] = value;
    }
    // DSH 的模型是"列表"（选择器里能选哪些），形状和上面几个具名槽位不同
    if (Array.isArray(mapping.models)) {
        const list = mapping.models.map((item) => String(item).trim()).filter(Boolean);
        if (list.length) models.models = list;
    }
    return {
        baseUrl: String(bundle.gateway_url),
        authToken,
        upstreamKey: creds.vendorKey,
        models,
        // 网关支持的模型 id：DSH 新建供应商时用它填初始列表（不覆盖已有列表）
        catalog: (options && Array.isArray(options.catalog)) ? options.catalog : [],
        missing: [
            authToken ? "" : "个人身份钥匙 ovgw_（控制台不持有，需要你本机填一次）",
            creds.vendorKey ? "" : "厂商钥匙 sk-",
        ].filter(Boolean),
    };
}

/**
 * 用当前期望态把所有"已开启"的客户端重写一遍。
 *
 * 记忆归属变了（个人 ↔ 团队）意味着身份钥匙变了，已经接管着的客户端必须跟着改，
 * 否则它们还在用旧钥匙往旧归属里写记忆。
 *
 * 按客户端的 identitySwitch 策略分派：
 *   app         → 完整重写配置
 *   credentials → 只改凭据里那把钥匙（DSH：改配置会触发它重载插件组合）
 */
function reapplyEnabledClients({ store, clientModule, lastState, userDataDir }) {
    const results = [];
    for (const client of lastState.clients || []) {
        if (!client.enabled) continue;
        const module = clientModule(client.id);
        if (!module) { results.push({ id: client.id, ok: false, error: "不支持的客户端" }); continue; }

        const identity = lastState.bundle && lastState.bundle.identity;
        if (module.identitySwitch === "credentials" && typeof module.applyIdentity === "function") {
            try {
                const done = module.applyIdentity(identity, store.keyForIdentity(identity), userDataDir());
                results.push({ id: client.id, ok: true, credentialsOnly: true, changed: done.changed });
            } catch (error) {
                results.push({ id: client.id, ok: false, error: error.message });
            }
            continue;
        }

        const desired = buildDesired(store, client.id, lastState.bundle,
            { ovUserKey: store.readCredentials().ovUserKey });
        if (!desired) { results.push({ id: client.id, ok: false, error: "还没连上控制台" }); continue; }
        if (desired.missing && desired.missing.length) {
            results.push({ id: client.id, ok: false, error: "缺：" + desired.missing.join("、") });
            continue;
        }
        try {
            module.apply(desired, userDataDir());
            results.push({ id: client.id, ok: true });
        } catch (error) {
            results.push({ id: client.id, ok: false, error: error.message });
        }
    }
    return results;
}

/** 只看不改：本机各客户端现在是什么状态。 */
function inspectClients({ store, clients, bundle, options }) {
    // 控制台下发的开关状态（bundle.clients 里带 enabled），要合进每一行
    const flags = {};
    if (bundle && Array.isArray(bundle.clients)) {
        for (const item of bundle.clients) flags[item.id] = Boolean(item.enabled);
    }

    return clients.map((module) => {
        const base = { id: module.id, name: module.name, restart: module.restart || "",
                       hint: module.hint || "", enabled: Boolean(flags[module.id]),
                       rollbackPolicy: module.rollbackPolicy || "restore",
                       identitySwitch: module.identitySwitch || "app",
                       // kind=mcp 的客户端（WorkBuddy）不选模型，只管 MCP 配置
                       kind: module.kind || "model" };
        if (!bundle) {
            return { ...base, state: "unconfigured", detail: "还没连上控制台" };
        }
        const desired = buildDesired(store, module.id, bundle, options);
        if (desired.missing.length) {
            return { ...base, state: "unconfigured", detail: "缺：" + desired.missing.join("、") };
        }
        // 没开启的客户端不算"漂移"——它本来就不该按控制台配置来，报"待更新"会误导。
        // 但配置文件路径照样给出来：界面要显示"配置位置"，不然一片空白。
        if (!base.enabled) {
            let file = "";
            try {
                file = module.settingsPath ? module.settingsPath() : "";
            } catch (error) { file = ""; }
            const info = { ...base, state: "unconfigured", detail: "未接管", file };
            // MCP 客户端把地址也带上，详情页要显示
            if (module.kind === "mcp") {
                const desired = buildDesired(store, module.id, bundle, options);
                if (desired && desired.mcpUrl) {
                    info.mcp = { url: desired.mcpUrl, server: "OpenViking", hasFile: false, currentUrl: "" };
                }
            }
            return info;
        }
        try {
            if (!module.detectInstalled()) {
                return { ...base, state: "unconfigured", detail: "这台电脑上没找到它的配置目录" };
            }
            const info = module.inspect(desired);
            if (!info.ok) return { ...base, state: "error", detail: info.error };
            // MCP 客户端把地址等细节带给界面（详情页要显示 MCP 地址）
            if (info.mcp) base.mcp = info.mcp;
            if (info.matches) {
                return { ...base, state: "configured", detail: "已按控制台配置", file: info.file };
            }
            return { ...base, state: "drift", file: info.file,
                     detail: `有 ${info.changes.length} 处需要更新`, changes: info.changes };
        } catch (error) {
            return { ...base, state: "error", detail: error.message };
        }
    });
}

/**
 * 把所有受支持的客户端接管起来（悬浮球"一键切换"用）。
 *
 * 只对确实装了、状态正常的客户端动手；已经开着的跳过。
 * 返回这次新接管了哪些，供界面说明。
 */
async function enableAllClients({ store, clients, consoleUrl, postJson }) {
    const config = store.readConfig();
    if (!config.applyToken) return [];
    const base = String(consoleUrl || "").replace(/\/+$/, "");
    const newly = [];
    for (const client of clients || []) {
        if (client.enabled) continue;
        if (client.state === "error") continue;      // 装都没装对的别硬开
        const saved = await postJson(`${base}/api/agent/enabled`, {
            token: config.applyToken, client: client.id, enabled: true,
        });
        if (saved.ok) newly.push(client.id);
    }
    return newly;
}

module.exports = { buildDesired, reapplyEnabledClients, inspectClients, enableAllClients };
