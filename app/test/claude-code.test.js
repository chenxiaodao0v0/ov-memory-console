/* Claude Code 写入器的沙箱测试
 *
 * 跑法：cd app && node --test
 *
 * 全程只在临时目录里操作，不碰真实的 ~/.claude/settings.json。
 * 这些用例对应"会把同事配置写坏"的真实场景，新增的几条是借鉴 magpie 后补的：
 *   并发覆盖保护、备份保留上限、精确回填式还原、软链写入。
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const crypto = require("node:crypto");

const claude = require("../src/clients/claude-code.js");

function sandbox() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-test-"));
    const settings = path.join(dir, "settings.json");
    process.env.OV_CLAUDE_SETTINGS = settings;
    return { dir, settings, baseDir: path.join(dir, "appdata") };
}

function cleanup(box) {
    fs.rmSync(box.dir, { recursive: true, force: true });
}

const DESIRED = {
    baseUrl: "http://localhost:1933/gateway",
    authToken: "ovgw_TESTTOKEN1234567890",
    upstreamKey: "sk-UPSTREAMKEY1234567890",
};

test("文件不存在时新建，只写三个键", () => {
    const box = sandbox();
    const result = claude.apply(DESIRED, box.baseDir);
    assert.equal(result.changed, true);
    const written = JSON.parse(fs.readFileSync(box.settings, "utf8"));
    assert.equal(written.env.ANTHROPIC_BASE_URL, DESIRED.baseUrl);
    assert.equal(written.env.ANTHROPIC_AUTH_TOKEN, DESIRED.authToken);
    assert.equal(written.env.ANTHROPIC_CUSTOM_HEADERS, `X-OpenViking-Upstream-Key: ${DESIRED.upstreamKey}`);
    assert.equal(result.backupPath, "");
    cleanup(box);
});

test("已有配置里的 hooks / mcpServers / 其他 env 键必须原样保留", () => {
    const box = sandbox();
    const original = {
        theme: "light",
        hooks: { Stop: [{ matcher: "*" }] },
        mcpServers: { epaasctl: { command: "python.exe" } },
        env: {
            ANTHROPIC_BASE_URL: "https://company.example/gateway",
            ANTHROPIC_AUTH_TOKEN: "ovgw_OLD",
            ANTHROPIC_DEFAULT_SONNET_MODEL: "claude-sonnet-4-5",
        },
    };
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify(original, null, 2), "utf8");
    const originalText = fs.readFileSync(box.settings, "utf8");

    const result = claude.apply(DESIRED, box.baseDir);
    assert.equal(result.changed, true);
    assert.ok(result.backupPath);
    assert.equal(fs.readFileSync(result.backupPath, "utf8"), originalText, "备份必须是原字节");

    const written = JSON.parse(fs.readFileSync(box.settings, "utf8"));
    assert.equal(written.env.ANTHROPIC_BASE_URL, DESIRED.baseUrl);
    assert.equal(written.theme, "light");
    assert.deepEqual(written.hooks, original.hooks);
    assert.deepEqual(written.mcpServers, original.mcpServers);
    assert.equal(written.env.ANTHROPIC_DEFAULT_SONNET_MODEL, "claude-sonnet-4-5");
    cleanup(box);
});

test("已挂其它自定义头时，只替换 OV 那一条", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_CUSTOM_HEADERS: "X-Team: alpha\nX-OpenViking-Upstream-Key: sk-OLDKEY\nX-Trace: beta" },
    }), "utf8");

    claude.apply(DESIRED, box.baseDir);
    const lines = JSON.parse(fs.readFileSync(box.settings, "utf8")).env.ANTHROPIC_CUSTOM_HEADERS.split("\n");
    assert.deepEqual(lines, ["X-Team: alpha", "X-Trace: beta",
        `X-OpenViking-Upstream-Key: ${DESIRED.upstreamKey}`]);
    cleanup(box);
});

test("已经一致时不写文件、不产生备份", () => {
    const box = sandbox();
    claude.apply(DESIRED, box.baseDir);
    const before = fs.readFileSync(box.settings, "utf8");
    const backupsBefore = claude.listBackups(box.baseDir).length;

    const second = claude.apply(DESIRED, box.baseDir);
    assert.equal(second.changed, false);
    assert.equal(fs.readFileSync(box.settings, "utf8"), before);
    assert.equal(claude.listBackups(box.baseDir).length, backupsBefore);
    cleanup(box);
});

test("原文件是坏 JSON 时报错，且文件一个字节都不动", () => {
    const box = sandbox();
    const broken = '{ "env": { "ANTHROPIC_BASE_URL": "x", } ';
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, broken, "utf8");

    assert.throws(() => claude.apply(DESIRED, box.baseDir), /不是合法 JSON/);
    assert.equal(fs.readFileSync(box.settings, "utf8"), broken);

    const info = claude.inspect(DESIRED);
    assert.equal(info.ok, false);
    cleanup(box);
});

test("预览能说清差在哪，且不泄露明文", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_CUSTOM_HEADERS: "X-Team: alpha\nX-OpenViking-Upstream-Key: sk-OLDKEY" },
    }), "utf8");

    const info = claude.inspect(DESIRED);
    assert.equal(info.matches, false);
    assert.equal(info.current.otherHeaderCount, 1);
    assert.deepEqual(info.changes.map((c) => c.key).sort(),
        ["ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "X-OpenViking-Upstream-Key"]);
    const text = JSON.stringify(info);
    assert.equal(text.includes(DESIRED.authToken), false);
    assert.equal(text.includes(DESIRED.upstreamKey), false);
    cleanup(box);
});

test("写前文件被别人改过 → 放弃写入（并发保护）", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({ env: {} }), "utf8");

    assert.throws(
        () => claude.apply(DESIRED, box.baseDir, {
            _beforeWrite() {
                // 模拟"用户此刻也在编辑器里保存了一下"
                fs.writeFileSync(box.settings, JSON.stringify({ env: {}, userSaid: "don't touch" }), "utf8");
            },
        }),
        /被改动过/);

    const after = JSON.parse(fs.readFileSync(box.settings, "utf8"));
    assert.equal(after.userSaid, "don't touch", "别人的改动必须保留");
    assert.equal(after.env.ANTHROPIC_BASE_URL, undefined, "我们的改动不该落下去");
    cleanup(box);
});

test("备份最多保留 10 份，老的自动清理", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    for (let i = 0; i < 14; i += 1) {
        fs.writeFileSync(box.settings, JSON.stringify({ env: { ANTHROPIC_BASE_URL: `http://old-${i}` } }), "utf8");
        claude.apply({ ...DESIRED, baseUrl: `http://gw-${i}` }, box.baseDir);
        // 让备份文件名（按秒）不冲突
        const list = claude.listBackups(box.baseDir);
        if (list.length) fs.renameSync(list[0].path, list[0].path.replace(".json", `-${i}.json`));
    }
    const total = claude.listBackups(box.baseDir).length;
    assert.ok(total <= 10, `备份应不超过 10 份，实际 ${total}`);
    cleanup(box);
});

test("精确回填：只还原我们动过的键，用户后来的其它修改保留", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_BASE_URL: "https://company.example/gateway", KEEP_ME: "1" },
    }, null, 2), "utf8");

    claude.apply(DESIRED, box.baseDir);

    // 应用之后，用户自己又改了点别的
    const mid = JSON.parse(fs.readFileSync(box.settings, "utf8"));
    mid.env.USER_AFTER_APPLY = "2";
    mid.hooks = { Stop: [] };
    fs.writeFileSync(box.settings, JSON.stringify(mid, null, 2), "utf8");

    const result = claude.rollback(box.baseDir);
    assert.equal(result.mode, "keys");
    const restored = JSON.parse(fs.readFileSync(box.settings, "utf8"));
    assert.equal(restored.env.ANTHROPIC_BASE_URL, "https://company.example/gateway", "我们的键要还原");
    assert.equal(restored.env.ANTHROPIC_CUSTOM_HEADERS, undefined, "我们加的键要删掉");
    assert.equal(restored.env.USER_AFTER_APPLY, "2", "用户后来的修改要保留");
    assert.deepEqual(restored.hooks, { Stop: [] }, "用户后来的修改要保留");
    assert.equal(restored.env.KEEP_ME, "1");
    cleanup(box);
});

test("没有回填记录时：整文件回到最开始那份快照", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    const originalText = JSON.stringify({ env: { KEEP: "1" } }, null, 2);
    fs.writeFileSync(box.settings, originalText, "utf8");

    claude.apply(DESIRED, box.baseDir);
    fs.rmSync(path.join(box.baseDir, "state"), { recursive: true, force: true });

    const result = claude.rollback(box.baseDir);
    assert.equal(result.mode, "snapshot", "没记录就整文件回快照");
    assert.equal(fs.readFileSync(box.settings, "utf8"), originalText);
    cleanup(box);
});

test("整文件回滚作为兜底：逐字节恢复", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    const originalText = JSON.stringify({ env: { KEEP: "1" } }, null, 2);
    fs.writeFileSync(box.settings, originalText, "utf8");

    const applied = claude.apply(DESIRED, box.baseDir);
    // 清掉 stash，强制走整文件回滚
    fs.rmSync(path.join(box.baseDir, "state"), { recursive: true, force: true });

    const result = claude.rollback(box.baseDir, applied.backupPath);
    assert.equal(result.mode, "file");
    assert.equal(fs.readFileSync(box.settings, "utf8"), originalText);
    cleanup(box);
});

test("softlink 指向真实文件：写入不会把软链替换成普通文件", () => {
    const box = sandbox();
    const realDir = path.join(box.dir, "real");
    fs.mkdirSync(realDir, { recursive: true });
    const realFile = path.join(realDir, "settings.json");
    fs.writeFileSync(realFile, JSON.stringify({ env: {} }), "utf8");

    const link = box.settings;
    try {
        fs.symlinkSync(realFile, link);
    } catch (error) {
        cleanup(box);
        return; // 没权限建软链（Windows 需要开发者模式），跳过
    }

    const before = crypto.createHash("sha256").update(fs.readFileSync(realFile)).digest("hex");
    claude.apply(DESIRED, box.baseDir);
    const afterLink = fs.readFileSync(link, "utf8");
    assert.equal(JSON.parse(afterLink).env.ANTHROPIC_BASE_URL, DESIRED.baseUrl, "通过软链也能读到新内容");
    assert.ok(before !== crypto.createHash("sha256").update(fs.readFileSync(realFile)).digest("hex"),
        "真实文件应该被改");
    assert.equal(fs.lstatSync(link).isSymbolicLink(), true, "软链本身不该被替换成文件");
    cleanup(box);
});

/* ---------- 模型档位（控制台下发的团队策略） ---------- */

