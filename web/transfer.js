/* 会话搬运 —— 把一个用户的整个会话重放进另一个用户的会话并 commit
 *
 * 只有管理员能操作（后端校验，前端也隐藏入口）。
 * 搬运会消耗目标用户的模型额度，所以必须两步：先预览，再确认执行。
 */

const transferState = {
    fromUser: "",
    toUser: "",
    sessions: [],
    selected: "",
    preview: null,
    job: null,
    busy: false,
    history: [],
};

async function loadTransferUsers() {
    const data = await api("/api/users");
    return (data.users || []).map((u) => u.user_id);
}

async function loadTransferSessions(user) {
    if (!user) return [];
    const data = await api(`/api/transfer/sessions?user=${encodeURIComponent(user)}&limit=50`);
    return data.sessions || [];
}

async function loadTransferHistory() {
    const data = await api("/api/transfer/history");
    return data.transfers || [];
}

/** 当前登录人是不是管理员：搬运是跨用户操作，只有管理员可用 */
function transferIsAdmin() {
    return typeof isAdmin === "function" ? isAdmin() : false;
}

async function renderTransfer() {
    if (!transferIsAdmin()) {
        renderPage("transfer", '<div class="empty">只有管理员可以搬运会话</div>');
        return;
    }
    const users = await loadTransferUsers();
    if (!transferState.fromUser) {
        transferState.fromUser = composeUser() || users[0] || "";
    }
    if (!transferState.toUser) {
        transferState.toUser = users.find((u) => u !== transferState.fromUser) || "";
    }
    transferState.sessions = await loadTransferSessions(transferState.fromUser);
    transferState.history = await loadTransferHistory();
    renderPage("transfer", transferBodyHtml(users), transferActionsHtml());
    bindTransfer();
}

PAGES.transfer = renderTransfer;

function transferActionsHtml() {
    return `<button class="btn btn-sm" id="transferReload">刷新</button>`;
}

function transferBodyHtml(users) {
    const opts = (selected) => users.map((u) =>
        `<option value="${esc(u)}"${u === selected ? " selected" : ""}>${esc(u)}</option>`).join("");
    const src = transferState.sessions;
    return `
        <div class="transfer-wrap">
            <section class="transfer-pick">
                <div class="transfer-row">
                    <label class="transfer-label">源用户</label>
                    <select class="input" id="transferFrom">${opts(transferState.fromUser)}</select>
                    <label class="transfer-label">目标用户</label>
                    <select class="input" id="transferTo">${opts(transferState.toUser)}</select>
                </div>
                <div class="transfer-hint" id="transferCount">
                    共 ${src.length} 个会话，选一个有消息的搬过去
                </div>
                <div class="transfer-list">
                    ${src.length ? src.map(transferRow).join("")
                        : '<div class="empty">这个用户没有会话</div>'}
                </div>
            </section>
            <aside class="transfer-side">
                ${transferPreviewHtml()}
                <button class="btn btn-primary transfer-go" id="transferGo"
                        ${transferState.selected && transferState.toUser && !transferState.busy ? "" : "disabled"}>
                    ${transferState.busy ? "搬运中…" : "开始搬运"}
                </button>
                <div class="transfer-warn">
                    搬运会消耗「目标用户」的模型额度，并在其记忆里生成内容。
                    不可撤销，请确认目标用户无误。
                </div>
            </aside>
        </div>
        ${transferJobHtml()}
        ${transferHistoryHtml()}
    `;
}

function transferRow(s) {
    const checked = transferState.selected === s.session_id ? "checked" : "";
    const empty = s.message_count === 0;
    return `
        <label class="transfer-item${empty ? " is-empty" : ""}">
            <input type="radio" name="transferSession"
                   data-sid="${esc(s.session_id)}" ${checked} ${empty ? "disabled" : ""}>
            <span class="transfer-item-main">
                <span class="transfer-item-id">${esc(s.session_id)}</span>
                <span class="transfer-item-meta">
                    ${s.message_count} 条消息 · 已提交 ${s.commit_count} 次 · ${esc((s.updated_at || "").slice(0, 16))}
                </span>
            </span>
        </label>
    `;
}

function transferPreviewHtml() {
    const p = transferState.preview;
    if (!p) return '<div class="transfer-hint">选中会话后自动预览</div>';
    return `
        <div class="transfer-preview">
            <div class="transfer-side-title">预览</div>
            <ul class="transfer-stats">
                <li><span>原始消息</span><b>${p.total_raw}</b></li>
                <li><span>可搬运</span><b>${p.usable}</b></li>
                <li><span>工具摘要</span><b>${p.tool_calls ?? 0}</b></li>
                <li><span>隐私已遮罩</span><b>${p.privacy_masked}</b></li>
                <li><span>总字符</span><b>${p.total_chars}</b></li>
            </ul>
            ${p.truncated ? '<div class="notice warn">消息过多，只搬前 400 条</div>' : ""}
        </div>
    `;
}

