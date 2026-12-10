/* 旧控制台地址迁移
 *
 * 公司控制台从本机 8765 搬到平台域名后，老机器上 userData/config.json 里
 * 仍然存着 http://127.0.0.1:8765，升级后界面只显示"连接异常"，看不出是地址过期。
 * 这里锁死迁移行为：命中已知旧地址就换成内置地址，并清掉旧令牌。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { createStore } = require("../src/store");

const NEW_URL = "https://intra-dev-openviking-memory.exexm.com/admin";

/** 与 main.js 保持一致的一份迁移实现（main.js 直接 require electron，测试里不能碰）。 */
const LEGACY = new Set([
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://192.168.10.4:8765",
    "http://192.168.10.4:8766",
    "https://intra-t-ov-memory-console.exexm.com",
    "https://intra-dev-openviking-memory.exexm.com",
]);

function migrate(store) {
    const config = store.readConfig();
    const url = String(config.consoleUrl || "").replace(/\/+$/, "");
    if (!LEGACY.has(url)) return false;
    store.writeConfig({ consoleUrl: NEW_URL, applyToken: "", userId: "" });
    return true;
}

function freshStore() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ov-migrate-"));
    return { dir, store: createStore(dir) };
}

test("旧的本机地址会被迁走，令牌一并清掉", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: "http://127.0.0.1:8765", applyToken: "ovag_old", userId: "alice" });
    assert.equal(migrate(store), true);
    const after = store.readConfig();
    assert.equal(after.consoleUrl, NEW_URL);
    assert.equal(after.applyToken, "");
    assert.equal(after.userId, "");
    fs.rmSync(dir, { recursive: true, force: true });
});

test("旧平台域名会迁到 OV 域名下的 /admin 入口", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: "https://intra-t-ov-memory-console.exexm.com",
                        applyToken: "ovag_old", userId: "alice" });
    assert.equal(migrate(store), true);
    assert.equal(store.readConfig().consoleUrl, NEW_URL);
    assert.equal(store.readConfig().applyToken, "");
    fs.rmSync(dir, { recursive: true, force: true });
});

test("OV 域名根路径（无 /admin）也会迁到 /admin 入口", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: "https://intra-dev-openviking-memory.exexm.com",
                        applyToken: "ovag_old", userId: "alice" });
    assert.equal(migrate(store), true);
    assert.equal(store.readConfig().consoleUrl, NEW_URL);
    fs.rmSync(dir, { recursive: true, force: true });
});

test("已经是公司地址的不动", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: NEW_URL, applyToken: "ovag_new", userId: "Jiashuai_Chen" });
    assert.equal(migrate(store), false);
    const after = store.readConfig();
    assert.equal(after.applyToken, "ovag_new");
    assert.equal(after.userId, "Jiashuai_Chen");
    fs.rmSync(dir, { recursive: true, force: true });
});

test("用户自己填的第三方地址不动（比如自建控制台）", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: "https://console.my-own.example", applyToken: "keep_me" });
    assert.equal(migrate(store), false);
    assert.equal(store.readConfig().applyToken, "keep_me");
    fs.rmSync(dir, { recursive: true, force: true });
});

test("末尾斜杠不影响判断", () => {
    const { dir, store } = freshStore();
    store.writeConfig({ consoleUrl: "http://127.0.0.1:8765" });
    // writeConfig 本身会去掉末尾斜杠，这里直接模拟历史脏数据
    fs.writeFileSync(path.join(dir, "config.json"),
        JSON.stringify({ consoleUrl: "http://127.0.0.1:8765/" }), "utf8");
    assert.equal(migrate(store), true);
    assert.equal(store.readConfig().consoleUrl, NEW_URL);
    fs.rmSync(dir, { recursive: true, force: true });
});
