/* 项目记忆页 · 项目卡片正文渲染
 *
 * 从 projects.js 拆出来：那边已经 700 行到顶了（单文件硬约束）。
 * 这里只有一件事：把项目对象渲染成卡片 HTML（字段、权限、里程碑、记忆表）。
 */

/** 干系人胶囊：有统计结果就用全局条数，否则退回「当前页」估算 */
function stakeholderChipsHtml(memoriesArg, allArg) {
    const detail = PROJECT_STATE.detail || {};
    const memories = memoriesArg || detail.memories || [];
    const stats = PROJECT_STATE.stakeholderStats;
    const filter = PROJECT_STATE.stakeholderFilter;
    // 只有「异步统计回来后局部重绘」这条路才用全局统计；
    // 带 memories 参数渲染时一律按这次传入的项目算，避免拿到别的项目的旧数据
    // 统计属于「当前打开的项目」：只在渲染的就是当前详情那份数据时才用，
    // 避免另一个项目的旧统计串进来
    const useStats = Boolean(stats) && (memoriesArg === undefined
        || (PROJECT_STATE.detail && PROJECT_STATE.detail.memories === memoriesArg));
    const entries = [];
    if (useStats) {
        entries.push(["", `全部 ${stats.total}`]);
        // 「通用」= 归集时没识别出客户（文件头 tenant 为空），不是一种客户
        if (stats.generic) entries.push(["__generic__", `未识别客户 ${stats.generic}`]);
        (stats.stakeholders || []).forEach((row) => {
            entries.push([row.name, `${row.name} ${row.count}`]);
        });
    } else {
        const names = new Set();
        memories.forEach((item) => {
            (item.stakeholder || "").split("、").forEach((name) => {
                if (name) names.add(name);
            });
        });
        const all = Number.isFinite(Number(allArg)) ? Number(allArg) : memories.length;
        entries.push(["", `全部 ${all}`]);
        if (memories.some((item) => !item.stakeholder)) entries.push(["__generic__", "通用"]);
        [...names].sort().forEach((name) => entries.push([name, name]));
    }
    const buttons = entries.map(([key, label]) =>
        `<button class="proj-filter${filter === key ? " is-active" : ""}"
            data-stakeholder-filter="${esc(key)}">${esc(label)}</button>`).join("");
    // 提示必须在这里生成：统计异步返回后是**整块重绘** chips 容器，
    // 拼在外面的提示会被冲掉（实测过）。
    return buttons + stakeholderFilterHint();
}

/** 为什么没有可筛的客户：项目没配客户 / 配了但历史归集没记干系人 */
function stakeholderFilterHint() {
    const detail = PROJECT_STATE.detail || {};
    const customers = (detail.customers || []).length;
    const stats = PROJECT_STATE.stakeholderStats;
    const allGeneric = stats && stats.total && Number(stats.generic) === Number(stats.total);
    if (!customers) {
        return '<span class="hint">本项目还没配「客户标签」，只能筛「未识别客户」；'
            + '到右侧补上客户后再判定，就会按客户归类</span>';
    }
    if (allGeneric) {
        return `<span class="hint">这些记忆是早期归集的，文件头没记干系人；`
            + `点下方「回填干系人」按客户名补一遍，之后就能按 ${esc(customers)} 个客户筛了</span>`;
    }
    return "";
}