test("按控制台下发的映射写入四个模型档位", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "claude-opus-4-8[1M]" },
    }, null, 2), "utf8");

    const desired = {
        ...DESIRED,
        models: {
            default: "deepseek-v4.1-flash-1017",
            sonnet: "deepseek-v4.1-flash-1017",
            opus: "deepseek-v4.1-flash-1017",
            haiku: "deepseek-v4.1-flash",
        },
    };
    const info = claude.inspect(desired);
    const modelChanges = info.changes.filter((c) => c.key.startsWith("ANTHROPIC_") && c.key.includes("MODEL"));
    assert.equal(modelChanges.length, 4, "四个档位都要出现在差异里");
    // 用户原来那个网关不认的名字必须被换掉
    const opus = modelChanges.find((c) => c.key === "ANTHROPIC_DEFAULT_OPUS_MODEL");
    assert.equal(opus.from, "claude-opus-4-8[1M]");
    assert.equal(opus.to, "deepseek-v4.1-flash-1017");

    claude.apply(desired, box.baseDir);
    const env = JSON.parse(fs.readFileSync(box.settings, "utf8")).env;
    assert.equal(env.ANTHROPIC_MODEL, "deepseek-v4.1-flash-1017");
    assert.equal(env.ANTHROPIC_DEFAULT_SONNET_MODEL, "deepseek-v4.1-flash-1017");
    assert.equal(env.ANTHROPIC_DEFAULT_OPUS_MODEL, "deepseek-v4.1-flash-1017");
    assert.equal(env.ANTHROPIC_DEFAULT_HAIKU_MODEL, "deepseek-v4.1-flash");
    cleanup(box);
});

