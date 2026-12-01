/* 项目记忆 · 点击展开详情
 *
 * 项目记忆副本的正文是**结构化的**（中文化的记忆会先有一段中文导读，然后
 * `（以下为原文，未改动）` 接英文原文）：
 *
 *     # 中文标题
 *     > 摘要
 *     ---
 *     （以下为原文，未改动）
 *     # 英文原标题
 *     ## Task Signature
 *     文本…
 *     ## Input
 *     {"summary": "...", "preconditions": [...]}
 *     ## Rubric
 *     {"criteria": [...]}
 *     ## ChatLog
 *     长对话…
 *
 * 直接丢 renderMarkdown 会把 JSON 原样摊出来，很难看。这里按结构拆成「字段卡片」，
 * JSON 字段渲染成定义列表，ChatLog 默认折叠。
 */

const MEM_DETAIL_CACHE = new Map();

/** 把正文拆成 { title, summary, body, originTitle, sections: [{label, body}] }
 *
 * 记忆副本有三种真实形态，都要吃得下（实测公司 145 条里 127 条没有 `##`）：
 *
 *   ① English trajectories：`# name` + `- Domain: …` `- Trigger: …` 列表式字段
 *   ② events：`# 标题` + `# Summary` + 段落（**用 H1 当字段名，不是 H2**）
 *   ③ 中文化记忆：`# 中文标题` + `> 摘要` + `---` + `（以下为原文，未改动）` + 原文
 *
 * 早期版本只认 `##` 和 `>`，其余行被直接丢掉 —— ①② 就成了「这条记忆没有正文」。
 * 现在：H1（标题之外的）和 H2 都当字段边界，边界之前的内容拆成摘要（`>` 引用）
 * 与正文（其余行）两部分。
 */
