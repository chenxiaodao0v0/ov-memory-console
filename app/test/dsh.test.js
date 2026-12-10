/* DSH 写入器的沙箱测试
 *
 * 跑法：cd app && node --test
 *
 * DSH 要改两个文件，而且 patch 是嵌套 YAML。这些用例覆盖的就是最容易写坏的地方：
 *   - 只改 openviking 块里的几个键，模型列表和其它供应商原样保留
 *   - 凭据库只动那一条 ref，records 段与其它 ref 原样保留
 *   - 幂等、还原、不泄露明文
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const dsh = require("../src/clients/dsh.js");

const PATCH = `- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: openviking
    model: deepseek-v4.1-flash-1017
- id: llm-pi-ai
  name: "@deepseek-ai/dsh-llm-deepseek-api-key"
  config:
    baseURL: http://172.28.1.167:8096/dsh/default
    apiKeyEnv: PROXY_USER_KEY
- id: llm-pi-ai
  name: "@deepseek-ai/dsh-llm-pi-ai"
  config:
    providers:
      exexm:
        apiKeyEnv: EXEXM_API_KEY
        api: anthropic-messages
        baseURL: https://relay.example
        models:
          - id: deepseek-v4.1-flash-1017
      openviking:
        displayName: openviking
        apiKeyEnv: OPENVIKING_GATEWAY_KEY
        api: openai-completions
        baseURL: http://localhost:1933/gateway/v1
        headers:
          X-OpenViking-Upstream-Key: sk-OLDKEY
        models:
          - id: deepseek-v4.1-flash-1017
            name: deepseek-v4.1-flash-1017
          - id: doubao-seed-2-0-lite
            name: doubao-seed-2-0-lite
- id: ui-theme
  name: "@deepseek-ai/dsh-client-ui-theme"
  config:
    preference: system
`;

const CREDS = `version: 1
refs:
  DEEPSEEK_API_KEY: sk-deepseek-keep
  OPENVIKING_GATEWAY_KEY: ovgw_OLDKEY
  EXEXM_API_KEY: exexm-keep
records:
  client-connection/browser-session:
    kind: secret
    payload:
      version: 1
      secret: keep-this-record
`;

function sandbox() {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-dsh-"));
    const home = path.join(dir, "dsh");
    const profile = "desktop";
    fs.mkdirSync(path.join(home, "profiles", profile), { recursive: true });
    const patch = path.join(home, "profiles", profile, "cordis.patch.yml");
    const creds = path.join(home, ".credentials.yaml");
    fs.writeFileSync(patch, PATCH, "utf8");
    fs.writeFileSync(creds, CREDS, "utf8");
    process.env.DSH_HOME = home;
    process.env.OV_DSH_PROFILE = profile;
    return { dir, home, patch, creds, baseDir: path.join(dir, "appdata") };
}

function cleanup(box) { fs.rmSync(box.dir, { recursive: true, force: true }); }

const DESIRED = {
    baseUrl: "http://localhost:1933/gateway",
    authToken: "ovgw_TESTTOKEN1234567890",
    upstreamKey: "sk-UPSTREAM1234567890",
    models: { default: "deepseek-v4.1-flash-1017" },
};

test("改 patch：只动 openviking 块的地址与请求头，模型列表与其它供应商保留", () => {
    const box = sandbox();
    const result = dsh.apply(DESIRED, box.baseDir);
    assert.equal(result.changed, true);
    const text = fs.readFileSync(box.patch, "utf8");

    // 目标键被改
    assert.match(text, /baseURL: http:\/\/localhost:1933\/gateway\/v1/);
    assert.match(text, /X-OpenViking-Upstream-Key: sk-UPSTREAM1234567890/);
    // 协议沿用原值（不擅自改成 anthropic-messages）
    assert.match(text, /api: openai-completions/);
    // 模型列表原样保留
    assert.match(text, /- id: deepseek-v4\.1-flash-1017\n            name: deepseek-v4\.1-flash-1017/);
    assert.match(text, /- id: doubao-seed-2-0-lite/);
    // 其它供应商与条目保留
    assert.match(text, /exexm:\n        apiKeyEnv: EXEXM_API_KEY/);
    assert.match(text, /name: "@deepseek-ai\/dsh-llm-deepseek-api-key"/);
    assert.ok(text.includes("@deepseek-ai/dsh-client-ui-theme"));
    assert.ok(text.includes("provider: openviking"), "agent-default-model 不该被删");
    cleanup(box);
});

test("改凭据库：只动那一条 ref，其它 ref 与 records 原样保留", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    const text = fs.readFileSync(box.creds, "utf8");

    assert.match(text, /OPENVIKING_GATEWAY_KEY: ovgw_TESTTOKEN1234567890/);
    assert.match(text, /DEEPSEEK_API_KEY: sk-deepseek-keep/, "其它 ref 必须保留");
    assert.match(text, /EXEXM_API_KEY: exexm-keep/, "其它 ref 必须保留");
    assert.match(text, /records:/, "records 段必须保留");
    assert.match(text, /secret: keep-this-record/, "records 内容必须保留");
    assert.match(text, /^version: 1$/m);
    cleanup(box);
});

test("重复应用不产生改动（幂等）", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    const p1 = fs.readFileSync(box.patch, "utf8");
    const c1 = fs.readFileSync(box.creds, "utf8");
    const backups = dsh.listBackups(box.baseDir).length;

    const second = dsh.apply(DESIRED, box.baseDir);
    assert.equal(second.changed, false);
    assert.equal(fs.readFileSync(box.patch, "utf8"), p1);
    assert.equal(fs.readFileSync(box.creds, "utf8"), c1);
    assert.equal(dsh.listBackups(box.baseDir).length, backups, "不该多出备份");
    cleanup(box);
});

test("inspect 能说清差在哪，且不泄露钥匙", () => {
    const box = sandbox();
    const info = dsh.inspect(DESIRED);
    assert.equal(info.ok, true);
    assert.equal(info.matches, false);
    const labels = info.changes.map((c) => c.label);
    // 样例里 baseURL 本来就是 /gateway/v1，所以不该报"网关地址"变化；
    // 该报的是厂商钥匙（旧值）与凭据库（旧值）。
    assert.ok(!labels.includes("网关地址"), "地址已一致时不该报变化");
    assert.ok(labels.includes("厂商钥匙"));
    assert.ok(labels.includes("凭据库"));
    const text = JSON.stringify(info);
    assert.equal(text.includes(DESIRED.authToken), false);
    assert.equal(text.includes(DESIRED.upstreamKey), false);
    cleanup(box);
});

test("openviking 段落不存在时新增一整块", () => {
    const box = sandbox();
    const withoutProvider = PATCH.replace(/      openviking:[\s\S]*?(?=- id: ui-theme)/, "");
    fs.writeFileSync(box.patch, withoutProvider, "utf8");

    const info = dsh.inspect(DESIRED);
    assert.equal(info.matches, false);
    assert.ok(info.changes.some((c) => c.label === "供应商段落"));

    dsh.apply(DESIRED, box.baseDir);
    const text = fs.readFileSync(box.patch, "utf8");
    assert.match(text, /      openviking:\n        displayName: OpenViking/);
    assert.match(text, /X-OpenViking-Upstream-Key: sk-UPSTREAM1234567890/);
    cleanup(box);
});

test("还原：两个文件都回到原样", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    assert.notEqual(fs.readFileSync(box.patch, "utf8"), PATCH);

    const result = dsh.rollback(box.baseDir);
    assert.equal(result.mode, "file");
    assert.equal(fs.readFileSync(box.patch, "utf8"), PATCH, "patch 必须逐字节还原");
    assert.equal(fs.readFileSync(box.creds, "utf8"), CREDS, "凭据库必须逐字节还原");
    cleanup(box);
});

test("精确撤销：只删我们的供应商块和那把钥匙，插件与其它凭据原样保留", () => {
    const box = sandbox();
    // 先记下"加之前"的样子
    const patchBefore = fs.readFileSync(box.patch, "utf8");
    const credBefore = fs.readFileSync(box.creds, "utf8");

    dsh.apply(DESIRED, box.baseDir);
    assert.match(fs.readFileSync(box.patch, "utf8"), /openviking:/);

    const result = dsh.withdraw(box.baseDir);
    assert.equal(result.mode, "withdraw");
    assert.equal(result.changed, true);

    // 样例里 openviking 块本来就存在（只是别的 key），所以应"还原"而不是删除
    assert.equal(fs.readFileSync(box.patch, "utf8"), patchBefore, "patch 应精确回到加之前");
    // 样例里这把钥匙本来就有（ovgw_OLDKEY），所以应"还原成原值"而不是删掉
    const credAfter = fs.readFileSync(box.creds, "utf8");
    assert.match(credAfter, /OPENVIKING_GATEWAY_KEY: ovgw_OLDKEY/, "应还原成接管前的钥匙");
    assert.match(credAfter, /records:/, "records 段必须保留");
    assert.equal(credAfter, credBefore, "凭据应精确回到加之前");
    cleanup(box);
});

test("精确撤销：用户接管后新装的插件不受影响", () => {
    const box = sandbox();
    const patchBefore = fs.readFileSync(box.patch, "utf8");
    dsh.apply(DESIRED, box.baseDir);
    // 模拟用户在接管期间又装了一个插件
    fs.appendFileSync(box.patch, "  - id: user-plugin\n    name: UserPlugin\n");
    const withUser = fs.readFileSync(box.patch, "utf8");

    dsh.withdraw(box.baseDir);
    const after = fs.readFileSync(box.patch, "utf8");
    assert.match(after, /user-plugin/, "用户后来装的插件必须留着");
    assert.notEqual(after, withUser, "确实发生了撤销");
    // 我们的改动被还原回去了
    assert.equal(after.includes("sk-UPSTREAM1234567890"), false, "我们的厂商钥匙不该还在");
    cleanup(box);
});

test("精确撤销：没接管过时是空操作", () => {
    const box = sandbox();
    const before = fs.readFileSync(box.patch, "utf8");
    const beforeCred = fs.readFileSync(box.creds, "utf8");
    const result = dsh.withdraw(box.baseDir);
    assert.equal(result.changed, false);
    assert.equal(fs.readFileSync(box.patch, "utf8"), before);
    assert.equal(fs.readFileSync(box.creds, "utf8"), beforeCred);
    cleanup(box);
});

test("精确撤销：我们新建的供应商块整条删掉", () => {
    const box = sandbox();
    // 造一个没有 openviking 的配置：我们这次才是"新建"
    fs.writeFileSync(box.patch, [
        "- id: llm-pi-ai",
        '  name: "@deepseek-ai/dsh-llm-pi-ai"',
        "  config:",
        "    providers:",
        "      exexm:",
        "        apiKeyEnv: EXEXM_API_KEY",
        "        api: anthropic-messages",
        "",
    ].join("\n"), "utf8");
    const before = fs.readFileSync(box.patch, "utf8");

    dsh.apply(DESIRED, box.baseDir);
    assert.match(fs.readFileSync(box.patch, "utf8"), /openviking:/);

    dsh.withdraw(box.baseDir);
    const after = fs.readFileSync(box.patch, "utf8");
    assert.equal(after.includes("openviking:"), false, "新建的块要整条删掉");
    assert.match(after, /exexm:/, "其它供应商要留着");
    assert.equal(after.trimEnd(), before.trimEnd(), "应回到加之前");
    cleanup(box);
});

test("切换身份：只改凭据里的网关钥匙，patch 一个字节都不动", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    const patchBefore = fs.readFileSync(box.patch, "utf8");

    const result = dsh.applyIdentity("team:rd-team", "ovgw_TEAMKEY1234567890", box.baseDir);
    assert.equal(result.mode, "credentials-only");
    assert.equal(result.changed, true);

    // patch 没有变：供应商定义与身份无关，只有钥匙换
    assert.equal(fs.readFileSync(box.patch, "utf8"), patchBefore, "patch 必须原样不动");

    const text = fs.readFileSync(box.creds, "utf8");
    assert.match(text, /OPENVIKING_GATEWAY_KEY: ovgw_TEAMKEY1234567890/);
    // 其它 key 与 records 必须原样保留
    assert.match(text, /records:/);
    cleanup(box);
});

test("切换身份：钥匙没变时不写文件", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    const before = fs.readFileSync(box.creds, "utf8");
    const result = dsh.applyIdentity("personal", DESIRED.authToken, box.baseDir);
    assert.equal(result.changed, false);
    assert.equal(fs.readFileSync(box.creds, "utf8"), before);
    cleanup(box);
});

test("没有回填记录时：整文件回到最开始那份快照", () => {
    const box = sandbox();
    dsh.apply(DESIRED, box.baseDir);
    fs.rmSync(path.join(box.baseDir, "state"), { recursive: true, force: true });

    const result = dsh.rollback(box.baseDir);
    assert.equal(result.mode, "snapshot", "没记录就整文件回快照");
    assert.equal(fs.readFileSync(box.patch, "utf8"), PATCH);
    assert.equal(fs.readFileSync(box.creds, "utf8"), CREDS);
    cleanup(box);
});

test("没有 llm-pi-ai 条目时自动创建，其它条目原样保留", () => {
    const box = sandbox();
    fs.writeFileSync(box.patch, "- id: ui-theme\n  name: x\n  config:\n    a: 1\n", "utf8");
    dsh.apply(DESIRED, box.baseDir);
    const text = fs.readFileSync(box.patch, "utf8");
    assert.match(text, /- id: ui-theme/, "原有条目必须保留");
    assert.match(text, /^ {4}a: 1$/m, "原有字段必须保留（缩进也要原样）");
    assert.match(text, /- id: llm-pi-ai/, "应自动补出插件条目");
    assert.match(text, /^      openviking:$/m);
    cleanup(box);
});

test("凭据库没有 refs 段时能补出来", () => {
    const box = sandbox();
    fs.writeFileSync(box.creds, "version: 1\n", "utf8");
    dsh.apply(DESIRED, box.baseDir);
    const text = fs.readFileSync(box.creds, "utf8");
    assert.match(text, /refs:/);
    assert.match(text, /OPENVIKING_GATEWAY_KEY: ovgw_TESTTOKEN1234567890/);
    cleanup(box);
});

/* ---------- 新人第一次接入（从零开始） ---------- */

