/* 用户意图约束的回归测试
 *
 * 两条行为曾经是"默认替用户做决定"，现在改成完全按开关：
 *   1. 启动 poll 不自动把 configured 但 enabled=false 的客户端改成开启
 *   2. 切记忆归属只重写 enabled=true 的客户端，不自动接管没开的
 *
 * 这些模块依赖 Electron 和本机目录，这里用"源码静态断言"锁死行为：
 * 测试便宜、稳定，且能直接挡住把旧逻辑改回来的提交。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP = path.join(__dirname, "..", "src");
const read = (p) => fs.readFileSync(path.join(APP, p), "utf8");

test("主进程不再有自动认领客户端的代码", () => {
    const main = read("main.js");
    assert.doesNotMatch(main, /adoptLegacyClients\s*\(/, "启动 poll 里不能自动认领");
    assert.doesNotMatch(main, /let\s+adoptedLegacy/, "认领标志应一并删除");
});

test("切归属不再自动接管全部客户端", () => {
    const main = read("main.js");
    const float = read(path.join("renderer", "float.js"));
    const desired = read("desired.js");
    assert.doesNotMatch(main, /enableAllClients/, "主进程不能调一键接管");
    assert.doesNotMatch(float, /ensureAll/, "悬浮球不能再传 ensureAll");
    assert.doesNotMatch(desired, /function enableAllClients/, "一键接管函数应删除");
});

test("切归属仍会重写已开启的客户端", () => {
    const main = read("main.js");
    assert.match(main, /reapplyEnabledClients\(\)/, "必须保留按 enabled 过滤的重写路径");
    const desired = read("desired.js");
    assert.match(desired, /if\s*\(!client\.enabled\)\s*continue/, "重写必须跳过未开启的客户端");
});

test("文案明确说明没开的客户端不会被接管", () => {
    const identity = read(path.join("renderer", "identity.js"));
    assert.match(identity, /没开的不会被动/, "确认文案要说清范围");
});
