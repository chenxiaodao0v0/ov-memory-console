/* 记忆冲突裁决（管理员）
 *
 * 普通成员遇到与他人内容的冲突、自己又没有写权限时，只能选「提交管理员裁决」。
 * 原来那条路径只落一个 JSON，谁都看不到。这里给管理员一个处理入口：
 *   待裁决列表 → 对比双方内容 → 批准（代用户分享）/ 驳回（写明原因）
 */

let arbitrationState = { items: [], filter: "pending", current: null };

/** 页面入口，注册到 PAGES */
async function renderArbitrationPage() {
    const data = await api("/api/arbitration?status=" + encodeURIComponent(arbitrationState.filter));
    arbitrationState.items = data.items || [];
    const actions = `
        <select id="arbFilter" class="select-sm">
            <option value="pending"${arbitrationState.filter === "pending" ? " selected" : ""}>待裁决</option>
            <option value="approved"${arbitrationState.filter === "approved" ? " selected" : ""}>已批准</option>
            <option value="rejected"${arbitrationState.filter === "rejected" ? " selected" : ""}>已驳回</option>
            <option value="all"${arbitrationState.filter === "all" ? " selected" : ""}>全部</option>
        </select>
        <button class="btn btn-sm" id="arbRefresh">刷新</button>`;
    renderPage("arbitration", arbitrationBodyHtml(data), actions);

    el("arbFilter").onchange = () => {
        arbitrationState.filter = el("arbFilter").value;
        renderArbitrationPage();
    };
    el("arbRefresh").onclick = () => renderArbitrationPage();
    bindArbitrationRows();
}

function arbitrationBodyHtml(data) {
    const items = data.items || [];
    const pending = data.pending || 0;
    if (!items.length) {
        return `<div class="notice ok">${pending
            ? `暂无该状态的记录（待裁决 ${pending} 条）`
            : "没有待裁决的冲突。成员分享时遇到与他人内容冲突，可选择「提交管理员裁决」送到这里。"}</div>`;
    }
    return `<div class="arb-summary">待裁决 <b>${pending}</b> 条，当前显示 ${items.length} 条</div>
        ${items.map(arbitrationCardHtml).join("")}`;
}

function arbitrationCardHtml(item) {
    const kind = item.relation === "needs_review" ? "待裁决" : "标注并存";
    const status = item.status || "pending";
    const statusText = { pending: "待处理", approved: "已批准", rejected: "已驳回" }[status] || status;
    const cls = status === "approved" ? "is-ok" : status === "rejected" ? "is-err" : "is-pending";
    const targets = (item.targets || []).map((t) =>
        `<div class="arb-target">${esc(String(t).split("/").pop())}</div>`).join("");
    const canDecide = status === "pending" && item.relation === "needs_review";
    const decided = status !== "pending"
        ? `<div class="arb-decided">${esc(item.decided_at || "")} 由 ${esc(item.decided_by || "")} ${statusText}${item.decision_note ? `：${esc(item.decision_note)}` : ""}</div>`
        : "";
    return `<div class="arb-card" data-arb="${esc(item.id)}">
        <div class="arb-head">
            <span class="arb-kind">${esc(kind)}</span>
            <button class="arb-name" data-arb-view="${esc(item.id)}">${esc(String(item.uri || "").split("/").pop())}</button>
            <span class="arb-user">来自 ${esc(item.user || "")}</span>
            <span class="grow"></span>
            <span class="arb-status ${cls}">${statusText}</span>
            <span class="arb-time">${esc(String(item.time || "").slice(0, 16).replace("T", " "))}</span>
        </div>
        <div class="arb-targets">
            ${kindsSummary(item)}
            与 ${targets || "<i>（无对手方）</i>"} 冲突
        </div>
        ${decided}
        ${canDecide ? `<div class="arb-actions">
            <button class="btn btn-sm" data-arb-view="${esc(item.id)}">查看对比</button>
            <button class="btn btn-sm btn-primary" data-arb-approve="${esc(item.id)}">批准分享</button>
            <button class="btn btn-sm" data-arb-reject="${esc(item.id)}">驳回</button>
        </div>` : ""}
        <div class="arb-detail" id="arbDetail-${esc(item.id)}" hidden></div>
    </div>`;
}

