/* 项目记忆 · 批量判定
 *
 * 一次执行 = 一次检索预筛（每个项目各检索一次，取并集）
 *          + 每条记忆 **只判一次**，一次性比对全部项目卡片（互斥选一个或 none）。
 *
 * 为什么不再按项目逐个判：一条记忆同时像两个项目时会被判两遍；而且要靠
 * offset/游标分批，定时调度根本没法收口。批量版一次执行就是完整收敛过程。
 *
 * 分轮只为了不让单个 HTTP 请求超时：把已判 URI 作为 skip 回传，循环到 pending=0。
 */

let BATCH_STATE = { result: null, running: false };

function cancelBatchJudge() {
    if (!BATCH_STATE.controller) return false;
    try { BATCH_STATE.controller.abort(); } catch (error) { /* 已结束 */ }
    BATCH_STATE.controller = null;
    BATCH_STATE.running = false;
    return true;
}

/** 两轮结果合并：计数相加、按项目分组合并、已判 URI 累积 */
function mergeBatchReports(base, next) {
    if (!base) return next;
    const byId = new Map();
    [...(base.groups || []), ...(next.groups || [])].forEach((group) => {
        const hit = byId.get(group.project_id);
        if (!hit) {
            byId.set(group.project_id, { ...group, to_pull: [...(group.to_pull || [])] });
        } else {
            hit.to_pull = hit.to_pull.concat(group.to_pull || []);
        }
    });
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
        elapsed_ms: (base.elapsed_ms || 0) + (next.elapsed_ms || 0),
        groups: [...byId.values()],
        labelled: [...(base.labelled || []), ...(next.labelled || [])],
        judged_uris: [...(base.judged_uris || []), ...(next.judged_uris || [])],
        by_stage: stages,
        pending: next.pending || 0,
        filtered: next.filtered || 0,
        mode: next.mode || base.mode,
        watermark: next.watermark || base.watermark,
        message: next.message || base.message,
    };
}

async function judgeAllProjects(apply, options) {
    // 默认走增量：只判上次之后新增/变更的候选。全量要显式传 incremental:false
    const incremental = !options || options.incremental !== false;
    cancelBatchJudge();
    const controller = new AbortController();
    BATCH_STATE.controller = controller;
    BATCH_STATE.running = true;
    const running = () => BATCH_STATE.controller === controller;

    BATCH_STATE.result = null;
    paintBatchJudge(`<div class="empty">${apply ? "归入中…" : "判定中…"}`
        + "检索预筛 → 每条记忆比对全部项目卡片</div>");
    setStatus(apply ? "批量归入中…" : "批量判定中…");

    const skip = new Set();
    try {
        for (let round = 0; round < 60; round += 1) {
            if (!running()) return;
            const part = await api("/api/projects/judge-all", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ apply: Boolean(apply), skip: [...skip],
                                       incremental }),
                signal: controller.signal,
            });
            if (!running()) return;
            (part.judged_uris || []).forEach((uri) => skip.add(uri));
            BATCH_STATE.result = mergeBatchReports(BATCH_STATE.result, part);
            saveBatchReport(BATCH_STATE.result);
            paintBatchJudge();

            if (!part.pending) break;
            if (!part.judged && !(part.judged_uris || []).length) break;
            setStatus(`已判 ${BATCH_STATE.result.judged} 条，还剩 ${part.pending} 条…`);
        }
        const result = BATCH_STATE.result || {};
        // 先清运行态再重绘。不清的话 paintBatchJudge 走的是"运行中"分支 ——
        // 只把 HTML 塞进去、不绑事件，按钮在页面上但点了没反应。
        if (running()) {
            BATCH_STATE.controller = null;
            BATCH_STATE.running = false;
        }
        paintBatchJudge();
        setStatus(apply
            ? `已归入 ${result.wrote || 0} 条记忆`
            : `判定 ${result.judged || 0} 条，待归入 ${countToPull(result)} 条`, "ok");
        if (apply) {
            BATCH_STATE.result = null;
            saveBatchReport(null);
            await loadProjects();
        }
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

function countToPull(report) {
    return (report.groups || []).reduce((sum, group) => sum + (group.to_pull || []).length, 0);
}