function freshBox(seed) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ovagent-dsh-fresh-"));
    const home = path.join(dir, "dsh");
    fs.mkdirSync(path.join(home, "profiles", "desktop"), { recursive: true });
    process.env.DSH_HOME = home;
    process.env.OV_DSH_PROFILE = "desktop";
    if (seed !== null) {
        fs.writeFileSync(path.join(home, "profiles", "desktop", "cordis.patch.yml"), seed, "utf8");
    }
    fs.writeFileSync(path.join(home, ".credentials.yaml"), "version: 1\nrefs:\n", "utf8");
    return { dir, home, baseDir: path.join(dir, "appdata"),
             patch: path.join(home, "profiles", "desktop", "cordis.patch.yml"),
             creds: path.join(home, ".credentials.yaml") };
}

const FRESH_DESIRED = {
    baseUrl: "http://localhost:1933/gateway",
    authToken: "ovgw_TESTTOKEN1234567890",
    upstreamKey: "sk-UPSTREAM1234567890",
    models: { default: "deepseek-v4.1-flash-1017" },
};

for (const [name, seed] of [
    ["空数组 []", "[]\n"],
    ["文件不存在", null],
    ["只有无关条目", '- id: ui-theme\n  name: "@deepseek-ai/dsh-client-ui-theme"\n  config:\n    preference: system\n'],
]) {
    test(`新人场景：${name} → 能自己长出一个可用的供应商块`, () => {
        const box = freshBox(seed);
        const info = dsh.inspect(FRESH_DESIRED);
        assert.equal(info.matches, false, "应当报告有差异");
        assert.ok(info.changes.some((c) => c.label === "插件条目"), "应报告需要新建条目");

        const applied = dsh.apply(FRESH_DESIRED, box.baseDir);
        assert.equal(applied.changed, true);

        const text = fs.readFileSync(box.patch, "utf8");
        assert.match(text, /^- id: llm-pi-ai$/m);
        assert.match(text, /^  name: "@deepseek-ai\/dsh-llm-pi-ai"$/m);
        assert.match(text, /^    providers:$/m);
        assert.match(text, /^      openviking:$/m);
        assert.match(text, /^        apiKeyEnv: OPENVIKING_GATEWAY_KEY$/m);
        assert.match(text, /^        baseURL: http:\/\/localhost:1933\/gateway\/v1$/m);
        assert.match(text, /^          X-OpenViking-Upstream-Key: sk-UPSTREAM1234567890$/m);
        assert.match(text, /^          - id: deepseek-v4\.1-flash-1017$/m);

        // 幂等
        assert.equal(dsh.apply(FRESH_DESIRED, box.baseDir).changed, false);
        // 自检认为已匹配
        assert.equal(dsh.inspect(FRESH_DESIRED).matches, true);

        cleanup(box);
    });
}

