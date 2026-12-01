/* 任务悬浮球：把所有异步任务的进度收在一个球里
 *
 * 覆盖的任务来源：
 *   · 批量共享 / 撤销 / 发布（走 /api/jobs，逐条推进）
 *   · 「提炼并分享」（kind=compose，单任务）
 *   · 里程碑提炼（kind=milestone，单任务 + 阶段进度）
 * 提炼（distill）走 OV 自己的任务接口，暂不并入这个球。
 *
 * 设计要点：
 *   · 球在右下角，显示「在跑几个 + 总进度环」，点开是任务面板；
 *   · 轮询只打一个接口 `/api/jobs/active`（在跑的），发现某条消失了再按 id 取终态，
 *     比逐条轮询省请求；
 *   · 关掉页面任务照样在服务端跑，重新进入用 active + recent 恢复显示。
 */

const JOB_POLL_MS = 1200;
const JOB_PANEL_KEEP_MS = 5 * 60 * 1000;   // 完成的任务在面板里留 5 分钟
let jobPollTimer = null;
let jobTracked = {};                       // job_id -> 最近快照
let jobCallbacks = {};                     // job_id -> { onDone }
let jobOpeners = {};                       // job_id -> 打开结果的函数
let jobPanelOpen = false;


const JOB_KIND_LABEL = {
    share: "共享",
    revoke: "撤销共享",
    publish: "发布",
    compose: "提炼并分享",
    milestone: "里程碑提炼",
    judge: "项目记忆判定",
};