/** 关联记忆那一块（筛选胶囊 + 表格 + 分页）：单独抽出来，筛选时只换这一块 */
function memorySectionHtml(project) {
    const memories = project.memories || [];
    // 干系人筛选：通用 = 文件头 tenant 为空；其余按客户名（多值用「、」连接，拆开都算）
    const GENERIC = "__generic__";
    const filter = PROJECT_STATE.stakeholderFilter;
    // 服务端按干系人筛过就直接用（跨页生效）；旧路径才在本地兜底
    const matched = filter && !project.memory_stakeholder
        ? memories.filter((item) => {
            const list = (item.stakeholder || "").split("、").filter(Boolean);
            return filter === GENERIC ? list.length === 0 : list.includes(filter);
        })
        : memories;

    const pageSize = project.memory_limit || MEMORY_PAGE_SIZE;
    const memoryTotal = Number(project.memory_total);
    const totalSafe = Number.isFinite(memoryTotal) ? memoryTotal : matched.length;
    const page = Math.floor((Number(project.memory_offset) || 0) / pageSize) + 1;
    const pages = Math.max(1, Math.ceil(totalSafe / pageSize));
    const sizeOptions = [5, 10, 20]
        .map((size) => `<option value="${size}"${pageSize === size ? " selected" : ""}>${size}</option>`)
        .join("");
    const pager = totalSafe ? `<div class="mem-pager">
        <span class="hint">共 ${totalSafe} 条${pages > 1 ? ` · 第 ${page} / ${pages} 页` : ""}</span>
        <label class="mem-size">每页 <select id="memSize" class="mem-size-select">${sizeOptions}</select> 条</label>
        <span class="grow"></span>
        <button class="btn btn-sm" data-mem-page="-1"${page <= 1 ? " disabled" : ""}>上一页</button>
        <button class="btn btn-sm" data-mem-page="1"${page >= pages ? " disabled" : ""}>下一页</button>
    </div>` : "";
    const memoryRows = matched.map((item) => `<tr class="pmem-row"
        data-mem-uri="${esc(item.uri)}" title="点击展开详情">
        <td class="mem-title"><span class="mem-caret">▸</span>${esc(item.title)}${item.title_en ? `<div class="mem-title-en">${esc(item.title_en)}</div>` : ""}</td>
        <td>${esc((item.stakeholder || "").trim() || "通用")}</td>
        <td>${esc(item.owner || "—")}</td>
        <td>${esc(fmtTime(item.collected_at))}</td>
    </tr>`).join("");

    return `
        <div class="proj-section" id="projMemSection">
            <div class="proj-label">关联记忆（共 ${totalSafe} 条${totalSafe > memories.length
                ? `，本页 ${memories.length}` : ""}）</div>
            ${memories.length ? `<div class="proj-filters" id="stakeholderChips">${stakeholderChipsHtml(memories, project.memory_all)}</div>
            <table class="mem-table">
                <colgroup>
                    <col><col class="col-stakeholder">
                    <col class="col-owner"><col class="col-time">
                </colgroup>
                <thead><tr><th>标题</th><th>干系人</th><th>来源</th><th>归集时间</th></tr></thead>
                <tbody>${memoryRows}</tbody></table>${pager}`
                : '<div class="empty">还没有归集记忆。点上方「判定全部项目」把候选记忆归入本项目。</div>'}
            ${matched.length > 100 ? '<div class="hint">只显示前 100 条</div>' : ""}
        </div>`;
}

