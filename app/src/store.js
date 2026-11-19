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
            };
        },

        writeConfig(payload) {
            const next = {
                consoleUrl: String((payload && payload.consoleUrl) || "").trim().replace(/\/+$/, ""),
                applyToken: String((payload && payload.applyToken) || "").trim(),
            };
            writeJsonPrivate(configPath, next);
            return next;
        },

        readCredentials() {
            const raw = readJson(credPath, {});
            return {
                personalGatewayKey: String(raw.personalGatewayKey || ""),
                vendorKey: String(raw.vendorKey || ""),
            };
        },

        writeCredentials(payload) {
            const current = this.readCredentials();
            const next = {
                personalGatewayKey: String(
                    (payload && payload.personalGatewayKey) ?? current.personalGatewayKey).trim(),
                vendorKey: String((payload && payload.vendorKey) ?? current.vendorKey).trim(),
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
function maskKey(value) {
    const text = String(value || "");
    if (!text) return "";
    if (text.length <= 12) return text.slice(0, 3) + "…";
    return text.slice(0, 8) + "…" + text.slice(-4);
}

module.exports = { createStore, maskKey };