/** 启动一个批量任务并开始跟踪 */
async function runJob(payload) {
    const job = await api("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    trackJob(job);
    return job;
}

/** 跟踪一个任务；options.onDone(job) 在结束时回调一次 */
function trackJob(job, options) {
    if (!job || !job.id) return;
    jobTracked[job.id] = job;
    if (options && typeof options.onDone === "function") {
        jobCallbacks[job.id] = { onDone: options.onDone };
    }
    if (options && typeof options.onOpen === "function") {
        jobOpeners[job.id] = options.onOpen;
    }
    ensurePolling();
    renderJobBoard();
    if (job.status && job.status !== "running" && jobCallbacks[job.id]) {
        fireDone(job);
    }
}

function fireDone(job) {
    // 完成提醒：绿色涟漪，提示「有结果了」
    if (job.status === "done" && !job.failed) flashJobBall();
    const entry = jobCallbacks[job.id];
    if (!entry) return;
    delete jobCallbacks[job.id];
    try {
        entry.onDone(job);
    } catch (error) {
        console.error("任务完成回调失败", error);
    }
}

/** 移除一个任务（分享完成后任务中心不再保留它） */
function untrackJob(jobId) {
    if (!jobId) return;
    delete jobTracked[jobId];
    delete jobCallbacks[jobId];
    delete jobOpeners[jobId];
    renderJobBoard();
}

/** 完成提醒：球上打一圈绿色涟漪 */
function flashJobBall() {
    const host = el("jobBoard");
    if (!host) return;
    host.classList.remove("is-flash");
    // 强制回流，保证连续完成也能重新触发动画
    void host.offsetWidth;
    host.classList.add("is-flash");
    clearTimeout(flashJobBall.timer);
    flashJobBall.timer = setTimeout(() => host.classList.remove("is-flash"), 4000);
}

function ensurePolling() {
    if (!jobPollTimer) {
        jobPollTimer = setInterval(pollJobs, JOB_POLL_MS);
        pollJobs();
    }
}

/** 轮询：只问「还在跑哪些」，消失的再补一次终态 */
async function pollJobs() {
    const tracked = Object.values(jobTracked);
    const runningIds = tracked.filter((j) => j.status === "running").map((j) => j.id);
    if (!runningIds.length) {
        // 没有在跑的任务就停止轮询：否则每轮重绘都会重置「完成后 3 秒自动收起」的计时器
        stopPolling();
        renderJobBoard();
        return;
    }
    let active = [];
    try {
        const data = await api("/api/jobs/active");
        active = (data.jobs || []).map((job) => job.id);
        (data.jobs || []).forEach((job) => { jobTracked[job.id] = job; });
    } catch (error) {
        /* 一次失败不打断，下一轮再试 */
    }
    // 之前认为在跑、但这轮不在 active 里 → 取一次终态
    const finished = runningIds.filter((id) => !active.includes(id));
    await Promise.all(finished.map(async (id) => {
        try {
            const job = await api(`/api/jobs/get?id=${encodeURIComponent(id)}`);
            const before = jobTracked[id];
            jobTracked[id] = job;
            if (before && before.status === "running") {
                finishJobStatus(job);
                fireDone(job);
            }
        } catch (error) {
            delete jobTracked[id];
        }
    }));
    pruneFinished();
    renderJobBoard();
}

function stopPolling() {
    if (jobPollTimer) {
        clearInterval(jobPollTimer);
        jobPollTimer = null;
    }
}

/** 完成超过 5 分钟的任务从面板里移除 */
function pruneFinished() {
    const now = Date.now();
    Object.values(jobTracked).forEach((job) => {
        if (job.status === "running") return;
        const finished = (job.finished_ts || 0) * 1000;
        if (finished && now - finished > JOB_PANEL_KEEP_MS) delete jobTracked[job.id];
    });
}

function finishJobStatus(job) {
    const kind = JOB_KIND_LABEL[job.kind] || job.kind;
    if (job.status === "failed") {
        setStatus(`${kind}失败：${(job.errors[0] || {}).error || "未知原因"}`, "err");
    } else if (job.failed) {
        setStatus(`${kind}完成：成功 ${job.ok} 条、失败 ${job.failed} 条`, "err");
    } else {
        setStatus(`${kind}完成：共 ${job.total} 步`, "ok");
    }
}

/** 渲染悬浮球 + 面板（容器一直是 #jobBoard） */
function renderJobBoard() {
    const host = el("jobBoard");
    if (!host) return;
    const jobs = Object.values(jobTracked)
        .sort((a, b) => (a.started_ts || 0) - (b.started_ts || 0));
    // 常驻：没有任务时也渲染一个空闲态的球（点开显示「暂无任务」）
    host.hidden = false;
    const running = jobs.filter((job) => job.status === "running");
    const percent = running.length
        ? Math.round(running.reduce((sum, job) => sum + jobPercent(job), 0) / running.length)
        : 0;
    const failed = jobs.some((job) => job.status === "failed" || job.failed);
    const idle = !jobs.length;
    const stateClass = idle ? "is-idle"
        : (running.length ? "is-running" : (failed ? "is-err" : "is-ok"));
    const badge = idle ? ""
        : (running.length
            ? `<span class="job-ball-count">${running.length}</span>`
            : '<span class="job-ball-count job-ball-check">✓</span>');

    const finishedCount = jobs.filter((job) => job.status !== "running").length;
    host.innerHTML = `
        <div class="job-ball-panel" id="jobBallPanel"${jobPanelOpen ? "" : " hidden"}>
            <div class="job-ball-panel-head">
                <span>任务</span>
                <span class="hint">${idle ? "暂无任务" : (running.length ? `${running.length} 个进行中` : "全部完成")}</span>
                <span class="grow"></span>
                ${finishedCount ? `<button class="job-ball-clearall" id="jobBallClearDone"
                    title="从列表里移除已完成的任务">清空已完成</button>` : ""}
                <button class="job-ball-clear" id="jobBallClear" title="关闭面板">×</button>
            </div>
            <div class="job-ball-list">${jobs.length
                ? jobs.map(jobCardHtml).join("")
                : '<div class="job-ball-empty">暂无任务。批量共享、提炼并分享、里程碑提炼的进度会显示在这里。</div>'}</div>
        </div>
        <button class="job-ball ${stateClass}" id="jobBallBtn" title="任务进度">
            <span class="job-ball-ring" style="--pct:${percent}"></span>
            <span class="job-ball-inner">
                <span class="job-ball-icon">${idle ? "◎" : (running.length ? "◔" : "✓")}</span>
                ${badge}
            </span>
        </button>`;

    el("jobBallBtn").onclick = () => {
        jobPanelOpen = !jobPanelOpen;
        renderJobBoard();
    };
    const closePanel = el("jobBallClear");
    if (closePanel) {
        closePanel.onclick = (event) => {
            event.stopPropagation();
            jobPanelOpen = false;
            renderJobBoard();
        };
    }
    const clearDone = el("jobBallClearDone");
    if (clearDone) {
        clearDone.onclick = (event) => {
            event.stopPropagation();
            Object.values(jobTracked).forEach((job) => {
                if (job.status !== "running") delete jobTracked[job.id];
            });
            renderJobBoard();
        };
    }
    host.querySelectorAll("[data-job-open]").forEach((node) => {
        node.onclick = (event) => {
            event.stopPropagation();
            const opener = jobOpeners[node.dataset.jobOpen];
            jobPanelOpen = false;
            if (opener) opener();
            renderJobBoard();
        };
        node.style.cursor = "pointer";
    });
    host.querySelectorAll("[data-job-dismiss]").forEach((btn) => {
        btn.onclick = (event) => {
            event.stopPropagation();
            delete jobTracked[btn.dataset.jobDismiss];
            renderJobBoard();
        };
    });
}

function jobPercent(job) {
    const total = Math.max(1, job.total || 1);
    return Math.min(100, Math.round(((job.done || 0) / total) * 100));
}

function jobCardHtml(job) {
    const kind = JOB_KIND_LABEL[job.kind] || job.kind;
    const total = Math.max(1, job.total);
    const percent = jobPercent(job);
    const running = job.status === "running";
    const elapsed = job.started_ts
        ? Math.max(0, Math.round((running ? Date.now() / 1000 : job.finished_ts) - job.started_ts))
        : 0;
    let eta = "";
    if (running && job.done > 0 && job.done < total) {
        const perStep = elapsed / job.done;
        eta = ` · 约剩 ${Math.max(0, Math.round(perStep * (total - job.done)))}s`;
    }
    const state = running
        ? '<span class="job-state is-running">进行中</span>'
        : job.failed
            ? '<span class="job-state is-err">部分失败</span>'
            : '<span class="job-state is-ok">已完成</span>';
    const errors = (job.errors || []).length
        ? `<div class="job-errors">${job.errors.slice(0, 5).map((e) =>
            `<div>${esc(e.item || "")}：${esc(e.error || "")}</div>`).join("")}</div>`
        : "";
    const canOpen = !running && job.status === "done" && Boolean(jobOpeners[job.id]);
    return `<div class="job-card${running ? " is-running" : ""}${canOpen ? " is-openable" : ""}"
                 ${canOpen ? `data-job-open="${esc(job.id)}"` : ""}>
        <div class="job-head">
            <span class="job-kind">${esc(kind)}</span>
            <span class="job-label">${esc(job.label || "")}</span>
            ${state}
            <span class="grow"></span>
            <span class="job-count">${job.done}/${job.total}</span>
            ${canOpen ? `<button class="btn btn-sm job-open" data-job-open="${esc(job.id)}">查看</button>` : ""}
            ${running ? "" : `<button class="job-dismiss" data-job-dismiss="${esc(job.id)}" title="移除">×</button>`}
        </div>
        <div class="job-bar"><span style="width:${percent}%"></span></div>
        <div class="job-foot">
            <span>${percent}%${eta} · ${elapsed}s</span>
            <span class="grow"></span>
            <span class="job-current">${esc(running ? (job.current || "") : (job.failed ? `${job.failed} 条失败` : ""))}</span>
        </div>
        ${errors}
    </div>`;
}

/** 进入控制台时恢复任务：在跑的 + 最近完成的（刷新页面后仍能看到进度） */
async function resumeJobBoard() {
    try {
        const [activeData, recentData] = await Promise.all([
            api("/api/jobs/active"),
            api("/api/jobs/recent?limit=6").catch(() => ({ jobs: [] })),
        ]);
        const now = Date.now() / 1000;
        (activeData.jobs || []).forEach((job) => { jobTracked[job.id] = job; });
        (recentData.jobs || []).forEach((job) => {
            if (job.status === "running") return;
            // 只恢复最近 5 分钟完成的，避免把昨天的任务翻出来
            if (job.finished_ts && now - job.finished_ts <= JOB_PANEL_KEEP_MS / 1000) {
                jobTracked[job.id] = job;
            }
        });
        if (Object.keys(jobTracked).length) ensurePolling();
        renderJobBoard();
    } catch (error) {
        /* 任务看板失败不影响主流程 */
    }
}

// 常驻 + 恢复：脚本一加载就渲染球，并把服务端在跑/刚完成的任务接回来
// （spaces.js 里的调用早于本文件加载，typeof 判断会跳过，所以这里自己跑一次）
if (typeof el === "function" && el("jobBoard")) resumeJobBoard();
