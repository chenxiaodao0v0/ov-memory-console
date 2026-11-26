const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP = path.join(__dirname, "..", "src");
const shell = fs.readFileSync(path.join(APP, "renderer", "shell.js"), "utf8");

test("开启客户端成功后回首页：closeDetail + return，不重开详情", () => {
    // 截取 saveAndToggle 里 wantEnabled 分支
    const start = shell.indexOf("if (wantEnabled) {", shell.indexOf("async function saveAndToggle"));
    const end = shell.indexOf("} else if (result.action === \"withdrawn\")", start);
    const branch = shell.slice(start, end);
    assert.match(branch, /closeDetail\(\)/, "开启成功后必须关闭详情回列表");
    assert.match(branch, /return;/, "必须 return，否则后面 renderDetail() 又打开详情");
    // 注意 branch 里的注释也提到了 renderDetail，所以只断言核心行为：关详情 + return。
});

test("失败时不回首页：错误分支仍留在详情页显示 hint", () => {
    const start = shell.indexOf("async function saveAndToggle");
    const fn = shell.slice(start, start + 3000);
    assert.match(fn, /操作失败：\$\{result\.error\}/, "失败要在 hint 显示错误");
    assert.match(fn, /renderDetail\(\);/, "非成功路径最后仍渲染详情");
});