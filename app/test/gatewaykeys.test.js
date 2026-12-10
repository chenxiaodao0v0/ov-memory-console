/* 网关地址与模型校验
 *
 * 这两条测的是"地址从哪来"，不是网络：公司环境里控制台与网关是两台不同主机，
 * 一旦把控制台地址当网关用，报出来的错会是"钥匙失效"，把人带偏。
 */

const test = require("node:test");
const assert = require("node:assert/strict");

const gk = require("../src/gatewaykeys");

test("给了网关地址就拼 /v1/models", () => {
    assert.equal(
        gk.gatewayModelsUrl("https://intra-dev-openviking-memory.exexm.com/gateway", "https://ignored"),
        "https://intra-dev-openviking-memory.exexm.com/gateway/v1/models",
    );
});

test("没给网关地址时回落到公司网关，而不是控制台主机", () => {
    const url = gk.gatewayModelsUrl(undefined, "https://intra-t-ov-memory-console.exexm.com");
    assert.match(url, /intra-dev-openviking-memory\.exexm\.com\/gateway\/v1\/models$/);
    assert.doesNotMatch(url, /intra-t-ov-memory-console/);
});

test("末尾多余的斜杠会被吃掉", () => {
    assert.equal(
        gk.gatewayModelsUrl("https://gw.example/gateway///", ""),
        "https://gw.example/gateway/v1/models",
    );
});
