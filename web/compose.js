/* 案例分享 —— 选案例 + 关联经验 → 提炼成自包含文档 → 分享到选定空间
 *
 * 账号隔离：只展示和操作 currentUser 自己的案例，界面上没有切账号入口。
 * 提炼与分享分两步，提炼结果必须人工过目后才允许写入团队/全员目录。
 */

const composeState = {
    cases: [],
    total: 0,
    page: 1,
    pages: 1,
    size: 10,
    query: "",
    picked: "",               // 选中的案例 URI（单选：一次只分享一个案例）
    preview: null,            // 生成结果
    busy: false,
    bundles: [],              // 已分享的文档
    instruction: "",          // 额外要求（重绘时保留，避免输入丢失）
    refreshOnce: false,       // 「刷新」按钮：强制绕过服务端清单缓存
};

const COMPOSE_PAGE_SIZES = [10, 20, 50];
const COMPOSE_PAGE_SIZE = 10;
// 生成任务的本地记录：刷新页面后据此恢复进度与结果
const COMPOSE_TASK_KEY = "ov.compose.task";
// 生成结果保留 10 分钟：与服务端任务保留期一致，刷新/切页回来还能看
const COMPOSE_PREVIEW_KEY = "ov.compose.preview";
const COMPOSE_PREVIEW_TTL_MS = 10 * 60 * 1000;

function saveComposePreview(preview) {
    try {
        if (!preview) {
            localStorage.removeItem(COMPOSE_PREVIEW_KEY);
            return;
        }
        localStorage.setItem(COMPOSE_PREVIEW_KEY,
            JSON.stringify({ preview, at: Date.now() }));
    } catch (error) {
        /* 存不下就算了，内存里还有 */
    }
}

function loadComposePreview() {
    try {
        const saved = JSON.parse(localStorage.getItem(COMPOSE_PREVIEW_KEY) || "null");
        if (!saved || !saved.preview) return null;
        if (Date.now() - (saved.at || 0) > COMPOSE_PREVIEW_TTL_MS) {
            localStorage.removeItem(COMPOSE_PREVIEW_KEY);
            return null;
        }
        return saved.preview;
    } catch (error) {
        localStorage.removeItem(COMPOSE_PREVIEW_KEY);
        return null;
    }
}

function clearComposePreview() {
    composeState.preview = null;
    localStorage.removeItem(COMPOSE_PREVIEW_KEY);
}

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
    if (composeState.refreshOnce) {
        params.set("refresh", "1");
        composeState.refreshOnce = false;
    }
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
    if (!composeState.preview) composeState.preview = loadComposePreview();
    renderPage("compose", composeBodyHtml(), composeActionsHtml());
    bindCompose();
}

PAGES.compose = renderCompose;

