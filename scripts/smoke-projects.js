/* 项目页渲染冒烟测试：用最小 DOM 桩在 Node 里跑 projects.js，不依赖浏览器。
 *
 * 覆盖：网格渲染、筛选、选中/收起、详情异步加载、表单校验、删除确认。
 * 跑法：node scripts/smoke-projects.js
 *
 * 注意：projects.js 用 const/let 做顶层声明，这类绑定不会挂到 vm 的 context 对象上，
 *      所以断言必须作为脚本在同一 context 内执行，不能从外部读 PROJECT_STATE。
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const WEB = path.join(__dirname, "..", "web");
const src = fs.readFileSync(path.join(WEB, "projects.js"), "utf8");
// 表单与租户名单面板已从 projects.js 拆出，冒烟测试要把它们装进同一个 context
const extraSrc = ["projects-form.js", "projects-tenants.js"]
    .map((name) => fs.readFileSync(path.join(WEB, name), "utf8"))
    .join("\n");

const FIXTURES = [
    {
        project_id: "anta-peilian-01", name: "安踏AI陪练一期上线", status: "active",
        goal: "12月前完成陪练功能上线，覆盖销售话术训练场景",
        started_at: "2026-11-01", ended_at: "",
        customers: ["安踏"], products: ["AI陪练"],
        members: [{ user: "alice", level: "write" }, { user: "bob", level: "read" }],
        admin: "alice", memory_count: 47,
        uri: "viking://resources/projects/anta-peilian-01",
    },
    {
        project_id: "fuyao-inventory-01", name: "福耀库存同步联调", status: "active",
        goal: "完成福耀库存字段映射与增量同步联调", started_at: "2026-11-10",
        ended_at: "", customers: ["福耀"], products: ["库存同步"],
        members: [{ user: "zhangsan", level: "write" }], admin: "alice",
        memory_count: 15, uri: "viking://resources/projects/fuyao-inventory-01",
    },
    {
        project_id: "ai-peilian-core-01", name: "AI陪练评分算法", status: "active",
        goal: "产品级能力建设，不归属任何单一客户", started_at: "2026-10-15",
        ended_at: "", customers: [], products: ["AI陪练"],
        members: [{ user: "lisi", level: "write" }], admin: "alice",
        memory_count: 8, uri: "viking://resources/projects/ai-peilian-core-01",
    },
    {
        project_id: "heytea-member-01", name: "喜茶会员积分改造", status: "done",
        goal: "会员积分规则重构，支持跨门店累积",
        started_at: "2026-09-01", ended_at: "2026-10-20",
        customers: ["喜茶"], products: ["会员"],
        members: [{ user: "alice", level: "write" }], admin: "alice",
        memory_count: 32, uri: "viking://resources/projects/heytea-member-01",
    },
];

const DETAIL = {
    ...FIXTURES[0],
    memories: [
        { uri: "viking://resources/projects/anta-peilian-01/memory/a.md",
          title: "拜访小美确认排期", owner: "alice", collected_at: "2026-11-23T10:00:00" },
    ],
    acl: {
        uri: "viking://resources/projects/anta-peilian-01", acl_mode: "restricted", tight: true,
        effective: [{ principal: "user:alice", level: "manage" },
                    { principal: "user:bob", level: "read" }],
    },
};

const elements = {};
function makeEl(id) {
    if (!elements[id]) {
        elements[id] = {
            id, innerHTML: "", hidden: false, disabled: false,
            onclick: null, onkeydown: null, dataset: {}, value: "", textContent: "",
            querySelector: () => null, querySelectorAll: () => [],
            scrollIntoView: () => {},
            classList: { add: () => {}, remove: () => {}, toggle: () => {} },
        };
    }
    return elements[id];
}

const calls = [];
const sandbox = {
    console,
    PAGES: {},
    document: {
        querySelectorAll: () => [],
        querySelector: () => null,
        getElementById: (id) => makeEl(id),
    },
    el: (id) => makeEl(id),
    esc: (value) => String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;"),
    renderPage: (tab, html) => { makeEl("projectsRoot").innerHTML = html; },
    setStatus: (text, kind) => calls.push(["status", text, kind]),
    // 与 web/app.js 的 fmtTime 同义：UTC ISO 串转本地显示
    fmtTime: (value, options) => {
        const text = String(value || "").trim();
        if (!text) return "";
        const date = new Date(text);
        if (Number.isNaN(date.getTime())) return text.slice(0, 16).replace("T", " ");
        const pad = (n) => String(n).padStart(2, "0");
        const head = (options && options.short)
            ? pad(date.getMonth() + 1) + "-" + pad(date.getDate())
            : date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
        return head + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
    },
    CSS: { escape: (s) => s },
    AbortController: class {
        constructor() { this.signal = { aborted: false }; }
        abort() { this.signal.aborted = true; }
    },
    setTimeout,
    Date,
    Promise,
    // api 桩：GET /api/projects 返回固定数据；save 记录请求体
    api: async (url, options) => {
        calls.push(["api", url, options ? JSON.parse(options.body || "null") : null]);
        if (url === "/api/tenant/whitelist") {
            return { tenants: { "星巴克": ["starbucks"], "福耀": ["fuyao"],
                                "安踏": ["anta"], "喜茶": ["heytea"] } };
        }
        if (url === "/api/users") {
            return { users: [
                { user_id: "alice", role: "admin" },
                { user_id: "bob", role: "user" },
                { user_id: "zhangsan", role: "user" },
            ] };
        }
        if (url === "/api/jev/health") {
            return { ok: true, model: "laya-rl-agent", device: "cpu",
                     auto_threshold: 0.9, review_threshold: 0.7, base_url: "http://127.0.0.1:8788" };
        }
        if (url === "/api/projects/judge") {
            return { project_id: "anta-peilian-01", judged: 5,
                     to_pull: [{ title: "拜访小美确认排期", owner: "alice",
                                 probability: 0.97, decision: "auto" },
                               { title: "评分算法讨论", owner: "bob",
                                 probability: 0.78, decision: "review" }],
                     others: [{ title: "福耀库存联调", project_id: "fuyao-inventory-01",
                                probability: 0.92 }],
                     rejected: 2, errors: 0, elapsed_ms: 1800, wrote: 0, message: "" };
        }
        if (url === "/api/projects") {
            return {
                projects: FIXTURES,
                inbox: { total: 24, by_customer: { "安踏": 9, "福耀": 7, "_unknown": 8 }, oldest_days: 12 },
            };
        }
        if (url.startsWith("/api/projects/detail")) return DETAIL;
        if (url === "/api/projects/delete") return { deleted: "anta-peilian-01" };
        return {};
    },
    window: { confirm: () => true, prompt: () => "anta-peilian-01" },
    __checks: [],
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

const TEST_BODY = `
    const ok = (name, cond) => __checks.push([name, Boolean(cond)]);
    const flush = () => new Promise((resolve) => setTimeout(resolve, 30));

    ok("PAGES.projects 已注册", typeof PAGES.projects === "function");

    await renderProjectsPage();
    await flush();

    const html = el("projectsRoot").innerHTML;
    ok("生成横向网格容器", html.includes('class="proj-tiles"'));
    ok("卡片是 article.proj-tile", html.includes('class="proj-tile"'));
    ok("不再使用纵向折叠 details", !html.includes("proj-card"));
    ok("渲染出 4 张卡片", (html.match(/class="proj-tile[ "]/g) || []).length === 4);
    ok("收件箱横幅显示真实条数", html.includes("24 条待处理"));
    ok("收件箱显示最老天数", html.includes("最老 12 天"));
    ok("未满 30 天不标红", !html.includes("inbox-overdue"));
    ok("状态筛选条存在", html.includes("proj-filter"));
    ok("卡片含目标摘要", html.includes("tile-goal"));
    ok("卡片含客户标签", html.includes("proj-tag cust"));
    ok("卡片含产品标签", html.includes("proj-tag prod"));
    // 4 个项目里 3 个有客户标签（产品级那个没有），计数比抠 HTML 稳
    ok("客户标签数量正确", (html.split("proj-tag cust").length - 1) === 3);
    ok("产品标签全部渲染", (html.split("proj-tag prod").length - 1) === 4);
    ok("卡片含记忆数", html.includes("47 条记忆"));

    selectProject("anta-peilian-01");
    await flush();
    ok("点击后选中态", el("projectsRoot").innerHTML.includes("is-selected"));
    ok("详情面板显示", el("projDetailPanel").hidden === false);
    const detail = el("projDetailBody").innerHTML;
    ok("详情含真实 ACL 快照", detail.includes("restricted"));
    ok("详情含 ACL 成员", detail.includes("manage") && detail.includes("read"));
    ok("详情含记忆列表", detail.includes("拜访小美确认排期"));
    ok("详情含目录路径", detail.includes("viking://resources/projects/anta-peilian-01"));

    selectProject("anta-peilian-01");
    await flush();
    ok("再点同一张收起", el("projDetailPanel").hidden === true);

    PROJECT_STATE.filter = "done";
    paintProjects();
    ok("筛选已结项只剩 1 张", (el("projectsRoot").innerHTML.match(/class="proj-tile[ "]/g) || []).length === 1);
    PROJECT_STATE.filter = "all";

    // 表单：成员改为从用户列表勾选
    await openProjectForm(null);
    ok("成员选择器已渲染", typeof paintMemberPicker === "function");
    ok("用户列表已加载", (PROJECT_STATE.users || []).length === 3);
    ok("客户白名单已加载", (PROJECT_STATE.tenants || []).length === 4);

    // 客户标签：多选上限 3
    PROJECT_STATE.formCustomers = [];
    paintCustomerChips("");
    toggleCustomer("星巴克");
    toggleCustomer("福耀");
    toggleCustomer("安踏");
    ok("客户可选到 3 个", PROJECT_STATE.formCustomers.length === 3);
    toggleCustomer("喜茶");
    ok("第 4 个被上限挡住", PROJECT_STATE.formCustomers.length === 3
        && !PROJECT_STATE.formCustomers.includes("喜茶"));
    toggleCustomer("安踏");
    ok("再点可取消", PROJECT_STATE.formCustomers.length === 2
        && !PROJECT_STATE.formCustomers.includes("安踏"));
    toggleCustomer("安踏");
    ok("取消后可再加", PROJECT_STATE.formCustomers.includes("安踏"));
    PROJECT_STATE.formMembers = new Map([["alice", "write"], ["bob", "read"]]);
    PROJECT_STATE.formAdmin = "alice";
    paintMemberPicker("");
    paintAdminOptions();

    // 表单校验：非法 ID 必须拦在前端
    el("pId").value = "安踏-项目";
    el("pName").value = "测试";
    await saveProjectForm();
    ok("非法 ID 被前端拦下", el("projFormHint").textContent.includes("项目 ID"));
    ok("非法 ID 不发起请求", !__calls.some((c) => c[0] === "api" && c[2] && c[2].project_id === "安踏-项目"));

    // 缺管理员要拦住
    PROJECT_STATE.formAdmin = "";
    el("pId").value = "new-proj-01";
    el("pName").value = "新项目";
    await saveProjectForm();
    ok("缺管理员被拦下", el("projFormHint").textContent.includes("管理员"));

    // 合法保存
    PROJECT_STATE.formAdmin = "alice";
    el("pStart").value = "2026-11-24";
    el("pGoal").value = "测试目标";
    PROJECT_STATE.formCustomers = ["安踏", "福耀", "星巴克", "喜茶"];
    el("pProducts").value = "AI陪练, 库存同步, 会员";
    await saveProjectForm();
    await flush();
    const saveCall = __calls.find((c) => c[0] === "api" && c[2] && c[2].project_id === "new-proj-01");
    ok("保存发起了 POST /api/projects", Boolean(saveCall));
    ok("客户标签截到 3 个", saveCall && saveCall[2].customers.length === 3);
    ok("产品标签截到 2 个", saveCall && saveCall[2].products.length === 2);
    ok("编辑时保留状态字段", saveCall && typeof saveCall[2].status === "string");
    ok("成员按选择器提交", saveCall && saveCall[2].members.length === 2
        && saveCall[2].members.every((m) => typeof m.user === "string" && typeof m.level === "string"));
    ok("管理员随成员一起提交", saveCall && saveCall[2].admin === "alice");

    // 语义判定结果的渲染
    const reportHtml = judgeResultHtml({
        project_id: "anta-peilian-01", judged: 5, rejected: 2, elapsed_ms: 1800, wrote: 0,
        to_pull: [{ title: "拜访小美确认排期", owner: "alice", probability: 0.97,
                    decision: "auto", stage: "l2" }],
        labelled: [{ title: "星巴克课程讨论", customers: ["星巴克"], products: [],
                     landing_kind: "inbox", landing_uri: "viking://resources/projects/_inbox/星巴克" }],
        by_stage: { l1: 1, l2: 3, label: 1, none: 0 },
        others: [{ title: "福耀库存联调", project_id: "fuyao-inventory-01", probability: 0.92 }],
        message: "",
    });
    ok("判定结果含归入按钮", reportHtml.includes("全部归入本项目"));
    ok("判定结果显示置信度", reportHtml.includes("0.97"));
    ok("判定结果区分其他项目", reportHtml.includes("判给其他项目"));
    ok("判定结果显示命中阶段", reportHtml.includes("L1 关键词定案"));
    ok("判定结果展示标签落点", reportHtml.includes("收件箱"));
    ok("Jev 不可用时会提示", jevStatusBar.call(null) !== undefined);
    // 默认后端是生成式大模型
    PROJECT_STATE.jev = { ok: false, backend: "genllm", message: "连不上" };
    ok("大模型状态条显示不可用", jevStatusBar().includes("大模型判定不可用"));
    PROJECT_STATE.jev = { ok: true, backend: "genllm", model: "doubao-seed-2-0-lite",
                          force_review: true, auto_threshold: 0.9, review_threshold: 0.7 };
    const llmBar = jevStatusBar();
    ok("大模型状态条显示可用", llmBar.includes("大模型判定可用"));
    ok("大模型状态条标注待复核", llmBar.includes("一律待复核"));
    // 切回 jev 时文案要跟着变
    PROJECT_STATE.jev = { ok: true, backend: "jev", model: "laya", device: "cpu",
                          auto_threshold: 0.9, review_threshold: 0.7 };
    ok("Jev 后端仍显示语义判定", jevStatusBar().includes("语义判定可用"));

    // 删除需要确认 ID
    await deleteProject("anta-peilian-01");
    const delCall = __calls.find((c) => c[0] === "api" && String(c[1]).includes("/delete"));
    ok("删除带 confirm 字段", delCall && delCall[2].confirm === "anta-peilian-01");


    // 判定互斥：同一时刻只允许一个判定在跑
    ok("空闲时取消返回 false", cancelJudge() === false);
    const fakeController = new AbortController();
    JUDGE_RUN = { id: "aitr", token: {}, controller: fakeController };
    ok("运行中取消返回 true", cancelJudge() === true);
    ok("取消后 signal 已置 aborted", fakeController.signal.aborted === true);
    ok("取消后运行态清空", JUDGE_RUN === null);

    // 续判按 URI 去重：不能出现「同一批记忆被判三十遍」
    const r1 = { judged: 2, judged_uris: ["u1", "u2"], by_stage: {}, to_pull: [], others: [], labelled: [], pending: 5, offset: 2 };
    const r2 = { judged: 1, judged_uris: ["u2", "u3"], by_stage: {}, to_pull: [], others: [], labelled: [], pending: 3, offset: 3 };
    const merged2 = mergeJudgeReports(mergeJudgeReports(null, r1), r2);
    ok("已判 URI 会累积", merged2.judged_uris.length === 4);
    ok("续判游标取最后一轮", merged2.offset === 3);

    // 分轮续判：两轮结果要能正确合并
    const merged = mergeJudgeReports(
        { judged: 2, rejected: 1, errors: 0, wrote: 0, jev_calls: 2, elapsed_ms: 100,
          to_pull: [{ title: "A" }], others: [], labelled: [],
          by_stage: { l2: 2 }, pending: 5 },
        { judged: 3, rejected: 0, errors: 1, wrote: 1, jev_calls: 3, elapsed_ms: 90,
          to_pull: [{ title: "B" }], others: [], labelled: [], by_stage: { l2: 2, l1: 1 },
          pending: 0 });
    ok("续判计数累加", merged.judged === 5 && merged.errors === 1 && merged.wrote === 1);
    ok("续判列表拼接", merged.to_pull.length === 2);
    ok("续判阶段累加", merged.by_stage.l2 === 4 && merged.by_stage.l1 === 1);
    ok("续判以最后一轮 pending 为准", merged.pending === 0);
    ok("首轮无需合并", mergeJudgeReports(null, { judged: 1 }).judged === 1);

    // 租户名单面板（从「记忆规则设置」页搬进项目记忆页）
    document.getElementById("whitelistHost").innerHTML = "";
    await renderWhitelistPanel("whitelistHost");
    const wlHtml = document.getElementById("whitelistHost").innerHTML;
    ok("租户名单面板渲染租户行", wlHtml.includes("星巴克") && wlHtml.includes("福耀"));
    ok("租户名单显示个数", wlHtml.includes("租户名单（4 个）"));
    document.getElementById("wlNewName").value = "南京银行";
    document.getElementById("wlNewAlias").value = "njcb";
    document.getElementById("wlAddBtn").onclick();
    ok("可以新增租户", document.getElementById("whitelistHost").innerHTML.includes("南京银行"));
    document.getElementById("wlSaveBtn").onclick();
    await new Promise((r) => setTimeout(r, 0));
    const wlWrite = __calls.find((c) => c[0] === "api" && c[1] === "/api/tenant/whitelist"
                                && c[2] && c[2].tenants);
    ok("保存名单带上新租户", wlWrite && "南京银行" in wlWrite[2].tenants);
    ok("保存名单保留别名", wlWrite && wlWrite[2].tenants["星巴克"].join() === "starbucks");
`;

sandbox.__calls = calls;

try {
    vm.runInContext(src, sandbox, { filename: "projects.js" });
vm.runInContext(extraSrc, sandbox, { filename: "projects-extra.js" });
    vm.runInContext(`(async () => { ${TEST_BODY} })()`, sandbox, { filename: "smoke-body.js" })
        .then(() => {
            let failed = 0;
            for (const [name, pass] of sandbox.__checks) {
                console.log(`${pass ? "  ✓" : "  ✗"} ${name}`);
                if (!pass) failed += 1;
            }
            const total = sandbox.__checks.length;
            console.log(`\n${total - failed}/${total} 通过`);
            process.exit(failed ? 1 : 0);
        })
        .catch((error) => {
            console.error("FAIL 断言异常:", error.message);
            console.error(error.stack.split("\n").slice(0, 5).join("\n"));
            process.exit(1);
        });
} catch (error) {
    console.error("FAIL 运行异常:", error.message);
    process.exit(1);
}
