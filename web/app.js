/* OpenViking 共享记忆控制台 —— 核心：状态、API、Tab 路由、顶栏
 *
 * 页面按 Tab 分离：memory / shares / teams / acl
 * 各页面把自己的渲染函数注册到 PAGES，由 switchTab 统一调度。
 */

/* ---------- 加载骨架 helper ----------
 * 所有页面的「加载中…」都换成它：结构先占位、内容到了整块替换，不跳版。
 * 视觉是中性灰 shimmer，不抢注意力（prefers-reduced-motion 时静止）。
 */
function skRowsHtml(count = 3, opts = {}) {
    const heavy = opts.heavy !== false;
    return Array.from({ length: count }, () => `
        <div class="sk-row${opts.compact ? " is-compact" : ""}">
            ${opts.dot === false ? "" : '<span class="sk-dot"></span>'}
            <div class="sk-lines">
                <span class="sk-line is-title"></span>
                <span class="sk-line is-sub"></span>
                ${heavy && !opts.compact ? '<span class="sk-line is-meta"></span>' : ""}
            </div>
        </div>`).join("");
}

/** 列表类占位（记忆列表、项目列表、抽屉行…） */
function skList(count = 3, opts = {}) {
    return `<div class="sk" role="status" aria-live="polite">
        <span class="sk-sr">加载中…</span>${skRowsHtml(count, opts)}</div>`;
}

/** 整页占位：一条工具栏 + 若干行 */
function skPage(count = 4) {
    return `<div class="sk" role="status" aria-live="polite">
        <span class="sk-sr">加载中…</span>
        <div class="sk-head"><span class="sk-bar"></span><span class="sk-bar"></span></div>
        ${skRowsHtml(count, { dot: false })}</div>`;
}

const state = {
    user: null,
    memories: [],
    selected: new Set(),
    config: null,
    tab: "memory",
    teamOptions: [],
    memPage: 1,
    memTotal: 0,
    memPages: 1,
};

const PAGES = {};   // tab -> async render()，由各页面文件末尾自行注册

/* 提炼产出的两类标记：新增的整合文档 / 被改写过的原始记忆 */
const distillAdded = new Set();
const distillUpdated = new Set();

async function loadDistillOutputs(user) {
    distillAdded.clear();
    distillUpdated.clear();
    if (!user) return;
    try {
        const data = await api(`/api/distill/outputs?user=${encodeURIComponent(user)}`);
        (data.added || []).forEach((u) => distillAdded.add(u));
        (data.updated || []).forEach((u) => distillUpdated.add(u));
    } catch (error) {
        /* 台账不可用不影响主流程 */
    }
}

const el = (id) => document.getElementById(id);
const esc = (text) => String(text ?? "").replace(/[&<>"]/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]
));

function setStatus(text, kind) {
    const node = el("status");
    if (!node) return;
    node.textContent = text || "";
    node.className = kind ? `status ${kind}` : "status";
}

function setPickerStatus(text, isError) {
    const node = el("pickerStatus");
    if (!node) return;
    node.textContent = text || "";
    node.className = isError ? "err" : "ok";
}

const TOKEN_KEY = "ov-console-token";

function consoleToken() {
    return localStorage.getItem(TOKEN_KEY) || "";
}

/* 子路径部署：控制台挂在 https://<host>/admin/ 下时，接口也要带同样的前缀，
 * 否则 /api/* 会打到同域名下的另一套服务（OV Studio）。挂在根路径时前缀为空，行为不变。 */
const API_BASE = (() => {
    const path = window.location.pathname;
    return path === "/admin" || path.startsWith("/admin/") ? "/admin" : "";
})();

function apiUrl(path) {
    return String(path).startsWith("/") ? API_BASE + path : path;
}
// 静态下载链接（如安装包）也要带同样的子路径前缀，否则会打到 OV Studio。
window.ovApiUrl = apiUrl;