function composeBodyHtml() {
    const hasPicked = Boolean(composeState.picked);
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
                    <span class="hint">点案例可展开详情</span>
                </div>
                <div class="compose-list">
                    ${composeState.cases.length ? composeState.cases.map(caseRow).join("")
                        : `<div class="empty">没有匹配的案例${composeState.query
                            ? `（关键词「${esc(composeState.query)}」只匹配文件名）` : ""}</div>`}
                </div>
                ${composePagerHtml()}
            </section>

            <aside class="compose-side">
                <div class="compose-side-block" id="composePickedBlock">
                    ${composePickedHtml()}
                </div>
                <div class="compose-side-block">
                    <label class="compose-label" for="composeInstruction">额外要求（可选）</label>
                    <textarea id="composeInstruction" class="input compose-textarea"
                              placeholder="例如：重点写 ACL 权限模型的选择依据">${esc(composeState.instruction)}</textarea>
                </div>
                <button class="btn btn-primary compose-go" id="composeGo"
                        ${hasPicked && !composeState.busy ? "" : "disabled"}>
                    ${composeState.busy ? "提炼中…" : "提炼并分享"}
                </button>
                ${composeState.preview ? `<button class="btn compose-go" id="composePreviewOpen">
                    查看提炼结果 <span class="hint">10 分钟内有效</span>
                </button>` : ""}
                <div id="composeTaskSlot">${composeState.task ? composeTaskHtml() : ""}</div>
                <div class="compose-side-block">
                    <div class="compose-side-title">已分享
                        <span class="hint">${composeState.bundles.length
                            ? `${composeState.bundles.length} 份 · 点击看详情` : "还没有分享"}</span>
                    </div>
                    ${composeState.bundles.length
                        ? `<div class="compose-bundle-scroll">${composeState.bundles.map(composeBundleHtml).join("")}</div>`
                        : '<div class="hint">提炼出文档后选分享空间，分享过的文档会出现在这里。</div>'}
                </div>
            </aside>
        </div>

    `;
}

function composeActionsHtml() {
    return `<button class="btn btn-sm" id="composeReload">刷新</button>`;
}

function caseRow(item) {
    const picked = composeState.picked === item.uri;
    const badge = item.linked_count
        ? `<span class="compose-linked">关联 ${item.linked_count}</span>`
        : `<span class="compose-linked is-none">无关联</span>`;
    const sharedBadge = item.shared
        ? '<span class="compose-shared" title="这个案例已经生成文档并分享到全员共享区">已分享</span>'
        : "";
    return `
        <div class="compose-item${picked ? " is-picked" : ""}" data-case-uri="${esc(item.uri)}"
             title="点击选中；要看内容点右侧「详情」">
            <label class="compose-radio-hit" title="选择这个案例">
                <input type="radio" name="composeCase" data-uri="${esc(item.uri)}"
                       ${picked ? "checked" : ""} aria-label="选择这个案例">
            </label>
            <span class="compose-item-main">
                <span class="compose-item-name">${esc(item.name)}</span>
                <span class="compose-item-sig">${esc(item.signature || "（无 Task Signature）")}</span>
            </span>
            <span class="compose-item-side">
                ${sharedBadge}
                ${badge}
                ${item.mtime ? `<span class="compose-item-date">${esc(fmtTime(item.mtime))}</span>` : ""}
            </span>
            <button type="button" class="compose-item-detail" data-detail="${esc(item.uri)}"
                    title="查看案例内容">详情</button>
        </div>
    `;
}

/** 右栏「当前案例」块：换选时只重绘这一块，不动 textarea */
function pickedCase() {
    return composeState.cases.find((c) => c.uri === composeState.picked) || null;
}

function composePickedHtml() {
    const item = pickedCase();
    if (!item) {
        return `
            <div class="compose-side-title">当前案例<span class="hint">未选择</span></div>
            <div class="hint">在左边点一个案例（点标题看详情）。一次分享一个案例，
                带「关联 N」的会连同关联经验一起整理。</div>`;
    }
    return `
        <div class="compose-side-title">当前案例
            <button class="compose-link" id="composeCaseOpen">看详情</button>
        </div>
        <div class="compose-picked-case" title="${esc(item.uri)}">${esc(item.name)}</div>
        ${item.shared
            ? '<div class="hint">这个案例已分享过；重新提炼会生成新文档，旧文档可在「已分享」里撤回</div>'
            : ""}
        <div class="hint">${item.linked_count
            ? `${item.linked_count} 条关联经验会一起读入`
            : "这个案例没有关联经验，只整理案例本身"}</div>`;
}

function paintComposePicked() {
    const block = el("composePickedBlock");
    if (block) block.innerHTML = composePickedHtml();
    const open = el("composeCaseOpen");
    if (open) open.onclick = () => openComposeCase(composeState.picked);
    const go = el("composeGo");
    if (go) go.disabled = !composeState.picked || composeState.busy;
    document.querySelectorAll(".compose-item").forEach((node) => {
        node.classList.toggle("is-picked", node.dataset.caseUri === composeState.picked);
    });
    document.querySelectorAll(".compose-item input[type=radio]").forEach((box) => {
        box.checked = box.dataset.uri === composeState.picked;
    });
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
                <span class="compose-task-text">正在提炼案例文档（${esc(task.label || "")}）</span>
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
                <div class="compose-side-title">分享到</div>
                <span class="compose-target-fixed">全员共享区</span>
                <span class="hint">同事都能看到；团队空间暂未开放</span>
            </div>
            <div class="compose-preview-actions">
                <button class="btn btn-sm" id="composeRegen">重新提炼</button>
                <button class="btn btn-primary" id="composePublish">分享到全员共享区</button>
                <button class="btn btn-sm" id="composeDiscard">放弃</button>
            </div>
        </section>
    `;
}

