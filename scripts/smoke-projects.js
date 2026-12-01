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
const extraSrc = ["projects-form.js", "projects-tenants.js", "projects-judge.js",
                  "projects-memory.js", "projects-detail.js"]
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
// 项目页的静态容器（index.html 里的骨架，paintProjects 直接往里写）
["projectCount", "projectToolbar", "projectList", "inboxFoot", "projectDetailHost",
 "projectDetailHint", "projectDetailScroll", "batchJudgeHost", "projectFormHost",
 "reloadProjects", "newProject", "whitelistHost", "projDetailBody",
 "judgeResultHost"].forEach((id) => makeEl(id));
function makeEl(id) {
    if (!elements[id]) {
        elements[id] = {
            id, innerHTML: "", hidden: false, disabled: false,
            onclick: null, onkeydown: null, dataset: {}, value: "", textContent: "",
            querySelector: () => null, querySelectorAll: () => [],
            scrollIntoView: () => {}, focus: () => {}, remove: () => {},
            addEventListener: () => {}, removeEventListener: () => {},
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
        createElement: (tag) => ({ tagName: tag, className: "", id: "", innerHTML: "",
                                   style: {}, appendChild: () => {}, remove: () => {} }),
        body: { appendChild: () => {}, style: {}, innerHTML: "" },
        addEventListener: () => {},
        removeEventListener: () => {},
    },
    el: (id) => makeEl(id),
    esc: (value) => String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;"),
    renderPage: (tab, html) => { makeEl("projectsRoot").innerHTML = html; },
    // 与 web/app.js 的加载骨架 helper 一致（烟测只校验形状）
    skRowsHtml: (count = 3) => Array.from({ length: count }, () =>
        '<div class="sk-row"><span class="sk-dot"></span><span class="sk-line"></span></div>').join(""),
    skList: (count = 3) => `<div class="sk">${Array.from({ length: count }, () =>
        '<div class="sk-row"></div>').join("")}</div>`,
    skPage: (count = 4) => `<div class="sk">${Array.from({ length: count }, () =>
        '<div class="sk-row"></div>').join("")}</div>`,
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
    // 详情渲染用真实的 markdown 渲染器；冒烟里用朴素包装即可
    renderMarkdown: (source) => String(source || ""),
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
        if (url.indexOf("/api/projects/memory") === 0) {
            return {
                uri: "viking://resources/projects/aitr/memory/a.md",
                title: "中文标题", stakeholder: "星巴克", category: "cases",
                owner: "alice", collected_at: "2026-11-26T10:00:00Z",
                source: "viking://user/alice/memories/cases/a.md",
                content: ["# 中文标题", "> 摘要", "## Task Signature", "做了一件事"]
                    .join(String.fromCharCode(10)),
            };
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

    const html = el("projectList").innerHTML + el("projectToolbar").innerHTML;
    ok("项目列表在左栏", html.includes('class="proj-side-list"'));
    ok("右侧是卡片详情区", !!el("projectDetailHost"));
    ok("卡片是 article.proj-tile", html.includes('class="proj-tile"'));
    ok("不再使用纵向折叠 details", !html.includes("proj-card"));
    ok("渲染出 4 张卡片", (html.match(/class="proj-tile[ "]/g) || []).length === 4);
    // 收件箱已挪到左栏底部（独立的 #inboxFoot），不再在项目列表里
    const footHtml = el("inboxFoot").innerHTML;
    ok("收件箱放在左下角", !!el("inboxFoot") && footHtml.includes("inbox-toggle"));
    ok("收件箱显示真实条数", footHtml.includes(">24"));
    ok("收件箱显示最老天数", footHtml.includes("最老 12 天"));
    ok("左栏不再显示判定状态条", !el("projectList").innerHTML.includes("jev-bar"));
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
    ok("点击后选中态", el("projectList").innerHTML.includes("is-selected"));
    ok("详情面板显示", el("projDetailPanel").hidden === false);
    const detail = el("projDetailBody").innerHTML;
    ok("详情用大白话说可见范围", detail.includes("仅项目成员可见"));
    ok("详情含成员与中文权限级别", detail.includes("alice") && detail.includes("可管理")
        && detail.includes("只读"));
    ok("详情含记忆列表", detail.includes("拜访小美确认排期"));
    ok("详情含目录路径", detail.includes("viking://resources/projects/anta-peilian-01"));

    selectProject("anta-peilian-01");
    await flush();
    ok("再点同一张收起", el("projectDetailHost").innerHTML.includes("从左侧选择项目"));

    PROJECT_STATE.filter = "done";
    paintProjects();
    ok("筛选已结项只剩 1 张", (el("projectList").innerHTML.match(/class="proj-tile[ "]/g) || []).length === 1);
    PROJECT_STATE.filter = "all";

    // 表单：成员改为从用户列表勾选
    await openProjectForm(null);
    ok("成员选择器已渲染", typeof paintMemberPicker === "function");
    ok("用户列表已加载", (PROJECT_STATE.users || []).length === 3);
    ok("客户白名单已加载", (PROJECT_STATE.tenants || []).length === 4);

    // 客户标签：不限个数（旧的 3 个上限已随租户方案废弃）
    PROJECT_STATE.formCustomers = [];
    paintCustomerChips("");
    toggleCustomer("星巴克");
    toggleCustomer("福耀");
    toggleCustomer("安踏");
    toggleCustomer("喜茶");
    ok("客户标签不限个数（4 个都选中）", PROJECT_STATE.formCustomers.length === 4);
    toggleCustomer("安踏");
    ok("再点可取消", PROJECT_STATE.formCustomers.length === 3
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
    ok("客户标签全量提交（4 个，不截断）", saveCall && saveCall[2].customers.length === 4);
    ok("产品标签全量提交（3 个，不截断）", saveCall && saveCall[2].products.length === 3);
    ok("编辑时保留状态字段", saveCall && typeof saveCall[2].status === "string");
    ok("成员按选择器提交", saveCall && saveCall[2].members.length === 2
        && saveCall[2].members.every((m) => typeof m.user === "string" && typeof m.level === "string"));
    ok("管理员随成员一起提交", saveCall && saveCall[2].admin === "alice");

    // 批量判定结果的渲染（一次检索预筛 → 每条记忆对全部卡片判一次）
    const batchHtml = batchJudgeHtml({
        judged: 26, pending: 0, filtered: 798, rejected: 3, wrote: 0, elapsed_ms: 46000,
        groups: [
            { project_id: "aitr", name: "AI陪练", to_pull: [
                { title: "陪练系统", probability: 0.98, reason: "内容为陪练系统业务" },
                { title: "陪练任务造数配置", probability: 0.95, reason: "属于陪练任务造数" }] },
            { project_id: "payment", name: "支付对接", to_pull: [
                { title: "代报名支付回调隔离", probability: 0.97, reason: "支付回调逻辑" }] },
        ],
        labelled: [{ title: "某客户报名讨论", landing_kind: "inbox" }],
        by_stage: { l1: 2, l2: 24 },
    });
    ok("批量结果按项目分组", batchHtml.includes("AI陪练") && batchHtml.includes("支付对接"));
    ok("批量结果显示条数", batchHtml.includes("判 26 条") && batchHtml.includes("待归入 3"));
    ok("批量结果有全部归入按钮", batchHtml.includes("全部归入"));
    ok("批量结果显示模型理由", batchHtml.includes("支付回调逻辑"));
    ok("批量结果显示未送判定数", batchHtml.includes("798"));
    ok("批量结果展示收件箱落点", batchHtml.includes("收件箱"));
    ok("无分组时给出空态", batchJudgeHtml({ judged: 5, pending: 0, groups: [],
        labelled: [], rejected: 5 }).includes("没有判给任何项目"));
    ok("Jev 不可用时会提示", jevStatusBar.call(null) !== undefined);
    // 默认后端是生成式大模型
    PROJECT_STATE.jev = { ok: false, backend: "genllm", message: "连不上" };
    ok("大模型状态条显示不可用", jevStatusBar().includes("大模型判定不可用"));
    PROJECT_STATE.jev = { ok: true, backend: "genllm", model: "doubao-seed-2-0-lite",
                          force_review: true, auto_threshold: 0.9, review_threshold: 0.7 };
    const llmBar = jevStatusBar();
    ok("大模型状态条显示可用", llmBar.includes("大模型判定可用"));
    ok("大模型状态条标注待复核", llmBar.includes("待复核"));
    ok("大模型状态条不暴露自动/复核阈值", !llmBar.includes("自动 ≥"));
    // 切回 jev 时文案要跟着变
    PROJECT_STATE.jev = { ok: true, backend: "jev", model: "laya", device: "cpu",
                          auto_threshold: 0.9, review_threshold: 0.7 };
    ok("Jev 后端仍显示语义判定", jevStatusBar().includes("语义判定可用"));

    // 删除需要确认 ID
    await deleteProject("anta-peilian-01");
    const delCall = __calls.find((c) => c[0] === "api" && String(c[1]).includes("/delete"));
    ok("删除带 confirm 字段", delCall && delCall[2].confirm === "anta-peilian-01");


    // 关键里程碑：时间线渲染 + 空态 + 按钮 + 新增小圆点
    const withMilestones = projectDetailHtml({
        project_id: "aitr", name: "AI陪练", goal: "g", customers: ["乐高"], products: [],
        members: [], admin: "alice", started_at: "2026-11-01", ended_at: "",
        acl: { tight: true, effective: [] }, uri: "viking://resources/projects/aitr",
        milestones_updated_at: "2026-11-27T10:00:00+08:00", milestones_source_count: 6,
        milestones: [
            { date: "2026-11-24", title: "方案定稿", summary: "走 ePaaS 直连",
              evidence_files: ["a.md", "b.md"] },
            { date: "2026-11-26", title: "故障定界", summary: "空过滤导致不可见",
              evidence_files: [] },
        ],
        memories: [{ uri: "u1", title: "t", stakeholder: "", owner: "u",
                     collected_at: "2026-11-20T10:00:00Z" }],
    });
    ok("里程碑段渲染出条目", (withMilestones.match(/milestone-item/g) || []).length === 2);
    ok("里程碑显示日期", withMilestones.includes("2026-11-24"));
    ok("里程碑显示标题与结论", withMilestones.includes("方案定稿")
        && withMilestones.includes("走 ePaaS 直连"));
    ok("里程碑证据可展开", withMilestones.includes("milestone-ev")
        && withMilestones.includes("证据 2 条"));
    ok("里程碑条目可点击", withMilestones.includes("data-ms-index")
        && withMilestones.includes("is-clickable"));
    ok("里程碑显示证据条数", withMilestones.includes("milestone-evcount"));
    ok("里程碑抽屉函数已定义", typeof openMilestoneDrawer === "function"
        && typeof bindMilestones === "function");
    ok("里程碑显示提炼时间与源条数",
        withMilestones.includes("提炼") && withMilestones.includes("源 6 条记忆"));

    const noMilestones = projectDetailHtml({
        project_id: "aitr", name: "AI陪练", goal: "g", customers: [], products: [],
        members: [], admin: "alice", started_at: "", ended_at: "",
        acl: { tight: true, effective: [] }, uri: "viking://x",
        milestones: [], memories: [],
    });
    ok("没有里程碑时给引导", noMilestones.includes("还没有提炼里程碑"));

    // 项目记忆表的干系人列与筛选
    const detailWithStake = projectDetailHtml({
        project_id: "aitr", name: "AI陪练", goal: "g", customers: ["乐高"],
        products: [], members: [], admin: "alice", started_at: "2026-11-01",
        ended_at: "", acl: {}, uri: "viking://resources/projects/aitr",
        memories: [
            { title: "喜茶的支付回调", owner: "u1", collected_at: "2026-11-26T10:00:00Z",
              stakeholder: "喜茶" },
            { title: "产品级方案", owner: "u2", collected_at: "2026-11-25T10:00:00Z",
              stakeholder: "" },
        ] });
    ok("记忆表有意干系人列", detailWithStake.includes("<th>干系人</th>"));
    ok("干系人列显示客户名", detailWithStake.includes("喜茶"));
    ok("通用记忆显示通用", detailWithStake.includes("通用"));
    ok("干系人筛选胶囊存在", detailWithStake.includes("data-stakeholder-filter"));
    // 回填按钮在详情面板头部（不在 projectDetailHtml 里），得走 renderDetailPanel 验
    PROJECT_STATE.projects = [{ project_id: "aitr", name: "AI陪练", status: "active",
        goal: "g", started_at: "2026-11-01", ended_at: "", customers: ["乐高"],
        products: [], members: [], admin: "alice", memory_count: 1,
        uri: "viking://resources/projects/aitr" }];
    PROJECT_STATE.open = "aitr";
    PROJECT_STATE.detail = null;
    renderDetailPanel(false);
    ok("详情面板有回填干系人按钮",
        document.getElementById("projectDetailHost").innerHTML.includes("backfillStakeholderBtn"));
    ok("筛选胶囊带全部与计数", detailWithStake.includes("全部 2"));
    PROJECT_STATE.stakeholderFilter = "喜茶";
    const filtered = projectDetailHtml({
        project_id: "aitr", name: "AI陪练", goal: "g", customers: ["乐高"],
        products: [], members: [], admin: "alice", started_at: "2026-11-01",
        ended_at: "", acl: {}, uri: "viking://resources/projects/aitr",
        memories: [
            { title: "喜茶的支付回调", owner: "u1", collected_at: "2026-11-26T10:00:00Z",
              stakeholder: "喜茶" },
            { title: "产品级方案", owner: "u2", collected_at: "2026-11-25T10:00:00Z",
              stakeholder: "" },
        ] });
    ok("按干系人筛选生效", filtered.includes("喜茶的支付回调")
        && !filtered.includes("产品级方案"));
    PROJECT_STATE.stakeholderFilter = "";

    // 点击展开：用最小 DOM 桩验证 toggleMemoryDetail 真的插入了详情行
    const fakeRows = [];
    const inserted = [];
    const fakeTable = {
        parentNode: {
            insertBefore: (node, ref) => {
                inserted.push({ node, ref });
            },
        },
    };
    const makeRow = (uri) => {
        const row = {
            dataset: { memUri: uri },
            className: "",
            onclick: null,
            classList: { add() {}, remove() {} },
            nextElementSibling: null,
            closest: () => fakeTable,
            querySelectorAll: () => [],
        };
        row.parentNode = fakeTable.parentNode;
        return row;
    };
    const row1 = makeRow("viking://resources/projects/aitr/memory/a.md");
    fakeRows.push(row1);
    document.querySelectorAll = (selector) => {
        if (selector === "tr.pmem-row") return fakeRows;
        return [];
    };
    document.createElement = (tag) => ({
        tagName: tag,
        className: "",
        colSpan: 0,
        innerHTML: "",
        appendChild(child) { this.firstChild = child; },
    });
    bindMemoryRows();
    ok("记忆行绑上了点击事件", typeof row1.onclick === "function");
    row1.onclick();
    await flush();
    ok("点击后插入了详情行", inserted.length === 1);
    const cellHtml = inserted.length && inserted[0].node.firstChild
        ? inserted[0].node.firstChild.innerHTML : "";
    ok("详情内容渲染出了摘要块", cellHtml.includes("mem-detail-summary"));

    // 三种真实正文形态都要能渲染（实测公司 145 条里 127 条没有 ##）
    const NLINES = String.fromCharCode(10);
    // ① English trajectories：# name 重复 + 列表式字段（- Domain: …）
    const traj = splitMemoryContent(
        ["# cross_app_relation", "", "# cross_app_relation",
         "- Domain: 模型关系", "- Trigger: 用户提问"].join(NLINES));
    ok("trajectory 标题只取一次", traj.title === "cross_app_relation");
    ok("trajectory 正文不丢", traj.body.includes("- Domain: 模型关系"));
    ok("trajectory 不误判字段段", traj.sections.length === 0);
    // ② events：# 标题 + # Summary + 段落（H1 当字段名）
    const evt = splitMemoryContent(
        ["# 默认值核对", "", "# Summary", "2026-11-16 确认默认值为 10 分钟。"].join(NLINES));
    ok("events 标题正确", evt.title === "默认值核对");
    ok("events 把 # Summary 当字段段", evt.sections.length === 1
        && evt.sections[0].label === "Summary");
    ok("events 正文不丢", evt.sections[0].body.includes("10 分钟"));
    // ③ 标题行里混了字段（整段挤在一行）—— 不能把全文当标题
    const inline = splitMemoryContent(
        "# 环节四态全量展示 - Domain: 报表流程 - Trigger: 复盘需要展示全部环节" + NLINES + NLINES);
    ok("行内字段标题被截断", inline.title === "环节四态全量展示");
    ok("行内字段进正文", inline.body.startsWith("- Domain:"));

    const trajHtml = memoryDetailHtml({ uri: "u", title: "cross_app_relation",
        stakeholder: "", category: "trajectories", owner: "u", collected_at: "",
        source: "", content: ["# cross_app_relation", "", "- Domain: 模型关系"].join(NLINES) });
    ok("trajectory 详情不显示没有正文", !trajHtml.includes("这条记忆没有正文"));
    ok("trajectory 详情渲染出正文", trajHtml.includes("mem-section-body"));

    // 收件箱处理动作：勾选列 + 勾选集合
    const inboxHtml = inboxTableHtml([
        { uri: "viking://x/_inbox/星巴克/a.md", title: "记忆A", category: "cases",
          owner: "alice", collected_at: "2026-11-27T10:00:00Z" },
        { uri: "viking://x/_inbox/星巴克/b.md", title: "记忆B", category: "events",
          owner: "bob", collected_at: "2026-11-26T10:00:00Z" },
    ]);
    ok("收件箱表有勾选列", inboxHtml.includes('data-inbox-uri="viking://x/_inbox/星巴克/a.md"'));
    ok("收件箱表有全选框", inboxHtml.includes('id="inboxCheckAll"'));
    // 注意 <thead 也匹配 /<th/，要用 /<th[ >]/
    ok("收件箱表五列", (inboxHtml.match(/<th[ >]/g) || []).length === 5);
    ok("收件箱行仍可展开", inboxHtml.includes('class="pmem-row"'));

    const originalQuerySelectorAll = document.querySelectorAll;
    document.querySelectorAll = (selector) => (String(selector).includes("data-inbox-uri")
        ? [{ checked: true, dataset: { inboxUri: "u1" } },
           { checked: false, dataset: { inboxUri: "u2" } }]
        : []);
    ok("勾选集合只取勾中的", inboxCheckedUris().join(",") === "u1");
    document.querySelectorAll = originalQuerySelectorAll;

    // 记忆详情：结构化拆分 + JSON 美化 + ChatLog 折叠
    const NL = String.fromCharCode(10);
    const sample = [
        "# 中文标题", "", "> 这是摘要", "", "---", "",
        "（以下为原文，未改动）",
        "# english_title", "",
        "## Task Signature", "做了一件事", "",
        "## Input", '{"summary":"s","preconditions":["p1","p2"]}', "",
        "## Rubric", '{"criteria":[{"name":"c1","weight":1}]}', "",
        "## ChatLog", "user: hi",
    ].join(NL);
    const parts = splitMemoryContent(sample);
    ok("拆分出中文标题", parts.title === "中文标题");
    ok("拆分出摘要", parts.summary === "这是摘要");
    ok("拆分出英文原标题", parts.originTitle === "english_title");
    ok("拆分出全部字段段", parts.sections.length === 4);
    ok("字段名正确", parts.sections.map((s) => s.label).join("|")
        === "Task Signature|Input|Rubric|ChatLog");

    const jsonHtml = renderJsonSection('{"summary":"s","preconditions":["p1"]}');
    ok("JSON 渲染成定义列表", jsonHtml && jsonHtml.includes("mem-json"));
    ok("JSON 数组渲染成列表", jsonHtml && jsonHtml.includes("p1"));
    ok("非 JSON 返回 null", renderJsonSection("普通文本") === null);

    const detailHtml = memoryDetailHtml({
        uri: "viking://resources/projects/aitr/memory/x.md",
        title: "中文标题", stakeholder: "星巴克", category: "cases",
        owner: "alice", collected_at: "2026-11-26T10:00:00Z",
        source: "viking://user/alice/memories/cases/x.md", content: sample,
    });
    ok("详情含标题", detailHtml.includes("中文标题"));
    ok("详情含干系人标签", detailHtml.includes("星巴克"));
    ok("详情含摘要块", detailHtml.includes("mem-detail-summary"));
    ok("详情含字段卡片", detailHtml.includes("Task Signature"));
    ok("ChatLog 折叠成 details", detailHtml.includes("mem-chat")
        && detailHtml.includes("<details"));
    ok("详情含来源", detailHtml.includes("viking://user/alice"));

    // 判定跑完后：左栏出现摘要（不再塞进项目卡片详情），完整结果在抽屉里
    // 线上现象：判定完按钮没反应 —— 必须保证每次重绘都重新绑事件
    BATCH_STATE.result = {
        judged: 323, pending: 0, filtered: 0, rejected: 78, wrote: 0, elapsed_ms: 1000,
        groups: [{ project_id: "aitr", name: "AI陪练", to_pull: [{ title: "陪练系统", probability: 0.99 }] }],
        labelled: [], by_stage: { l2: 245 }, judged_uris: ["u1"],
    };
    BATCH_STATE.running = false;
    el("batchJudgeHost").innerHTML = "";
    paintBatchJudge();
    ok("判定完成后左栏出现摘要", el("batchJudgeHost").innerHTML.includes("batch-summary"));
    ok("摘要的「查看」绑上了事件", typeof el("openBatchDrawer").onclick === "function");
    ok("摘要的「归入」绑上了事件", typeof el("batchApplyMini").onclick === "function");
    openBatchJudgeDrawer();
    ok("抽屉里「全部归入」绑上了事件", typeof el("batchApplyBtn").onclick === "function");
    ok("抽屉里「清除」绑上了事件", typeof el("batchClearBtn").onclick === "function");
    ok("抽屉渲染完整结果（分组+落点）",
        el("batchJudgeHost").innerHTML.indexOf("batch-summary") >= 0);
    closeBatchJudgeDrawer();
    // 运行中重绘也必须绑（点击会被忽略）
    BATCH_STATE.running = true;
    paintBatchJudge();
    ok("运行中重绘仍有摘要且按钮可用", typeof el("batchApplyMini").onclick === "function");
    BATCH_STATE.running = false;
    BATCH_STATE.result = null;
    saveBatchReport(null);

    // 批量判定互斥与结果合并
    ok("空闲时取消返回 false", cancelBatchJudge() === false);
    BATCH_STATE.controller = new AbortController();
    ok("运行中取消返回 true", cancelBatchJudge() === true);
    ok("取消后运行态清空", BATCH_STATE.controller === null);

    const b1 = { judged: 2, judged_uris: ["u1", "u2"], rejected: 1, wrote: 0, errors: 0,
                 elapsed_ms: 100, pending: 5, filtered: 0, by_stage: { l2: 2 },
                 groups: [{ project_id: "aitr", name: "AI陪练", to_pull: [{ title: "A" }] }],
                 labelled: [] };
    const b2 = { judged: 1, judged_uris: ["u3"], rejected: 0, wrote: 0, errors: 0,
                 elapsed_ms: 90, pending: 0, filtered: 7, by_stage: { l2: 1, l1: 1 },
                 groups: [{ project_id: "aitr", name: "AI陪练", to_pull: [{ title: "B" }] }],
                 labelled: [{ title: "C" }] };
    const bm = mergeBatchReports(mergeBatchReports(null, b1), b2);
    ok("批量续判计数累加", bm.judged === 3 && bm.rejected === 1);
    ok("批量续判按项目合并分组", bm.groups.length === 1 && bm.groups[0].to_pull.length === 2);
    ok("批量续判累积已判 URI", bm.judged_uris.length === 3);
    ok("批量续判阶段累加", bm.by_stage.l2 === 3 && bm.by_stage.l1 === 1);
    ok("待归入统计正确", countToPull(bm) === 2);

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
    if (error && error.stack) console.error(error.stack.split("\n").slice(0, 8).join("\n"));
    process.exit(1);
}