/** 重复 / 矛盾的数量徽章 */
function kindsSummary(item) {
    const dup = item.duplicate_count || 0;
    const div = item.divergence_count || 0;
    const parts = [];
    if (div) parts.push(`<span class="arb-kind is-divergence">结论相反 ${div}</span>`);
    if (dup) parts.push(`<span class="arb-kind is-duplicate">内容重复 ${dup}</span>`);
    return parts.join(" ");
}

function bindArbitrationRows() {
    document.querySelectorAll("[data-arb-view]").forEach((btn) => {
        btn.onclick = () => openArbitrationDetail(btn.dataset.arbView);
    });
    document.querySelectorAll("[data-arb-approve]").forEach((btn) => {
        btn.onclick = () => decideArbitration(btn.dataset.arbApprove, "approve");
    });
    document.querySelectorAll("[data-arb-reject]").forEach((btn) => {
        btn.onclick = () => decideArbitration(btn.dataset.arbReject, "reject");
    });
}

/** 展开双方正文对比 */
async function openArbitrationDetail(id) {
    const box = el(`arbDetail-${id}`);
    if (!box) return;
    if (!box.hidden) {
        box.hidden = true;
        return;
    }
    box.hidden = false;
    box.innerHTML = '<div class="hint">加载中…</div>';
    try {
        const data = await api(`/api/arbitration/detail?id=${encodeURIComponent(id)}`);
        const panel = (src, label) => {
            if (!src) return "";
            // 正文按 Markdown 渲染（原样显示 ## 标题和 - 列表很粗糙）
            const body = src.error
                ? `<div class="notice err">${esc(src.error)}</div>`
                : `<div class="md-body">${renderMarkdown(src.content || "")}</div>`;
            // 类型决定这条该怎么看：重复看措辞，矛盾看结论
            const badge = src.kind === "divergence"
                ? '<span class="arb-kind is-divergence">结论相反</span>'
                : src.kind === "duplicate"
                    ? '<span class="arb-kind is-duplicate">内容重复</span>'
                    : "";
            return `<div class="arb-pane">
                <div class="arb-pane-head">${badge}<span class="arb-pane-label">${esc(label)}：${esc(src.name)}</span></div>
                ${body}
            </div>`;
        };
        box.innerHTML = `<div class="arb-compare">
            ${panel(data.source, "待分享")}
            ${(data.targets || []).map((t, i) => panel(t,
                t.kind === "divergence" ? `对手方 ${i + 1}（结论相反）`
                    : t.kind === "duplicate" ? `对手方 ${i + 1}（内容重复）`
                        : `对手方 ${i + 1}`)).join("")}
        </div>`;
    } catch (error) {
        box.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

/** 批准 / 驳回 */
async function decideArbitration(id, action) {
    const label = action === "approve" ? "批准并替他分享" : "驳回";
    let note = "";
    if (action === "reject") {
        note = window.prompt(`驳回理由（会记入记录，便于成员理解）：`, "") || "";
        if (note === null) return;
    } else if (!window.confirm(`确认${label}？会以该成员身份写入共享区。`)) {
        return;
    }
    try {
        const data = await api("/api/arbitration/decide", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, action, note, actor: state.user || "admin" }),
        });
        setStatus(action === "approve" ? "已批准并完成分享" : "已驳回", "ok");
        await renderArbitrationPage();
        updateArbitrationBadge();
        return data;
    } catch (error) {
        setStatus(`处理失败：${error.message}`, "err");
    }
}

/** 导航红点：待裁决数量 */
async function updateArbitrationBadge() {
    const badge = el("arbBadge");
    if (!badge) return;
    try {
        const data = await api("/api/arbitration/stats");
        const n = data.pending || 0;
        badge.textContent = n ? String(n) : "";
        badge.hidden = !n;
    } catch (error) {
        badge.hidden = true;
    }
}

PAGES.arbitration = renderArbitrationPage;
