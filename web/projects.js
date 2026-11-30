/* 项目卡片页（v2 模型）
 *
 * 项目是主角，客户和产品只是标签。
 * 一个项目 = 一次有始有终的交付（同一项目范围 + 同一批人 + 时间连续）。
 *
 * 数据全部走服务端：/api/projects、/api/projects/detail、/api/projects/delete。
 * 页面不缓存状态 —— 界面上看到的必须是 viking://resources/projects/ 里真实存在的。
 */
// 与后端 projects.MAX_CUSTOMERS 保持一致
const PROJ_MAX_CUSTOMERS = 3;

const PROJ_STATUS_META = {
    active: { text: "进行中", cls: "ok" },
    done: { text: "已结项", cls: "" },
    archived: { text: "已归档", cls: "" },
};

// open = 当前展开详情的项目 ID；filter = 状态筛选（all/active/done/archived）
// 项目记忆一页多少条（与服务端 MEMORY_PAGE_SIZE 对齐；服务端还会用返回的 memory_limit 校正）
const MEMORY_PAGE_SIZE = 20;

let PROJECT_STATE = {
    projects: [], inbox: {}, jev: null, users: null, tenants: null,
    editing: null, filter: "all", open: null, scrollToDetail: false,
    detail: null,
    // 表单内的暂存态：成员 user->level、管理员、客户标签（多选）
    formMembers: null, formAdmin: "", formCustomers: [],
    // 项目记忆表的干系人筛选："" = 全部，__generic__ = 通用，其余为客户名
    stakeholderFilter: "",
    // 左栏收件箱：当前展开的客户 + 它的记忆列表
    inboxCustomer: "",
    inboxMemories: [],
    // 从收件箱「建新项目」时暂存勾选项，项目建好后自动归入
    pendingInboxMove: null,
    // 项目记忆列表当前页偏移（服务端分页，只读这一页的文件）
    memoryOffset: 0,
};

async function renderProjectsPage() {
    // 项目页是整页分栏工作台（和记忆库同一套 .col 骨架），
    // 骨架在 index.html 里，这里只负责绑工具栏并往两栏里填内容
    el("newProject").onclick = () => openProjectForm(null);
    el("reloadProjects").onclick = () => loadProjects();
    if (!PROJECT_STATE.projects.length) {
        el("projectList").innerHTML = '<div class="empty">加载中…</div>';
    }
    await loadProjects();
}

async function loadProjects() {
    try {
        const data = await api("/api/projects");
        PROJECT_STATE.projects = data.projects || [];
        PROJECT_STATE.inbox = (data.inbox || {}).by_customer || {};
        PROJECT_STATE.inboxOldest = (data.inbox || {}).oldest_days || 0;
        // 判定服务状态单独拉，失败不影响项目列表
        try {
            PROJECT_STATE.jev = await api("/api/jev/health");
        } catch (error) {
            PROJECT_STATE.jev = { ok: false, message: error.message };
        }
        paintProjects();
    } catch (error) {
        el("projectList").innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

function paintProjects() {
    const inbox = PROJECT_STATE.inbox;
    const total = Object.values(inbox).reduce((a, b) => a + b, 0);
    const filter = PROJECT_STATE.filter;
    const counts = { all: PROJECT_STATE.projects.length };
    ["active", "done", "archived"].forEach((status) => {
        counts[status] = PROJECT_STATE.projects.filter((p) => p.status === status).length;
    });
    const visible = filter === "all"
        ? PROJECT_STATE.projects
        : PROJECT_STATE.projects.filter((p) => p.status === filter);
    const filters = [["all", "全部"], ["active", "进行中"], ["done", "已结项"], ["archived", "已归档"]]
        .map(([key, label]) => `<button class="proj-filter${filter === key ? " is-active" : ""}"
            data-filter="${key}">${label}<i>${counts[key]}</i></button>`).join("");
    const tiles = visible.map(projectTileHtml).join("")
        || '<div class="empty">这个筛选下还没有项目。</div>';

    const countHost = el("projectCount");
    if (countHost) countHost.textContent = String(PROJECT_STATE.projects.length);

    // 左栏工具条：状态筛选 + 批量判定
    const toolbar = el("projectToolbar");
    if (toolbar) {
        toolbar.innerHTML = `<div class="proj-filters">${filters}</div>
            <button class="btn btn-sm" id="judgeAllBtn">判定全部项目</button>`;
    }

    // 左栏正文：项目卡片列表（租户名单不在界面展示，由管理员直接下达配置）
    const list = el("projectList");
    if (list) {
        list.innerHTML = `<div class="proj-side-list" id="projectTiles">${tiles}</div>`;
    }

    // 收件箱固定在左栏底部（它不属于任何项目，放列表里会被项目淹没）
    const foot = el("inboxFoot");
    if (foot) {
        foot.innerHTML = inboxFootHtml(inbox, total);
        const toggle = el("inboxToggle");
        if (toggle) {
            toggle.onclick = () => {
                const box = el("inboxCustomers");
                if (box) box.hidden = !box.hidden;
            };
        }
        document.querySelectorAll("[data-inbox-customer]").forEach((btn) => {
            btn.onclick = () => openInbox(btn.dataset.inboxCustomer);
        });
    }

    document.querySelectorAll(".proj-filter").forEach((btn) => {
        btn.onclick = () => { PROJECT_STATE.filter = btn.dataset.filter; paintProjects(); };
    });
    document.querySelectorAll(".proj-side-list .proj-tile").forEach((tile) => {
        const id = tile.dataset.project;
        tile.onclick = () => selectProject(id);
        tile.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                selectProject(id);
            }
        };
    });

    renderDetailPanel(false);

    const judgeAllBtn = el("judgeAllBtn");
    if (judgeAllBtn) judgeAllBtn.onclick = () => judgeAllProjects(false);
    if (typeof paintBatchJudge === "function") paintBatchJudge();

}

