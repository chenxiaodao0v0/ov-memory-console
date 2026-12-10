/* 本机存储：控制台连接信息 + 两把钥匙
 *
 * 设计约定（来自 docs/DESIGN-memory-agent.md）：
 *   - 厂商钥匙（sk-…）**只存在本机**，绝不上传控制台；
 *   - 个人身份钥匙（ovgw_…）同理，控制台不持有，需要时由本机提供；
 *   - 两个文件都写 0600，目录由调用方传入（便于测试时换成临时目录）。
 *
 * 为什么不放进控制台的配置：控制台那份是"期望态"，属于团队；这一份是
 * "我这台机器的东西"，属于个人。混在一起会既难审计又难迁移。
 */

const fs = require("node:fs");
const path = require("node:path");

const CONFIG_FILE = "config.json";
const CRED_FILE = "credentials.json";

function readJson(file, fallback) {
    try {
        const parsed = JSON.parse(fs.readFileSync(file, "utf8"));
        return parsed && typeof parsed === "object" ? parsed : fallback;
    } catch (error) {
        return fallback;
    }
}

function writeJsonPrivate(file, payload) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const text = JSON.stringify(payload, null, 2);
    // 先写临时文件再改名：中途断电不会留下半个文件
    const temp = file + ".tmp";
    fs.writeFileSync(temp, text, { encoding: "utf8", mode: 0o600 });
    fs.renameSync(temp, file);
    try { fs.chmodSync(file, 0o600); } catch (error) { /* Windows 上无意义，忽略 */ }
}

function createStore(baseDir) {
    const configPath = path.join(baseDir, CONFIG_FILE);
    const credPath = path.join(baseDir, CRED_FILE);

    return {
        configPath,
        credPath,

        readConfig() {
            const raw = readJson(configPath, {});
            return {
                consoleUrl: String(raw.consoleUrl || ""),
                applyToken: String(raw.applyToken || ""),
                userId: String(raw.userId || ""),
                // 桌面悬浮球：是否显示 + 上次停在哪
                floatVisible: raw.floatVisible !== false,
                floatPos: raw.floatPos && typeof raw.floatPos.x === "number"
                    ? { x: raw.floatPos.x, y: raw.floatPos.y } : null,
            };
        },

        /** 按字段合并：只传想改的字段，其它保持原样（换绑/解绑都要用）。 */
        writeConfig(payload) {
            const current = this.readConfig();
            const next = {
                consoleUrl: String((payload && payload.consoleUrl) ?? current.consoleUrl)
                    .trim().replace(/\/+$/, ""),
                applyToken: String((payload && payload.applyToken) ?? current.applyToken).trim(),
                userId: String((payload && payload.userId) ?? current.userId).trim(),
                floatVisible: (payload && payload.floatVisible !== undefined)
                    ? Boolean(payload.floatVisible) : current.floatVisible,
                floatPos: (payload && payload.floatPos !== undefined)
                    ? payload.floatPos : current.floatPos,
            };
            writeJsonPrivate(configPath, next);
            return next;
        },

        readCredentials() {
            const raw = readJson(credPath, {});
            return {
                personalGatewayKey: String(raw.personalGatewayKey || ""),
                vendorKey: String(raw.vendorKey || ""),
                // OpenViking 用户钥匙：给 WorkBuddy 的 MCP 用（网关的 ovgw_ 那套不认这个端点）
                ovUserKey: String(raw.ovUserKey || ""),
                // 团队钥匙由 App 本地代管：{ team_id: { label, key } }
                teamKeys: readTeamKeys(raw.teamKeys),
            };
        },

        /** 覆盖写入团队钥匙（从控制台拉到什么就存什么）。 */
        writeTeamKeys(teams) {
            const current = this.readCredentials();
            const next = {};
            for (const item of Array.isArray(teams) ? teams : []) {
                const teamId = String((item && item.team_id) || "").trim();
                const key = String((item && item.key) || "").trim();
                if (!teamId || !key) continue;          // 没钥匙的团队不占位
                next[teamId] = { label: String(item.label || teamId), key };
            }
            writeJsonPrivate(credPath, {
                personalGatewayKey: current.personalGatewayKey,
                vendorKey: current.vendorKey,
                // 必须带上，否则会把刚写好的 OV 用户钥匙冲掉（WorkBuddy 的 MCP 要用）
                ovUserKey: current.ovUserKey || "",
                teamKeys: next,
            });
            return { teamCount: Object.keys(next).length };
        },

        /** 某把钥匙当前该用哪一把：个人走本机，团队走本地代管的团队钥匙。 */
        keyForIdentity(identity) {
            const creds = this.readCredentials();
            const text = String(identity || "personal");
            if (!text.startsWith("team:")) return creds.personalGatewayKey || "";
            const teamId = text.slice("team:".length);
            const entry = creds.teamKeys[teamId];
            return entry ? entry.key : "";
        },

        writeCredentials(payload) {
            const current = this.readCredentials();
            const next = {
                personalGatewayKey: String(
                    (payload && payload.personalGatewayKey) ?? current.personalGatewayKey).trim(),
                vendorKey: String((payload && payload.vendorKey) ?? current.vendorKey).trim(),
                ovUserKey: String((payload && payload.ovUserKey) ?? current.ovUserKey).trim(),
                // 换绑/解绑时必须能显式清空（传 {}）；没传才沿用旧值。
                // 旧逻辑写死 current.teamKeys，导致换绑后残留旧身份的团队钥匙，
                // 写进客户端后就是"API 密钥无效"（实测踩过）。
                teamKeys: (payload && payload.teamKeys && typeof payload.teamKeys === "object")
                    ? payload.teamKeys : (current.teamKeys || {}),
            };
            writeJsonPrivate(credPath, next);
            return {
                personalGatewayKey: maskKey(next.personalGatewayKey),
                vendorKey: maskKey(next.vendorKey),
                hasPersonalGatewayKey: Boolean(next.personalGatewayKey),
                hasVendorKey: Boolean(next.vendorKey),
            };
        },
    };
}

/** 只回掩码，明文永远不进界面、不进日志。 */
/** 团队钥匙表：只接受 { team_id: {label, key} } 形状，坏数据当空。 */
function readTeamKeys(raw) {
    if (!raw || typeof raw !== "object") return {};
    const out = {};
    for (const [teamId, item] of Object.entries(raw)) {
        const id = String(teamId || "").trim();
        const key = String((item && item.key) || "").trim();
        if (!id || !key) continue;
        out[id] = { label: String((item && item.label) || id), key };
    }
    return out;
}

function maskKey(value) {
    const text = String(value || "");
    if (!text) return "";
    if (text.length <= 12) return text.slice(0, 3) + "…";
    return text.slice(0, 8) + "…" + text.slice(-4);
}

module.exports = { createStore, maskKey };
