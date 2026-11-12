/* 任务看板：显示批量操作的实时进度
 *
 * 后端把耗时的批量操作（共享 / 撤销）放到后台线程跑，逐条回报进度。
 * 这里固定渲染在页面底部，轮询 /api/jobs/get 更新。
 *
 * 关键点：任务在服务端执行，关掉页面也会继续；重新进入时用 /api/jobs/active
 * 恢复显示，不会「看起来消失了但其实还在跑」。
 */

const JOB_POLL_MS = 900;
let jobPollTimer = null;
let jobTracked = {};      // job_id -> 最近一次快照，避免重复渲染

const JOB_KIND_LABEL = {
    share: "共享",
    revoke: "撤销共享",
    publish: "发布",
};

/** 启动任务并开始跟踪 */
async function runJob(payload) {
    const job = await api("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    trackJob(job);
    return job;
}

function trackJob(job) {
    jobTracked[job.id] = job;
    renderJobBoard();
    if (!jobPollTimer) {
        jobPollTimer = setInterval(pollJobs, JOB_POLL_MS);
    }
}

/** 轮询所有在跑的任务 */
async function pollJobs() {
    const ids = Object.values(jobTracked)
        .filter((j) => j.status === "running")
        .map((j) => j.id);
    if (!ids.length) {
        clearInterval(jobPollTimer);
        jobPollTimer = null;
        return;
    }
    await Promise.all(ids.map(async (id) => {
        try {
            const job = await api(`/api/jobs/get?id=${encodeURIComponent(id)}`);
            const before = jobTracked[id];
            jobTracked[id] = job;
            if (job.status !== "running" && before && before.status === "running") {
                finishJobStatus(job);
                // 完成一条就刷新列表，让共享状态立即反映
                if (state.user && job.ok) await selectUser(state.user, true);
            }
        } catch (error) {
            // 任务被清理也算结束
            delete jobTracked[id];
        }
    }));
    renderJobBoard();
}

function finishJobStatus(job) {
    const kind = JOB_KIND_LABEL[job.kind] || job.kind;
    if (job.status === "failed") {
        setStatus(`${kind}失败：${(job.errors[0] || {}).error || "未知原因"}`, "err");
    } else if (job.failed) {
        setStatus(`${kind}完成：成功 ${job.ok} 条、失败 ${job.failed} 条`, "err");
    } else {
        setStatus(`${kind}完成：共 ${job.total} 条`, "ok");
    }
}

/** 渲染任务看板（固定在页面底部） */
function renderJobBoard() {
    const host = el("jobBoard");
    if (!host) return;
    const jobs = Object.values(jobTracked)
        .sort((a, b) => (a.started_ts || 0) - (b.started_ts || 0));
    if (!jobs.length) {
        host.hidden = true;
        host.innerHTML = "";
        return;
    }
    host.hidden = false;
    host.innerHTML = jobs.map(jobCardHtml).join("");
    host.querySelectorAll("[data-job-dismiss]").forEach((btn) => {
        btn.onclick = () => {
            delete jobTracked[btn.dataset.jobDismiss];
            renderJobBoard();
        };
    });
}

function jobCardHtml(job) {
    const kind = JOB_KIND_LABEL[job.kind] || job.kind;
    const total = Math.max(1, job.total);
    const percent = Math.min(100, Math.round((job.done / total) * 100));
    const running = job.status === "running";
    const elapsed = job.started_ts
        ? Math.max(0, Math.round((running ? Date.now() / 1000 : job.finished_ts) - job.started_ts))
        : 0;
    // 已用时长 / 预估剩余：按当前速率外推，让用户知道大概还要多久
    let eta = "";
    if (running && job.done > 0) {
        const perItem = elapsed / job.done;
        const left = Math.max(0, Math.round(perItem * (job.total - job.done)));
        eta = ` · 约剩 ${left}s`;
    }
    const state = running
        ? `<span class="job-state is-running">进行中</span>`
        : job.failed
            ? `<span class="job-state is-err">部分失败</span>`
            : `<span class="job-state is-ok">已完成</span>`;
    const errors = (job.errors || []).length
        ? `<div class="job-errors">${job.errors.slice(0, 5).map((e) =>
            `<div>${esc(e.item || "")}：${esc(e.error || "")}</div>`).join("")}</div>`
        : "";
    return `<div class="job-card${running ? " is-running" : ""}">
        <div class="job-head">
            <span class="job-kind">${esc(kind)}</span>
            <span class="job-label">${esc(job.label || "")}</span>
            ${state}
            <span class="grow"></span>
            <span class="job-count">${job.done}/${job.total}</span>
            ${running ? "" : `<button class="job-dismiss" data-job-dismiss="${esc(job.id)}" title="移除">×</button>`}
        </div>
        <div class="job-bar"><span style="width:${percent}%"></span></div>
        <div class="job-foot">
            <span>${percent}%${eta}</span>
            <span class="grow"></span>
            <span class="job-current">${esc(running ? (job.current || "") : (job.failed ? `${job.failed} 条失败` : ""))}</span>
        </div>
        ${errors}
    </div>`;
}

/** 进入控制台时恢复未结束的任务（刷新页面后仍能看到进度） */
async function resumeJobBoard() {
    try {
        const data = await api("/api/jobs/active");
        (data.jobs || []).forEach((job) => { jobTracked[job.id] = job; });
        if ((data.jobs || []).length) {
            renderJobBoard();
            if (!jobPollTimer) {
                jobPollTimer = setInterval(pollJobs, JOB_POLL_MS);
            }
        }
    } catch (error) {
        /* 恢复失败不影响主流程 */
    }
}
