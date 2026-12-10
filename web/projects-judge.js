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
// 待归入的勾选（按 URI）：归入/丢弃都支持「只处理选中的几条」
const BATCH_PICKS = new Set();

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
        // 已归入/已丢弃的条目要自动从勾选里消失，否则计数会一直虚高
        const alive = new Set();
        (data.groups || []).forEach((g) => (g.items || []).forEach((i) => alive.add(i.uri)));
        (data.labelled || []).forEach((g) => (g.items || []).forEach((i) => alive.add(i.uri)));
        [...BATCH_PICKS].forEach((uri) => { if (!alive.has(uri)) BATCH_PICKS.delete(uri); });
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
                if (failed) {
                    setStatus(`判定失败：${reason || "详情看任务球"}`, "err");
                    return;
                }
                // 「判了多少」和「多少条不落档」是两个数：不说清，用户会以为
                // 判 100 条只归入 30 条是丢数据。
                const skippedNoHome = result.rejected || 0;
                const parts = [`判定 ${result.judged || 0} 条`];
                if (skippedNoHome) parts.push(`无归属不落档 ${skippedNoHome} 条`);
                parts.push(`待归入 ${PENDING.total} 条`);
                setStatus(parts.join(" · "), "ok");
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
    // 「无归属」= 模型判不出项目，也没有客户/产品线索 → 不归集、不落档。
    // 单独列出来，否则「判 20 条只有 3 条待归入」看着像丢了 17 条。
    const noHome = last.rejected || 0;
    const judgedText = last.judged
        ? `本次判 ${last.judged} 条${noHome ? ` · 无归属不落档 ${noHome} 条` : ""}` : "";
    const line = total
        ? `待归入 ${total} 条${judgedText ? ` · ${judgedText}` : ""}`
        : (last.judged ? `${judgedText} · 没有待归入` : "没有待归入的结论");
    // 候选是怎么筛出来的：候选少时这几项能直接看出是阈值、上限还是已有结论挡掉的
    const stats = last.stats || {};
    const parts = [];
    if (stats.matched) parts.push(`检索候选 ${stats.matched}`);
    if (stats.below_threshold) parts.push(`低于相似度阈值 ${stats.below_threshold}`);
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

/** 一行待归入：勾选框 + 标题 + 附加列 + 单条归入 */
function pendingRowHtml(item, extraCells) {
    const checked = BATCH_PICKS.has(item.uri) ? " checked" : "";
    return `<tr>
        <td class="batch-pick-cell">
            <input type="checkbox" class="batch-pick" data-pick-uri="${esc(item.uri)}"${checked}>
        </td>
        <td class="mem-title">${esc(item.title)}
            ${item.reason ? `<div class="mem-title-en">${esc(item.reason)}</div>` : ""}</td>
        ${extraCells}
        <td class="batch-row-ops">
            <button class="btn btn-sm" data-apply-one="${esc(item.uri)}"
                title="只归入这一条">归入</button></td>
    </tr>`;
}

