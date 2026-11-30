/* 案例分享 —— 选案例 + 关联经验 → 生成自包含文档 → 发布到选定空间
 *
 * 账号隔离：只展示和操作 currentUser 自己的案例，界面上没有切账号入口。
 * 生成与发布分两步，生成结果必须人工过目后才允许写入团队目录。
 */

const composeState = {
    cases: [],
    total: 0,
    page: 1,
    pages: 1,
    size: 20,
    query: "",
    selected: new Set(),      // 选中的案例 URI
    preview: null,            // 生成结果
    busy: false,
    bundles: [],              // 已发布的案例包
    instruction: "",          // 额外要求（重绘时保留，避免输入丢失）
};

const COMPOSE_PAGE_SIZES = [10, 20, 50];
const COMPOSE_PAGE_SIZE = 20;
// 生成任务的本地记录：刷新页面后据此恢复进度与结果
const COMPOSE_TASK_KEY = "ov.compose.task";

/* 当前操作人：以登录身份为准，而不是 state.user
 * （state.user 只在记忆页点选用户行时才赋值，登录后仍是 null） */
function composeUser() {
    return (typeof currentUserId === "function" ? currentUserId() : null)
        || (typeof identity !== "undefined" && identity ? identity.user_id : null);
}

/** POST JSON。项目里的 api() 只是 fetch 的薄包装，不会自动序列化 body。 */
function postJson(path, payload) {
    return api(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
}

/* ---------- 数据 ---------- */

async function loadComposeCases() {
    const user = composeUser();
    if (!user) return;
    const params = new URLSearchParams({
        user, page: String(composeState.page), size: String(composeState.size),
    });
    if (composeState.query) params.set("q", composeState.query);
    const data = await api(`/api/compose/cases?${params}`);
    composeState.cases = data.cases || [];
    composeState.total = data.total || 0;
    composeState.pages = data.pages || 1;
}

async function loadComposeBundles() {
    const user = composeUser();
    if (!user) return;
    const data = await api(`/api/compose/published?user=${encodeURIComponent(user)}`);
    composeState.bundles = data.bundles || [];
}

/* ---------- 渲染：主页面 ---------- */

async function renderCompose() {
    const user = composeUser();
    if (!user) {
        renderPage("compose", '<div class="empty">请先选择身份</div>');
        return;
    }
    await Promise.all([loadComposeCases(), loadComposeBundles()]);
    await resumeComposeTask();
    renderPage("compose", composeBodyHtml(), composeActionsHtml());
    bindCompose();
}

PAGES.compose = renderCompose;

function composeBodyHtml() {
    const chosen = composeState.selected.size;
    const picked = composeState.cases.filter((c) => composeState.selected.has(c.uri));
    const linked = picked.reduce((sum, c) => sum + c.linked_count, 0);
    const pageAllPicked = composeState.cases.length
        && composeState.cases.every((c) => composeState.selected.has(c.uri));
    const sizeOptions = COMPOSE_PAGE_SIZES
        .map((size) => `<option value="${size}"${composeState.size === size ? " selected" : ""}>${size}</option>`)
        .join("");

    return `
        <div class="compose-wrap">
            <section class="compose-pick">
                <div class="compose-bar">
                    <input type="search" id="composeSearch" class="input"
                           placeholder="搜索案例名…" value="${esc(composeState.query)}">
                    <span class="compose-count">共 <b>${composeState.total}</b> 个案例</span>
                </div>
                <div class="compose-toolbar">
                    <label class="compose-size">每页
                        <select id="composeSize" class="input">${sizeOptions}</select> 条
                    </label>
                    <span class="grow"></span>
                    <button class="btn btn-sm" id="composePickPage" ${composeState.cases.length ? "" : "disabled"}>
                        ${pageAllPicked ? "取消本页" : "全选本页"}
                    </button>
                    <button class="btn btn-sm" id="composeClear" ${chosen ? "" : "disabled"}>清空选择</button>
                </div>
                <div class="compose-list">
                    ${composeState.cases.length ? composeState.cases.map(caseRow).join("")
                        : `<div class="empty">没有匹配的案例${composeState.query
                            ? `（关键词「${esc(composeState.query)}」只匹配文件名）` : ""}</div>`}
                </div>
                ${composePagerHtml()}
            </section>

            <aside class="compose-side">
                <div class="compose-side-block" id="composeSelectedBlock">
                    ${composeSelectedHtml()}
                </div>
                <div class="compose-side-block">
                    <label class="compose-label" for="composeInstruction">额外要求（可选）</label>
                    <textarea id="composeInstruction" class="input compose-textarea"
                              placeholder="例如：重点写 ACL 权限模型的选择依据">${esc(composeState.instruction)}</textarea>
                </div>
                <button class="btn btn-primary compose-go" id="composeGo"
                        ${chosen && !composeState.busy ? "" : "disabled"}>
                    ${composeState.busy ? "生成中…" : "生成预览"}
                </button>
                ${composeState.task ? composeTaskHtml() : ""}
                <div class="compose-side-block">
                    <div class="compose-side-title">已发布
                        <span class="hint">${composeState.bundles.length
                            ? `${composeState.bundles.length} 个包 · 点击看详情` : "还没有发布"}</span>
                    </div>
                    ${composeState.bundles.length
                        ? `<div class="compose-bundle-scroll">${composeState.bundles.map(composeBundleHtml).join("")}</div>`
                        : '<div class="hint">生成预览后选发布空间，发布过的包会出现在这里。</div>'}
                </div>
            </aside>
        </div>

        ${composeState.preview ? composePreviewHtml() : ""}
    `;
}

function composeActionsHtml() {
    return `<button class="btn btn-sm" id="composeReload">刷新</button>`;
}

function caseRow(item) {
    const picked = composeState.selected.has(item.uri);
    const badge = item.linked_count
        ? `<span class="compose-linked">关联 ${item.linked_count}</span>`
        : `<span class="compose-linked is-none">无关联</span>`;
    return `
        <label class="compose-item${picked ? " is-picked" : ""}">
            <input type="checkbox" data-uri="${esc(item.uri)}" ${picked ? "checked" : ""}>
            <span class="compose-item-main">
                <span class="compose-item-name">${esc(item.name)}</span>
                <span class="compose-item-sig">${esc(item.signature || "（无 Task Signature）")}</span>
            </span>
            <span class="compose-item-side">
                ${badge}
                ${item.mtime ? `<span class="compose-item-date">${esc(fmtTime(item.mtime))}</span>` : ""}
            </span>
        </label>
    `;
}

/* ---------- 抽屉：已发布案例包的详情 ---------- */

function composeDrawerEsc(event) {
    if (event.key === "Escape" && el("composeDrawer")) closeComposeDrawer();
}

function closeComposeDrawer() {
    const node = el("composeDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", composeDrawerEsc);
}

async function openComposeBundle(bundle) {
    closeComposeDrawer();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "composeDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="cmpDrawerMask"></div>
        <aside class="cmp-drawer-panel" role="dialog" aria-modal="true" aria-label="案例包详情">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">已发布案例包</div>
                    <div class="cmp-drawer-title">${esc(bundle.title || "（未命名）")}</div>
                    <div class="cmp-drawer-sub">${esc(fmtTime(bundle.created_at))}</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="cmpDrawerClose">关闭</button>
            </div>
            <div class="cmp-drawer-body" id="cmpDrawerBody">
                <div class="empty">正在读取正文…</div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", composeDrawerEsc);
    el("cmpDrawerClose").onclick = closeComposeDrawer;
    el("cmpDrawerMask").onclick = closeComposeDrawer;

    try {
        const detail = await api(`/api/compose/bundle?user=${encodeURIComponent(composeUser())}`
            + `&bundle_id=${encodeURIComponent(bundle.bundle_id)}`);
        const body = el("cmpDrawerBody");
        if (!body) return;
        body.innerHTML = composeBundleDetailHtml(detail);
        bindComposeDrawerActions(detail);
    } catch (error) {
        const body = el("cmpDrawerBody");
        if (body) body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

function composeBundleDetailHtml(detail) {
    const targets = detail.targets || [];
    const active = targets.filter((t) => t.status !== "revoked");
    return `
        <div class="cmp-section">
            <div class="cmp-section-title">发布位置（${targets.length} 处）</div>
            <ul class="cmp-targets">
                ${targets.map((t) => `
                    <li>
                        <span class="compose-chip">${t.scope === "global"
                            ? "全员共享区" : "团队 " + esc(teamName(t.team_id))}</span>
                        ${t.status === "revoked"
                            ? '<span class="cmp-state is-off">已撤销</span>'
                            : `<span class="cmp-state is-on">生效中</span>
                               <button class="btn btn-sm" data-revoke="${esc(t.share_id)}">撤回</button>`}
                    </li>`).join("")}
            </ul>
            ${active.length > 1 ? `
                <button class="btn btn-sm" data-revoke-bundle="${esc(detail.bundle_id)}">
                    全部撤回（${active.length} 处）
                </button>` : ""}
        </div>
        <div class="cmp-section">
            <div class="cmp-section-title">正文
                <span class="hint">${detail.chars} 字符</span>
            </div>
            ${detail.read_error
                ? `<div class="notice warn">正文读取失败：${esc(detail.read_error)}</div>`
                : `<div class="md-body cmp-content">${renderMarkdown(detail.content || "")}</div>`}
        </div>`;
}

function bindComposeDrawerActions(detail) {
    document.querySelectorAll("#composeDrawer [data-revoke]").forEach((btn) => {
        btn.onclick = async () => {
            if (!confirm("确认撤回这一处的共享？")) return;
            await revokeCompose({ share_id: btn.dataset.revoke });
            closeComposeDrawer();
        };
    });
    document.querySelectorAll("#composeDrawer [data-revoke-bundle]").forEach((btn) => {
        btn.onclick = async () => {
            const count = (detail.targets || []).filter((t) => t.status !== "revoked").length;
            if (!confirm(`确认撤回这个案例包在 ${count} 处的共享？`)) return;
            await revokeCompose({ bundle_id: btn.dataset.revokeBundle });
            closeComposeDrawer();
        };
    });
}

/** 右栏「已选 N 个案例」块：勾选变化时只重绘这一块，不动 textarea */
function composeSelectedHtml() {
    const chosen = composeState.selected.size;
    const picked = composeState.cases.filter((c) => composeState.selected.has(c.uri));
    const linked = picked.reduce((sum, c) => sum + c.linked_count, 0);
    return `
        <div class="compose-side-title">
            已选 ${chosen} 个案例
            ${chosen ? '<button class="compose-link" id="composeClear2">清空</button>' : ""}
        </div>
        ${chosen ? `
            <ul class="compose-picked">${picked.slice(0, 4).map((c) =>
                `<li title="${esc(c.uri)}">${esc(c.name)}</li>`).join("")}</ul>
            ${picked.length > 4 ? `<div class="hint">另有 ${picked.length - 4} 个已选</div>` : ""}
            <div class="hint">约 ${linked} 条关联经验会一起读入</div>`
        : '<div class="hint">在左边勾选案例。带「关联 N」的能生成更完整的内容</div>'}`;
}

function paintComposeSelected() {
    const block = el("composeSelectedBlock");
    if (block) block.innerHTML = composeSelectedHtml();
    const clear2 = el("composeClear2");
    if (clear2) clear2.onclick = clearComposeSelection;
    const go = el("composeGo");
    if (go) go.disabled = !composeState.selected.size || composeState.busy;
    const clear = el("composeClear");
    if (clear) clear.disabled = !composeState.selected.size;
}

function clearComposeSelection() {
    composeState.selected.clear();
    document.querySelectorAll(".compose-item.is-picked").forEach((node) => {
        node.classList.remove("is-picked");
        const box = node.querySelector("input[data-uri]");
        if (box) box.checked = false;
    });
    paintComposeSelected();
    const all = el("composePickPage");
    if (all) all.textContent = "全选本页";
}

function composePagerHtml() {
    if (composeState.pages <= 1) return "";
    return `
        <div class="pager">
            <button class="btn btn-sm" data-cpage="prev"
                ${composeState.page <= 1 ? "disabled" : ""}>上一页</button>
            <span class="pager-info">${composeState.page} / ${composeState.pages}</span>
            <button class="btn btn-sm" data-cpage="next"
                ${composeState.page >= composeState.pages ? "disabled" : ""}>下一页</button>
        </div>
    `;
}

/* ---------- 渲染：生成任务栏 ---------- */

function composeTaskHtml() {
    const task = composeState.task;
    if (!task) return "";
    if (task.status === "running") {
        const secs = Math.round(((Date.now() / 1000) - (task.started_ts || 0)));
        return `
            <section class="compose-task is-running">
                <span class="compose-task-dot" aria-hidden="true"></span>
                <span class="compose-task-text">正在生成案例包（${esc(task.label || "")}）</span>
                <span class="compose-task-time">${secs}s</span>
                <span class="hint">可以离开本页，任务在后台继续</span>
            </section>
        `;
    }
    const box = task.result || {};
    if (box.result) {
        const cost = Math.round((task.finished_ts || 0) - (task.started_ts || 0));
        return `
            <section class="compose-task is-done">
                <span class="compose-task-text">✅ 生成完成 · 用时 ${cost}s ·
                    ${esc(box.result.title || "")}</span>
                <button class="btn btn-sm" id="composeView">查看</button>
                <button class="btn btn-sm" id="composeDropTask">关闭</button>
            </section>
        `;
    }
    return `
        <section class="compose-task is-failed">
            <span class="compose-task-text">❌ 生成失败：${esc(box.error || "未知原因")}</span>
            <button class="btn btn-sm" id="composeDropTask">关闭</button>
        </section>
    `;
}

/* ---------- 渲染：预览 ---------- */

function composePreviewHtml() {
    const p = composeState.preview;
    const missing = p.missing || [];
    return `
        <section class="compose-preview">
            <div class="compose-preview-head">
                <input class="input compose-title" id="composeTitle"
                       value="${esc(p.title)}" maxlength="80">
                <span class="hint">${p.chars} 字符 · 案例 ${p.materials.cases.length}
                    · 经验 ${p.materials.experiences.length}</span>
            </div>
            ${missing.length ? `
                <div class="notice warn">
                    有 ${missing.length} 条关联经验已不存在，生成内容未包含它们：
                    ${missing.map((m) => `<code>${esc(m.uri.split("/").pop())}</code>`).join(" ")}
                </div>` : ""}
            ${p.truncated ? '<div class="notice warn">材料超出长度上限，只用了前面一部分</div>' : ""}
            <div class="md-body compose-preview-body">${renderMarkdown(p.content)}</div>
            <div class="compose-targets">
                <div class="compose-side-title">发布到（可多选）</div>
                <label class="compose-target">
                    <input type="checkbox" data-scope="global" checked>
                    <span>全员共享区</span>
                </label>
                ${(state.teamOptions || []).map((team) => `
                    <label class="compose-target">
                        <input type="checkbox" data-scope="team" data-team="${esc(team.team_id)}">
                        <span>团队 ${esc(team.name)}</span>
                    </label>
                `).join("")}
            </div>
            <div class="compose-preview-actions">
                <button class="btn btn-sm" id="composeRegen">重新生成</button>
                <button class="btn btn-primary" id="composePublish">发布到选中空间</button>
                <button class="btn btn-sm" id="composeDiscard">放弃</button>
            </div>
        </section>
    `;
}

/* ---------- 渲染：已发布（可撤回） ---------- */

function composeBundleHtml(bundle) {
    const active = bundle.targets.filter((t) => t.status !== "revoked");
    const scopes = bundle.targets.map((t) => `<span class="compose-chip">${t.scope === "global"
        ? "全员共享区" : "团队 " + esc(teamName(t.team_id))}</span>`).join("");
    return `
        <button type="button" class="compose-bundle" data-bundle="${esc(bundle.bundle_id)}"
                title="点击查看案例详情">
            <span class="compose-bundle-top">
                <span class="compose-bundle-name">${esc(bundle.title || "（未命名）")}</span>
                <span class="compose-bundle-arrow" aria-hidden="true">›</span>
            </span>
            <span class="compose-bundle-meta">
                <span class="compose-bundle-time">${esc(fmtTime(bundle.created_at))}</span>
                <span class="compose-bundle-count">${active.length} 处生效</span>
            </span>
            <span class="compose-bundle-scopes">${scopes}</span>
        </button>`;
}

function teamName(teamId) {
    const hit = (state.teamOptions || []).find((t) => t.team_id === teamId);
    return hit ? hit.name : teamId;
}

/* ---------- 交互 ---------- */

function bindCompose() {
    const reload = el("composeReload");
    if (reload) reload.onclick = () => PAGES.compose();

    const search = el("composeSearch");
    if (search) {
        let timer = null;
        search.oninput = () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                composeState.query = search.value.trim();
                composeState.page = 1;
                PAGES.compose();
            }, 350);
        };
    }

    document.querySelectorAll("[data-cpage]").forEach((btn) => {
        btn.onclick = () => {
            const delta = btn.dataset.cpage === "next" ? 1 : -1;
            composeState.page = Math.min(composeState.pages,
                Math.max(1, composeState.page + delta));
            PAGES.compose();
        };
    });

    document.querySelectorAll(".compose-item input[data-uri]").forEach((box) => {
        box.onchange = () => {
            if (box.checked) composeState.selected.add(box.dataset.uri);
            else composeState.selected.delete(box.dataset.uri);
            // 只重绘右栏「已选」块，列表与输入框都不动
            box.closest(".compose-item").classList.toggle("is-picked", box.checked);
            paintComposeSelected();
        };
    });

    const size = el("composeSize");
    if (size) size.onchange = () => {
        composeState.size = Number(size.value) || COMPOSE_PAGE_SIZE;
        composeState.page = 1;
        PAGES.compose();
    };

    const pickPage = el("composePickPage");
    if (pickPage) pickPage.onclick = () => {
        const pageUris = composeState.cases.map((c) => c.uri);
        const allPicked = pageUris.every((uri) => composeState.selected.has(uri));
        pageUris.forEach((uri) => {
            if (allPicked) composeState.selected.delete(uri);
            else composeState.selected.add(uri);
        });
        document.querySelectorAll(".compose-item input[data-uri]").forEach((box) => {
            box.checked = composeState.selected.has(box.dataset.uri);
            box.closest(".compose-item").classList.toggle("is-picked", box.checked);
        });
        pickPage.textContent = allPicked ? "全选本页" : "取消本页";
        paintComposeSelected();
    };

    const clear = el("composeClear");
    if (clear) clear.onclick = clearComposeSelection;
    const clear2 = el("composeClear2");
    if (clear2) clear2.onclick = clearComposeSelection;

    const instruction = el("composeInstruction");
    if (instruction) instruction.oninput = () => {
        composeState.instruction = instruction.value;
    };

    const go = el("composeGo");
    if (go) go.onclick = startCompose;

    const view = el("composeView");
    if (view) view.onclick = () => {
        // 展开预览：内容已经在 composeState.preview 里
        const box = composeState.preview;
        if (!box) return;
        document.querySelector(".compose-preview")?.scrollIntoView({ block: "start" });
    };
    const drop = el("composeDropTask");
    if (drop) drop.onclick = () => {
        composeState.task = null;
        localStorage.removeItem(COMPOSE_TASK_KEY);
        renderCompose();
    };

    if (composeState.preview) {
        const regen = el("composeRegen");
        if (regen) regen.onclick = startCompose;
        const discard = el("composeDiscard");
        if (discard) discard.onclick = () => {
            composeState.preview = null;
            PAGES.compose();
        };
        const publish = el("composePublish");
        if (publish) publish.onclick = publishCompose;
    }

    document.querySelectorAll("[data-bundle]").forEach((btn) => {
        const bundle = composeState.bundles.find((b) => b.bundle_id === btn.dataset.bundle);
        btn.onclick = () => { if (bundle) openComposeBundle(bundle); };
    });
    // 抽屉打开时才有 [data-revoke-bundle]，这里兜底绑定列表页可能残留的撤回按钮
    document.querySelectorAll(".compose-bundle [data-revoke]").forEach((btn) => {
        btn.onclick = (event) => {
            event.stopPropagation();
            revokeCompose({ share_id: btn.dataset.revoke });
        };
    });
}