/** 左下角收件箱：计数 + 展开客户列表；点客户在右栏看里面有哪些记忆 */
function inboxFootHtml(inbox, total) {
    const oldest = PROJECT_STATE.inboxOldest || 0;
    const current = PROJECT_STATE.inboxCustomer || "";
    const rows = Object.entries(inbox).map(([name, count]) => `<button
        class="inbox-cust${current === name ? " is-active" : ""}"
        data-inbox-customer="${esc(name)}" title="查看这 ${count} 条记忆">
        <span>${esc(name === "_unknown" ? "未识别客户" : name)}</span><b>${count}</b></button>`).join("");
    return `<button class="inbox-toggle" id="inboxToggle">
            <span class="inbox-title">收件箱</span>
            <b>${total}</b>
            ${oldest ? `<span class="hint${oldest >= 30 ? " inbox-overdue" : ""}">最老 ${oldest} 天</span>` : ""}
            <span class="grow"></span>
            <span class="inbox-caret">▾</span>
        </button>
        <div class="inbox-customers" id="inboxCustomers"${current ? "" : " hidden"}>
            ${rows || '<div class="hint">收件箱是空的</div>'}
        </div>`;
}

async function openInbox(customer) {
    PROJECT_STATE.open = null;
    PROJECT_STATE.detail = null;
    PROJECT_STATE.inboxCustomer = customer;
    PROJECT_STATE.inboxMemories = [];
    paintProjects();
    try {
        const data = await api(`/api/projects/inbox?customer=${encodeURIComponent(customer)}`);
        if (PROJECT_STATE.inboxCustomer !== customer) return;
        PROJECT_STATE.inboxMemories = data.memories || [];
        renderDetailPanel(false);
    } catch (error) {
        setStatus(`读取收件箱失败：${error.message}`, "err");
    }
}

function closeInbox() {
    PROJECT_STATE.inboxCustomer = "";
    PROJECT_STATE.inboxMemories = [];
    paintProjects();
}

/** 收件箱记忆表：点行展开正文，和项目记忆用同一套展开逻辑 */
function inboxTableHtml(items) {
    const rows = items.map((item) => `<tr class="pmem-row" data-mem-uri="${esc(item.uri)}"
        title="点击展开详情">
        <td class="mem-check"><input type="checkbox" data-inbox-uri="${esc(item.uri)}"></td>
        <td class="mem-title"><span class="mem-caret">▸</span>${esc(item.title)}</td>
        <td>${esc(item.category || "—")}</td>
        <td>${esc(item.owner || "—")}</td>
        <td>${esc(fmtTime(item.collected_at))}</td>
    </tr>`).join("");
    return `<table class="mem-table">
        <thead><tr>
            <th class="mem-check"><input type="checkbox" id="inboxCheckAll" title="全选"></th>
            <th>标题</th><th>类别</th><th>归属人</th><th>归集时间</th>
        </tr></thead>
        <tbody>${rows}</tbody></table>`;
}

