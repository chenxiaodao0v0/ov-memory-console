/* App 异步任务跟踪器测试：只测公开 API 的状态聚合。 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { createJobTracker } = require(path.join(__dirname, "..", "src", "agentjobs.js"));

test("track 登记任务并按运行状态聚合", () => {
    let pushed = null;
    const tracker = createJobTracker({
        readConfig: () => ({}),
        onUpdate: (s) => { pushed = s; },
    });
    tracker.track({ id: "j1", kind: "share_original", label: "a.md", status: "running", total: 2 });
    tracker.track({ id: "j2", kind: "compose", label: "b.md", status: "done", total: 1,
                    result: { result: { content: "草稿" } } });
    assert.equal(tracker.activeSnapshot().length, 1);       // 只有 j1 在跑
    assert.equal(tracker.activeSnapshot()[0].id, "j1");
    assert.equal(pushed.length, 2);
    tracker.stopPolling();
});
