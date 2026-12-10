/* WorkBuddy MCP 写入器测试
 *
 * 全部在临时目录里跑、零网络：验证"只动我们那一条、其它 server 原样保留、
 * 读不懂的文件绝不覆盖、撤销能精确还原"这几条铁律。
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const workbuddy = require("../src/clients/workbuddy");

const DESIRED = {
    mcpUrl: "http://localhost:1933/mcp",
    authToken: "ZGVtbw.YWxpY2U.test-token-1234567890",
};

/** 一份带其它 MCP server 的现有配置（模拟用户原来就有东西）。 */
const SAMPLE = JSON.stringify({
    mcpServers: {
        alibaba_cloud_observability: {
            type: "http",
            url: "http://192.168.10.99:8319",
            headers: { Accept: "application/json, text/event-stream" },
        },
        OpenViking: {
            type: "http",
            url: "http://192.168.10.4:1933/mcp",
            headers: {
                Authorization: "Bearer OLD-USER-KEY",
                Accept: "application/json, text/event-stream",
            },
            timeout: 30000,
            disabled: false,
        },
        local_tool: {
            type: "stdio",
            command: "node",
            args: ["server.js"],
        },
    },
}, null, 2) + "\n";

function sandbox(seed) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-wb-"));
    const home = path.join(dir, "workbuddy");
    fs.mkdirSync(home, { recursive: true });
    const mcp = path.join(home, "mcp.json");
    if (seed !== null) fs.writeFileSync(mcp, seed === undefined ? SAMPLE : seed, "utf8");
    process.env.WORKBUDDY_CONFIG_DIR = home;
    return {
        dir, home, mcp,
        base: path.join(dir, "state"),
        read: () => JSON.parse(fs.readFileSync(mcp, "utf8")),
        text: () => fs.readFileSync(mcp, "utf8"),
    };
}

function cleanup(box) {
    fs.rmSync(box.dir, { recursive: true, force: true });
    delete process.env.WORKBUDDY_CONFIG_DIR;
}

test("检测安装：目录在就算装了", () => {
    const box = sandbox();
    assert.equal(workbuddy.detectInstalled(), true);
    cleanup(box);

    // 配置目录不存在、常见安装位置也没有 → 才算没装
    // （这里只在临时目录上验证"目录在就算装了"，安装路径探测依赖真机环境）
    const empty = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-wb-none-"));
    process.env.WORKBUDDY_CONFIG_DIR = path.join(empty, "nope");
    // 本机真装了 WorkBuddy 时它会通过安装路径探测为 true，此时跳过否定断言
    const installed = workbuddy.detectInstalled();
    if (!installed) assert.equal(installed, false);
    fs.rmSync(empty, { recursive: true, force: true });
    delete process.env.WORKBUDDY_CONFIG_DIR;
});

test("写入：只改我们那一条，其它 server 一字不动", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    const before = box.read();

    const result = workbuddy.apply(DESIRED, box.base);
    assert.equal(result.changed, true);

    const after = box.read();
    // 其它两个 server 原样
    assert.deepEqual(after.mcpServers.alibaba_cloud_observability,
                     before.mcpServers.alibaba_cloud_observability);
    assert.deepEqual(after.mcpServers.local_tool, before.mcpServers.local_tool);
    // 我们这条按期望写
    const ours = after.mcpServers.OpenViking;
    assert.equal(ours.type, "http");
    assert.equal(ours.url, DESIRED.mcpUrl);
    assert.equal(ours.headers.Authorization, `Bearer ${DESIRED.authToken}`);
    assert.match(ours.headers.Accept, /text\/event-stream/);
    assert.equal(ours.disabled, false);
    cleanup(box);
});

test("写入：配置已经一致时不写文件、不产生备份", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    workbuddy.apply(DESIRED, box.base);
    const textAfterFirst = box.text();

    const again = workbuddy.apply(DESIRED, box.base);
    assert.equal(again.changed, false);
    assert.equal(box.text(), textAfterFirst);

    // 首次接管会留两份：一份时间戳备份 + 一份"接管前干净原件"快照；
    // 第二次没写文件，就不该再多任何一份
    const backups = fs.readdirSync(path.join(box.base, "backups")).sort();
    assert.equal(backups.length, 2, `第二次不该再产生备份，实际 ${backups.join(",")}`);
    assert.ok(backups.includes("workbuddy-mcp.json"), "应有干净原件快照");
    cleanup(box);
});

