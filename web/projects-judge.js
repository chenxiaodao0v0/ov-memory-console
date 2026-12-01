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

let BATCH_STATE = { last: null };
let PENDING = { total: 0, groups: [], labelled: [], loaded: false, error: "" };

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

/** 是否已有判定任务在跑：判定挪到服务端任务后，重复点只会提醒，不会起两个 */
function runningJudgeJob() {
    return Object.values(jobTracked || {}).find(
        (job) => job && job.kind === "judge" && job.status === "running") || null;
}

async function judgeAllProjects(options) {
    // 默认走增量：只判上次之后新增/变更的候选。全量要显式传 incremental:false
    const incremental = !options || options.incremental !== false;
    if (runningJudgeJob()) {
        setStatus("已有判定在跑，进度看右下角任务球", "warn");
        return;
    }
    paintBatchJudge('<div class="empty">判定中… 进度看右下角任务球</div>');
    setStatus(incremental ? "增量判定已开始，进度见右下角任务球"
        : "全量判定已开始，进度见右下角任务球");

    try {
        // 判定在服务端跑：切页/刷新都不会断，任务球里能一直看到进度
        const job = await runJob({ kind: "judge", incremental });
        trackJob(job, {
            onDone: async (done) => {
                const result = done.result || {};
                BATCH_STATE.last = {
                    judged: result.judged || 0,
                    rejected: result.rejected || 0,
                    mode: result.incremental ? "incremental(job)" : "full",
                    message: result.message || "",
                    stats: result.stats || {},
                };
                await refreshPending();
                paintBatchJudge();
                const failed = done.status === "failed";
                const reason = (done.errors && done.errors[0] && done.errors[0].error) || "";
                setStatus(failed ? `判定失败：${reason || "详情看任务球"}`
                    : `判定 ${result.judged || 0} 条，待归入 ${PENDING.total} 条`,
                    failed ? "err" : "ok");
            },
        });
    } catch (error) {
        paintBatchJudge(`<div class="notice err">判定启动失败：${esc(error.message)}</div>`);
        setStatus(`判定启动失败：${error.message}`, "err");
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
    // 候选是怎么筛出来的：候选少时这几项能直接看出是阈值、上限还是已有结论挡掉的
    const stats = last.stats || {};
    const parts = [];
    if (stats.matched) parts.push(`命中 ${stats.matched}`);
    if (stats.below_threshold) parts.push(`低于阈值 ${stats.below_threshold}`);
    if (stats.category_dropped) {
        // 公司配置只收过程型记忆：不写清楚，用户只会看到「候选怎么这么少」
        parts.push(`类别排除 ${stats.category_dropped}（只收 events / trajectories）`);
    }
    if (stats.skipped_pending) parts.push(`跳过已有结论 ${stats.skipped_pending}`);
    if (stats.search_failed_users) parts.push(`检索失败 ${stats.search_failed_users} 人`);
    const statsLine = parts.length ? parts.join(" · ") : "";
    return `<div class="batch-summary">
        <div class="batch-summary-main">
            <div class="batch-summary-title">批量判定${
                mode ? ` <span class="batch-mode">${mode}</span>` : ""}</div>
            <div class="batch-summary-line">${line}</div>
            ${statsLine ? `<div class="batch-summary-note">${statsLine}</div>` : ""}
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
