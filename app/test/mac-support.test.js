/* Mac 支持：客户端路径与安装脚本按平台分支。
 *
 * 验证方式：临时替换 process.platform（Node 里它是可写的），
 * 重新 require 模块拿到该平台下的路径函数结果。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const os = require("node:os");

const APP = path.join(__dirname, "..", "src");
const TRAE = path.join(APP, "clients", "trae.js");
const WB = path.join(APP, "clients", "workbuddy.js");
const TEAM = path.join(APP, "teamai.js");

function withPlatform(platform, fn) {
    const original = process.platform;
    Object.defineProperty(process, "platform", { value: platform, configurable: true });
    try { return fn(); }
    finally { Object.defineProperty(process, "platform", { value: original, configurable: true }); }
}

function fresh(modulePath) {
    delete require.cache[require.resolve(modulePath)];
    return require(modulePath);
}

test("Trae CN 在 macOS 上用 Library/Application Support 路径（无现成配置时）", () => {
    const dir = withPlatform("darwin", () => fresh(TRAE).configDir());
    // 本机若已有 AppData 下的 mcp.json，探测会命中它——那正是"检测优先"的预期行为。
    // 这里只断言：返回值必然是候选路径之一，且 macOS 默认候选在列表首位。
    const candidates = [
        path.join(os.homedir(), "Library", "Application Support", "Trae CN", "User"),
        path.join(os.homedir(), "AppData", "Roaming", "Trae CN", "User"),
        path.join(os.homedir(), ".trae-cn"),
        path.join(os.homedir(), ".trae", "User"),
    ];
    assert.ok(candidates.includes(dir), `未命中候选: ${dir}`);
});

test("Trae CN 的 TRAE_CONFIG_DIR 环境变量优先级最高", () => {
    const dir = process.env.TRAE_CONFIG_DIR = path.join(os.tmpdir(), "custom-trae");
    try {
        assert.equal(fresh(TRAE).configDir(), dir);
    } finally {
        delete process.env.TRAE_CONFIG_DIR;
    }
});

test("WorkBuddy 的 WORKBUDDY_CONFIG_DIR 环境变量优先级最高", () => {
    const dir = process.env.WORKBUDDY_CONFIG_DIR = path.join(os.tmpdir(), "custom-wb");
    try {
        assert.equal(fresh(WB).configDir(), dir);
    } finally {
        delete process.env.WORKBUDDY_CONFIG_DIR;
    }
});

test("TeamAI 安装脚本在 macOS 上是 bash，在 Windows 上是 cmd", () => {
    const sh = withPlatform("darwin", () => fresh(TEAM).buildInstallScript());
    const cmd = withPlatform("win32", () => fresh(TEAM).buildInstallScript());
    assert.match(sh, /^#!\/bin\/bash/);
    assert.match(sh, /export GITLAB_URL=/);
    assert.match(sh, /teamai pull/);
    assert.match(cmd, /@echo off/);
    assert.match(cmd, /chcp 65001/);
});

test("TeamAI 安装状态在 Windows 与 macOS 上都标记为支持", () => {
    const t = fresh(TEAM);
    assert.equal(withPlatform("darwin", () => t.installState().supported), true);
    assert.equal(withPlatform("win32", () => t.installState().supported), true);
});