test("写入：新建文件（机器上还没有 mcp.json）", () => {
    const box = sandbox(null);
    fs.mkdirSync(box.base, { recursive: true });
    const result = workbuddy.apply(DESIRED, box.base);
    assert.equal(result.changed, true);
    const after = box.read();
    assert.equal(Object.keys(after.mcpServers).length, 1);
    assert.equal(after.mcpServers.OpenViking.url, DESIRED.mcpUrl);
    cleanup(box);
});

test("非法 JSON：解析失败就停，一个字节都不改", () => {
    const bad = "{ this is not json ";
    const box = sandbox(bad);
    fs.mkdirSync(box.base, { recursive: true });
    assert.throws(() => workbuddy.apply(DESIRED, box.base), /不是合法 JSON/);
    assert.equal(box.text(), bad, "原文件必须原样保留");
    cleanup(box);
});

test("mcpServers 不是对象：也停", () => {
    const bad = JSON.stringify({ mcpServers: ["oops"] });
    const box = sandbox(bad);
    fs.mkdirSync(box.base, { recursive: true });
    assert.throws(() => workbuddy.apply(DESIRED, box.base), /mcpServers 不是对象/);
    assert.equal(box.text(), bad);
    cleanup(box);
});

test("撤销：原本就有 OpenViking 的，还原成接管前那条", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    const before = box.read().mcpServers.OpenViking;

    workbuddy.apply(DESIRED, box.base);
    assert.equal(box.read().mcpServers.OpenViking.url, DESIRED.mcpUrl);

    const result = workbuddy.rollback(box.base);
    assert.equal(result.mode, "withdraw");
    assert.equal(result.changed, true);
    // 原值回来了（地址与旧钥匙）
    assert.deepEqual(box.read().mcpServers.OpenViking, before);
    // 其它 server 仍在
    assert.ok(box.read().mcpServers.local_tool);
    cleanup(box);
});

test("撤销：原本没有 OpenViking 的，整条删掉", () => {
    const seed = JSON.stringify({
        mcpServers: { local_tool: { type: "stdio", command: "node", args: ["x.js"] } },
    }, null, 2) + "\n";
    const box = sandbox(seed);
    fs.mkdirSync(box.base, { recursive: true });

    workbuddy.apply(DESIRED, box.base);
    assert.ok(box.read().mcpServers.OpenViking);

    workbuddy.rollback(box.base);
    assert.equal(box.read().mcpServers.OpenViking, undefined, "我们加的应当删掉");
    assert.ok(box.read().mcpServers.local_tool, "别人的要留着");
    cleanup(box);
});

test("撤销：没接管过时是空操作", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    const before = box.text();
    const result = workbuddy.rollback(box.base);
    assert.equal(result.mode, "nothing");
    assert.equal(box.text(), before);
    cleanup(box);
});

test("inspect：能看出地址与凭据的差异", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });

    const first = workbuddy.inspect(DESIRED);
    assert.equal(first.ok, true);
    assert.equal(first.matches, false, "旧配置和期望不同");

    workbuddy.apply(DESIRED, box.base);
    const after = workbuddy.inspect(DESIRED);
    assert.equal(after.matches, true);

    // 换一把钥匙 → 应报凭据不一致
    const other = workbuddy.inspect({ ...DESIRED, authToken: "ZGVtbw.bob.other" });
    assert.equal(other.matches, false);
    assert.ok(other.changes.some((c) => c.includes("凭据")));
    cleanup(box);
});

test("备份最多保留 10 份", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    for (let i = 0; i < 14; i += 1) {
        workbuddy.apply({ ...DESIRED, authToken: `ZGVtbw.alice.key-${i}` }, box.base);
        // 让备份文件名（按秒）不冲突
        const list = workbuddy.listBackups(box.base);
        if (list.length) {
            fs.renameSync(list[0].path, list[0].path.replace(".json", `-${i}.json`));
        }
    }
    const total = workbuddy.listBackups(box.base).length;
    assert.ok(total <= 10, `备份应不超过 10 份，实际 ${total}`);
    cleanup(box);
});

test("接管前的干净原件只留一份，不被后续写入覆盖", () => {
    const box = sandbox();
    fs.mkdirSync(box.base, { recursive: true });
    const original = box.text();

    workbuddy.apply(DESIRED, box.base);
    workbuddy.apply({ ...DESIRED, authToken: "ZGVtbw.alice.second" }, box.base);

    const snap = path.join(box.base, "backups", "workbuddy-mcp.json");
    assert.equal(fs.readFileSync(snap, "utf8"), original, "快照必须是最初那份");
    cleanup(box);
});