function transferJobHtml() {
    const job = transferState.job;
    if (!job) return "";
    if (job.status === "running") {
        return `<section class="compose-task is-running">
            <span class="compose-task-dot"></span>
            <span class="compose-task-text">正在搬运并提交，后台继续跑，可离开本页</span>
        </section>`;
    }
    const box = job.result || {};
    const info = box.result || {};
    if (info.status) {
        return `<section class="compose-task is-done">
            <span class="compose-task-text">✅ 搬运完成：写入 ${esc(info.memory_write ?? 0)} 篇、
                改写 ${esc(info.memory_edit ?? 0)} 篇${info.error ? " · " + esc(info.error) : ""}</span>
            <button class="btn btn-sm" id="transferDropJob">关闭</button>
        </section>`;
    }
    return `<section class="compose-task is-failed">
        <span class="compose-task-text">❌ 搬运失败：${esc(box.error || "未知原因")}</span>
        <button class="btn btn-sm" id="transferDropJob">关闭</button>
    </section>`;
}

function transferHistoryHtml() {
    const rows = transferState.history;
    if (!rows.length) return "";
    return `
        <section class="transfer-history">
            <div class="transfer-side-title">最近搬运</div>
            <table class="transfer-table">
                <thead><tr>
                    <th>时间</th><th>来源 → 目标</th><th>会话</th>
                    <th>消息</th><th>写入</th><th>改写</th><th>状态</th>
                </tr></thead>
                <tbody>
                ${rows.map((r) => `
                    <tr>
                        <td>${esc((r.created_at || "").replace("T", " "))}</td>
                        <td>${esc(r.from_user)} → ${esc(r.to_user)}</td>
                        <td class="transfer-mono">${esc((r.session_id || "").slice(0, 28))}</td>
                        <td>${r.messages}</td>
                        <td>${r.memory_write}</td>
                        <td>${r.memory_edit}</td>
                        <td>${r.status === "completed" ? "✅" : r.status === "failed" ? "❌" : "⏳"}
                            ${r.error ? `<span class="transfer-err" title="${esc(r.error)}">!</span>` : ""}</td>
                    </tr>`).join("")}
                </tbody>
            </table>
        </section>
    `;
}

function bindTransfer() {
    const reload = el("transferReload");
    if (reload) reload.onclick = () => renderTransfer();

    const from = el("transferFrom");
    if (from) from.onchange = () => {
        transferState.fromUser = from.value;
        transferState.selected = "";
        transferState.preview = null;
        renderTransfer();
    };
    const to = el("transferTo");
    if (to) to.onchange = () => {
        transferState.toUser = to.value;
        const go = el("transferGo");
        if (go) go.disabled = !transferState.selected || !to.value;
    };

    document.querySelectorAll('input[name="transferSession"]').forEach((box) => {
        box.onchange = async () => {
            transferState.selected = box.dataset.sid;
            transferState.job = null;
            try {
                transferState.preview = await postJson("/api/transfer/preview", {
                    actor: composeUser(),
                    from_user: transferState.fromUser,
                    session_id: transferState.selected,
                });
            } catch (error) {
                transferState.preview = null;
                setStatus(`预览失败：${error.message}`, "err");
            }
            renderTransfer();
        };
    });

    const go = el("transferGo");
    if (go) go.onclick = startTransfer;
    const drop = el("transferDropJob");
    if (drop) drop.onclick = () => { transferState.job = null; renderTransfer(); };
}

async function startTransfer() {
    if (!transferState.selected || !transferState.toUser) return;
    const msg = `确认把 ${transferState.fromUser} 的会话搬运给 ${transferState.toUser}？\n`
        + "会在目标用户的记忆里生成新内容，并消耗其模型额度。";
    if (!confirm(msg)) return;
    transferState.busy = true;
    renderTransfer();
    try {
        const r = await postJson("/api/transfer/start", {
            actor: composeUser(),
            from_user: transferState.fromUser,
            to_user: transferState.toUser,
            session_id: transferState.selected,
        });
        transferState.job = { id: r.id, status: "running", result: null };
        pollTransfer(r.id);
    } catch (error) {
        transferState.busy = false;
        setStatus(`搬运失败：${error.message}`, "err");
        renderTransfer();
    }
}

async function pollTransfer(jobId) {
    for (let i = 0; i < 120; i += 1) {
        await new Promise((r) => setTimeout(r, 5000));
        let job = null;
        try {
            job = await api(`/api/jobs/get?id=${encodeURIComponent(jobId)}`);
        } catch (error) {
            transferState.busy = false;
            transferState.job = { status: "failed", result: { error: "任务已失效" } };
            renderTransfer();
            return;
        }
        transferState.job = job;
        if (job.status === "running") {
            renderTransfer();
            continue;
        }
        transferState.busy = false;
        transferState.history = await loadTransferHistory();
        renderTransfer();
        return;
    }
}