function batchJudgeHtml(report) {
    if (!report) return "";
    const total = countToPull(report);
    const groups = (report.groups || []).map((group) => {
        const rows = (group.to_pull || []).map((item) => `<tr>
            <td class="mem-title">${esc(item.title)}
                ${item.reason ? `<div class="mem-title-en">${esc(item.reason)}</div>` : ""}</td>
            <td class="batch-score">${Number(item.probability || 0).toFixed(2)}</td>
        </tr>`).join("");
        if (!rows) return "";
        return `<div class="proj-section">
            <div class="proj-label">${esc(group.name || group.project_id)}
                <span class="badge">${(group.to_pull || []).length}</span></div>
            <table class="mem-table">${rows}</table>
        </div>`;
    }).join("");

    const labelled = (report.labelled || []).map((item) => `<tr>
        <td class="mem-title">${esc(item.title)}</td>
        <td>${esc(item.landing_kind === "product" ? "产品空间" : "收件箱")}</td>
    </tr>`).join("");

    const progress = report.pending
        ? `<div class="empty">已判 ${report.judged} 条，还剩 ${report.pending} 条，继续中…</div>`
        : "";

    return `<div class="panel batch-judge">
        <div class="panel-head">
            <span class="panel-title">批量判定结果</span>
            <span class="badge">判 ${report.judged || 0} 条</span>
            <span class="badge">待归入 ${total}</span>
            ${report.rejected ? `<span class="badge">不属于任何项目 ${report.rejected}</span>` : ""}
            <span class="grow"></span>
            ${total ? '<button class="btn btn-sm btn-primary" id="batchApplyBtn">全部归入</button>' : ""}
            <button class="btn btn-sm" id="batchClearBtn">清除</button>
        </div>
        <div class="panel-note">
            ${String(report.mode || "").startsWith("incremental") ? "增量：只判水位之后新增/变更的记忆。" : ""}
            一次检索预筛 → 每条记忆只判一次、一次性比对全部项目卡片。
            ${report.filtered ? `另有各项目合计 ${report.filtered} 条低于相似度下限未送判定。` : ""}
            ${report.elapsed_ms ? `耗时 ${(report.elapsed_ms / 1000).toFixed(1)}s。` : ""}
        </div>
        ${progress}
        ${groups || (report.pending ? "" : '<div class="empty">没有判给任何项目的记忆。</div>')}
        ${labelled ? `<div class="proj-section">
            <div class="proj-label">判不出项目，落收件箱/产品空间</div>
            <table class="mem-table">${labelled}</table>
        </div>` : ""}
    </div>`;
}

const BATCH_STORE_KEY = "ov.batch.judge.v1";

function saveBatchReport(report) {
    try {
        if (!report) {
            localStorage.removeItem(BATCH_STORE_KEY);
            return;
        }
        localStorage.setItem(BATCH_STORE_KEY, JSON.stringify({ report, at: Date.now() }));
    } catch (error) { /* 存不下就算了，内存里还有 */ }
}

function loadBatchReport() {
    try {
        const saved = JSON.parse(localStorage.getItem(BATCH_STORE_KEY) || "null");
        return saved && saved.report ? saved.report : null;
    } catch (error) {
        return null;
    }
}

/** 左栏摘要卡（收件箱上方）：判定完就一直留着，点「查看」看详情 */
function batchSummaryHtml(report) {
    const total = countToPull(report);
    const incremental = String(report.mode || "").startsWith("incremental");
    const modeText = report.mode ? (incremental ? "增量" : "全量") : "";
    const watermark = report.watermark ? `自 ${report.watermark.slice(5, 16).replace("T", " ")}` : "";
    return `<div class="batch-summary">
        <div class="batch-summary-main">
            <div class="batch-summary-title">批量判定${
                modeText ? ` <span class="batch-mode">${modeText}</span>` : ""}</div>
            <div class="batch-summary-line">判 ${report.judged || 0} 条 · 待归入 ${total} 条${
                report.rejected ? ` · 不属于 ${report.rejected} 条` : ""}${
                watermark ? ` · ${watermark}` : ""}</div>
            ${report.message && !report.judged
                ? `<div class="batch-summary-note">${esc(report.message)}</div>` : ""}
        </div>
        <span class="grow"></span>
        <button class="btn btn-sm" id="openBatchDrawer">查看</button>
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
    if (!BATCH_STATE.result) BATCH_STATE.result = loadBatchReport();
    const report = BATCH_STATE.result;
    if (!report) {
        host.innerHTML = "";
        return;
    }
    host.innerHTML = batchSummaryHtml(report);
    const open = el("openBatchDrawer");
    if (open) open.onclick = openBatchJudgeDrawer;
    const mini = el("batchApplyMini");
    if (mini) {
        mini.onclick = () => {
            if (!BATCH_STATE.running) judgeAllProjects(true);
        };
    }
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

/** 完整判定结果：抽屉里看，不再往项目卡片详情里塞 */
function openBatchJudgeDrawer() {
    const report = BATCH_STATE.result;
    if (!report) return;
    closeBatchJudgeDrawer();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "batchJudgeDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="batchJudgeMask"></div>
        <aside class="cmp-drawer-panel is-judge" role="dialog" aria-modal="true"
               aria-label="批量判定结果">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">项目记忆</div>
                    <div class="cmp-drawer-title">批量判定结果</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="batchJudgeClose">关闭</button>
            </div>
            <div class="cmp-drawer-body">${batchJudgeHtml(report)}</div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", batchJudgeEsc);
    el("batchJudgeMask").onclick = closeBatchJudgeDrawer;
    el("batchJudgeClose").onclick = closeBatchJudgeDrawer;
    bindBatchButtons();
}

/** 每次渲染都要绑：漏绑就是「按钮在、点了没反应」 */
function bindBatchButtons() {
    const applyBtn = el("batchApplyBtn");
    if (applyBtn) {
        applyBtn.onclick = () => {
            if (BATCH_STATE.running) return;   // 运行中不重复触发
            judgeAllProjects(true);
        };
    }
    const clearBtn = el("batchClearBtn");
    if (clearBtn) {
        clearBtn.onclick = () => {
            BATCH_STATE.result = null;
            saveBatchReport(null);
            closeBatchJudgeDrawer();
            paintBatchJudge();
        };
    }
}
