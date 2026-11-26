/* 项目卡片页（v2 模型）
 *
 * 项目是主角，客户和产品只是标签。
 * 一个项目 = 一次有始有终的交付（同一目标 + 同一批人 + 时间连续）。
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
let PROJECT_STATE = {
    projects: [], inbox: {}, jev: null, users: null, tenants: null,
    editing: null, filter: "all", open: null, scrollToDetail: false,
    detail: null,
    // 表单内的暂存态：成员 user->level、管理员、客户标签（多选）
    formMembers: null, formAdmin: "", formCustomers: [],
};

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
        // 判定服务状态单独拉，失败不影响项目列表
        try {
            PROJECT_STATE.jev = await api("/api/jev/health");
        } catch (error) {
            PROJECT_STATE.jev = { ok: false, message: error.message };
        }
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
        ${jevStatusBar()}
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
        <div id="projectFormHost"></div>
        <div class="panel" id="whitelistPanel">
            <div class="panel-head">
                <span class="panel-title">租户名单</span>
                <span class="hint">客户已降级为标签，但标签候选仍取自这份名单</span>
            </div>
            <div id="whitelistHost"></div>
        </div>`;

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

    const wlHost = el("whitelistHost");
    if (wlHost && !wlHost.innerHTML.trim()) {
        if (typeof renderWhitelistPanel === "function") renderWhitelistPanel("whitelistHost");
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
        <div class="tile-goal">${esc(project.goal || "（未填目标）")}</div>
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
            ? (info.force_review ? "· 结果一律待复核" : "")
            : `on ${esc(info.device || "cpu")}`;
        return `<div class="jev-bar ok">
            <span class="jev-dot"></span>
            ${label}可用 · ${esc(info.model || "")} ${where}
            <span class="hint">自动 ≥${info.auto_threshold}，复核 ≥${info.review_threshold}</span>
        </div>`;
    }
    return `<div class="jev-bar err">
        <span class="jev-dot"></span>
        ${label}不可用：${esc(info.message || "未连接")}
        <span class="hint">服务地址 ${esc(info.base_url || "")}；项目仍可手工维护，判定按钮会报错</span>
    </div>`;
}

/** 判定结果面板：建议归入 / 判给别的项目 / 标签落点 / 不归属 */
function judgeResultHtml(report) {
    const pull = report.to_pull || [];
    const others = report.others || [];
    const labelled = report.labelled || [];
    const stages = report.by_stage || {};
    const stageText = [["l1", "L1 关键词定案"], ["l2", "L2 语义判定"],
                       ["label", "标签落点"], ["none", "不归属"]]
        .filter(([key]) => stages[key])
        .map(([key, label]) => `${label} ${stages[key]}`).join(" · ");

    const rows = pull.map((item) => `<tr>
        <td class="mem-title">${esc(item.title)}</td>
        <td>${esc(item.owner || "—")}</td>
        <td><span class="badge">${esc(item.stage.toUpperCase())}</span></td>
        <td><span class="conf ${item.decision}">${item.probability.toFixed(2)}</span></td>
        <td><span class="badge ${item.decision === "auto" ? "ok" : "warn"}">${item.decision === "auto" ? "确定" : "待复核"}</span></td>
    </tr>`).join("");
    const otherRows = others.map((item) => `<tr>
        <td class="mem-title">${esc(item.title)}</td>
        <td colspan="3"><span class="hint">判给 ${esc(item.project_id)}（${item.probability.toFixed(2)}）</span></td>
    </tr>`).join("");
    const labelRows = labelled.map((item) => `<tr>
        <td class="mem-title">${esc(item.title)}</td>
        <td>${esc((item.customers || []).join("、") || (item.products || []).join("、") || "—")}</td>
        <td class="mono">${esc(item.landing_kind === "inbox" ? "收件箱" : "产品空间")}</td>
        <td class="mono hint">${esc(item.landing_uri || "")}</td>
    </tr>`).join("");

    return `<div class="judge-panel">
        <div class="judge-head">
            <span class="panel-title">语义判定结果</span>
            <span class="badge">判定 ${report.judged} 条</span>
            <span class="badge ${pull.length ? "ok" : ""}">建议归入 ${pull.length}</span>
            ${labelled.length ? `<span class="badge warn">标签落点 ${labelled.length}</span>` : ""}
            <span class="badge">不归属 ${report.rejected}</span>
            <span class="hint">${report.elapsed_ms}ms · 模型调用 ${report.jev_calls ?? "—"} 次${report.wrote ? ` · 已写入 ${report.wrote} 条` : ""}</span>
        </div>
        ${stageText ? `<div class="hint" style="margin-bottom:8px">命中阶段：${esc(stageText)}</div>` : ""}
        ${report.message ? `<div class="notice">${esc(report.message)}</div>` : ""}
        ${pull.length ? `<table class="mem-table">
            <thead><tr><th>标题</th><th>来源</th><th>阶段</th><th>置信度</th><th>判定</th></tr></thead>
            <tbody>${rows}</tbody></table>
            ${report.wrote ? "" : `<div class="judge-actions">
                <button class="btn btn-sm btn-primary" data-apply-judge="${esc(report.project_id)}">
                    全部归入本项目（${pull.length} 条）
                </button>
                <span class="hint">归入后会写进项目目录，权限沿用项目 ACL</span>
            </div>`}`
            : '<div class="empty">没有判给本项目的记忆。可以先把项目目标写具体些，判定会更准。</div>'}
        ${labelled.length ? `<div class="judge-section">
            <div class="proj-label">判不出项目、但能定位客户/产品（落收件箱或产品空间，等人工归类）</div>
            <table class="mem-table">
                <thead><tr><th>标题</th><th>标签</th><th>落点</th><th>路径</th></tr></thead>
                <tbody>${labelRows}</tbody></table>
        </div>` : ""}
        ${others.length ? `<div class="judge-section">
            <div class="proj-label">判给其他项目（不处理）</div>
            <table class="mem-table"><tbody>${otherRows}</tbody></table>
        </div>` : ""}
    </div>`;
}
function selectProject(id) {
    // 注意：这里**不取消**正在跑的判定 —— 只是切面板看看。
    // 判定在后台继续，回到这个项目还能看到结果/进度。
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
        <div id="judgeResultHost"></div>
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
        <td class="mem-title">${esc(item.title)}${item.title_en ? `<div class="mem-title-en">${esc(item.title_en)}</div>` : ""}</td>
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
 * 重新判定：让 Jev 扫一遍候选记忆，看哪些判给本项目。
 * 只判定不写入 —— 先给人看结论，点「全部归入」才真写。
 */
/** 两轮判定结果合并：计数相加、列表拼接、阶段计数累加 */
function mergeJudgeReports(base, next) {
    if (!base) return next;
    const stages = { ...base.by_stage };
    Object.entries(next.by_stage || {}).forEach(([k, v]) => {
        stages[k] = (stages[k] || 0) + v;
    });
    return {
        ...next,
        judged: (base.judged || 0) + (next.judged || 0),
        rejected: (base.rejected || 0) + (next.rejected || 0),
        errors: (base.errors || 0) + (next.errors || 0),
        wrote: (base.wrote || 0) + (next.wrote || 0),
        jev_calls: (base.jev_calls || 0) + (next.jev_calls || 0),
        elapsed_ms: (base.elapsed_ms || 0) + (next.elapsed_ms || 0),
        to_pull: [...(base.to_pull || []), ...(next.to_pull || [])],
        others: [...(base.others || []), ...(next.others || [])],
        labelled: [...(base.labelled || []), ...(next.labelled || [])],
        by_stage: stages,
        pending: next.pending || 0,
        offset: next.offset || 0,
        filtered: next.filtered || 0,
        judged_uris: [...(base.judged_uris || []), ...(next.judged_uris || [])],
    };
}

// 同一时刻只允许一个判定在跑。点第二个项目的判定时，先把上一个掐掉 ——
// 两个续判循环并发会各自开 8 路模型调用，叠加后被端点限流，
// 单请求被拖到几十秒，最后撞上网关超时（浏览器只看到 HTML 错误页）。
let JUDGE_RUN = null;

function cancelJudge(reason) {
    if (!JUDGE_RUN) return false;
    try { JUDGE_RUN.controller.abort(); } catch (error) { /* 已经结束 */ }
    JUDGE_RUN = null;
    if (reason) setStatus(reason);
    return true;
}

async function judgeProject(id, apply) {
    const cancelled = cancelJudge("已停止上一个项目的判定，改为判定当前项目…");
    const token = {};
    const controller = new AbortController();
    JUDGE_RUN = { id, token, controller };
    const running = () => JUDGE_RUN && JUDGE_RUN.token === token;

    // host 每轮重新取：用户可能切到别的项目又切回来，缓存的节点早就被换掉了。
    // 只有当前打开的是这个项目时才往里写，避免把结果显示到别人家的面板上。
    const paint = (html) => {
        if (PROJECT_STATE.open !== id) return;
        const node = el("judgeResultHost");
        if (node) node.innerHTML = html;
    };
    paint(`<div class="empty">${cancelled ? "已切换项目 · " : ""}`
        + `语义检索挑候选 + 大模型判定中…</div>`);
    setStatus(apply ? "归入中…" : `判定中…（${id}）`);
    try {
        // 单轮有时间预算，没判完（pending>0）就续判，直到判完。
        // 续判要把「已经判过的 URI」回传：不传的话每轮都会重新挑同一批 top-N 再判一遍
        // （实测两轮重叠 9/10 条，pending 永远不降，等于原地打转）。
        // 用 URI 而不是下标，是因为检索排序在轮次之间会漂移，按下标会重复判又漏判。
        let report = null;
        let offset = 0;
        const judgedUris = new Set();
        for (let round = 0; round < 40; round += 1) {
            if (!running()) return;
            const part = await api("/api/projects/judge", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    id, apply: Boolean(apply), offset,
                    skip: apply ? [] : [...judgedUris],
                }),
                signal: controller.signal,
            });
            if (!running()) return;
            report = mergeJudgeReports(report, part);
            (part.judged_uris || []).forEach((uri) => judgedUris.add(uri));
            offset = Number(part.offset || offset + Number(part.judged || 0));
            if (!part.pending) break;
            paint(`<div class="empty">${esc(id)} · 已判 ${report.judged} 条，`
                + `还剩 ${part.pending} 条，继续中…（第 ${round + 2} 轮）</div>`);
            setStatus(`${id}：已判 ${report.judged} 条，还剩 ${part.pending} 条…`);
        }
        if (!running()) return;
        paint(judgeResultHtml(report));
        const btn = document.querySelector(`[data-apply-judge="${id}"]`);
        if (btn) btn.onclick = () => judgeProject(id, true);
        if (apply) {
            setStatus(`已归入 ${report.wrote} 条记忆`, "ok");
            PROJECT_STATE.detail = null;
            await loadProjects();
            loadProjectDetail(id);
        } else {
            setStatus(`判定 ${report.judged} 条，建议归入 ${report.to_pull.length} 条`, "ok");
        }
    } catch (error) {
        if (error && error.name === "AbortError") return;
        if (!running()) return;
        paint(`<div class="notice err">判定失败：${esc(error.message)}</div>`);
        setStatus(`判定失败：${error.message}`, "err");
    } finally {
        if (running()) JUDGE_RUN = null;
    }
}

PAGES.projects = renderProjectsPage;
