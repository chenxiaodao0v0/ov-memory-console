/* 项目记忆 · 批量判定与归入
 *
 * 判定（judge-all）只负责「判」：结论写进服务端待归入台账（project_decisions）。
 * 归入（apply-pending）只负责「写」：按台账重读正文、校验摘要后落盘，**不再调模型**。
 *
 * 这样反复点判定不会重复花钱，待归入的结论也不会因为水位推进而丢失，
 * 刷新页面 / 换台机器都能接着把上一轮的结论归入。
 *
 * 分轮只为了不让单个 HTTP 请求超时：把已判 URI 作为 skip 回传，循环到 pending=0。
 */

let BATCH_STATE = { running: false, controller: null, last: null };
let PENDING = { total: 0, groups: [], labelled: [], loaded: false, error: "" };

function cancelBatchJudge() {
    if (!BATCH_STATE.controller) return false;
    try { BATCH_STATE.controller.abort(); } catch (error) { /* 已结束 */ }
    BATCH_STATE.controller = null;
    BATCH_STATE.running = false;
    return true;
}

/** 两轮结果合并：计数相加、已判 URI 累积 */
function mergeBatchReports(base, next) {
    if (!base) return next;
    const stages = { ...(base.by_stage || {}) };
    Object.entries(next.by_stage || {}).forEach(([key, value]) => {
        stages[key] = (stages[key] || 0) + value;
    });
    return {
        ...next,
        judged: (base.judged || 0) + (next.judged || 0),
        rejected: (base.rejected || 0) + (next.rejected || 0),
        errors: (base.errors || 0) + (next.errors || 0),
        wrote: (base.wrote || 0) + (next.wrote || 0),
        queued: (base.queued || 0) + (next.queued || 0),
        elapsed_ms: (base.elapsed_ms || 0) + (next.elapsed_ms || 0),
        judged_uris: [...(base.judged_uris || []), ...(next.judged_uris || [])],
        by_stage: stages,
        pending: next.pending || 0,
        filtered: next.filtered || 0,
        mode: next.mode || base.mode,
        watermark: next.watermark || base.watermark,
        message: next.message || base.message,
    };
}

async function loadPending() {
    try {
        const data = await api("/api/projects/pending");
        PENDING = {
            total: data.total || 0,
            groups: data.groups || [],
            labelled: data.labelled || [],
            loaded: true,
            error: "",
        };
    } catch (error) {
        PENDING = { total: 0, groups: [], labelled: [], loaded: true, error: error.message };
    }
    return PENDING;
}

async function refreshPending() {
    await loadPending();
    paintBatchJudge();
}

async function judgeAllProjects(options) {
    // 默认走增量：只判上次之后新增/变更的候选。全量要显式传 incremental:false
    const incremental = !options || options.incremental !== false;
    cancelBatchJudge();
    const controller = new AbortController();
    BATCH_STATE.controller = controller;
    BATCH_STATE.running = true;
    const running = () => BATCH_STATE.controller === controller;

    BATCH_STATE.last = null;
    paintBatchJudge('<div class="empty">判定中… 检索预筛 → 每条记忆比对全部项目卡片</div>');
    setStatus("批量判定中…");

    const skip = new Set();
    try {
        for (let round = 0; round < 60; round += 1) {
            if (!running()) return;
            const part = await api("/api/projects/judge-all", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ apply: false, skip: [...skip], incremental }),
                signal: controller.signal,
            });
            if (!running()) return;
            (part.judged_uris || []).forEach((uri) => skip.add(uri));
            BATCH_STATE.last = mergeBatchReports(BATCH_STATE.last, part);
            paintBatchJudge();

            if (!part.pending) break;
            if (!part.judged && !(part.judged_uris || []).length) break;
            setStatus(`已判 ${BATCH_STATE.last.judged} 条，还剩 ${part.pending} 条…`);
        }
        if (running()) {
            BATCH_STATE.controller = null;
            BATCH_STATE.running = false;
        }
        await refreshPending();
        const last = BATCH_STATE.last || {};
        setStatus(last.judged
            ? `判定 ${last.judged} 条，待归入 ${PENDING.total} 条`
            : (last.message || "没有需要判定的记忆"), "ok");
    } catch (error) {
        if (error && error.name === "AbortError") return;
        if (!running()) return;
        BATCH_STATE.controller = null;
        BATCH_STATE.running = false;
        paintBatchJudge(`<div class="notice err">判定失败：${esc(error.message)}</div>`);
        setStatus(`判定失败：${error.message}`, "err");
    } finally {
        if (running()) {
            BATCH_STATE.controller = null;
            BATCH_STATE.running = false;
        }
    }
}

/** 左栏摘要卡（收件箱上方）：待归入条数 + 查看/归入 */
function batchSummaryHtml() {
    const total = PENDING.total || 0;
    const last = BATCH_STATE.last || {};
    const mode = last.mode ? (String(last.mode).startsWith("incremental") ? "增量" : "全量") : "";
    const note = last.message && !last.judged ? esc(last.message) : "";
    const line = total
        ? `待归入 ${total} 条${last.judged ? ` · 本次判 ${last.judged} 条` : ""}`
        : (last.judged ? `本次判 ${last.judged} 条 · 没有待归入` : "没有待归入的结论");
    return `<div class="batch-summary">
        <div class="batch-summary-main">
            <div class="batch-summary-title">批量判定${
                mode ? ` <span class="batch-mode">${mode}</span>` : ""}</div>
            <div class="batch-summary-line">${line}</div>
            ${note ? `<div class="batch-summary-note">${note}</div>` : ""}
        </div>
        <span class="grow"></span>
        ${total ? '<button class="btn btn-sm" id="openBatchDrawer">查看</button>' : ""}
        ${total ? '<button class="btn btn-sm btn-primary" id="batchApplyMini">归入</button>' : ""}
    </div>`;
}