/** 收件箱里的勾选集合 */
function inboxCheckedUris() {
    return [...document.querySelectorAll("#projectDetailHost input[data-inbox-uri]")]
        .filter((box) => box.checked)
        .map((box) => box.dataset.inboxUri);
}

/** 收件箱处理动作：归入项目 / 建新项目 / 丢弃 */
function bindInboxActions(customer) {
    const boxes = () => [...document.querySelectorAll("#projectDetailHost input[data-inbox-uri]")];
    const refresh = () => {
        const count = inboxCheckedUris().length;
        const label = el("inboxSelCount");
        if (label) label.textContent = count ? `已选 ${count}` : "勾选后操作";
        const select = el("inboxTargetProject");
        if (select) select.disabled = !count;
        ["inboxMoveBtn", "inboxNewProjectBtn", "inboxDiscardBtn"].forEach((id) => {
            const button = el(id);
            if (button) button.disabled = !count;
        });
    };
    const checkAll = el("inboxCheckAll");
    if (checkAll) {
        checkAll.onchange = () => {
            boxes().forEach((box) => { box.checked = checkAll.checked; });
            refresh();
        };
    }
    boxes().forEach((box) => { box.onchange = refresh; });
    refresh();

    const moveBtn = el("inboxMoveBtn");
    if (moveBtn) {
        moveBtn.onclick = async () => {
            const uris = inboxCheckedUris();
            const projectId = (el("inboxTargetProject") || {}).value || "";
            if (!uris.length) return setStatus("先勾选要归入的记忆", "warn");
            if (!projectId) return setStatus("先选择要归入的项目", "warn");
            moveBtn.disabled = true;
            setStatus(`正在归入 ${uris.length} 条…`);
            try {
                const res = await api("/api/projects/inbox/move", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ customer, uris, project_id: projectId }),
                });
                const failed = (res.failed || []).length;
                setStatus(`已归入 ${(res.moved || []).length} 条`
                    + (failed ? `，失败 ${failed} 条` : ""), failed ? "warn" : "ok");
                await loadProjects();
                await openInbox(customer);
            } catch (error) {
                setStatus(`归入失败：${error.message}`, "err");
                moveBtn.disabled = false;
            }
        };
    }

    const newBtn = el("inboxNewProjectBtn");
    if (newBtn) {
        newBtn.onclick = () => {
            const uris = inboxCheckedUris();
            if (!uris.length) return setStatus("先勾选要带进新项目的记忆", "warn");
            PROJECT_STATE.pendingInboxMove = { customer, uris };
            openProjectForm(null, { customers: [customer] });
        };
    }

    const discardBtn = el("inboxDiscardBtn");
    if (discardBtn) {
        discardBtn.onclick = async () => {
            const uris = inboxCheckedUris();
            if (!uris.length) return setStatus("先勾选要丢弃的记忆", "warn");
            if (!window.confirm(`丢弃选中的 ${uris.length} 条记忆副本？
`
                + "副本会从收件箱删除，原始记忆不受影响，但项目记忆里不会再有这几条。")) return;
            discardBtn.disabled = true;
            try {
                const res = await api("/api/projects/inbox/discard", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ customer, uris }),
                });
                const failed = (res.failed || []).length;
                setStatus(`已丢弃 ${(res.removed || []).length} 条`
                    + (failed ? `，失败 ${failed} 条` : ""), failed ? "warn" : "ok");
                await loadProjects();
                await openInbox(customer);
            } catch (error) {
                setStatus(`丢弃失败：${error.message}`, "err");
                discardBtn.disabled = false;
            }
        };
    }
}