function pendingGroupsHtml() {
    const head = '<thead><tr><th class="batch-pick-cell"></th><th>标题</th>'
        + '<th>%s</th><th class="batch-row-ops">操作</th></tr></thead>';

    const groups = (PENDING.groups || []).map((group) => {
        const rows = (group.items || []).map((item) => pendingRowHtml(item,
            `<td class="batch-score">${Number(item.confidence || 0).toFixed(2)}</td>`)).join("");
        if (!rows) return "";
        return `<div class="proj-section">
            <div class="proj-label">${esc(group.project_name || group.project_id)}
                <span class="badge">${(group.items || []).length}</span>
                <span class="hint">归入后写入该项目的记忆目录</span></div>
            <table class="mem-table">${head.replace("%s", "置信度")}${rows}</table>
        </div>`;
    }).join("");

    const labelled = (PENDING.labelled || []).map((group) => {
        const isDrop = group.landing_kind === "drop";
        const rows = (group.items || []).map((item) => pendingRowHtml(item,
            `<td>${isDrop ? "无归属（不落档）" : "收件箱"}</td>`)).join("");
        if (!rows) return "";
        const title = isDrop
            ? "无归属：判不出项目也没有客户，归入时自动跳过"
            : "判不出项目但有关键客户，落收件箱";
        return `<div class="proj-section">
            <div class="proj-label">${title}
                <span class="badge">${(group.items || []).length}</span></div>
            <table class="mem-table">${head.replace("%s", "落点")}${rows}</table>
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
                    <div class="cmp-drawer-sub">归入按判定结论写盘，不再调模型；
                        无归属（判不出项目也没有客户/产品线索）的记忆不会落档，
                        也不在这里</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="batchJudgeClose">关闭</button>
            </div>
            <div class="cmp-drawer-body">
                <div class="batch-judge">
                    <div class="panel-head batch-pick-bar">
                        <label class="batch-pick-all">
                            <input type="checkbox" id="batchPickAll"> 全选
                        </label>
                        <span class="hint" id="batchPickCount">未选</span>
                        <span class="grow"></span>
                        <button class="btn btn-sm" id="batchDiscardPicked" disabled>丢弃选中</button>
                        <button class="btn btn-sm" id="batchApplyPicked" disabled>归入选中</button>
                    </div>
                    ${pendingGroupsHtml()}
                    <div class="panel-head batch-foot">
                        <span class="grow"></span>
                        <button class="btn btn-sm" id="batchDiscardBtn">全部丢弃</button>
                        <button class="btn btn-sm btn-primary" id="batchApplyBtn"
                            ${PENDING.total ? "" : "disabled"}>全部归入</button>
                    </div>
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

async function applyPending(uris) {
    // uris 为空 = 全部归入；给了就是「只归入这几条」
    const subset = Array.isArray(uris) && uris.length ? uris : null;
    const buttons = [el("batchApplyBtn"), el("batchApplyMini"),
                     el("batchApplyPicked")].filter(Boolean);
    buttons.forEach((btn) => { btn.disabled = true; });
    setStatus(subset ? `归入选中的 ${subset.length} 条…` : "归入中…");
    try {
        const data = await api("/api/projects/apply-pending", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(subset ? { uris: subset } : {}),
        });
        (subset || []).forEach((uri) => BATCH_PICKS.delete(uri));
        await refreshPending();
        await loadProjects();
        const parts = [`归入 ${data.applied || 0} 条`];
        if (data.skipped) parts.push(`无归属跳过 ${data.skipped} 条`);
        if (data.stale) parts.push(`${data.stale} 条正文已变更需重判`);
        if (data.failed) parts.push(`${data.failed} 条失败`);
        // 落盘成功但台账没更新：内容已在，再点一次「归入」就能补上
        if (data.mark_failed) parts.push(`${data.mark_failed} 条已落盘待补台账（再点归入即可）`);
        if (data.remaining) parts.push(`还剩 ${data.remaining} 条`);
        if (subset) parts.unshift(`本次选中 ${subset.length} 条`);
        setStatus(parts.join(" · "), (data.failed || data.mark_failed) ? "warn" : "ok");
        if (el("batchJudgeDrawer") && !PENDING.total) closeBatchJudgeDrawer();
    } catch (error) {
        setStatus(`归入失败：${error.message}`, "err");
    } finally {
        buttons.forEach((btn) => { btn.disabled = false; });
    }
}

async function discardPending(uris) {
    const subset = Array.isArray(uris) && uris.length ? uris : null;
    if (!subset && !PENDING.total) return;
    const count = subset ? subset.length : PENDING.total;
    if (!window.confirm(`丢弃 ${count} 条待归入的判定结论？\n\n`
        + "只会丢掉结论，不动任何已落盘的记忆。")) return;
    try {
        const data = await api("/api/projects/discard-pending", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(subset ? { uris: subset } : {}),
        });
        (subset || []).forEach((uri) => BATCH_PICKS.delete(uri));
        await refreshPending();
        setStatus(`已丢弃 ${data.discarded || 0} 条`, "ok");
        if (el("batchJudgeDrawer")) closeBatchJudgeDrawer();
    } catch (error) {
        setStatus(`丢弃失败：${error.message}`, "err");
    }
}

/** 勾选数量 → 按钮可用性与提示文字 */
function syncPickUI() {
    const count = BATCH_PICKS.size;
    const info = el("batchPickCount");
    if (info) info.textContent = count ? `已选 ${count} 条` : "未选";
    const picked = [el("batchApplyPicked"), el("batchDiscardPicked")].filter(Boolean);
    picked.forEach((btn) => { btn.disabled = !count || BATCH_STATE.running; });
    const all = el("batchPickAll");
    if (all) {
        const total = PENDING.total || 0;
        all.checked = Boolean(total) && count === total;
        all.indeterminate = count > 0 && count < total;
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
    if (discard) discard.onclick = () => discardPending();

    // 勾选
    document.querySelectorAll("input.batch-pick").forEach((box) => {
        box.onchange = () => {
            if (box.checked) BATCH_PICKS.add(box.dataset.pickUri);
            else BATCH_PICKS.delete(box.dataset.pickUri);
            syncPickUI();
        };
    });
    const pickAll = el("batchPickAll");
    if (pickAll) {
        pickAll.onchange = () => {
            BATCH_PICKS.clear();
            if (pickAll.checked) {
                (PENDING.groups || []).forEach((g) => (g.items || []).forEach((i) => BATCH_PICKS.add(i.uri)));
                (PENDING.labelled || []).forEach((g) => (g.items || []).forEach((i) => BATCH_PICKS.add(i.uri)));
                pickAll.checked = true;
            }
            document.querySelectorAll("input.batch-pick").forEach((box) => {
                box.checked = pickAll.checked;
            });
            syncPickUI();
        };
    }
    // 单条归入
    document.querySelectorAll("[data-apply-one]").forEach((btn) => {
        btn.onclick = () => applyPending([btn.dataset.applyOne]);
    });
    const applyPicked = el("batchApplyPicked");
    if (applyPicked) applyPicked.onclick = () => applyPending([...BATCH_PICKS]);
    const discardPicked = el("batchDiscardPicked");
    if (discardPicked) discardPicked.onclick = () => discardPending([...BATCH_PICKS]);
    syncPickUI();
}