function paintBatchJudge(html) {
    const host = el("batchJudgeHost");
    if (!host) return;
    if (typeof html === "string") {
        host.innerHTML = html;
        return;
    }
    if (PENDING.error) {
        host.innerHTML = `<div class="notice err">待归入读取失败：${esc(PENDING.error)}</div>`;
        return;
    }
    if (!PENDING.total && !(BATCH_STATE.last && BATCH_STATE.last.judged)) {
        host.innerHTML = "";
        return;
    }
    host.innerHTML = batchSummaryHtml();
    bindBatchButtons();
}

function pendingGroupsHtml() {
    const groups = (PENDING.groups || []).map((group) => {
        const rows = (group.items || []).map((item) => `<tr>
            <td class="mem-title">${esc(item.title)}
                ${item.reason ? `<div class="mem-title-en">${esc(item.reason)}</div>` : ""}</td>
            <td class="batch-score">${Number(item.confidence || 0).toFixed(2)}</td>
        </tr>`).join("");
        if (!rows) return "";
        return `<div class="proj-section">
            <div class="proj-label">${esc(group.project_name || group.project_id)}
                <span class="badge">${(group.items || []).length}</span></div>
            <table class="mem-table">${rows}</table>
        </div>`;
    }).join("");

    const labelled = (PENDING.labelled || []).map((group) => {
        const rows = (group.items || []).map((item) => `<tr>
            <td class="mem-title">${esc(item.title)}</td>
            <td>${group.landing_kind === "product" ? "产品空间" : "收件箱"}</td>
        </tr>`).join("");
        if (!rows) return "";
        return `<div class="proj-section">
            <div class="proj-label">判不出项目，落${
                group.landing_kind === "product" ? "产品空间" : "收件箱"}
                <span class="badge">${(group.items || []).length}</span></div>
            <table class="mem-table">${rows}</table>
        </div>`;
    }).join("");

    const body = groups + labelled;
    return body || '<div class="empty">没有待归入的记忆。</div>';
}

function batchJudgeEsc(event) {
    if (event.key === "Escape" && el("batchJudgeDrawer")) closeBatchJudgeDrawer();
}

function closeBatchJudgeDrawer() {
    const node = el("batchJudgeDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", batchJudgeEsc);
}

/** 完整待归入清单：抽屉里看，不再往项目卡片详情里塞 */
async function openBatchJudgeDrawer() {
    await loadPending();
    closeBatchJudgeDrawer();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "batchJudgeDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="batchJudgeMask"></div>
        <aside class="cmp-drawer-panel is-judge" role="dialog" aria-modal="true"
               aria-label="待归入的记忆">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">项目记忆</div>
                    <div class="cmp-drawer-title">待归入 ${PENDING.total} 条</div>
                    <div class="cmp-drawer-sub">归入按判定结论写盘，不再调模型</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="batchJudgeClose">关闭</button>
            </div>
            <div class="cmp-drawer-body">
                <div class="batch-judge">
                    <div class="panel-head">
                        <span class="grow"></span>
                        <button class="btn btn-sm" id="batchDiscardBtn">全部丢弃</button>
                        <button class="btn btn-sm btn-primary" id="batchApplyBtn"
                            ${PENDING.total ? "" : "disabled"}>全部归入</button>
                    </div>
                    ${pendingGroupsHtml()}
                </div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", batchJudgeEsc);
    el("batchJudgeMask").onclick = closeBatchJudgeDrawer;
    el("batchJudgeClose").onclick = closeBatchJudgeDrawer;
    bindBatchButtons();
}

async function applyPending() {
    const buttons = [el("batchApplyBtn"), el("batchApplyMini")].filter(Boolean);
    buttons.forEach((btn) => { btn.disabled = true; });
    setStatus("归入中…");
    try {
        const data = await api("/api/projects/apply-pending", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        });
        await refreshPending();
        await loadProjects();
        const parts = [`归入 ${data.applied || 0} 条`];
        if (data.stale) parts.push(`${data.stale} 条正文已变更需重判`);
        if (data.failed) parts.push(`${data.failed} 条失败`);
        if (data.remaining) parts.push(`还剩 ${data.remaining} 条`);
        setStatus(parts.join(" · "), data.failed ? "warn" : "ok");
        if (el("batchJudgeDrawer") && !PENDING.total) closeBatchJudgeDrawer();
    } catch (error) {
        setStatus(`归入失败：${error.message}`, "err");
    } finally {
        buttons.forEach((btn) => { btn.disabled = false; });
    }
}

async function discardPending() {
    if (!PENDING.total) return;
    if (!window.confirm(`丢弃 ${PENDING.total} 条待归入的判定结论？\n\n`
        + "只会丢掉结论，不动任何已落盘的记忆。")) return;
    try {
        const data = await api("/api/projects/discard-pending", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        });
        await refreshPending();
        setStatus(`已丢弃 ${data.discarded || 0} 条`, "ok");
        if (el("batchJudgeDrawer")) closeBatchJudgeDrawer();
    } catch (error) {
        setStatus(`丢弃失败：${error.message}`, "err");
    }
}

/** 每次渲染都要绑：漏绑就是「按钮在、点了没反应」 */
function bindBatchButtons() {
    const open = el("openBatchDrawer");
    if (open) open.onclick = openBatchJudgeDrawer;
    [el("batchApplyMini"), el("batchApplyBtn")].filter(Boolean).forEach((btn) => {
        btn.onclick = () => {
            if (BATCH_STATE.running) return;   // 判定运行中不重复触发
            applyPending();
        };
    });
    const discard = el("batchDiscardBtn");
    if (discard) discard.onclick = discardPending;
}