function inboxBanner(inbox, total) {
    const cells = Object.entries(inbox).map(([name, count]) =>
        `<span class="inbox-cell">${esc(name === "_unknown" ? "未识别客户" : name)}
         <b>${count}</b></span>`).join("");
    const oldest = PROJECT_STATE.inboxOldest || 0;
    // 30 天没处理的标红：没有压力，收件箱必然变成没人敢动的垃圾堆
    const oldestHint = oldest
        ? `<span class="hint${oldest >= 30 ? " inbox-overdue" : ""}">最老 ${oldest} 天${oldest >= 30 ? "（超期）" : ""}</span>`
        : "";
    return `<div class="inbox-banner">
        <div class="inbox-head">
            <span class="inbox-title">收件箱</span>
            <span class="badge warn">${total} 条待处理</span>
            ${oldestHint}
            <span class="grow"></span>
            <button class="btn btn-sm" id="buildFromInbox">从选中记忆建项目</button>
        </div>
        <div class="inbox-cells">${cells}</div>
    </div>`;
}

/** 小卡片：只放一眼能看全的信息，详情点开在卡片网格下方 */
function projectTileHtml(project) {
    const meta = PROJ_STATUS_META[project.status] || PROJ_STATUS_META.active;
    const tags = [
        ...(project.customers || []).map((c) => `<span class="proj-tag cust">${esc(c)}</span>`),
        ...(project.products || []).map((p) => `<span class="proj-tag prod">${esc(p)}</span>`),
    ].join("");
    const period = project.ended_at
        ? `${esc(project.started_at)} ~ ${esc(project.ended_at)}`
        : `${esc(project.started_at)} ~ 进行中`;
    const selected = PROJECT_STATE.open === project.project_id ? " is-selected" : "";

    return `<article class="proj-tile${selected}" data-project="${esc(project.project_id)}" tabindex="0">
        <div class="tile-head">
            <span class="tile-name" title="${esc(project.name)}">${esc(project.name)}</span>
            <span class="badge ${meta.cls}">${meta.text}</span>
        </div>
        <div class="tile-id">${esc(project.project_id)}</div>
        <div class="tile-goal">${esc(project.goal || "（未填项目范围）")}</div>
        <div class="tile-tags">${tags || '<span class="hint">无标签</span>'}</div>
        <div class="tile-foot">
            <span>${project.memory_count} 条记忆</span>
            <span>${period}</span>
        </div>
    </article>`;
}

/** Jev 判定服务状态条：不可用时页面要明说，别让人以为按钮坏了 */
function jevStatusBar() {
    const info = PROJECT_STATE.jev;
    if (!info) return "";
    // 后端可能是生成式大模型（genllm，默认）或 Jev；文案按后端走
    const isLlm = (info.backend || "genllm") === "genllm";
    const label = isLlm ? "大模型判定" : "语义判定";
    if (info.ok) {
        const where = isLlm
            ? (info.force_review ? "· 结果标待复核" : "")
            : `on ${esc(info.device || "cpu")}`;
        const thresholds = isLlm ? "判定结论直接采用，依据记在副本头" :
            `自动 ≥${info.auto_threshold}，复核 ≥${info.review_threshold}`;
        return `<div class="jev-bar ok">
            <span class="jev-dot"></span>
            ${label}可用 · ${esc(info.model || "")} ${where}
            <span class="hint">${thresholds}</span>
        </div>`;
    }
    return `<div class="jev-bar err">
        <span class="jev-dot"></span>
        ${label}不可用：${esc(info.message || "未连接")}
        <span class="hint">服务地址 ${esc(info.base_url || "")}；项目仍可手工维护，判定按钮会报错</span>
    </div>`;
}

/** 判定结果面板：建议归入 / 判给别的项目 / 标签落点 / 不归属 */
function selectProject(id) {
    // 注意：这里**不取消**正在跑的判定 —— 只是切面板看看。
    // 判定在后台继续，回到这个项目还能看到结果/进度。
    // 干系人筛选跟着项目走，换项目就重置（否则会看到「空列表」以为没记忆）
    if (PROJECT_STATE.open !== id) PROJECT_STATE.stakeholderFilter = "";
    PROJECT_STATE.inboxCustomer = "";
    PROJECT_STATE.inboxMemories = [];
    PROJECT_STATE.open = PROJECT_STATE.open === id ? null : id;
    PROJECT_STATE.memoryOffset = 0;
    PROJECT_STATE.scrollToDetail = Boolean(PROJECT_STATE.open);
    PROJECT_STATE.detail = null;
    paintProjects();
    if (PROJECT_STATE.open) loadProjectDetail(PROJECT_STATE.open);
}

