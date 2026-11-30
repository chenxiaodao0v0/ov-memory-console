/* 项目记忆页 · 项目卡片正文渲染
 *
 * 从 projects.js 拆出来：那边已经 700 行到顶了（单文件硬约束）。
 * 这里只有一件事：把项目对象渲染成卡片 HTML（字段、权限、里程碑、记忆表）。
 */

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
            <div class="milestone-head">
                <span class="milestone-date">${esc(item.date)}</span>
                <span class="milestone-title">${esc(item.title)}</span>
                <span class="milestone-open">详情 ›</span>
            </div>
            ${item.summary ? `<div class="milestone-summary">${esc(item.summary)}</div>` : ""}
            ${files.length ? `<div class="milestone-evcount">证据 ${files.length} 条</div>` : ""}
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
        <details class="proj-path">
            <summary>存放位置<span class="hint">排查问题时才需要</span></summary>
            <div class="proj-value mono">${esc(project.uri || "")}</div>
        </details>`;
}
