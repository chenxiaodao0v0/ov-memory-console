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
    size: 10,
    query: "",
    selected: new Set(),      // 选中的案例 URI
    preview: null,            // 生成结果
    busy: false,
    bundles: [],              // 已发布的案例包
};

const COMPOSE_PAGE_SIZE = 10;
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
    const linked = composeState.cases
        .filter((c) => composeState.selected.has(c.uri))
        .reduce((sum, c) => sum + c.linked_count, 0);

    return `
        <div class="compose-wrap">
            <section class="compose-pick">
                <div class="compose-bar">
                    <input type="search" id="composeSearch" class="input"
                           placeholder="搜索案例名…" value="${esc(composeState.query)}">
                    <span class="hint">共 ${composeState.total} 个案例</span>
                </div>
                <div class="compose-list">
                    ${composeState.cases.length ? composeState.cases.map(caseRow).join("")
                        : '<div class="empty">没有匹配的案例</div>'}
                </div>
                ${composePagerHtml()}
            </section>

            <aside class="compose-side">
                <div class="compose-side-block">
                    <div class="compose-side-title">已选 ${chosen} 个案例</div>
                    <p class="hint">
                        ${chosen ? `将读取这 ${chosen} 个案例及其约 ${linked} 条关联经验`
                                 : "选一个案例开始。带「关联 N」的案例能生成更完整的内容"}
                    </p>
                </div>
                <div class="compose-side-block">
                    <label class="compose-label" for="composeInstruction">额外要求（可选）</label>
                    <textarea id="composeInstruction" class="input compose-textarea"
                              placeholder="例如：重点写 ACL 权限模型的选择依据"></textarea>
                </div>
                <button class="btn btn-primary compose-go" id="composeGo"
                        ${chosen && !composeState.busy ? "" : "disabled"}>
                    ${composeState.busy ? "生成中…" : "生成预览"}
                </button>
                ${composeState.task ? composeTaskHtml() : ""}
            </aside>
        </div>

        ${composeState.preview ? composePreviewHtml() : ""}
        ${composeBundlesHtml()}
    `;
}

function composeActionsHtml() {
    return `<button class="btn btn-sm" id="composeReload">刷新</button>`;
}

function caseRow(item) {
    const checked = composeState.selected.has(item.uri) ? "checked" : "";
    const badge = item.linked_count
        ? `<span class="compose-linked">关联 ${item.linked_count}</span>`
        : `<span class="compose-linked is-none">无关联</span>`;
    return `
        <label class="compose-item">
            <input type="checkbox" data-uri="${esc(item.uri)}" ${checked}>
            <span class="compose-item-main">
                <span class="compose-item-name">${esc(item.name)}</span>
                <span class="compose-item-sig">${esc(item.signature || "（无 Task Signature）")}</span>
            </span>
            ${badge}
        </label>
    `;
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

function composeBundlesHtml() {
    if (!composeState.bundles.length) return "";
    return `
        <section class="compose-bundles">
            <div class="compose-side-title">已发布的案例包</div>
            ${composeState.bundles.map((bundle) => {
                const active = bundle.targets.filter((t) => t.status !== "revoked");
                return `
                <div class="compose-bundle">
                    <div class="compose-bundle-head">
                        <span class="compose-bundle-name">${esc(bundle.title || "（未命名）")}</span>
                        <span class="hint">${esc((bundle.created_at || "").slice(0, 16))}
                            · 发到 ${bundle.targets.length} 处</span>
                    </div>
                    <ul class="compose-bundle-targets">
                        ${bundle.targets.map((t) => `
                            <li>
                                <span class="compose-scope">${t.scope === "global"
                                    ? "全员共享区" : "团队 " + esc(teamName(t.team_id))}</span>
                                ${t.status === "revoked"
                                    ? '<span class="compose-revoked">已撤销</span>'
                                    : `<span class="compose-active">生效中</span>
                                       <button class="btn btn-sm" data-revoke="${esc(t.share_id)}">撤回</button>`}
                            </li>`).join("")}
                    </ul>
                    ${active.length > 1 ? `
                        <button class="btn btn-sm" data-revoke-bundle="${esc(bundle.bundle_id)}">
                            全部撤回（${active.length} 处）
                        </button>` : ""}
                </div>`;
            }).join("")}
        </section>
    `;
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
            // 只刷新侧栏统计与按钮状态，避免整页重绘丢失输入
            const chosen = composeState.selected.size;
            const go = el("composeGo");
            if (go) {
                go.disabled = !chosen || composeState.busy;
                const hint = document.querySelector(".compose-side-block .hint");
                if (hint) {
                    const linked = composeState.cases
                        .filter((c) => composeState.selected.has(c.uri))
                        .reduce((s, c) => s + c.linked_count, 0);
                    hint.textContent = `将读取这 ${chosen} 个案例及其约 ${linked} 条关联经验`;
                }
            }
        };
    });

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

    document.querySelectorAll("[data-revoke]").forEach((btn) => {
        btn.onclick = () => revokeCompose({ share_id: btn.dataset.revoke });
    });
    document.querySelectorAll("[data-revoke-bundle]").forEach((btn) => {
        btn.onclick = () => revokeCompose({ bundle_id: btn.dataset.revokeBundle });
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