/** 详情要单独拉一次：列表接口不带记忆列表和 ACL 快照，那是逐目录读的 */
async function loadProjectDetail(id, offset) {
    const host = el("projDetailBody");
    if (host) host.innerHTML = '<div class="empty">加载中…</div>';
    const pageOffset = Math.max(0, Number(offset) || 0);
    try {
        const data = await api(`/api/projects/detail?id=${encodeURIComponent(id)}`
            + `&offset=${pageOffset}&limit=${MEMORY_PAGE_SIZE}`);
        if (PROJECT_STATE.open !== id) return;          // 加载期间用户已切走
        PROJECT_STATE.detail = data;
        PROJECT_STATE.memoryOffset = Number(data.memory_offset) || 0;
        const body = el("projDetailBody");
        if (body) body.innerHTML = projectDetailHtml(data);
        // 详情是**这里**渲染的，不走 renderDetailPanel —— 绑定必须跟着放这儿，
        // 否则记忆行和干系人胶囊都没事件（点了没反应）
        bindStakeholderChips();
        bindMemoryRows();
        bindMemoryPager(id);
    } catch (error) {
        const body = el("projDetailBody");
        if (body) body.innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

/** 详情面板：放在卡片网格下方，占满整行，不打断网格排布 */
function renderDetailPanel(scroll) {
    const host = el("projectDetailHost");
    if (!host) return;
    const id = PROJECT_STATE.open;
    const project = id ? PROJECT_STATE.projects.find((p) => p.project_id === id) : null;
    const hint = el("projectDetailHint");
    // 收件箱态优先：右栏显示该客户收件箱里的记忆列表
    if (PROJECT_STATE.inboxCustomer) {
        const customer = PROJECT_STATE.inboxCustomer;
        const items = PROJECT_STATE.inboxMemories || [];
        if (hint) hint.textContent = `收件箱 · ${customer}`;
        const options = (PROJECT_STATE.projects || [])
            .map((p) => `<option value="${esc(p.project_id)}">${esc(p.name)}</option>`).join("");
        host.innerHTML = `<div class="panel">
            <div class="panel-head">
                <span class="panel-title">收件箱 · ${esc(customer)}</span>
                <span class="badge">${items.length}</span>
                <span class="grow"></span>
                <button class="btn btn-sm" id="closeInboxBtn">收起</button>
            </div>
            ${items.length ? `<div class="col-toolbar inbox-actions">
                <span class="hint" id="inboxSelCount">勾选后操作</span>
                <select class="select-sm" id="inboxTargetProject" disabled>
                    <option value="">归入项目…</option>${options}
                </select>
                <button class="btn btn-sm" id="inboxMoveBtn" disabled>归入</button>
                <button class="btn btn-sm" id="inboxNewProjectBtn" disabled>建新项目</button>
                <button class="btn btn-sm" id="inboxDiscardBtn" disabled>丢弃</button>
            </div>` : ""}
            <div class="proj-detail-body">
                ${items.length ? inboxTableHtml(items)
                    : '<div class="empty">这个客户的收件箱是空的（可能刚被判定归入项目）。</div>'}
            </div>
        </div>`;
        el("closeInboxBtn").onclick = () => closeInbox();
        bindMemoryRows();
        if (items.length) bindInboxActions(customer);
        return;
    }
    if (!project) {
        PROJECT_STATE.open = null;
        if (hint) hint.textContent = "";
        host.innerHTML = `<div class="proj-placeholder">
            <div class="proj-placeholder-title">从左侧选择项目</div>
            <div class="hint">右侧显示该项目的卡片：项目范围、干系人、关键里程碑、关联记忆与目录权限。</div>
        </div>`;
        return;
    }
    const meta = PROJ_STATUS_META[project.status] || PROJ_STATUS_META.active;
    if (hint) hint.textContent = `${project.name} · ${meta.text}`;
    // 「距上次提炼新增了几条记忆」——只在详情已加载时才算得出来
    const detail = PROJECT_STATE.detail && PROJECT_STATE.detail.project_id === id
        ? PROJECT_STATE.detail : null;
    const freshCount = detail
        ? (detail.memories || []).filter((item) => (item.collected_at || "")
            > (project.milestones_updated_at || "")).length
        : 0;
    host.innerHTML = `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">${esc(project.name)}</span>
            <span class="badge ${meta.cls}">${meta.text}</span>
            <span class="tile-id">${esc(project.project_id)}</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="closeProjDetail">收起</button>
            <button class="btn btn-sm" id="finishProjBtn">${project.status === "done" ? "重新打开" : "结项"}</button>
            <button class="btn btn-sm" id="deleteProjBtn">删除</button>
            <button class="btn btn-sm" id="milestoneBtn">提炼里程碑${freshCount
                ? '<i class="dot"></i>' : ""}</button>
            <button class="btn btn-sm" id="backfillStakeholderBtn">回填干系人</button>
            <button class="btn btn-sm btn-primary" id="editProjBtn">编辑</button>
        </div>
        <div class="proj-detail-body" id="projDetailBody"></div>
        <div id="judgeResultHost"></div>
    </div>`;
    el("closeProjDetail").onclick = () => selectProject(id);
    el("backfillStakeholderBtn").onclick = () => backfillStakeholders(id);
    el("milestoneBtn").onclick = () => refineMilestones(id);
    el("editProjBtn").onclick = () => openProjectForm(id);
    el("finishProjBtn").onclick = () => toggleProjectStatus(id);
    el("deleteProjBtn").onclick = () => deleteProject(id);
    // 详情是异步的：先填已有字段（无记忆/ACL），拉回来再补
    const body = el("projDetailBody");
    if (body && PROJECT_STATE.detail && PROJECT_STATE.detail.project_id === id) {
        body.innerHTML = projectDetailHtml(PROJECT_STATE.detail);
        // 胶囊和记忆行都要等详情 HTML 插进去之后才存在
        bindStakeholderChips();
        bindMemoryRows();
        bindMemoryPager(id);
    }
    if (scroll) {
        const scroller = el("projectDetailScroll");
        if (scroller) scroller.scrollTo({ top: 0, behavior: "smooth" });
    }
}

/** 结项 / 重新打开：项目状态由人决定，不按最后一条记忆时间自动判 */
async function toggleProjectStatus(id) {
    const project = PROJECT_STATE.projects.find((p) => p.project_id === id);
    if (!project) return;
    const done = project.status === "done";
    const today = new Date().toISOString().slice(0, 10);
    if (!done && !window.confirm(`确认「${project.name}」已经结项？\n结项后仍可接收复盘类记忆。`)) return;
    const record = { ...project, status: done ? "active" : "done",
                     ended_at: done ? "" : today };
    try {
        await api("/api/projects", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(record),
        });
        setStatus(done ? "已重新打开" : "已结项", "ok");
        PROJECT_STATE.detail = null;
        await loadProjects();
        if (PROJECT_STATE.open === id) loadProjectDetail(id);
    } catch (error) {
        setStatus(`操作失败：${error.message}`, "err");
    }
}

/** 删除是破坏性的：目录连同里面的记忆副本一起删，要求输入项目 ID 确认 */
async function deleteProject(id) {
    const typed = window.prompt(
        `删除会连目录和里面的记忆副本一起删掉，无法恢复。\n请输入项目 ID「${id}」确认：`);
    if (typed === null) return;
    if (typed.trim() !== id) {
        setStatus("项目 ID 不匹配，已取消", "warn");
        return;
    }
    try {
        await api("/api/projects/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, confirm: id }),
        });
        PROJECT_STATE.open = null;
        PROJECT_STATE.detail = null;
        setStatus(`项目「${id}」已删除`, "ok");
        await loadProjects();
    } catch (error) {
        setStatus(`删除失败：${error.message}`, "err");
    }
}