async function startCompose() {
    const chosen = Array.from(composeState.selected);
    if (!chosen.length) return;
    composeState.busy = true;
    composeState.task = null;
    const go = el("composeGo");
    if (go) { go.disabled = true; go.textContent = "提交中…"; }
    try {
        const job = await postJson("/api/compose/start", {
            user: composeUser(),
            case_uris: chosen,
            instruction: (el("composeInstruction") || {}).value || "",
        });
        // 记到本地：刷新后靠它把进度条和结果接回来
        localStorage.setItem(COMPOSE_TASK_KEY, JSON.stringify({
            job_id: job.id, user: composeUser(), at: Date.now(),
        }));
        composeState.task = { id: job.id, status: "running", label: job.label };
        renderCompose();
        pollComposeTask(job.id);
    } catch (error) {
        composeState.busy = false;
        setStatus(`提交失败：${error.message}`, "err");
        if (go) { go.disabled = false; go.textContent = "生成预览"; }
    }
}

/** 轮询生成任务；完成后取回结果并渲染预览。 */
async function pollComposeTask(jobId) {
    for (let i = 0; i < 200; i += 1) {
        await new Promise((r) => setTimeout(r, 1500));
        let job = null;
        try {
            job = await api(`/api/jobs/get?id=${encodeURIComponent(jobId)}`);
        } catch (error) {
            // 任务过期（服务端只保留 10 分钟）或服务重启：明确告知，别让人干等
            composeState.busy = false;
            composeState.task = null;
            localStorage.removeItem(COMPOSE_TASK_KEY);
            setStatus("生成任务已失效，请重新生成", "err");
            renderCompose();
            return;
        }
        composeState.task = job;
        if (job.status === "running") {
            const secs = Math.round(((Date.now() / 1000) - (job.started_ts || 0)));
            const go = el("composeGo");
            if (go) go.textContent = `生成中 ${secs}s…`;
            continue;
        }
        // 结束
        composeState.busy = false;
        const box = job.result || {};
        if (box.result) {
            composeState.preview = box.result;
            localStorage.removeItem(COMPOSE_TASK_KEY);
            setStatus(`生成完成，用时约 ${
                Math.round((job.finished_ts || 0) - (job.started_ts || 0))} 秒`, "ok");
        } else {
            setStatus(`生成失败：${box.error || "未知原因"}`, "err");
        }
        renderCompose();
        return;
    }
}

