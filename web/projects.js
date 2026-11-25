/* 项目卡片页（v2 模型）
 *
 * 项目是主角，客户和产品只是标签。
 * 一个项目 = 一次有始有终的交付（同一目标 + 同一批人 + 时间连续）。
 *
 * 数据全部走服务端：/api/projects、/api/projects/detail、/api/projects/delete。
 * 页面不缓存状态 —— 界面上看到的必须是 viking://resources/projects/ 里真实存在的。
 */
const PROJ_STATUS_META = {
    active: { text: "进行中", cls: "ok" },
    done: { text: "已结项", cls: "" },
    archived: { text: "已归档", cls: "" },
};

// open = 当前展开详情的项目 ID；filter = 状态筛选（all/active/done/archived）
let PROJECT_STATE = { projects: [], inbox: {}, editing: null, filter: "all", open: null, scrollToDetail: false };

async function renderProjectsPage() {
    renderPage("projects", '<div id="projectsRoot"><div class="empty">加载中…</div></div>');
    await loadProjects();
}

async function loadProjects() {
    try {
        const data = await api("/api/projects");
        PROJECT_STATE.projects = data.projects || [];
        PROJECT_STATE.inbox = (data.inbox || {}).by_customer || {};
        PROJECT_STATE.inboxOldest = (data.inbox || {}).oldest_days || 0;
        paintProjects();
    } catch (error) {
        el("projectsRoot").innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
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

    el("projectsRoot").innerHTML = `
        ${total ? inboxBanner(inbox, total) : ""}
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">项目</span>
                <span class="badge">${PROJECT_STATE.projects.length}</span>
                <span class="grow"></span>
                <button class="btn btn-sm" id="reloadProjects">刷新</button>
                <button class="btn btn-sm btn-primary" id="newProject">新建项目</button>
            </div>
            <div class="panel-note">
                项目 = 一次有始有终的交付。一个项目一套成员；客户和产品只是标签，
                不再决定记忆放在哪。
            </div>
            <div class="proj-filters">${filters}</div>
        </div>
        <div class="proj-tiles" id="projectTiles">${tiles}</div>
        <div id="projDetailPanel" class="proj-detail-panel" hidden></div>
        <div id="projectFormHost"></div>`;

    el("newProject").onclick = () => openProjectForm(null);
    el("reloadProjects").onclick = () => loadProjects();
    const buildBtn = el("buildFromInbox");
    if (buildBtn) buildBtn.onclick = () => openProjectForm(null);

    document.querySelectorAll(".proj-filter").forEach((btn) => {
        btn.onclick = () => { PROJECT_STATE.filter = btn.dataset.filter; paintProjects(); };
    });
    document.querySelectorAll(".proj-tile").forEach((tile) => {
        const id = tile.dataset.project;
        tile.onclick = () => selectProject(id);
        tile.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                selectProject(id);
            }
        };
    });
    // 只有点了卡片才滚到详情；筛选/刷新时保持当前位置
    renderDetailPanel(PROJECT_STATE.scrollToDetail);
    PROJECT_STATE.scrollToDetail = false;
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
        <div class="tile-goal">${esc(project.goal || "（未填目标）")}</div>
        <div class="tile-tags">${tags || '<span class="hint">无标签</span>'}</div>
        <div class="tile-foot">
            <span>${project.memory_count} 条记忆</span>
            <span>${period}</span>
        </div>
    </article>`;
}

/** 点卡片展开/收起详情；再点同一张收起 */
function selectProject(id) {
    PROJECT_STATE.open = PROJECT_STATE.open === id ? null : id;
    PROJECT_STATE.scrollToDetail = Boolean(PROJECT_STATE.open);
    PROJECT_STATE.detail = null;
    paintProjects();
    if (PROJECT_STATE.open) loadProjectDetail(PROJECT_STATE.open);
}

/** 详情要单独拉一次：列表接口不带记忆列表和 ACL 快照，那是逐目录读的 */
async function loadProjectDetail(id) {
    const host = el("projDetailBody");
    if (host) host.innerHTML = '<div class="empty">加载中…</div>';
    try {
        const data = await api(`/api/projects/detail?id=${encodeURIComponent(id)}`);
        if (PROJECT_STATE.open !== id) return;          // 加载期间用户已切走
        PROJECT_STATE.detail = data;
        const body = el("projDetailBody");
        if (body) body.innerHTML = projectDetailHtml(data);
    } catch (error) {
        const body = el("projDetailBody");
        if (body) body.innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

/** 详情面板：放在卡片网格下方，占满整行，不打断网格排布 */
function renderDetailPanel(scroll) {
    const panel = el("projDetailPanel");
    if (!panel) return;
    const id = PROJECT_STATE.open;
    const project = id ? PROJECT_STATE.projects.find((p) => p.project_id === id) : null;
    if (!project) {
        PROJECT_STATE.open = null;
        panel.hidden = true;
        panel.innerHTML = "";
        return;
    }
    const meta = PROJ_STATUS_META[project.status] || PROJ_STATUS_META.active;
    panel.hidden = false;
    panel.innerHTML = `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">${esc(project.name)}</span>
            <span class="badge ${meta.cls}">${meta.text}</span>
            <span class="tile-id">${esc(project.project_id)}</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="closeProjDetail">收起</button>
            <button class="btn btn-sm" id="judgeProjBtn">重新判定</button>
            <button class="btn btn-sm" id="finishProjBtn">${project.status === "done" ? "重新打开" : "结项"}</button>
            <button class="btn btn-sm" id="deleteProjBtn">删除</button>
            <button class="btn btn-sm btn-primary" id="editProjBtn">编辑</button>
        </div>
        <div class="proj-detail-body" id="projDetailBody"></div>
    </div>`;
    el("closeProjDetail").onclick = () => selectProject(id);
    el("judgeProjBtn").onclick = () => judgeProject(id);
    el("editProjBtn").onclick = () => openProjectForm(id);
    el("finishProjBtn").onclick = () => toggleProjectStatus(id);
    el("deleteProjBtn").onclick = () => deleteProject(id);
    // 详情是异步的：先填已有字段（无记忆/ACL），拉回来再补
    const body = el("projDetailBody");
    if (body && PROJECT_STATE.detail && PROJECT_STATE.detail.project_id === id) {
        body.innerHTML = projectDetailHtml(PROJECT_STATE.detail);
    }
    if (scroll) panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
    const memoryRows = memories.slice(0, 100).map((item) => `<tr>
        <td class="mem-title">${esc(item.title)}</td>
        <td>${esc(item.owner || "—")}</td>
        <td>${esc(fmtTime(item.collected_at))}</td>
    </tr>`).join("");

    return `
        <div class="proj-fields">
            <div class="proj-field proj-goal">
                <div class="proj-label">目标（同时是 Jev 判定依据）</div>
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
        <div class="proj-section">
            <div class="proj-label">关联记忆（${memories.length}）</div>
            ${memories.length ? `<table class="mem-table">
                <thead><tr><th>标题</th><th>来源</th><th>归集时间</th></tr></thead>
                <tbody>${memoryRows}</tbody></table>`
                : '<div class="empty">还没有归集记忆。Jev 判定接入后会自动归入；在此之前可用规则引擎按关键词归集。</div>'}
            ${memories.length > 100 ? '<div class="hint">只显示前 100 条</div>' : ""}
        </div>
        <div class="proj-section">
            <div class="proj-label">目录</div>
            <div class="proj-value mono">${esc(project.uri || "")}</div>
        </div>`;
}

/**
 * 重新判定：让 Jev 重跑这个项目的归属。
 * Jev 部署完成前不假装有功能 —— 直接说明原因，不给「点了没反应」的体验。
 */
async function judgeProject(id) {
    setStatus("Jev 尚未接入，项目判定暂不可用；当前只能按关键词规则归集。", "warn");
}

/* ---------- 新建 / 编辑表单 ---------- */

function openProjectForm(id) {
    PROJECT_STATE.editing = id;
    const source = id ? (PROJECT_STATE.projects.find((p) => p.project_id === id) || {}) : {};
    const customers = (source.customers || []).join(", ");
    const products = (source.products || []).join(", ");
    const members = (source.members || []).map((m) => `${m.user}:${m.level}`).join(", ");

    el("projectFormHost").innerHTML = `<div class="panel proj-form">
        <div class="panel-head">
            <span class="panel-title">${id ? "编辑项目" : "新建项目"}</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="cancelProject">取消</button>
        </div>
        <div class="panel-note">
            项目 ID 建后不可改（ACL 挂在目录上，改名不能重配）。目标字段同时是 Jev 的判定依据。
        </div>
        <div class="proj-form-grid">
            <label>项目 ID<input id="pId" value="${esc(source.project_id || "")}" placeholder="anta-peilian-01" ${id ? "readonly" : ""}></label>
            <label>项目名称<input id="pName" value="${esc(source.name || "")}" placeholder="安踏AI陪练一期上线"></label>
            <label>开始时间<input id="pStart" value="${esc(source.started_at || "")}" placeholder="2026-11-01"></label>
            <label>管理员<input id="pAdmin" value="${esc(source.admin || "")}" placeholder="alice"></label>
            <label class="proj-wide">目标（要交付什么 + 给谁用 + 涉及哪些模块）
                <input id="pGoal" value="${esc(source.goal || "")}" placeholder="12月前完成陪练功能上线，覆盖销售话术训练场景"></label>
            <label>客户标签（逗号分隔，≤3）<input id="pCustomers" value="${esc(customers)}" placeholder="安踏, 福耀"></label>
            <label>产品标签（逗号分隔，≤2）<input id="pProducts" value="${esc(products)}" placeholder="AI陪练"></label>
            <label class="proj-wide">成员（user:级别，逗号分隔）<input id="pMembers" value="${esc(members)}" placeholder="alice:write, bob:read"></label>
        </div>
        <div class="proj-form-actions">
            <button class="btn btn-primary" id="saveProject">保存</button>
            <span class="hint" id="projFormHint">保存后即可看到卡片；判定在 Jev 接入后自动执行。</span>
        </div>
    </div>`;
    el("projectFormHost").scrollIntoView({ behavior: "smooth", block: "nearest" });
    el("saveProject").onclick = saveProjectForm;
    el("cancelProject").onclick = () => { el("projectFormHost").innerHTML = ""; };
}

function projSplitWords(value) {
    return String(value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
}

async function saveProjectForm() {
    const id = el("pId").value.trim();
    const name = el("pName").value.trim();
    // 与后端 projects.PROJECT_ID_RE 保持一致：首尾必须是字母或数字
    if (!/^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])$/.test(id)) {
        el("projFormHint").textContent = "项目 ID 需 2-40 位小写字母/数字/连字符，且首尾不能是连字符";
        return;
    }
    if (!name) {
        el("projFormHint").textContent = "项目名称不能为空";
        return;
    }
    const members = projSplitWords(el("pMembers").value).map((pair) => {
        const [user, level] = pair.split(":").map((s) => s.trim());
        return { user, level: (level || "read").toLowerCase() };
    }).filter((m) => m.user);

    const edited = PROJECT_STATE.editing;
    const previous = edited ? PROJECT_STATE.projects.find((p) => p.project_id === edited) : null;
    const record = {
        project_id: id,
        name,
        // 编辑时保留原状态和结束时间：改名称不该把已结项的项目悄悄改回进行中
        status: previous ? previous.status : "active",
        goal: el("pGoal").value.trim(),
        started_at: el("pStart").value.trim(),
        ended_at: previous ? (previous.ended_at || "") : "",
        customers: projSplitWords(el("pCustomers").value).slice(0, 3),
        products: projSplitWords(el("pProducts").value).slice(0, 2),
        members,
        admin: el("pAdmin").value.trim(),
    };

    el("projFormHint").textContent = "保存中…";
    el("saveProject").disabled = true;
    try {
        const data = await api("/api/projects", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(record),
        });
        el("projectFormHost").innerHTML = "";
        const aclNote = data.acl_changed ? "，目录权限已更新" : "";
        setStatus(`项目「${name}」已保存${aclNote}`, "ok");
        PROJECT_STATE.detail = null;
        await loadProjects();
        if (data.created) {
            PROJECT_STATE.open = id;
            paintProjects();
            loadProjectDetail(id);
        } else if (PROJECT_STATE.open === id) {
            loadProjectDetail(id);
        }
    } catch (error) {
        el("saveProject").disabled = false;
        el("projFormHint").textContent = `保存失败：${error.message}`;
        setStatus(`保存失败：${error.message}`, "err");
    }
}

PAGES.projects = renderProjectsPage;