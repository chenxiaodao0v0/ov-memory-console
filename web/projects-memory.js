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

/** 记忆列表分页：上一页 / 下一页（服务端分页，只读那一页的文件） */
function bindMemoryPager(projectId) {
    document.querySelectorAll("[data-mem-page]").forEach((btn) => {
        btn.onclick = () => {
            const detail = PROJECT_STATE.detail || {};
            const size = Number(detail.memory_limit) || MEMORY_PAGE_SIZE;
            const current = Number(detail.memory_offset) || 0;
            const next = Math.max(0, current + Number(btn.dataset.memPage) * size);
            loadProjectDetail(projectId || PROJECT_STATE.open, next);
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