async function publishCompose() {
    const preview = composeState.preview;
    if (!preview) return;
    const targets = [];
    document.querySelectorAll(".compose-target input:checked").forEach((box) => {
        if (box.dataset.scope === "global") targets.push({ scope: "global" });
        else targets.push({ scope: "team", team_id: box.dataset.team });
    });
    if (!targets.length) {
        setStatus("请至少选择一个发布目标", "err");
        return;
    }
    const title = (el("composeTitle") || {}).value || preview.title;
    try {
        const result = await postJson("/api/compose/publish", {
            user: composeUser(), title, content: preview.content, targets,
        });
        const ok = (result.published || []).length;
        const bad = (result.failed || []).length;
        if (bad) {
            setStatus(`已发布 ${ok} 处，${bad} 处失败：${result.failed[0].error}`, "warn");
        } else {
            setStatus(`已发布到 ${ok} 处`, "ok");
        }
        composeState.preview = null;
        composeState.selected.clear();
        await PAGES.compose();
    } catch (error) {
        setStatus(`发布失败：${error.message}`, "err");
    }
}

async function revokeCompose(payload) {
    const isBundle = Boolean(payload.bundle_id);
    if (!confirm(isBundle
        ? "撤回这个案例包的全部共享？内容会从所有目标空间删除。"
        : "撤回这一处共享？内容会从该空间删除。")) return;
    try {
        const result = await postJson("/api/compose/revoke", {
            user: composeUser(), ...payload,
        });
        const ok = (result.revoked || []).length;
        const bad = (result.failed || []).length;
        setStatus(bad ? `收回 ${ok} 处，${bad} 处失败` : result.note, bad ? "warn" : "ok");
        await PAGES.compose();
    } catch (error) {
        setStatus(`撤回失败：${error.message}`, "err");
    }
}

/** 刷新后恢复未完成的生成任务。 */
async function resumeComposeTask() {
    let saved = null;
    try {
        saved = JSON.parse(localStorage.getItem(COMPOSE_TASK_KEY) || "null");
    } catch (error) {
        saved = null;
    }
    if (!saved || !saved.job_id) return;
    if (saved.user && saved.user !== composeUser()) {
        localStorage.removeItem(COMPOSE_TASK_KEY);
        return;
    }
    try {
        const job = await api(`/api/jobs/get?id=${encodeURIComponent(saved.job_id)}`);
        if (job.status === "running") {
            composeState.busy = true;
            composeState.task = job;
            pollComposeTask(saved.job_id);
            return;
        }
        const box = job.result || {};
        if (box.result) composeState.preview = box.result;
        composeState.busy = false;
        composeState.task = job;
        localStorage.removeItem(COMPOSE_TASK_KEY);
    } catch (error) {
        localStorage.removeItem(COMPOSE_TASK_KEY);
    }
}