/* ---------- 渲染：已分享（可撤回） ---------- */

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
    if (reload) reload.onclick = () => {
        composeState.refreshOnce = true;
        PAGES.compose();
    };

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

    // 单选：整行都能点选中（命中区大）；看内容点行尾「详情」按钮
    document.querySelectorAll(".compose-item").forEach((row) => {
        const box = row.querySelector("input[type=radio]");
        box.onchange = () => {
            composeState.picked = row.dataset.caseUri;
            paintComposePicked();
        };
        row.onclick = (event) => {
            if (event.target.closest("input")) return;
            const detail = event.target.closest("[data-detail]");
            if (detail) {
                event.stopPropagation();
                openComposeCase(detail.dataset.detail);
                return;
            }
            if (composeState.picked === row.dataset.caseUri) return;
            composeState.picked = row.dataset.caseUri;
            paintComposePicked();
        };
    });

    const size = el("composeSize");
    if (size) size.onchange = () => {
        composeState.size = Number(size.value) || COMPOSE_PAGE_SIZE;
        composeState.page = 1;
        PAGES.compose();
    };

    const openCase = el("composeCaseOpen");
    if (openCase) openCase.onclick = () => openComposeCase(composeState.picked);
    const openPreview = el("composePreviewOpen");
    if (openPreview) openPreview.onclick = openComposePreviewDrawer;

    const instruction = el("composeInstruction");
    if (instruction) {
        instruction.value = composeState.instruction || instruction.value;
        instruction.oninput = () => {
            composeState.instruction = instruction.value;
        };
    }

    const go = el("composeGo");
    if (go) go.onclick = startCompose;

    const view = el("composeView");
    if (view) view.onclick = openComposePreviewDrawer;
    const drop = el("composeDropTask");
    if (drop) drop.onclick = () => {
        composeState.task = null;
        localStorage.removeItem(COMPOSE_TASK_KEY);
        renderCompose();
    };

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

let composeTicker = null;

/** 生成任务每秒更新一下已用时间（只改文字，不重绘页面、不轮询接口） */
function startComposeTicker() {
    stopComposeTicker();
    composeTicker = setInterval(() => {
        const task = composeState.task;
        if (!task || task.status !== "running") { stopComposeTicker(); return; }
        const secs = Math.round((Date.now() / 1000) - (task.started_ts || 0));
        const node = document.querySelector("#composeTaskSlot .compose-task-time");
        const go = el("composeGo");
        if (node) node.textContent = `${secs}s`;
        if (go && isOnComposePage()) go.textContent = `提炼中 ${secs}s…`;
    }, 1000);
}

function stopComposeTicker() {
    if (composeTicker) {
        clearInterval(composeTicker);
        composeTicker = null;
    }
}

/** 任务结束（由悬浮球回调）：取回结果，**不跳页面、不把结果铺到页面底部** */
function onComposeJobDone(job) {
    composeState.busy = false;
    composeState.task = job;
    stopComposeTicker();
    localStorage.removeItem(COMPOSE_TASK_KEY);
    const box = job.result || {};
    if (box.result) {
        composeState.preview = box.result;
        saveComposePreview(box.result);
        const cost = Math.round((job.finished_ts || 0) - (job.started_ts || 0));
        setStatus(`提炼完成（${cost}s）：点右下角悬浮球 →「查看」看结果`, "ok");
    } else {
        setStatus(`提炼失败：${box.error || "未知原因"}`, "err");
    }
    if (isOnComposePage()) {
        paintComposeTask();
        const go = el("composeGo");
        if (go) {
            go.disabled = !composeState.picked;
            go.textContent = "提炼并分享";
        }
    }
}

/** 只重绘侧栏任务条，不重新拉列表（避免"突然跳回页面"） */
function paintComposeTask() {
    const slot = el("composeTaskSlot");
    if (!slot) return;
    slot.innerHTML = composeState.task ? composeTaskHtml() : "";
    const view = el("composeView");
    if (view) view.onclick = openComposePreviewDrawer;
    const drop = el("composeDropTask");
    if (drop) drop.onclick = () => {
        composeState.task = null;
        localStorage.removeItem(COMPOSE_TASK_KEY);
        paintComposeTask();
    };
}

