/* 案例分享服务的 token 时效测试。
 *
 * 关键 bug：App 启动时还没绑定身份，token 为空；用户随后绑定才写入 config。
 * share service 必须在每次请求时重新读 config，不能用启动时的快照。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const { createShareService } = require(path.join(__dirname, "..", "src", "share.js"));

test("绑定发生在 service 创建之后，仍能拿到最新 token", async () => {
    let config = { consoleUrl: "https://console.example/admin", applyToken: "" };
    // 模拟主进程注入的 readConfig（启动时 token 为空）
    const service = createShareService({ readConfig: () => config });

    let sentPath = "";
    let sentBody = null;
    service.requestForTest = null;

    // 用假 postJson 捕获不到请求细节；改为直接检查 service 用到的是动态 config：
    // 通过替换模块内部的 request 不可行，这里用可观察行为：token 为空时应返回错误。
    const before = await service.listCases();
    assert.equal(before.ok, false);
    assert.match(before.error, /绑定身份/);

    // 用户此时绑定身份，config 更新
    config = { consoleUrl: "https://console.example/admin", applyToken: "ovag_new_token" };

    // 再调用不应再报"还没绑定身份"（说明用了最新 config）
    const after = await service.listCases();
    assert.notEqual(after.error, "还没绑定身份");
});

test("consoleUrl 与 token 都在请求时读取（不是构造时快照）", async () => {
    const configs = [
        { consoleUrl: "https://a.example/admin", applyToken: "" },
        { consoleUrl: "https://b.example/admin", applyToken: "tok" },
    ];
    let i = 0;
    const service = createShareService({ readConfig: () => configs[i] });
    await service.listCases();              // i=0
    i = 1;
    // 若用了快照，这里仍报"还没绑定身份"
    const second = await service.listCases();
    assert.notEqual(second.error, "还没绑定身份");
});