function projectDetailHtml(project) {
    const customers = (project.customers || [])
        .map((c) => `<span class="proj-tag cust">${esc(c)}</span>`).join("");
    const products = (project.products || [])
        .map((p) => `<span class="proj-tag prod">${esc(p)}</span>`).join("");
    const members = (project.members || [])
        .map((m) => `<span class="proj-member">${esc(m.user)}<i>${esc(m.level)}</i></span>`).join("");
    const period = project.ended_at
        ? `${esc(project.started_at)} ~ ${esc(project.ended_at)}`
        : `${esc(project.started_at)} ~ 进行中`;
    // 可见范围：用「谁能看到」这种白话说，不暴露 ACL / restricted / manage 这些词
    const acl = project.acl || {};
    const LEVEL_TEXT = { manage: "可管理", write: "可编辑", read: "只读" };
    const aclPeople = (acl.effective || []).map((entry) => {
        const raw = String(entry.principal || "");
        const name = raw.startsWith("user:") ? raw.slice(5)
            : raw.startsWith("group:") ? `群组 · ${raw.slice(6)}` : raw;
        const level = LEVEL_TEXT[entry.level] || "";
        return `<span class="proj-member">${esc(name)}<i>${esc(level)}</i></span>`;
    }).join("");
    const aclLine = acl.error
        ? '<span class="notice err">权限信息暂时没读到，刷新页面再试一次</span>'
        : `${acl.tight ? '<span class="badge ok">仅项目成员可见</span>'
                       : '<span class="badge">跟随上级目录的权限</span>'}
           ${aclPeople || '<span class="hint">还没有单独授权的人</span>'}`;
    const errors = (project.errors || [])
        .map((e) => `<div class="notice warn">${esc(e)}</div>`).join("");
    const memories = project.memories || [];
    // 关键里程碑：由「提炼里程碑」按钮生成，整段覆盖写回 _project.md
    const milestones = project.milestones || [];
    const milestoneAt = project.milestones_updated_at || "";
    const freshCount = memories.filter((item) => (item.collected_at || "") > milestoneAt).length;
    // 里程碑前端分页：每页 5 条，倒序（后端已按日期倒序下发）
    const MS_PAGE_SIZE = 5;
    const msPages = Math.max(1, Math.ceil(milestones.length / MS_PAGE_SIZE));
    const msPage = Math.min(Math.max(1, Number(PROJECT_STATE.milestonePage) || 1), msPages);
    const msStart = (msPage - 1) * MS_PAGE_SIZE;
    const msShown = milestones.slice(msStart, msStart + MS_PAGE_SIZE);
    const milestoneItems = msShown.map((item, offset) => {
        const index = msStart + offset;
        const files = item.evidence_files || [];
        return `<li class="milestone-item is-clickable" data-ms-index="${index}"
                    title="点击查看里程碑详情与证据记忆">
            <span class="milestone-rail" aria-hidden="true"><span class="milestone-dot"></span></span>
            <div class="milestone-card">
                <div class="milestone-head">
                    <span class="milestone-date">${esc(item.date)}</span>
                    <span class="milestone-title">${esc(item.title)}</span>
                </div>
                ${item.summary ? `<div class="milestone-summary">${esc(item.summary)}</div>` : ""}
                <div class="milestone-foot">
                    ${files.length
                        ? `<span class="milestone-evcount">证据 ${files.length} 条</span>`
                        : '<span class="milestone-evcount is-none">无证据</span>'}
                    <span class="grow"></span>
                    <span class="milestone-open">查看详情 ›</span>
                </div>
            </div>
        </li>`;
    }).join("");
    const milestoneHtml = `<div class="proj-section">
        <div class="proj-label">关键里程碑${milestoneAt
            ? ` <span class="hint">${esc(fmtTime(milestoneAt))} 提炼${project.milestones_source_count
                ? `（源 ${project.milestones_source_count} 条记忆）` : ""}</span>` : ""}</div>
        ${milestones.length ? `<ol class="milestone-list">${milestoneItems}</ol>`
            : '<div class="empty">还没有提炼里程碑。点右上角「提炼里程碑」，用项目记忆生成时间线。</div>'}
        ${milestones.length ? `<div class="milestone-pager">
            <span class="hint">共 ${milestones.length} 条${msPages > 1 ? ` · 第 ${msPage}/${msPages} 页` : ""}</span>
            <span class="grow"></span>
            ${msPages > 1 ? `
                <button class="btn btn-sm" data-ms-page="-1"${msPage <= 1 ? " disabled" : ""}>上一页</button>
                <button class="btn btn-sm" data-ms-page="1"${msPage >= msPages ? " disabled" : ""}>下一页</button>` : ""}
        </div>` : ""}
    </div>`;

    return `
        <div class="proj-fields">
            <div class="proj-field proj-goal">
                <div class="proj-label">项目依据（同时用于语义检索与大模型判定）</div>
                <div class="proj-value">${esc(project.goal || "（未填）")}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">客户标签</div>
                <div class="proj-value">${customers || '<span class="hint">未配置</span>'}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">产品标签</div>
                <div class="proj-value">${products || '<span class="hint">未配置</span>'}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">周期</div>
                <div class="proj-value">${period}</div>
            </div>
            <div class="proj-field">
                <div class="proj-label">成员（管理员 ${esc(project.admin || "—")}）</div>
                <div class="proj-value">${members || '<span class="hint">没有成员</span>'}</div>
            </div>
            <div class="proj-field proj-goal">
                <div class="proj-label">谁能看到这个项目</div>
                <div class="proj-value">${aclLine}</div>
            </div>
        </div>
        ${errors}
        ${milestoneHtml}
        ${memorySectionHtml(project)}
        <details class="proj-path">
            <summary>存放位置<span class="hint">排查问题时才需要</span></summary>
            <div class="proj-value mono">${esc(project.uri || "")}</div>
        </details>`;
}