async function startCompose() {
    const caseUri = composeState.picked;
    if (!caseUri) {
        setStatus("请先选一个案例", "warn");
        return;
    }
    composeState.busy = true;
    composeState.task = null;
    closeComposePreviewDrawer();
    const go = el("composeGo");
    if (go) { go.disabled = true; go.textContent = "提交中…"; }
    try {
        const job = await postJson("/api/compose/start", {
            user: composeUser(),
            case_uri: caseUri,
            instruction: composeState.instruction
                || (el("composeInstruction") || {}).value || "",
        });
        // 记到本地：刷新后靠它把进度条和结果接回来
        localStorage.setItem(COMPOSE_TASK_KEY, JSON.stringify({
            job_id: job.id, user: composeUser(), at: Date.now(),
        }));
        composeState.task = job;
        // 进任务悬浮球：进度、完成涟漪、点「查看」弹结果都在球里
        trackJob(job, { onDone: onComposeJobDone, onOpen: openComposePreviewDrawer });
        startComposeTicker();
        if (isOnComposePage()) {
            paintComposeTask();
            if (go) { go.disabled = true; go.textContent = "提炼中…"; }
        }
        setStatus("已提交提炼任务，进度见右下角悬浮球");
    } catch (error) {
        composeState.busy = false;
        setStatus(`提交失败：${error.message}`, "err");
        if (go) { go.disabled = false; go.textContent = "提炼并分享"; }
    }
}

async function publishCompose() {
    const preview = composeState.preview;
    if (!preview) {
        setStatus("这份文档已经分享过了，可在右侧「已分享」里查看", "warn");
        return;
    }
    // 目前只支持全员共享区（团队空间暂未开放）
    const targets = [{ scope: "global" }];
    const title = (el("composeTitle") || {}).value || preview.title;
    const button = el("composePublish");
    if (button) {
        button.disabled = true;
        button.classList.add("is-loading");
        button.textContent = "分享中…";
    }
    setStatus("正在分享到全员共享区…");
    try {
        const result = await postJson("/api/compose/publish", {
            user: composeUser(), title, content: preview.content, targets,
            // 让后端记下「这个案例 → 这份文档」，案例列表才能标「已分享」
            case_uri: composeState.picked || preview.case_uri || "",
        });
        const ok = (result.published || []).length;
        const bad = (result.failed || []).length;
        if (bad) {
            setStatus(`分享失败：${result.failed[0].error}`, "err");
            return;
        }
        setStatus(`已分享到全员共享区（${ok} 份）`, "ok");
        // 分享完成后：结果和任务卡都没有存在意义了，一起收掉
        const jobId = composeState.task && composeState.task.id;
        if (jobId) untrackJob(jobId);
        composeState.task = null;
        localStorage.removeItem(COMPOSE_TASK_KEY);
        clearComposePreview();
        composeState.picked = "";
        closeComposePreviewDrawer();
        await PAGES.compose();
    } catch (error) {
        setStatus(`分享失败：${error.message}`, "err");
    } finally {
        const fresh = el("composePublish");
        if (fresh) {
            fresh.disabled = false;
            fresh.classList.remove("is-loading");
            fresh.textContent = "分享到全员共享区";
        }
    }
}

async function revokeCompose(payload) {
    const isBundle = Boolean(payload.bundle_id);
    if (!confirm(isBundle
        ? "撤回这份文档的全部分享？内容会从所有目标空间删除。"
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
            trackJob(job, { onDone: onComposeJobDone, onOpen: openComposePreviewDrawer });
            startComposeTicker();
            return;
        }
        const box = job.result || {};
        if (box.result) {
            composeState.preview = box.result;
            saveComposePreview(box.result);
        }
        composeState.busy = false;
        composeState.task = job;
        localStorage.removeItem(COMPOSE_TASK_KEY);
    } catch (error) {
        localStorage.removeItem(COMPOSE_TASK_KEY);
    }
}
