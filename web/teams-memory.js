/* 团队记忆浏览
 *
 * 「查看团队记忆」看的是团队 key 对应空间（memory_user / team_code）里的记忆，
 * 不是成员的个人记忆。从 teams.js 拆出来：那边已经 750 行了。
 */

/* ---------- 团队记忆浏览（团队 key 对应的空间，不是成员个人记忆） ---------- */

let teamMemoryState = {
    teamId: "", teamName: "", memories: [], categories: [],
    category: "", query: "",
};

function teamMemoryEsc(event) {
    if (event.key === "Escape" && el("teamMemoryDrawer")) closeTeamMemory();
}

function closeTeamMemory() {
    const node = el("teamMemoryDrawer");
    if (node) node.remove();
    // 下面可能还压着团队详情抽屉，别把它的滚动锁一起解开
    if (!el("teamDrawer")) document.body.style.overflow = "";
    document.removeEventListener("keydown", teamMemoryEsc);
}

async function openTeamMemory(teamId, teamName) {
    closeTeamMemory();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "teamMemoryDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="teamMemoryMask"></div>
        <aside class="cmp-drawer-panel is-memory" role="dialog" aria-modal="true"
               aria-label="团队记忆">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">团队记忆</div>
                    <div class="cmp-drawer-title">${esc(teamName || "团队")}</div>
                    <div class="cmp-drawer-sub" id="teamMemorySub">读取中…</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="teamMemoryBack" hidden>← 列表</button>
                <button class="btn btn-sm" id="teamMemoryClose">关闭</button>
            </div>
            <div class="cmp-drawer-body" id="teamMemoryBody">
                <div class="empty">读取中…</div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", teamMemoryEsc);
    el("teamMemoryMask").onclick = closeTeamMemory;
    el("teamMemoryClose").onclick = closeTeamMemory;

    try {
        const data = await api(`/api/team/memories?team_id=${encodeURIComponent(teamId)}`);
        teamMemoryState = {
            teamId,
            teamName: data.team_name || teamName || "团队",
            memories: data.memories || [],
            categories: data.categories || [],
            category: "",
            query: "",
        };
        const sub = el("teamMemorySub");
        if (sub) {
            sub.textContent = `${data.memory_user || "团队空间"} · 共 ${data.total} 条`;
        }
        paintTeamMemoryList();
    } catch (error) {
        const body = el("teamMemoryBody");
        if (body) body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

function paintTeamMemoryList() {
    const body = el("teamMemoryBody");
    if (!body) return;
    const back = el("teamMemoryBack");
    if (back) back.hidden = true;

    const s = teamMemoryState;
    const chips = [["", `全部 ${s.memories.length}`]]
        .concat(s.categories.map((c) => [c.name, `${c.name} ${c.count}`]));
    const rows = filteredTeamMemories();

    body.innerHTML = `
        <div class="tm-mem-bar">
            <input type="search" id="tmMemSearch" class="tm-search"
                   placeholder="搜索记忆…" value="${esc(s.query)}">
        </div>
        <div class="tm-mem-chips">${chips.map(([key, label]) => `
            <button class="proj-filter${s.category === key ? " is-active" : ""}"
                    data-tm-cat="${esc(key)}">${esc(label)}</button>`).join("")}</div>
        <div class="tm-mem-list">${rows.length ? rows.map((row) => `
            <button class="tm-mem-row" data-uri="${esc(row.uri)}">
                <span class="tm-mem-title">${esc(row.title)}</span>
                <span class="tm-mem-meta">
                    <span class="compose-chip">${esc(row.category || "未分类")}</span>
                    <span>${esc(fmtTime(row.mod_time))}</span>
                </span>
            </button>`).join("")
            : '<div class="tm-empty-inline">没有匹配的记忆</div>'}</div>`;

    const search = el("tmMemSearch");
    if (search) {
        search.oninput = () => {
            teamMemoryState.query = search.value.trim();
            paintTeamMemoryList();
            const again = el("tmMemSearch");
            if (again) { again.focus(); again.setSelectionRange(again.value.length, again.value.length); }
        };
    }
    body.querySelectorAll("[data-tm-cat]").forEach((btn) => {
        btn.onclick = () => {
            teamMemoryState.category = btn.dataset.tmCat || "";
            paintTeamMemoryList();
        };
    });
    body.querySelectorAll("[data-uri]").forEach((btn) => {
        btn.onclick = () => openTeamMemoryContent(btn.dataset.uri);
    });
}

function filteredTeamMemories() {
    const s = teamMemoryState;
    const word = s.query.toLowerCase();
    return s.memories.filter((row) => {
        if (s.category && row.category !== s.category) return false;
        if (word && !String(row.title || "").toLowerCase().includes(word)) return false;
        return true;
    });
}

async function openTeamMemoryContent(uri) {
    const body = el("teamMemoryBody");
    if (!body) return;
    const back = el("teamMemoryBack");
    if (back) back.hidden = false;
    body.innerHTML = '<div class="empty">读取中…</div>';
    try {
        const data = await api(`/api/team/content?team_id=${encodeURIComponent(teamMemoryState.teamId)}`
            + `&uri=${encodeURIComponent(uri)}`);
        body.innerHTML = `<div class="md-body tm-mem-content">${renderMarkdown(data.content || "")}</div>`;
        body.scrollTop = 0;
        if (back) back.onclick = () => paintTeamMemoryList();
    } catch (error) {
        body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
        if (back) back.onclick = () => paintTeamMemoryList();
    }
}