test("没下发模型时不碰模型键（保持用户自己的设置）", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "my-own-model" },
    }, null, 2), "utf8");

    claude.apply(DESIRED, box.baseDir);   // DESIRED 里没有 models
    const env = JSON.parse(fs.readFileSync(box.settings, "utf8")).env;
    assert.equal(env.ANTHROPIC_DEFAULT_OPUS_MODEL, "my-own-model", "没下发就不能动");
    cleanup(box);
});

test("还原时模型档位也回填成原值", () => {
    const box = sandbox();
    fs.mkdirSync(path.dirname(box.settings), { recursive: true });
    fs.writeFileSync(box.settings, JSON.stringify({
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "claude-opus-4-8[1M]", ANTHROPIC_MODEL: "opus" },
    }, null, 2), "utf8");

    claude.apply({ ...DESIRED, models: { default: "deepseek-v4.1-flash-1017", opus: "deepseek-v4.1-flash-1017" } },
        box.baseDir);
    const mid = JSON.parse(fs.readFileSync(box.settings, "utf8")).env;
    assert.equal(mid.ANTHROPIC_MODEL, "deepseek-v4.1-flash-1017");

    claude.rollback(box.baseDir);
    const back = JSON.parse(fs.readFileSync(box.settings, "utf8")).env;
    assert.equal(back.ANTHROPIC_MODEL, "opus", "原来的默认模型要回来");
    assert.equal(back.ANTHROPIC_DEFAULT_OPUS_MODEL, "claude-opus-4-8[1M]", "原来是怪名字也要原样回填");
    cleanup(box);
});