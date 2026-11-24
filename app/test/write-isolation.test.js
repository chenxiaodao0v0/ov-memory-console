/* 写配置的隔离约束
 *
 * 曾经踩过的事故：测试脚本里改 `process.env.USERPROFILE` 想造沙箱，但 Windows 上
 * `os.homedir()` 走的是 `uv_os_homedir()`（读进程环境块），改 `process.env` 不生效，
 * 于是 `apply()` 直接写到了真实的 `~/.dsh/profiles/desktop/cordis.patch.yml`，
 * 把同事的供应商块覆盖成了测试夹具。
 *
 * 所以：三个客户端模块都必须支持「显式目标文件」，并且测试要用模块自己的
 * 覆盖变量（OV_DSH_PATCH / OV_CLAUDE_SETTINGS / OV_CODEX_CONFIG），
 * 不要指望改 USERPROFILE。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const claude = require("../src/clients/claude-code");
const codex = require("../src/clients/codex");
const dsh = require("../src/clients/dsh");

const DESIRED = {
    baseUrl: "https://gw.example/gateway",
    authToken: "ovgw_test_token",
    upstreamKey: "sk-test-upstream",
    models: { default: "model-x" },
};

function tempDir() {
    return fs.mkdtempSync(path.join(os.tmpdir(), "ov-agent-iso-"));
}

test("claude-code：给了 target 就只写 target", () => {
    const dir = tempDir();
    const target = path.join(dir, "settings.json");
    const result = claude.apply(DESIRED, dir, { target });
    assert.equal(path.resolve(result.file), path.resolve(target));
    assert.ok(fs.existsSync(target));
    fs.rmSync(dir, { recursive: true, force: true });
});

test("codex：给了 target 就只写 target", () => {
    const dir = tempDir();
    const target = path.join(dir, "config.toml");
    const result = codex.apply(DESIRED, dir, { target });
    assert.equal(path.resolve(result.file), path.resolve(target));
    assert.ok(fs.existsSync(target));
    fs.rmSync(dir, { recursive: true, force: true });
});

test("dsh：给了 target 就只写 target，不碰真实 ~/.dsh", () => {
    const dir = tempDir();
    const target = path.join(dir, "cordis.patch.yml");
    const result = dsh.apply(DESIRED, path.join(dir, "userdata"), { target });
    const real = path.join(os.homedir(), ".dsh", "profiles", "desktop", "cordis.patch.yml");
    assert.equal(path.resolve(result.file), path.resolve(target));
    assert.notEqual(path.resolve(result.file), path.resolve(real));
    fs.rmSync(dir, { recursive: true, force: true });
});

test("dsh：OV_DSH_PATCH 能改默认路径", () => {
    const dir = tempDir();
    const target = path.join(dir, "patched.yml");
    const previous = process.env.OV_DSH_PATCH;
    process.env.OV_DSH_PATCH = target;
    try {
        fs.writeFileSync(target, "[]\n", "utf8");
        const result = dsh.apply(DESIRED, path.join(dir, "userdata"), {});
        assert.equal(path.resolve(result.file), path.resolve(target));
    } finally {
        if (previous === undefined) delete process.env.OV_DSH_PATCH;
        else process.env.OV_DSH_PATCH = previous;
        fs.rmSync(dir, { recursive: true, force: true });
    }
});