async function api(path, options) {
    const opts = { ...(options || {}) };
    opts.headers = { ...(opts.headers || {}) };
    const token = consoleToken();
    if (token) opts.headers["X-Console-Token"] = token;
    let response = await fetch(apiUrl(path), opts);
    if (response.status === 401) {
        // 控制台启用了 token：问一次，存本地，再重试
        const typed = window.prompt("控制台 token（找团队管理员要）：", token);
        if (typed && typed.trim()) {
            localStorage.setItem(TOKEN_KEY, typed.trim());
            opts.headers["X-Console-Token"] = typed.trim();
            response = await fetch(apiUrl(path), opts);
        }
    }
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
        // 网关超时/不可用返回的是 HTML 错误页，直接说"响应不是 JSON"没法排查
        if (!payload && [502, 503, 504].includes(response.status)) {
            throw new Error(`网关超时或服务暂不可用（HTTP ${response.status}），`
                + "请稍后重试；判定会自动分轮，单轮不会很久");
        }
        throw new Error((payload && payload.error) || `HTTP ${response.status}`);
    }
    if (!payload) throw new Error("响应不是 JSON（可能是网关错误页）");
    return payload;
}

function baseName(uri) {
    const name = String(uri || "").split("/").pop() || String(uri || "");
    return name.replace(/\.md$/, "");
}

/* 时间显示：接口给的都是 UTC 的 ISO 串（末尾 Z）。
 *
 * 直接 `slice(0, 16)` 等于把 UTC 当本地时间显示，在东八区看会整整齐齐差 8 小时
 * ——「今天 11:02 写的记忆显示成 03:02」就是这么来的。统一走这里转本地时区。
 *
 * fmtTime(v)              → 2026-11-25 11:02
 * fmtTime(v, {short:1})   → 11-25 11:02
 * fmtDate(v)              → 2026-11-25
 */