/** 干系人筛选胶囊：必须等详情 HTML 插进去之后再绑，否则拿到的是空集合 */
function bindStakeholderChips() {
    document.querySelectorAll("[data-stakeholder-filter]").forEach((btn) => {
        btn.onclick = () => {
            PROJECT_STATE.stakeholderFilter = btn.dataset.stakeholderFilter || "";
            renderDetailPanel(false);
        };
    });
}

/** 提炼关键里程碑：一次模型调用，整段覆盖写回 _project.md */
async function refineMilestones(id) {
    const button = el("milestoneBtn");
    if (button) {
        button.disabled = true;
        button.textContent = "提炼中…";
    }
    setStatus("正在提炼里程碑（单次模型调用，约 10~20 秒）…");
    try {
        const res = await api("/api/projects/milestones", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id }),
        });
        if (res.error) {
            setStatus(`提炼失败：${res.error}`, "err");
            return;
        }
        const count = (res.milestones || []).length;
        const dropped = res.dropped || 0;
        setStatus(`提炼完成：${count} 条里程碑`
            + `（源 ${res.source_count} 条记忆${dropped ? `，丢弃 ${dropped} 条证据无效` : ""}）`,
            count ? "ok" : "warn");
        await loadProjectDetail(id);
        // 按钮在面板头部，loadProjectDetail 只刷新正文 —— 重渲染整个面板才能
        // 把按钮文字从「提炼中…」恢复、并按新的 updated_at 更新「有新增」小圆点
        renderDetailPanel(false);
    } catch (error) {
        setStatus(`提炼失败：${error.message}`, "err");
    } finally {
        const fresh = el("milestoneBtn");
        if (fresh) {
            fresh.disabled = false;
            if (fresh.textContent.includes("提炼中")) fresh.textContent = "提炼里程碑";
        }
    }
}