function splitMemoryContent(content) {
    const text = String(content || "").replace(/\r\n/g, "\n");
    const marker = "（以下为原文，未改动）";
    let guide = "";
    let origin = text;
    if (text.includes(marker)) {
        const index = text.indexOf(marker);
        guide = text.slice(0, index);
        origin = text.slice(index + marker.length);
    }

    const parse = (source) => {
        const lines = source.split("\n");
        let title = "";
        const body = [];        // 字段边界之前的非引用行
        const summary = [];     // 字段边界之前的 `>` 引用行
        const sections = [];
        let current = null;
        let inFence = false;
        for (const line of lines) {
            if (/^\s*```/.test(line)) inFence = !inFence;
            // 第一个 H1 是标题；之后的 H1/H2 都当字段名（events 用 `# Summary`）
            if (!inFence && /^#{1,2}\s+/.test(line)) {
                let label = line.replace(/^#{1,2}\s+/, "").trim();
                if (!title && /^#\s+/.test(line)) {
                    // 有些记忆的 H1 把整段字段挤在同一行（`# 标题 - Domain: … - Trigger: …`），
                    // 不截断的话整篇正文会被当成标题吃掉
                    const cut = label.search(/\s-\s/);
                    if (cut > 0) {
                        const rest = label.slice(cut).trim();
                        label = label.slice(0, cut).trim();
                        title = label;
                        body.push(rest.startsWith("-") ? rest : `- ${rest}`);
                        continue;
                    }
                    title = label;
                    continue;
                }
                // 与标题同名的 H1（trajectories 常见）不算字段名，正文续写
                if (label === title && !current) {
                    continue;
                }
                if (current) sections.push(current);
                current = { label, body: [] };
                continue;
            }
            if (current) {
                current.body.push(line);
            } else if (/^>/.test(line)) {
                summary.push(line);
            } else if (line.trim() && !/^-{3,}$/.test(line.trim())) {
                body.push(line);
            }
        }
        if (current) sections.push(current);
        const clean = (list) => list.join("\n")
            .replace(/\n{3,}/g, "\n\n")
            .trim();
        return {
            title,
            summary: summary.map((line) => line.replace(/^>\s?/, "").trim())
                .filter(Boolean).join(" "),
            body: clean(body),
            sections: sections.map((section) => ({
                label: section.label,
                body: clean(section.body),
            })).filter((section) => section.body),
        };
    };

    const head = parse(guide);
    const tail = parse(origin);
    return {
        title: head.title || tail.title,
        summary: head.summary || tail.summary,
        body: head.body || tail.body,
        originTitle: guide.trim() ? tail.title : "",
        sections: [...head.sections, ...tail.sections],
    };
}

/** JSON 字段 → 定义列表；解析不了返回 null */
function renderJsonSection(body) {
    const text = String(body || "").trim();
    if (!text.startsWith("{")) return null;
    let data;
    try {
        data = JSON.parse(text);
    } catch (error) {
        return null;
    }
    const render = (value, depth) => {
        if (value === null || value === undefined) return '<span class="hint">—</span>';
        if (typeof value === "string" || typeof value === "number"
            || typeof value === "boolean") {
            return esc(String(value));
        }
        if (Array.isArray(value)) {
            if (!value.length) return '<span class="hint">（空）</span>';
            if (value.every((item) => typeof item !== "object" || item === null)) {
                return `<ul class="mem-json-list">${value
                    .map((item) => `<li>${esc(String(item))}</li>`).join("")}</ul>`;
            }
            return value.map((item) => `<div class="mem-json-item">${render(item, depth + 1)}</div>`).join("");
        }
        if (depth > 3) return '<span class="hint">…</span>';
        return `<dl class="mem-json">${Object.entries(value).map(([key, item]) => `
            <dt>${esc(key)}</dt><dd>${render(item, depth + 1)}</dd>`).join("")}</dl>`;
    };
    return render(data, 0);
}

function memoryDetailHtml(data) {
    const parsed = splitMemoryContent(data.content);
    const chips = [];
    if (data.stakeholder) {
        chips.push(`<span class="proj-tag cust">${esc(data.stakeholder)}</span>`);
    } else {
        chips.push('<span class="proj-tag">通用</span>');
    }
    if (data.category) chips.push(`<span class="badge">${esc(data.category)}</span>`);
    if (data.matched_in) chips.push(`<span class="badge">${esc(data.matched_in)}</span>`);
    if (data.owner) chips.push(`<span class="proj-member">${esc(data.owner)}</span>`);
    if (data.collected_at) {
        chips.push(`<span class="hint">归集于 ${esc(fmtTime(data.collected_at))}</span>`);
    }

    const sections = parsed.sections.map((section) => {
        const isChat = /chatlog|对话/i.test(section.label);
        const body = String(section.body || "").trim();
        if (!body) return "";
        const json = isChat ? null : renderJsonSection(body);
        const inner = json !== null ? json : renderMarkdown(body);
        if (isChat) {
            return `<details class="mem-section mem-chat">
                <summary>${esc(section.label)}（点开看完整对话）</summary>
                <div class="mem-section-body">${inner}</div>
            </details>`;
        }
        return `<div class="mem-section">
            <div class="mem-section-label">${esc(section.label)}</div>
            <div class="mem-section-body">${inner}</div>
        </div>`;
    }).join("");

    const bodyHtml = parsed.body
        ? `<div class="mem-section"><div class="mem-section-body">${renderMarkdown(parsed.body)}</div></div>`
        : "";
    const empty = !bodyHtml && !sections;
    return `<div class="mem-detail">
        <div class="mem-detail-head">
            <div class="mem-detail-title">${esc(parsed.title || data.title || "")}</div>
            ${parsed.originTitle ? `<div class="mem-title-en">${esc(parsed.originTitle)}</div>` : ""}
            <div class="mem-detail-chips">${chips.join("")}</div>
        </div>
        ${parsed.summary ? `<div class="mem-detail-summary">${esc(parsed.summary)}</div>` : ""}
        <div class="mem-sections">${bodyHtml}${sections}${empty
            ? '<div class="empty">这条记忆没有正文。</div>' : ""}</div>
        <div class="mem-detail-foot">
            <span class="hint mono">${esc(data.source || "")}</span>
        </div>
    </div>`;
}

/** 点一行展开/收起详情；内容懒加载并缓存 */
async function toggleMemoryDetail(uri, row) {
    const table = row.closest("table");
    if (!table) return;
    const existing = row.nextElementSibling;
    if (existing && existing.classList.contains("pmem-detail-row")) {
        existing.remove();
        row.classList.remove("is-open");
        return;
    }
    document.querySelectorAll(".pmem-detail-row").forEach((node) => node.remove());
    document.querySelectorAll(".pmem-row.is-open").forEach((node) => node.classList.remove("is-open"));

    const detailRow = document.createElement("tr");
    detailRow.className = "pmem-detail-row";
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.innerHTML = '<div class="empty">加载中…</div>';
    detailRow.appendChild(cell);
    row.parentNode.insertBefore(detailRow, row.nextSibling);
    row.classList.add("is-open");

    try {
        let data = MEM_DETAIL_CACHE.get(uri);
        if (!data) {
            data = await api(`/api/projects/memory?uri=${encodeURIComponent(uri)}`);
            MEM_DETAIL_CACHE.set(uri, data);
        }
        cell.innerHTML = memoryDetailHtml(data);
    } catch (error) {
        cell.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

/** 里程碑条目：点开右侧抽屉，看详情与证据记忆 */
function bindMilestones() {
    const detail = PROJECT_STATE.detail;
    if (!detail) return;
    document.querySelectorAll("[data-ms-index]").forEach((node) => {
        node.onclick = () => openMilestoneDrawer(detail, Number(node.dataset.msIndex));
    });
}

function milestoneEsc(event) {
    if (event.key === "Escape" && el("milestoneDrawer")) closeMilestoneDrawer();
}

function closeMilestoneDrawer() {
    const node = el("milestoneDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", milestoneEsc);
}

/** 取一条证据记忆的详情（与记忆行展开共用缓存） */
async function loadMemoryDetail(uri) {
    if (MEM_DETAIL_CACHE.has(uri)) return MEM_DETAIL_CACHE.get(uri);
    const data = await api(`/api/projects/memory?uri=${encodeURIComponent(uri)}`);
    MEM_DETAIL_CACHE.set(uri, data);
    return data;
}

async function openMilestoneDrawer(project, index) {
    const milestone = (project.milestones || [])[index];
    if (!milestone) return;
    closeMilestoneDrawer();

    const files = milestone.evidence_files || [];
    const base = `${String(project.uri || "").replace(/\/$/, "")}/memory/`;
    const node = document.createElement("div");
    node.className = "ms-drawer";
    node.id = "milestoneDrawer";
    node.innerHTML = `
        <div class="ms-drawer-mask" id="msDrawerMask"></div>
        <aside class="ms-drawer-panel" role="dialog" aria-modal="true">
            <div class="ms-drawer-head">
                <div class="ms-drawer-heading">
                    <div class="ms-drawer-date">${esc(milestone.date)}</div>
                    <div class="ms-drawer-title">${esc(milestone.title)}</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="msDrawerClose">关闭</button>
            </div>
            <div class="ms-drawer-body">
                <div class="ms-drawer-label">里程碑结论</div>
                <div class="ms-drawer-summary">${esc(milestone.summary || "（没有概括）")}</div>
                ${milestoneDetailHtml(milestone.detail)}
                <div class="ms-drawer-label">证据记忆（${files.length} 条）<span class="hint">点一条展开正文</span></div>
                ${files.length
                    ? `<div class="ms-evidence-list" id="msEvidenceList">${files.map((file) => `
                        <button class="ms-evidence" data-ev-file="${esc(file)}">
                            <span class="ms-ev-name">${esc(file)}</span>
                            <span class="ms-ev-meta">读取中…</span>
                        </button>`).join("")}</div>`
                    : '<div class="empty">这条里程碑没有关联证据记忆。</div>'}
                <div class="ms-evidence-detail" id="msEvidenceDetail"></div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", milestoneEsc);
    el("msDrawerClose").onclick = closeMilestoneDrawer;
    el("msDrawerMask").onclick = closeMilestoneDrawer;

    // 证据记忆：并发取标题/归属人/时间，充实列表
    await Promise.all((files || []).map(async (file) => {
        const uri = base + file;
        try {
            const data = await loadMemoryDetail(uri);
            const button = node.querySelector(`[data-ev-file="${file}"]`);
            if (!button) return;
            const meta = [data.owner, data.collected_at ? fmtTime(data.collected_at) : ""]
                .filter(Boolean).join(" · ");
            button.querySelector(".ms-ev-name").textContent = data.title || file;
            button.querySelector(".ms-ev-meta").textContent = meta || "—";
            button.dataset.evUri = uri;
            button.onclick = () => showEvidenceDetail(button, uri, data);
        } catch (error) {
            const button = node.querySelector(`[data-ev-file="${file}"]`);
            if (button) button.querySelector(".ms-ev-meta").textContent = "读取失败";
        }
    }));
}

/** 里程碑的结构化细节：背景 / 关键动作 / 结论与交付 / 影响与遗留 */
function milestoneDetailHtml(detail) {
    const info = detail || {};
    const actions = Array.isArray(info.actions) ? info.actions.filter(Boolean) : [];
    const blocks = [];
    if (info.background) {
        blocks.push({ label: "背景", body: `<div class="ms-detail-text">${esc(info.background)}</div>` });
    }
    if (actions.length) {
        blocks.push({ label: "关键动作",
            body: `<ul class="ms-detail-actions">${actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` });
    }
    if (info.result) {
        blocks.push({ label: "结论与交付", body: `<div class="ms-detail-text">${esc(info.result)}</div>` });
    }
    if (info.impact) {
        blocks.push({ label: "影响与遗留", body: `<div class="ms-detail-text">${esc(info.impact)}</div>` });
    }
    if (!blocks.length) {
        return '<div class="hint ms-detail-empty">这条里程碑只有一句话结论。重新点一次「提炼里程碑」会生成背景、关键动作、结论与影响。</div>';
    }
    return `<div class="ms-detail">${blocks.map((block) => `
        <div class="ms-detail-sec">
            <div class="ms-detail-label">${esc(block.label)}</div>
            ${block.body}
        </div>`).join("")}</div>`;
}

/** 在抽屉里展开某条证据记忆的正文（与记忆行同一套结构化渲染） */
function showEvidenceDetail(button, uri, data) {
    document.querySelectorAll(".ms-evidence.is-active").forEach((node) => {
        node.classList.remove("is-active");
    });
    button.classList.add("is-active");
    const host = el("msEvidenceDetail");
    if (!host) return;
    host.innerHTML = memoryDetailHtml(data);
    host.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/** 记忆列表分页：上一页 / 下一页（服务端分页，只读那一页的文件） */
function bindMemoryPager(projectId) {
    document.querySelectorAll("[data-mem-page]").forEach((btn) => {
        btn.onclick = () => {
            const detail = PROJECT_STATE.detail || {};
            const size = Number(detail.memory_limit) || MEMORY_PAGE_SIZE;
            const current = Number(detail.memory_offset) || 0;
            const next = Math.max(0, current + Number(btn.dataset.memPage) * size);
            loadProjectDetail(projectId || PROJECT_STATE.open, next, size,
                { partial: true });
        };
    });
    const size = el("memSize");
    if (size) {
        size.onchange = () => {
            PROJECT_STATE.memorySize = Number(size.value) || MEMORY_PAGE_SIZE;
            loadProjectDetail(projectId || PROJECT_STATE.open, 0, PROJECT_STATE.memorySize,
                { partial: true });
        };
    }
}

/** 里程碑翻页（前端分页，每页 5 条） */
function bindMilestonePager(projectId) {
    document.querySelectorAll("[data-ms-page]").forEach((btn) => {
        btn.onclick = () => {
            const detail = PROJECT_STATE.detail || {};
            const total = (detail.milestones || []).length;
            const pages = Math.max(1, Math.ceil(total / 5));
            const page = Math.min(pages, Math.max(1,
                (Number(PROJECT_STATE.milestonePage) || 1) + Number(btn.dataset.msPage)));
            PROJECT_STATE.milestonePage = page;
            // 只重绘详情正文（用已有数据，不再请求接口）
            renderDetailPanel(false);
        };
    });
}

/** 给记忆表的每一行绑展开事件（详情渲染后统一调用） */
function bindMemoryRows() {
    document.querySelectorAll("tr.pmem-row").forEach((row) => {
        row.onclick = () => toggleMemoryDetail(row.dataset.memUri || "", row);
        // 行里有勾选框（收件箱）时，点勾选框只勾选，不要顺带展开详情
        row.querySelectorAll("input").forEach((input) => {
            input.onclick = (event) => event.stopPropagation();
        });
    });
}