function fmtTime(value, options) {
    const text = String(value || "").trim();
    if (!text) return "";
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) return text.slice(0, 16).replace("T", " ");
    const pad = (n) => String(n).padStart(2, "0");
    const short = `${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
        + `${pad(date.getHours())}:${pad(date.getMinutes())}`;
    return options && options.short ? short : `${date.getFullYear()}-${short}`;
}

function fmtDate(value) {
    const text = String(value || "").trim();
    if (!text) return "";
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) return text.slice(0, 10);
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/* ---------- Tab 路由 ---------- */

const TAB_META = {
    memory: { title: "记忆库", subtitle: "" },
    "memory-agent": { title: "记忆代理", subtitle: "给同事装的桌面小工具：下载安装后配置自动同步；这里看谁接入了" },
    projects: { title: "项目记忆", subtitle: "项目 = 一次有始有终的交付（同一目标 + 同一批人 + 时间连续）；客户和产品只是标签" },
    compose: { title: "案例分享", subtitle: "选一个案例，提炼成一份可直接分享的文档" },
    shares: { title: "共享清单", subtitle: "查看、对账与撤销已共享的记忆" },
    teams: { title: "团队", subtitle: "创建团队、管理成员与团队内共享" },
    acl: { title: "权限", subtitle: "设置每个目录谁能查看与使用" },
    arbitration: { title: "记忆冲突裁决", subtitle: "处理成员提交的冲突：对比双方后批准或驳回" },
};

async function switchTab(tab) {
    if (!PAGES[tab]) return;
    state.tab = tab;
    document.querySelectorAll(".nav-item").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.tab === tab);
    });
    // 三个常驻页面：记忆库、项目记忆各自是整页分栏工作台，其余走通用容器
    const memoryPage = document.querySelector('[data-page="memory"]');
    const projectsPage = document.querySelector('[data-page="projects"]');
    const genericPage = document.querySelector('[data-page="__generic"]');
    const isMemory = tab === "memory";
    const isProjects = tab === "projects";
    if (memoryPage) memoryPage.hidden = !isMemory;
    if (projectsPage) projectsPage.hidden = !isProjects;
    genericPage.hidden = isMemory || isProjects;
    if (!isMemory && !isProjects) {
        el("genericBody").innerHTML = skPage(4);
    }
    try {
        await PAGES[tab]();
    } catch (error) {
        if (isMemory || isProjects) return;
        el("genericBody").innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

/** 通用页面外壳：标题 + 副标 + 右侧操作 + 内容 */
function pageShell(tabKey, bodyHtml, actionsHtml) {
    const meta = TAB_META[tabKey] || { title: "", subtitle: "" };
    return `<div class="page-head">
            <div class="page-head-main">
                <h2 class="page-title">${esc(meta.title)}</h2>
                ${meta.subtitle ? `<p class="page-desc">${esc(meta.subtitle)}</p>` : ""}
            </div>
            <div class="row-actions">${actionsHtml || ""}</div>
        </div>${bodyHtml}`;
}

/** 通用页面渲染入口：各页面调用它把 HTML 放进内容区 */
function renderPage(tabKey, bodyHtml, actionsHtml) {
    el("genericBody").innerHTML = pageShell(tabKey, bodyHtml, actionsHtml);
}

/* ---------- 顶栏 ---------- */

async function loadHealth() {
    // 待裁决数量：管理员一进控制台就能看到有没有事要做
    if (typeof updateArbitrationBadge === "function") updateArbitrationBadge();
    try {
        const data = await api("/api/health");
        state.config = data;
        el("connText").textContent = `${data.account} · 已连接`;
                el("pickerEnv").textContent = `${data.account} · 写入身份 ${data.admin_user}`;
        el("targetRoot").value = data.share_root || data.publish_root || "";
        el("appVersion").textContent = `v${data.version || "?"}`
            + (data.commit ? ` · ${data.commit}` : "");
        await loadUsers();
    } catch (error) {
        el("connText").textContent = "连接失败";
        document.querySelector(".conn-dot")?.classList.add("off");
        setStatus(error.message, "err");
    }
}

/* ---------- 成员列 ---------- */

async function loadUsers() {
    const data = await api("/api/users");
    const inTeam = (typeof teamState !== "undefined") && teamState.detail;
    const roleOf = {};
    let users = data.users || [];

    // 普通成员只能看到自己：控制台不鉴权，但界面按身份收敛
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    const admin = (typeof isAdmin === "function") ? isAdmin() : true;
    if (!admin && me) {
        users = users.filter((u) => u.user_id === me);
    }
    if (inTeam) {
        const members = teamState.detail.members || [];
        members.forEach((m) => { roleOf[m.user_id] = m.role; });
        const ids = new Set(members.map((m) => m.user_id));
        users = users.filter((u) => ids.has(u.user_id));
    }
    el("userColTitle").textContent = inTeam ? "团队成员" : "账号成员";
    const box = el("users");
    box.innerHTML = users.length
        ? users.map((u) => {
            const tag = inTeam
                ? (roleOf[u.user_id] === "owner" ? "owner" : "")
                : (u.role || "");
            return `<div class="user-row" data-user="${esc(u.user_id)}" role="button" tabindex="0">
                <span>${esc(u.user_id)}</span>
                <span class="user-role">${esc(tag)}</span>
            </div>`;
        }).join("")
        : '<div class="empty">该空间暂无成员</div>';
    el("userCount").textContent = users.length;
    box.querySelectorAll(".user-row").forEach((row) => {
        const go = () => selectUser(row.dataset.user);
        row.onclick = go;
        row.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") { event.preventDefault(); go(); }
        };
        row.classList.toggle("is-active", row.dataset.user === state.user);
    });
}

/* ---------- 记忆列表 ---------- */

async function selectUser(userId, keepPage = false) {
    state.user = userId;
    state.selected.clear();
    document.querySelectorAll(".user-row").forEach((node) => {
        node.classList.toggle("is-active", node.dataset.user === userId);
    });
    el("memories").innerHTML = skList(6);
    if (!(typeof teamState !== "undefined" && teamState.current)) {
        setPreviewText("点击中间条目查看正文");
    }
    el("publishBtn").disabled = true;
    // 换成员/换分类时回第 1 页，避免停在超范围的空页
    if (!keepPage) state.memPage = 1;
    // 先把该用户的提炼产出集合取回来，列表才能打标
    await loadDistillOutputs(userId);
    const category = el("categorySel").value;
    try {
        const team = (typeof teamState !== "undefined") ? teamState.current : null;
        const teamParam = team ? `&team_id=${encodeURIComponent(team.team_id)}` : "";
        const shareVal = el("shareFilter") ? el("shareFilter").value : "";
        const shareParam = shareVal ? `&share=${encodeURIComponent(shareVal)}` : "";
        const data = await api(`/api/memories?user=${encodeURIComponent(userId)}`
            + `&category=${encodeURIComponent(category)}${teamParam}${shareParam}`
            + `&page=${state.memPage}&size=${MEM_PAGE_SIZE}`);
        state.memories = data.memories || [];
        state.teamOptions = data.team_options || [];
        state.memTotal = data.total || state.memories.length;
        state.memPages = data.pages || 1;
        state.memPage = data.page || 1;
        el("linkHint").textContent = category === "cases" ? "共享 case 会带上关联经验" : "";
        renderMemories();
    } catch (error) {
        el("memories").innerHTML = `<div class="empty">${esc(error.message)}</div>`;
    }
}

const MEM_PAGE_SIZE = 50;

function renderMemories() {
    const box = el("memories");
    updateMemCount();
    el("checkAll").checked = false;
    if (!state.memories.length) {
        box.innerHTML = '<div class="empty">该成员没有可读取的记忆</div>';
        return;
    }
    box.innerHTML = state.memories.map((m) => {
        const stamp = fmtTime(m.mod_time);
        const distillKind = distillAdded.has(m.uri) ? "is-distilled" : distillUpdated.has(m.uri) ? "is-rewritten" : "";
        // 检查过分歧后，命中的行加一个标记，方便一眼定位
        const diverged = (typeof divergenceSet === "function") && divergenceSet().has(m.uri);
        return `<div class="mem-row${distillKind ? " " + distillKind : ""}" data-uri="${esc(m.uri)}">
            <input type="checkbox" data-check="${esc(m.uri)}">
            <div class="mem-main">
                <div class="mem-name" title="${esc(baseName(m.uri))}">
                    <span class="mem-name-text">${esc(baseName(m.uri))}</span>
                    ${distillAdded.has(m.uri) ? '<span class="distill-badge" title="记忆提炼新生成的整合文档">◆ 提炼产出</span>' : distillUpdated.has(m.uri) ? '<span class="distill-badge is-rewritten" title="原始记忆被提炼过程改写">◇ 提炼改写</span>' : ""}
                    ${diverged ? '<span class="distill-badge is-diverged" title="与该条目结论相反的记录已保留">⚡ 有分歧</span>' : ""}
                </div>
                <div class="mem-meta">${esc(m.category)}${stamp ? " · " + esc(stamp) : ""}</div>
            </div>
            ${scopePillsHtml(m)}
        </div>`;
    }).join("");
    box.querySelectorAll(".mem-row").forEach((row) => {
        const uri = row.dataset.uri;
        const memory = state.memories.find((m) => m.uri === uri);
        const checkbox = row.querySelector("input");
        const pill = row.querySelector("[data-scope-menu]");
        checkbox.onclick = (event) => {
            event.stopPropagation();
            toggleSelect(uri, checkbox.checked);
        };
        if (pill) {
            pill.onclick = (event) => {
                event.stopPropagation();
                openScopeMenu(pill, memory);
            };
        }
        row.onclick = (event) => {
            if (event.target === checkbox || event.target === pill) return;
            previewMemory(uri, row);
        };
    });
    box.insertAdjacentHTML("beforeend", memPagerHtml());
    box.querySelectorAll("[data-mem-page]").forEach((btn) => {
        btn.onclick = (event) => {
            event.stopPropagation();
            const next = Number(btn.dataset.memPage);
            if (!Number.isFinite(next) || next === state.memPage) return;
            state.memPage = next;
            selectUser(state.user, true);
            box.scrollTop = 0;
        };
    });
}

/** 记忆列表分页条：记忆会越攒越多，长滚动翻找很费劲 */
function memPagerHtml() {
    const pages = state.memPages || 1;
    const page = state.memPage || 1;
    if (pages <= 1) return "";
    const nums = [];
    for (let i = 1; i <= pages; i += 1) {
        if (i === 1 || i === pages || Math.abs(i - page) <= 1) nums.push(i);
        else if (nums[nums.length - 1] !== "…") nums.push("…");
    }
    const buttons = nums.map((n) => (n === "…"
        ? '<span class="pager-gap">…</span>'
        : `<button class="pager-btn${n === page ? " is-current" : ""}" data-mem-page="${n}">${n}</button>`)).join("");
    return `<div class="pager pager-inline">
        <button class="pager-btn" data-mem-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>‹</button>
        ${buttons}
        <button class="pager-btn" data-mem-page="${page + 1}" ${page >= pages ? "disabled" : ""}>›</button>
        <span class="pager-info">${page}/${pages} 页</span>
    </div>`;
}

function updateMemCount() {
    const shared = state.memories.filter((m) => m.shared).length;
    const total = state.memTotal || state.memories.length;
    el("memCount").innerHTML = `${total} 条`
        + (state.memPages > 1 ? ` · 本页 ${state.memories.length}` : "")
        + (shared ? ` · <span style="color:var(--success);font-weight:600">本页已共享 ${shared}</span>` : "");
}

/* ---------- 单条共享开关 ---------- */

async function toggleShare(memory, pill) {
    if (!memory) return;
    pill.classList.add("is-busy");
    const wasShared = memory.shared;
    setStatus(wasShared ? "收回中…" : "共享中…");
    try {
        if (wasShared) {
            await api("/api/share/revoke", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ share_id: memory.share_id }),
            });
            memory.shared = false;
            memory.share_id = null;
            setStatus("已收回：内容已删除，搜索索引约 1 分钟后清理完毕", "ok");
        } else {
            const payload = { user: state.user, uris: [memory.uri] };
            const team = (typeof teamState !== "undefined") ? teamState.current : null;
            if (team) payload.team_id = team.team_id;
            const data = await api("/api/share", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            const result = (data.results || [])[0] || {};
            if (!result.ok) throw new Error(result.error || "共享失败");
            memory.shared = true;
            memory.share_id = result.share_id;
            const linked = (data.auto_linked || []).length;
            const where = team ? `团队「${team.name}」` : "全员共享区";
            setStatus(linked ? `已共享到${where}（另带上 ${linked} 条关联经验）` : `已共享到${where}`, "ok");
        }
        pill.textContent = memory.shared ? "已共享" : "私有";
        pill.classList.toggle("is-shared", memory.shared);
        updateMemCount();
    } catch (error) {
        setStatus(`操作失败：${error.message}`, "err");
    } finally {
        pill.classList.remove("is-busy");
    }
}

function toggleSelect(uri, checked) {
    if (checked) state.selected.add(uri); else state.selected.delete(uri);
    syncPublishButton();
}

function syncPublishButton() {
    const button = el("publishBtn");
    const count = state.selected.size;
    if (!button) return;
    button.disabled = count === 0;
    button.textContent = count ? `共享选中项 (${count})` : "共享选中项";
}

/* ---------- 预览 ---------- */

function setPreviewText(text) {
    const node = el("preview");
    node.className = "col-body col-preview is-empty";
    node.textContent = text;
}

async function previewMemory(uri, row) {
    document.querySelectorAll(".mem-row").forEach((node) => node.classList.remove("is-active"));
    if (row) row.classList.add("is-active");
    const node = el("preview");
    node.className = "col-body col-preview is-empty";
    node.textContent = "读取中…";
    try {
        const data = await api(`/api/content?user=${encodeURIComponent(state.user)}`
            + `&uri=${encodeURIComponent(uri)}`);
        // 记忆正文是 markdown，渲染成排版好的 HTML；链接可以点击跳到另一条记忆
        node.className = "col-body col-preview";
        node.innerHTML = `<div class="md-body">${renderMarkdown(data.content)}</div>`;
        bindMarkdownLinks(node, uri);
        node.scrollTop = 0;
    } catch (error) {
        node.className = "col-body col-preview is-empty";
        node.textContent = `读取失败：${error.message}`;
    }
}

/* ---------- 批量共享 ---------- */

/* 批量任务提交后，按钮恢复由任务完成回调处理，这里只负责发起 */

async function publishSelected() {
    const uris = Array.from(state.selected);
    if (!uris.length) return;
    const team = (typeof teamState !== "undefined") ? teamState.current : null;
    const where = team ? `团队「${team.name}」` : "全员共享区";
    if (!window.confirm(`即将把 ${state.user} 的 ${uris.length} 条记忆共享到 ${where}，确认？`)) return;
    // 分享前查重：与已有内容高度相似时先让人决定，避免重复副本堆积
    if (typeof checkConflictsBeforeShare === "function") {
        const decision = await checkConflictsBeforeShare(state.user, uris);
        if (!decision.proceed) {
            setStatus(decision.recordOnly ? "已提交管理员裁决，本次不分享" : "已取消分享", "ok");
            return;
        }
    }
    const button = el("publishBtn");
    button.disabled = true;
    try {
        // 逐条共享单条约 1.36 秒，批量必须异步：提交后立刻返回 job_id，
        // 进度显示在底部看板，关掉页面任务也会继续
        const payload = { kind: "share", user: state.user, uris };
        if (team) payload.team_id = team.team_id;
        await runJob(payload);
        state.selected.clear();
        syncPublishButton();
        setStatus(`已提交共享 ${uris.length} 条，进度见底部`, "ok");
    } catch (error) {
        setStatus(`共享提交失败：${error.message}`, "err");
        button.disabled = false;
    }
}

/* ---------- 启动 ---------- */

el("checkAll").onchange = (event) => {
    document.querySelectorAll(".mem-row input[type=checkbox]").forEach((box) => {
        box.checked = event.target.checked;
        toggleSelect(box.dataset.check, event.target.checked);
    });
};
el("publishBtn").onclick = publishSelected;
el("categorySel").onchange = () => { if (state.user) selectUser(state.user); };
const divergenceBtn = el("checkDivergence");
if (divergenceBtn) {
    divergenceBtn.onclick = () => checkDivergence(divergenceBtn);
}
const shareFilterNode = el("shareFilter");
if (shareFilterNode) {
    shareFilterNode.onchange = () => { if (state.user) selectUser(state.user); };
}
document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.onclick = () => switchTab(btn.dataset.tab);
});

// 启动：有身份直接进空间选择，没有则先登录
el("userChip").onclick = switchIdentity;
el("switchIdentityBtn").onclick = switchIdentity;
loadHealth().then(() => {
    if (identity) {
        // 老用户：必须显式关掉登录页，否则它会盖在空间选择器上
        el("loginScreen").hidden = true;
        applyIdentity();
        enterSpace(SPACE_ALL);
    } else {
        renderLogin();
    }
});
