/* Codex 写入器的沙箱测试（TOML 按行手术）
 *
 * 跑法：cd app && node --test
 *
 * 重点验证两件事：
 *   1. 只改目标段落，用户其它 100 多行配置（MCP、插件、项目信任）逐字节不动
 *   2. 还原能把顶层键与段落键回填，并删掉我们新建的段落
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const codex = require("../src/clients/codex.js");

const SAMPLE = `model_provider = "custom"
model = "old-model"
disable_response_storage = true

[model_providers.custom]
name = "custom"
wire_api = "responses"
requires_openai_auth = true
base_url = "https://relay.example/v1"
experimental_bearer_token = "sk-OLD"

[mcp_servers.epaasctl]
# 这行注释必须保留
command = "python.exe"
args = ["-m", "epaasctl.mcp_server"]

[projects.'d:\\\\work\\\\demo']
trust_level = "trusted"
`;

function sandbox() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-codex-"));
    const config = path.join(dir, "config.toml");
    process.env.OV_CODEX_CONFIG = config;
    return { dir, config, baseDir: path.join(dir, "appdata") };
}

function cleanup(box) { fs.rmSync(box.dir, { recursive: true, force: true }); }

const DESIRED = {
    baseUrl: "http://localhost:1933/gateway",
    authToken: "ovgw_TESTTOKEN1234567890",
    upstreamKey: "sk-UPSTREAM1234567890",
    models: { default: "deepseek-v4.1-flash-1017" },
};

function write(box, text) {
    fs.mkdirSync(path.dirname(box.config), { recursive: true });
    fs.writeFileSync(box.config, text, "utf8");
}

test("空文件也能写出一个可用的 Codex 配置", () => {
    const box = sandbox();
    const result = codex.apply(DESIRED, box.baseDir);
    assert.equal(result.changed, true);
    const text = fs.readFileSync(box.config, "utf8");
    assert.match(text, /model_provider = "openviking"/);
    assert.match(text, /model = "deepseek-v4\.1-flash-1017"/);
    assert.match(text, /\[model_providers\.openviking\]/);
    assert.match(text, /base_url = "http:\/\/localhost:1933\/gateway\/v1"/);
    assert.match(text, /wire_api = "responses"/);
    assert.match(text, /experimental_bearer_token = "ovgw_TESTTOKEN1234567890"/);
    assert.match(text, /http_headers = \{ "X-OpenViking-Upstream-Key" = "sk-UPSTREAM1234567890" \}/);
    cleanup(box);
});

test("已有配置：只改目标，其它段落与注释逐字节保留", () => {
    const box = sandbox();
    write(box, SAMPLE);
    const result = codex.apply(DESIRED, box.baseDir);
    assert.equal(result.changed, true);
    assert.ok(result.backupPath);
    assert.equal(fs.readFileSync(result.backupPath, "utf8"), SAMPLE, "备份必须原字节");

    const text = fs.readFileSync(box.config, "utf8");
    // 目标改了
    assert.match(text, /^model_provider = "openviking"$/m);
    assert.match(text, /^model = "deepseek-v4\.1-flash-1017"$/m);
    // 原有 provider 段落一字不动
    assert.match(text, /\[model_providers\.custom\]\nname = "custom"\nwire_api = "responses"\nrequires_openai_auth = true\nbase_url = "https:\/\/relay\.example\/v1"\nexperimental_bearer_token = "sk-OLD"/);
    // 注释与其它段落保留
    assert.match(text, /# 这行注释必须保留/);
    assert.match(text, /\[mcp_servers\.epaasctl\]/);
    assert.ok(text.includes("[projects.'d:\\\\work\\\\demo']"), "项目段落必须原样保留");
    cleanup(box);
});

test("重复应用不产生改动（幂等）", () => {
    const box = sandbox();
    write(box, SAMPLE);
    codex.apply(DESIRED, box.baseDir);
    const first = fs.readFileSync(box.config, "utf8");
    const backups = codex.listBackups(box.baseDir).length;

    const second = codex.apply(DESIRED, box.baseDir);
    assert.equal(second.changed, false);
    assert.equal(fs.readFileSync(box.config, "utf8"), first);
    assert.equal(codex.listBackups(box.baseDir).length, backups);
    cleanup(box);
});

test("inspect 能说清差在哪，且不泄露钥匙", () => {
    const box = sandbox();
    write(box, SAMPLE);
    const info = codex.inspect(DESIRED);
    assert.equal(info.ok, true);
    assert.equal(info.matches, false);
    const labels = info.changes.map((c) => c.label).sort();
    assert.deepEqual(labels, ["供应商段落", "模型供应商", "默认模型"].sort());
    const text = JSON.stringify(info);
    assert.equal(text.includes(DESIRED.authToken), false);
    assert.equal(text.includes(DESIRED.upstreamKey), false);
    cleanup(box);
});

test("写前文件被改过 → 放弃写入", () => {
    const box = sandbox();
    write(box, SAMPLE);
    assert.throws(() => codex.apply(DESIRED, box.baseDir, {
        _beforeWrite() { fs.appendFileSync(box.config, "\n# 用户此刻保存了一下\n"); },
    }), /被改动过/);
    assert.match(fs.readFileSync(box.config, "utf8"), /# 用户此刻保存了一下/);
    cleanup(box);
});

test("还原：回填原值并删掉我们新建的段落", () => {
    const box = sandbox();
    write(box, SAMPLE);
    codex.apply(DESIRED, box.baseDir);
    assert.match(fs.readFileSync(box.config, "utf8"), /\[model_providers\.openviking\]/);

    const result = codex.rollback(box.baseDir);
    assert.equal(result.mode, "keys");
    const text = fs.readFileSync(box.config, "utf8");
    assert.match(text, /^model_provider = "custom"$/m, "原供应商要回来");
    assert.match(text, /^model = "old-model"$/m, "原模型要回来");
    assert.equal(text.includes("[model_providers.openviking]"), false, "我们新建的段落要删掉");
    // 用户自己后来的改动不能丢
    assert.match(text, /\[mcp_servers\.epaasctl\]/);
    cleanup(box);
});

test("还原时用户应用后新增的段落保留", () => {
    const box = sandbox();
    write(box, SAMPLE);
    codex.apply(DESIRED, box.baseDir);
    fs.appendFileSync(box.config, "\n[user_added_after]\nfoo = 1\n");

    codex.rollback(box.baseDir);
    const text = fs.readFileSync(box.config, "utf8");
    assert.match(text, /\[user_added_after\]/, "用户后来加的段落必须保留");
    assert.match(text, /^model_provider = "custom"$/m);
    cleanup(box);
});

test("没有回填记录时：整文件回到最开始那份快照", () => {
    const box = sandbox();
    write(box, SAMPLE);
    codex.apply(DESIRED, box.baseDir);
    fs.rmSync(path.join(box.baseDir, "state"), { recursive: true, force: true });

    const result = codex.rollback(box.baseDir);
    assert.equal(result.mode, "snapshot", "没记录就整文件回快照");
    assert.equal(fs.readFileSync(box.config, "utf8"), SAMPLE);
    cleanup(box);
});

test("整文件回滚作为兜底", () => {
    const box = sandbox();
    write(box, SAMPLE);
    const applied = codex.apply(DESIRED, box.baseDir);
    fs.rmSync(path.join(box.baseDir, "state"), { recursive: true, force: true });
    const result = codex.rollback(box.baseDir, applied.backupPath);
    assert.equal(result.mode, "file");
    assert.equal(fs.readFileSync(box.config, "utf8"), SAMPLE);
    cleanup(box);
});

test("网关地址已带 /v1 时不会重复拼接", () => {
    assert.equal(codex.codexBaseUrl("http://x/gateway"), "http://x/gateway/v1");
    assert.equal(codex.codexBaseUrl("http://x/gateway/v1"), "http://x/gateway/v1");
    assert.equal(codex.codexBaseUrl("http://x/gateway/"), "http://x/gateway/v1");
});