test("新人场景：文件是我们新建的，还原时要删掉（回到从没配过）", () => {
    const box = freshBox(null);          // 连文件都没有
    dsh.apply(FRESH_DESIRED, box.baseDir);
    assert.ok(fs.existsSync(box.patch), "先确认已创建");

    const result = dsh.rollback(box.baseDir);
    assert.ok(result.files.some((f) => f.includes("删除新建文件")), "应记录为删除新建文件");
    assert.equal(fs.existsSync(box.patch), false, "新建的配置文件应被删除");

    // 凭据库原本存在（freshBox 写了 version+refs），所以是回滚而不是删
    assert.equal(fs.readFileSync(box.creds, "utf8"), "version: 1\nrefs:\n");
    cleanup(box);
});

test("新人场景：条目存在但缺 providers 段 → 自动补出来", () => {
    const box = freshBox('- id: llm-pi-ai\n  name: "@deepseek-ai/dsh-llm-pi-ai"\n  config:\n    foo: bar\n');
    dsh.apply(FRESH_DESIRED, box.baseDir);
    const text = fs.readFileSync(box.patch, "utf8");
    assert.match(text, /^    providers:$/m);
    assert.match(text, /^      openviking:$/m);
    assert.match(text, /foo: bar/, "原有字段必须保留");
    cleanup(box);
});
test("连点两次应用：第二次不改变，且回滚记录不能被清空", () => {
    const box = sandbox();
    const first = dsh.apply(DESIRED, box.baseDir);
    assert.equal(first.changed, true);
    const backups = dsh.listBackups(box.baseDir).length;
    assert.ok(backups > 0);

    const second = dsh.apply(DESIRED, box.baseDir);
    assert.equal(second.changed, false, "第二次应该没有变化");
    assert.equal(dsh.listBackups(box.baseDir).length, backups, "备份不该被删");

    // 关键：状态里仍要有备份记录，否则还原会报「没有可用的备份」
    const result = dsh.rollback(box.baseDir);
    assert.ok(result.files.length > 0, "应当能回滚");
    assert.equal(fs.readFileSync(box.patch, "utf8"), PATCH, "patch 回到原样");
    assert.equal(fs.readFileSync(box.creds, "utf8"), CREDS, "凭据库回到原样");
    cleanup(box);
});