/** 按客户名回填存量记忆的干系人（纯字面匹配，不调模型） */
async function backfillStakeholders(id) {
    setStatus("按客户名回填干系人…");
    try {
        const res = await api("/api/projects/stakeholder-backfill", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id }),
        });
        if (res.error) {
            setStatus(`回填失败：${res.error}`, "err");
            return;
        }
        setStatus(`回填完成：扫描 ${res.scanned} 条，命中客户 ${res.hit} 条，`
            + `改动 ${res.changed} 条`, "ok");
        await loadProjectDetail(id);
    } catch (error) {
        setStatus(`回填失败：${error.message}`, "err");
    }
}

function projectDetailHtml(project) {
    const customers = (project.customers || [])
        .map((c) => `<span class="proj-tag cust">${esc(c)}</span>`).join("")
        || '<span class="hint">无客户（产品级）</span>';
    const products = (project.products || [])
        .map((p) => `<span class="proj-tag prod">${esc(p)}</span>`).join("")
        || '<span class="hint">—</span>';

    const members = (project.members || [])
        .map((m) => `<span class="proj-member">${esc(m.user)}<i>${esc(m.level)}</i></span>`).join("")
        || '<span class="hint">未配成员</span>';
    const period = project.ended_at
        ? `${esc(project.started_at)} ~ ${esc(project.ended_at)}`
        : `${esc(project.started_at)} ~ 进行中`;
    const acl = project.acl || {};
    const aclLine = acl.error
        ? `<span class="badge err">${esc(acl.error)}</span>`
        : `${acl.tight ? '<span class="badge ok">restricted</span>' : '<span class="badge err">未收紧</span>'}
           ${(acl.effective || []).map((e) => `<span class="proj-member">${esc(String(e.principal || "").replace("user:", ""))}<i>${esc(e.level)}</i></span>`).join("")}`;

    const memories = project.memories || [];
    // 干系人筛选：通用 = 文件头 tenant 为空；其余按客户名（多值用「、」连接，拆开都算）
    const GENERIC = "__generic__";
    const filter = PROJECT_STATE.stakeholderFilter;
    const names = new Set();
    memories.forEach((item) => {
        (item.stakeholder || "").split("、").forEach((name) => {
            if (name) names.add(name);
        });
    });
    const hasGeneric = memories.some((item) => !item.stakeholder);
    const matched = memories.filter((item) => {
        if (!filter) return true;
        const list = (item.stakeholder || "").split("、").filter(Boolean);
        if (filter === GENERIC) return list.length === 0;
        return list.includes(filter);
    });
    const chips = [["", `全部 ${memories.length}`]]
        .concat(hasGeneric ? [[GENERIC, "通用"]] : [])
        .concat([...names].sort().map((name) => [name, name]))
        .map(([key, label]) => `<button class="proj-filter${filter === key ? " is-active" : ""}"
            data-stakeholder-filter="${esc(key)}">${esc(label)}</button>`).join("");
    // 关键里程碑：由「提炼里程碑」按钮生成，整段覆盖写回 _project.md
    const milestones = project.milestones || [];
    const milestoneAt = project.milestones_updated_at || "";
    const freshCount = memories.filter((item) => (item.collected_at || "") > milestoneAt).length;
    const milestoneItems = milestones.map((item) => {
        const files = item.evidence_files || [];
        return `<li class="milestone-item">
            <div class="milestone-head">
                <span class="milestone-date">${esc(item.date)}</span>
                <span class="milestone-title">${esc(item.title)}</span>
            </div>
            ${item.summary ? `<div class="milestone-summary">${esc(item.summary)}</div>` : ""}
            ${files.length ? `<details class="milestone-ev">
                <summary>证据 ${files.length} 条</summary>
                <ul>${files.map((f) => `<li class="mono">${esc(f)}</li>`).join("")}</ul>
            </details>` : ""}
        </li>`;
    }).join("");
    const milestoneHtml = `<div class="proj-section">
        <div class="proj-label">关键里程碑${milestoneAt
            ? ` <span class="hint">${esc(fmtTime(milestoneAt))} 提炼${project.milestones_source_count
                ? `（源 ${project.milestones_source_count} 条记忆）` : ""}</span>` : ""}</div>
        ${milestones.length ? `<ol class="milestone-list">${milestoneItems}</ol>`
            : '<div class="empty">还没有提炼里程碑。点右上角「提炼里程碑」，用项目记忆生成时间线。</div>'}
    </div>`;

    const pageSize = project.memory_limit || MEMORY_PAGE_SIZE;
    const memoryTotal = Number(project.memory_total);
    const totalSafe = Number.isFinite(memoryTotal) ? memoryTotal : matched.length;
    const page = Math.floor((Number(project.memory_offset) || 0) / pageSize) + 1;
    const pages = Math.max(1, Math.ceil(totalSafe / pageSize));
    const pager = totalSafe > pageSize ? `<div class="mem-pager">
        <span class="hint">共 ${totalSafe} 条 · 第 ${page} / ${pages} 页</span>
        <span class="grow"></span>
        <button class="btn btn-sm" data-mem-page="-1"${page <= 1 ? " disabled" : ""}>上一页</button>
        <button class="btn btn-sm" data-mem-page="1"${page >= pages ? " disabled" : ""}>下一页</button>
    </div>` : (totalSafe ? `<div class="mem-pager"><span class="hint">共 ${totalSafe} 条</span></div>` : "");
    const memoryRows = matched.map((item) => `<tr class="pmem-row"
        data-mem-uri="${esc(item.uri)}" title="点击展开详情">
        <td class="mem-title"><span class="mem-caret">▸</span>${esc(item.title)}${item.title_en ? `<div class="mem-title-en">${esc(item.title_en)}</div>` : ""}</td>
        <td>${esc((item.stakeholder || "").trim() || "通用")}</td>
        <td>${esc(item.owner || "—")}</td>
        <td>${esc(fmtTime(item.collected_at))}</td>
    </tr>`).join("");

    return `
        <div class="proj-fields">
            <div class="proj-field proj-goal">
                <div class="proj-label">项目范围（同时是语义检索查询串与大模型判定依据）</div>
                <div class="proj-value">${esc(project.goal || "（未填）")}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">客户标签</div>
                <div class="proj-value">${customers}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">产品标签</div>
                <div class="proj-value">${products}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">周期</div>
                <div class="proj-value">${period}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">成员（管理员 ${esc(project.admin || "—")}）</div>
                <div class="proj-value">${members}</div>
            </div>
            <div class="proj-field proj-goal">
                <div class="proj-label">目录权限（服务端实时 ACL）</div>
                <div class="proj-value">${aclLine}</div>
            </div>
        </div>
        ${milestoneHtml}
        <div class="proj-section">
            <div class="proj-label">关联记忆（共 ${totalSafe} 条${totalSafe > memories.length
                ? `，本页 ${memories.length}` : ""}）</div>
            ${memories.length ? `<div class="proj-filters">${chips}</div>
            <table class="mem-table">
                <colgroup>
                    <col><col class="col-stakeholder">
                    <col class="col-owner"><col class="col-time">
                </colgroup>
                <thead><tr><th>标题</th><th>干系人</th><th>来源</th><th>归集时间</th></tr></thead>
                <tbody>${memoryRows}</tbody></table>${pager}`
                : '<div class="empty">还没有归集记忆。点上方「判定全部项目」把候选记忆归入本项目。</div>'}
            ${matched.length > 100 ? '<div class="hint">只显示前 100 条</div>' : ""}
        </div>
        <div class="proj-section">
            <div class="proj-label">目录</div>
            <div class="proj-value mono">${esc(project.uri || "")}</div>
        </div>`;
}

PAGES.projects = renderProjectsPage;
