/* 记忆提炼页
 *
 * 复用 OpenViking 原生 `compile --skill memory`：模型会在目标记忆目录内
 * 自行 ls/search/read，把零散经验整合成结构化文档（add/update/delete）。
 *
 * 重要：它会改写用户自己的私有记忆（新增整合文档、更新已有条目），
 * 所以触发前必须明确确认，且只允许对「自己」的记忆做。
 */

const DISTILL_CATEGORIES = [
    { value: "experiences", label: "经验 experiences" },
    { value: "cases", label: "案例 cases" },
    { value: "events", label: "事件 events" },
    { value: "entities", label: "实体 entities" },
    { value: "preferences", label: "偏好 preferences" },
];

const DISTILL_WINDOWS = [
    { value: "incremental", label: "增量（自上次提炼）" },
    { value: "today", label: "今天" },
    { value: "3d", label: "最近 3 天" },
    { value: "7d", label: "最近 7 天" },
    { value: "30d", label: "最近 30 天" },
    { value: "all", label: "不限（全部）" },
    { value: "custom", label: "自定义日期" },
];

const DISTILL_MEMORY_KEY = "ov-console-distill";

let distillState = { taskId: null, user: null, target: null, timer: null, lastResult: null, runId: null };
let distillSegments = [];       // 分段计划（来自预检）
let distillQueue = [];          // 待执行的分段
let distillDone = 0;            // 已完成段数
let distillBaseInstruction = "";
let distillSegFailures = [];
let distillTarget = null;       // 当前选中的目标成员（管理员可切换）
let distillTeamChoice = "";     // 选中的发布团队；提炼期间不随页面重渲染丢失

/* ---------- 页面 ---------- */

async function renderDistillPage() {
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    if (!me) {
        renderPage("distill", '<div class="notice err">未选择身份</div>');
        return;
    }
    const options = DISTILL_CATEGORIES.map((c) =>
        `<option value="${c.value}">${esc(c.label)}</option>`).join("");
    const admin = (typeof isAdmin === "function") ? isAdmin() : false;
    let userOptions = `<option value="${esc(me)}">${esc(me)}（我自己）</option>`;
    if (admin) {
        try {
            const data = await api("/api/users");
            const others = (data.users || []).filter((u) => u.user_id !== me);
            userOptions += others.map((u) =>
                `<option value="${esc(u.user_id)}">${esc(u.user_id)}</option>`).join("");
        } catch (error) { /* 拉不到就只显示自己 */ }
    }
    distillTarget = me;
    const windowOptions = DISTILL_WINDOWS.map((w) =>
        `<option value="${w.value}"${w.value === "incremental" ? " selected" : ""}>${esc(w.label)}</option>`).join("");
    renderPage("distill", `
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">提炼我的记忆</span>
                <span class="badge mute">${esc(me)}</span>
            </div>
            <div class="panel-note">
                让 OpenViking 阅读你指定范围内的经验，合并重复结论、补齐缺失环节，产出一份更完整的结构化文档。
                只处理你自己的记忆，原始条目不会被删除。
            </div>

            <div class="distill-form">
                <label class="field">
                    <span class="field-label">目标成员${admin ? "" : ' <span class="hint">只能整理自己</span>'}</span>
                    <div class="field-control">
                        <select id="distillUser"${admin ? "" : " disabled"}>${userOptions}</select>
                    </div>
                </label>
                <div class="notice warn" id="distillOtherHint" hidden>
                    正在整理<b>他人</b>的私有记忆：产出会写进对方的目录，请确认已获得同意。
                </div>
                <label class="field">
                    <span class="field-label">记忆类型</span>
                    <div class="field-control">
                        <select id="distillCategory">${options}</select>
                    </div>
                </label>
                <label class="field">
                    <span class="field-label">时间范围</span>
                    <div class="field-control">
                        <select id="distillWindow">${windowOptions}</select>
                    </div>
                </label>
                <div class="distill-custom" id="distillCustom" hidden>
                    <label class="field">
                        <span class="field-label">从</span>
                        <div class="field-control"><input type="date" id="distillSince"></div>
                    </label>
                    <label class="field">
                        <span class="field-label">到</span>
                        <div class="field-control"><input type="date" id="distillUntil"></div>
                    </label>
                </div>
                <label class="field">
                    <span class="field-label">产出发布到</span>
                    <div class="field-control">
                        <select id="distillTeam">
                            <option value="">不发布（只留在个人记忆）</option>
                        </select>
                    </div>
                </label>
                <div class="hint distill-team-hint" id="distillTeamHint"></div>
                <label class="field">
                    <span class="field-label">整合意图 <span class="req">建议填写</span></span>
                    <div class="field-control">
                        <input type="text" id="distillInstruction"
                               placeholder="例：把主题相同的案例合并成一篇，保留各自复现步骤">
                    </div>
                </label>
                <div class="preset-row" id="distillPresets"></div>
                <div class="distill-scope" id="distillScope"></div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="distillStart">开始提炼</button>
                    <span class="hint">提交后可离开本页，回来仍能看到进度</span>
                </div>
            </div>

            <div class="notice warn distill-warn">
                ⚠ 提炼会<b>改写你的私有记忆</b>：可能新增整合文档、更新已有条目。
                建议先用较小的时间范围试一次。
            </div>
        </div>

        <div id="distillProgress"></div>
        <div id="distillHistory"></div>`);

    el("distillStart").onclick = startDistill;
    // 必须在 DOM 渲染后调用：renderTeamOptions 要读写 #distillTeam
    renderTeamOptions().then(() => {
        // 提炼耗时长，用户可能中途切页面；这里把之前选的团队恢复回来
        const sel = el("distillTeam");
        if (sel && distillTeamChoice && Array.from(sel.options).some((o) => o.value === distillTeamChoice)) {
            sel.value = distillTeamChoice;
        }
    });
    const teamSel = el("distillTeam");
    if (teamSel) teamSel.onchange = () => { distillTeamChoice = teamSel.value; };
    const userSel = el("distillUser");
    if (userSel) {
        userSel.onchange = () => {
            distillTarget = userSel.value;
            const hint = el("distillOtherHint");
            if (hint) hint.hidden = distillTarget === me;
            renderTeamOptions();
            loadDistillPreview(distillTarget);
        };
    }
    el("distillCategory").onchange = () => loadDistillPreview(distillTargetUser());
    el("distillWindow").onchange = () => {
        const custom = el("distillWindow").value === "custom";
        const box = el("distillCustom");
        if (box) box.hidden = !custom;
        loadDistillPreview(distillTargetUser());
    };
    ["distillSince", "distillUntil"].forEach((id) => {
        const node = el(id);
        if (node) node.onchange = () => loadDistillPreview(distillTargetUser());
    });
    renderDistillPresets();
    renderDistillHistory();
    loadDistillPreview(distillTargetUser());
    // 页面重进时若还有未完任务，继续轮询
    if (distillState.taskId && distillState.user === me) resumeDistillPolling();
}

// 预设指令。注意：不要出现「不要删除原文件」这类限制——实测它会让模型只新建
// 合并文档而保留全部原件，条目总数不减反增，等于没整合。
const DISTILL_INSTRUCTION_PRESETS = [
    "把主题相同的条目合并成一篇完整的方法论文档，被完整吸收的原文件直接删除，不要保留重复内容",
    "找出重复或冲突的结论，合并重复项并删除冗余条目，冲突处标注各自适用条件",
    "补齐缺失的验证方式与注意事项，形成可复用的操作手册；已被它覆盖的零散条目合并删除",
];

function renderDistillPresets() {
    const box = el("distillPresets");
    if (!box) return;
    box.innerHTML = DISTILL_INSTRUCTION_PRESETS
        .map((text, i) => `<button class="chip chip-btn" data-preset="${i}">${esc(text.slice(0, 18))}…</button>`)
        .join("");
    box.querySelectorAll("[data-preset]").forEach((btn) => {
        btn.onclick = () => {
            el("distillInstruction").value = DISTILL_INSTRUCTION_PRESETS[Number(btn.dataset.preset)];
            box.querySelectorAll("[data-preset]").forEach((b) => b.classList.remove("is-picked"));
            btn.classList.add("is-picked");
        };
    });
}

/** 团队下拉：只列目标成员所属的团队（不能把内容塞进他不在的团队） */
async function renderTeamOptions() {
    const sel = el("distillTeam");
    if (!sel) return;
    const target = distillTargetUser();
    try {
        const data = await api(`/api/memories?user=${encodeURIComponent(target)}&category=experiences`);
        const teams = data.team_options || [];
        sel.innerHTML = '<option value="">不发布（只留在个人记忆）</option>'
            + teams.map((t) => `<option value="${esc(t.team_id)}">${esc(t.name)}（${t.member_count} 人）</option>`).join("");
        const hint = el("distillTeamHint");
        if (hint) {
            hint.textContent = teams.length
                ? "发布后产出会复制到该团队的 _distilled 目录，团队共用、不区分个人。"
                : `${target} 不在任何团队，无法发布到团队。`;
        }
    } catch (error) {
        /* 拉不到就只保留「不发布」 */
    }
}

/** 把本段新增的整合文档复制到团队 _distilled 目录 */
async function publishToTeam(user, teamId, uris, taskId) {
    try {
        const data = await api("/api/distill/publish", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user, team_id: teamId, uris, task_id: taskId || undefined }),
        });
        return { published: (data.published || []).length,
                 skipped: (data.skipped || []).length };
    } catch (error) {
        setStatus(`发布到团队失败：${error.message}`, "err");
        return { published: 0, skipped: 0, failed: true };
    }
}

/** 当前提炼目标：管理员切了别人就用别人，否则是自己 */
function distillTargetUser() {
    const sel = el("distillUser");
    return (sel && sel.value) || distillTarget || currentUserId();
}

/* ---------- 预检：类型 + 时间窗 ---------- */

function currentWindowParams() {
    const window = el("distillWindow").value;
    const category = el("distillCategory").value;
    const params = { window, category };
    if (window === "custom") {
        const since = el("distillSince")?.value;
        const until = el("distillUntil")?.value;
        if (since) params.since = since;
        if (until) params.until = until;
    }
    return params;
}

async function loadDistillPreview(me) {
    const select = el("distillCategory");
    if (!select || !me) return;
    const box = el("distillScope");
    try {
        const w = currentWindowParams();
        const query = new URLSearchParams({ user: me, window: w.window, category: w.category });
        if (w.since) query.set("since", w.since);
        if (w.until) query.set("until", w.until);
        const data = await api(`/api/distill/preview?${query.toString()}`);

        const counts = data.counts || {};
        select.innerHTML = DISTILL_CATEGORIES.map((c, i) => {
            const n = counts[c.value] ?? 0;
            return `<option value="${c.value}"${c.value === w.category || i === 0 ? " selected" : ""}>`
                + `${esc(c.label)}（共 ${n} 篇）</option>`;
        }).join("");

        const selected = data.selected ?? 0;
        const segments = data.segments || [];
        distillSegments = segments;
        if (box) {
            const extra = data.baseline
                ? `<div class="hint">上次提炼：${esc(String(data.baseline.at).slice(0, 16).replace("T", " "))}`
                  + `（产出 ${data.baseline.outputs} 篇，本次已排除）</div>`
                : "";
            // 首次提炼没有增量基线：自动退回「不限」，避免按钮死锁
        if (data.need_baseline && !loadDistillPreview._fellBack) {
            loadDistillPreview._fellBack = true;
            const winSel = el("distillWindow");
            if (winSel && winSel.value === "incremental") {
                winSel.value = "all";
                await loadDistillPreview(me);
                return;
            }
        }
        loadDistillPreview._fellBack = false;
        if (data.need_baseline) {
                box.className = "distill-scope is-over";
                box.innerHTML = esc(data.message || "还没有成功的提炼记录，无法增量。");
            } else if (segments.length) {
                box.className = "distill-scope is-over";
                box.innerHTML = `<b>${esc(data.window_label)}有 ${selected} 篇</b>，`
                    + `将自动分 <b>${segments.length}</b> 段依次提炼（每段约 ${data.chunk_size} 篇）。`
                    + `<div class="hint">分段的目的是防止一次处理过多导致失败。</div>${extra}`;
            } else {
                box.className = "distill-scope";
                box.innerHTML = `<b>将处理 ${selected} 篇</b>（${esc(data.window_label)}）${extra}`;
            }
        }
        const btn = el("distillStart");
        if (btn) btn.disabled = data.need_baseline === true || selected === 0;
    } catch (error) {
        if (box) box.innerHTML = `<span class="hint">预检失败：${esc(error.message)}</span>`;
    }
}

/* ---------- 触发 ---------- */

async function startDistill() {
    const me = distillTargetUser();
    if (!me) return;
    const category = el("distillCategory").value;
    const label = DISTILL_CATEGORIES.find((c) => c.value === category)?.label || category;
    const instruction = (el("distillInstruction").value || "").trim();
    const win = currentWindowParams();
    const windowLabel = DISTILL_WINDOWS.find((w) => w.value === win.window)?.label || win.window;
    const segs = distillSegments || [];

    let tip = `确认提炼 ${me} 的记忆？\n\n`
        + (instruction ? "" : "提示：未填写整合意图时，模型可能判断无需改动而返回空结果。\n\n")
        + `类型：${label}\n时间：${windowLabel}\n`
        + `发布到：${distillTeamChoice
            ? (el("distillTeam")?.selectedOptions[0]?.textContent || "团队")
            : "不发布（只留在个人记忆）"}\n`;
    if (segs.length) {
        tip += `\n记忆较多，将自动分 ${segs.length} 段依次处理，总耗时可能较长。\n`;
    }
    tip += "\n提炼会改写你的私有记忆：可能新增整合文档、更新已有条目。\n确认继续？";
    if (!window.confirm(tip)) return;

    // 组装待执行队列：有分段就按段跑，否则跑整段
    distillBaseInstruction = instruction;
    distillSegFailures = [];
    distillDone = 0;
    if (segs.length) {
        distillQueue = segs.map((s) => ({ since: s.since, until: s.until, count: s.count, index: s.index }));
    } else {
        distillQueue = [{ since: win.since, until: win.until, count: null, index: 1 }];
    }
    const button = el("distillStart");
    button.disabled = true;
    button.textContent = segs.length ? `执行中 1/${segs.length}` : "提交中…";
    await runNextSegment(me, category);
}

/** 依次执行队列里的分段 */
async function runNextSegment(me, category) {
    const total = distillQueue.length ? (distillDone + distillQueue.length) : 1;
    if (!distillQueue.length) {
        finishAllSegments();
        return;
    }
    const seg = distillQueue.shift();
    const button = el("distillStart");
    if (button) button.textContent = total > 1 ? `执行中 ${distillDone + 1}/${total}` : "提交中…";
    el("distillProgress").innerHTML = distillProgressHtml("pending", null, seg, distillDone, total);
    try {
        const body = { user: me, actor: currentUserId(), category, window: "custom",
                       since: seg.since || undefined, until: seg.until || undefined,
                       instruction: distillBaseInstruction || undefined };
        const data = await api("/api/distill", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        distillState = { taskId: data.task_id, user: me, target: data.target,
                         timer: null, lastResult: null, runId: null };
        distillState.seg = seg;
        distillState.segTotal = total;
        distillState.segDone = distillDone;
        resumeDistillPolling(me, category);
    } catch (error) {
        distillSegFailures.push(`第 ${seg.index} 段：${error.message}`);
        distillDone += 1;
        await runNextSegment(me, category);
    }
}

function finishAllSegments() {
    const button = el("distillStart");
    if (button) { button.disabled = false; button.textContent = "开始提炼"; }
    const segmented = distillQueue.length === 0 && distillDone > 1;
    if (distillSegFailures.length) {
        setStatus(segmented
            ? `分段提炼有 ${distillSegFailures.length} 段失败：${distillSegFailures[0]}`
            : `提炼失败：${distillSegFailures[0]}`, "err");
    } else if (segmented) {
        setStatus(`分段提炼全部完成（共 ${distillDone} 段）`, "ok");
    }
    renderDistillHistory();
}

/* ---------- 轮询 ---------- */

function resumeDistillPolling(me, category) {
    if (distillState.timer) clearInterval(distillState.timer);
    pollDistillOnce(me, category);
    distillState.timer = setInterval(() => pollDistillOnce(me, category), 3000);
}

async function pollDistillOnce(me, category) {
    const { taskId, user } = distillState;
    if (!taskId) return;
    const total = distillState.segTotal || 1;
    const done = distillState.segDone || 0;
    try {
        const data = await api(`/api/distill/status?user=${encodeURIComponent(user)}`
            + `&task_id=${encodeURIComponent(taskId)}`);
        const finished = ["completed", "failed", "cancelled"].includes(data.status);
        el("distillProgress").innerHTML = distillProgressHtml(data.status, data,
            distillState.seg, done, total);

        if (!finished) return;
        clearInterval(distillState.timer);
        distillState.timer = null;
        distillState.taskId = null;

        const res = data.result || {};
        distillDone = done + 1;
        if (data.status === "completed") {
            const adds = (res.adds || []).length;
            const updates = (res.updates || []).length;
            let published = 0;
            let failed = false;
            // 用记住的选择，避免提炼期间页面重渲染把下拉重置成「不发布」
            const teamId = distillTeamChoice
                || (el("distillTeam") ? el("distillTeam").value : "");
            // 新增的整合文档和被改写的记忆都算提炼产物，一起发布
            const candidates = [...new Set([...(res.adds || []), ...(res.updates || [])])];
            let suffix = "";
            if (teamId) {
                if (!candidates.length) {
                    suffix = "，无可发布内容";
                } else {
                    const result = await publishToTeam(user, teamId, candidates, taskId);
                    published = result.published;
                    failed = result.failed;
                    suffix = failed
                        ? "，团队发布失败"
                        : published
                            ? `，已发布 ${published} 篇到团队`
                            : "，产出已过期（文件已被后续提炼改名），未发布";
                }
            }
            if (total === 1) {
                setStatus(`提炼完成：新增 ${adds} 篇、改写 ${updates} 篇${suffix}`,
                    failed ? "err" : "ok");
            } else {
                setStatus(`第 ${distillDone}/${total} 段完成（新增 ${adds}、改写 ${updates}）${suffix}`, "ok");
            }
        } else {
            const reason = data.friendly_error || data.error || "未知原因";
            distillSegFailures.push(`第 ${distillDone}/${total} 段：${reason}`);
            if (total === 1) setStatus(`提炼失败：${reason}`, "err");
        }
        renderDistillHistory();

        // 还有下一段就继续
        if (distillQueue.length) {
            await runNextSegment(me, category);
        } else {
            const button = el("distillStart");
            if (button) { button.disabled = false; button.textContent = "开始提炼"; }
            if (distillSegFailures.length) finishAllSegments();
        }
    } catch (error) {
        clearInterval(distillState.timer);
        distillState.timer = null;
        el("distillProgress").innerHTML = `<div class="notice err">查询进度失败：${esc(error.message)}</div>`;
        const button = el("distillStart");
        if (button) { button.disabled = false; button.textContent = "开始提炼"; }
    }
}

function distillProgressHtml(status, data, seg, doneCount, totalCount) {
    const segLabel = (totalCount || 1) > 1
        ? `<span class="badge mute">第 ${(doneCount || 0) + 1}/${totalCount} 段</span>`
        : "";
    const segNote = (totalCount || 1) > 1 && seg && seg.count
        ? `<div class="hint">本段 ${seg.count} 篇；分段执行期间请勿关闭页面</div>` : "";
    if (status === "pending" && !data) {
        return `<div class="panel"><div class="panel-head">
            <span class="panel-title">执行中</span>
            ${segLabel}
            <span class="badge warn">排队中</span>
        </div><div class="panel-note">已提交，等待 OpenViking 开始处理…${segNote}</div></div>`;
    }
    const map = {
        pending: ["排队中", "warn"], running: ["执行中", "warn"],
        completed: ["已完成", "ok"], failed: ["失败", "err"], cancelled: ["已取消", "mute"],
    };
    const [label, cls] = map[status] || [status, "mute"];
    const res = (data && data.result) || {};
    const list = (items) => (items || []).map((u) =>
        `<div class="row-sub">${esc(u.split("/").slice(-1)[0])}</div>`).join("");
    const secs = data && data.processing_seconds ? `耗时 ${data.processing_seconds.toFixed(0)} 秒` : "";
    return `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">执行状态</span>
            ${segLabel}
            <span class="badge ${cls}">${esc(label)}</span>
            <span class="hint">${esc(secs)}</span>
        </div>
        ${data && data.error ? `<div class="notice err">${esc(data.error)}</div>` : ""}
        ${(res.adds || []).length ? `<div class="distill-block">
            <div class="distill-block-title">新增 ${res.adds.length} 篇</div>${list(res.adds)}</div>` : ""}
        ${(res.updates || []).length ? `<div class="distill-block">
            <div class="distill-block-title">改写 ${res.updates.length} 篇</div>${list(res.updates)}</div>` : ""}
        ${(res.deletes || []).length ? `<div class="distill-block">
            <div class="distill-block-title">删除 ${res.deletes.length} 篇</div>${list(res.deletes)}</div>` : ""}
        ${status === "completed" && !(res.adds || []).length && !(res.updates || []).length
            ? '<div class="hint">没有产生改动（该范围内容可能已经足够整合，或没有可提炼的经验）</div>' : ""}
    </div>`;
}

/* ---------- 台账历史（服务端 SQLite） ---------- */

async function renderDistillHistory() {
    const box = el("distillHistory");
    if (!box) return;
    try {
        const query = new URLSearchParams({ limit: "20" });
        // 记录只显示当前目标成员的，切人即切记录
        const target = distillTargetUser();
        if (target) query.set("user", target);
        const data = await api(`/api/distill/history?${query.toString()}`);
        const runs = data.runs || [];
        if (!runs.length) { box.innerHTML = ""; return; }

        const rows = runs.map((r, i) => {
            const ok = r.status === "completed";
            const running = r.status === "pending" || r.status === "running";
            const badge = ok ? "ok" : running ? "warn" : "err";
            const badgeText = ok ? "完成" : running ? "进行中" : "失败";
            const meta = [
                new Date(r.created_at).toLocaleString("zh-CN"),
                r.file_count ? `处理 ${r.file_count} 篇` : "",
                ok ? `新增 ${r.adds} · 改写 ${r.updates}` : "",
                r.error ? esc(String(r.error).slice(0, 80)) : "",
            ].filter(Boolean).join(" · ");
            return `<div class="distill-record" data-index="${i}">
                <button class="distill-record-head" data-run="${esc(r.run_id)}">
                    <span class="badge ${badge}">${badgeText}</span>
                    <span class="distill-record-target">${esc(r.category)}</span>
                    <span class="distill-record-meta">${meta}</span>
                    <span class="distill-record-chevron" aria-hidden="true">▾</span>
                </button>
                <div class="distill-record-body" id="distillBody${i}" hidden=""></div>
            </div>`;
        }).join("");

        box.innerHTML = `<div class="panel">
            <div class="panel-head">
                <span class="panel-title">提炼记录</span>
                <span class="hint">共 ${runs.length} 条（服务端台账，换浏览器也能看到）</span>
            </div>
            ${rows}
        </div>`;

        box.querySelectorAll("[data-run]").forEach((btn) => {
            btn.onclick = () => toggleDistillRecord(btn.dataset.run, btn);
        });
    } catch (error) {
        box.innerHTML = `<div class="panel"><div class="hint">读取记录失败：${esc(error.message)}</div></div>`;
    }
}

/** 展开某次提炼：显示范围、耗时与产出清单 */
async function toggleDistillRecord(runId, head) {
    const body = head.parentElement.querySelector(".distill-record-body");
    if (!body) return;
    if (!body.hidden) {
        body.hidden = true;
        head.setAttribute("aria-expanded", "false");
        return;
    }
    body.hidden = false;
    head.setAttribute("aria-expanded", "true");
    body.innerHTML = '<div class="hint">读取中…</div>';
    try {
        const query = new URLSearchParams({ limit: "50" });
        const target = distillTargetUser();
        if (target) query.set("user", target);
        const data = await api(`/api/distill/history?${query.toString()}`);
        const run = (data.runs || []).find((r) => r.run_id === runId);
        if (!run) { body.innerHTML = '<div class="hint">记录不存在</div>'; return; }
        const lines = [
            `时间窗：${run.since ? run.since.slice(0, 10) : "不限"} → ${run.until ? run.until.slice(0, 10) : "现在"}`,
            `处理范围：${run.category} · ${run.file_count} 篇`,
            run.task_id ? `任务：${run.task_id}` : "",
            run.finished_at ? `完成：${new Date(run.finished_at).toLocaleString("zh-CN")}` : "",
            run.error ? `错误：${run.error}` : "",
        ].filter(Boolean);
        const outputs = run.output_uris || [];
        // 每篇产出标明是「新增」还是「改写」：旧记录没有分类信息时按改写算
        const addedSet = new Set(run.added_uris || []);
        const updatedSet = new Set(run.updated_uris || []);
        // 老记录没存分类清单（加字段之前），宁可标不出来也不乱标
        const hasKindInfo = addedSet.size > 0 || updatedSet.size > 0;
        const kindOf = (uri) => (addedSet.has(uri) ? "added" : "updated");
        const addedCount = outputs.filter((u) => kindOf(u) === "added").length;
        const updatedCount = outputs.length - addedCount;
        const kindBadge = (kind) => {
            if (!hasKindInfo) return "";
            return kind === "added"
                ? '<span class="distill-kind is-added">◆ 新增</span>'
                : '<span class="distill-kind is-updated">◇ 改写</span>';
        };
        const counts = !hasKindInfo ? "" : [
            addedCount ? `新增 ${addedCount}` : "",
            updatedCount ? `改写 ${updatedCount}` : "",
        ].filter(Boolean).join(" · ");
        // 指令可能很长（历史记录里还带过文件清单），默认截断，可展开
        const rawInstruction = String(run.instruction || "").split("\n")[0].trim();
        const shortInstruction = rawInstruction.length > 80
            ? rawInstruction.slice(0, 80) + "…" : rawInstruction;
        const instructionHtml = rawInstruction
            ? `<div class="hint distill-instruction" title="${esc(rawInstruction)}">
                  指令：<span class="distill-instruction-text">${esc(shortInstruction)}</span>
                  ${rawInstruction.length > 80 ? '<button class="btn btn-sm distill-instruction-toggle">展开</button>' : ""}
               </div>` : "";
        body.innerHTML = `<div class="distill-detail-empty">
            ${lines.map((x) => `<div>${esc(x)}</div>`).join("")}
            ${instructionHtml}
        </div>
        ${outputs.length ? `<div class="distill-detail-group">
            <div class="distill-detail-title">本次产出 ${outputs.length} 篇${counts ? `（${counts}）` : ""}（点开看正文）</div>
            ${outputs.map((uri) => `<button class="distill-file" data-uri="${esc(uri)}">
                ${kindBadge(kindOf(uri))}
                <span class="distill-file-name">${esc(uri.split("/").pop())}</span>
                <span class="distill-file-hint">查看</span>
            </button>`).join("")}
        </div>` : ""}`;
        const toggle = body.querySelector(".distill-instruction-toggle");
        if (toggle) {
            toggle.onclick = () => {
                const span = body.querySelector(".distill-instruction-text");
                const expanded = toggle.dataset.expanded === "1";
                span.textContent = expanded ? shortInstruction : rawInstruction;
                toggle.textContent = expanded ? "展开" : "收起";
                toggle.dataset.expanded = expanded ? "0" : "1";
            };
        }
        body.querySelectorAll("[data-uri]").forEach((btn) => {
            btn.onclick = () => previewRunOutput(run, btn.dataset.uri, btn);
        });
    } catch (error) {
        body.innerHTML = `<div class="hint">读取失败：${esc(error.message)}</div>`;
    }
}

/** 预览产出正文：直接在所点的文件下方就地展开，再点一次收起 */
async function previewRunOutput(run, uri, button) {
    const group = button.closest(".distill-detail-group") || button.parentElement;
    const wasOpen = button.dataset.open === "1";
    // 先收起同组里已展开的
    group.querySelectorAll(".distill-inline-preview").forEach((n) => n.remove());
    group.querySelectorAll(".distill-file.is-picked").forEach((b) => {
        b.classList.remove("is-picked");
        delete b.dataset.open;
    });
    if (wasOpen) return;

    button.classList.add("is-picked");
    button.dataset.open = "1";

    const box = document.createElement("div");
    box.className = "distill-inline-preview";
    button.after(box);

    if ((run.uris?.deletes || []).includes(uri)) {
        box.innerHTML = '<div class="hint">该文件已被删除，无正文可看</div>';
        return;
    }
    box.innerHTML = '<div class="hint">读取中…</div>';
    try {
        const data = await api(`/api/content?user=${encodeURIComponent(run.user_id)}&uri=${encodeURIComponent(uri)}`);
        box.innerHTML = `<div class="distill-preview-head">
                <span>${esc(uri.split("/").pop())}</span>
                <button class="btn btn-sm" data-close="1">收起</button>
            </div>
            <div class="distill-preview-body md-body">${renderMarkdown(data.content || "")}</div>`;
        bindMarkdownLinks(box, uri);
        const close = box.querySelector("[data-close]");
        if (close) close.onclick = () => {
            box.remove();
            button.classList.remove("is-picked");
            delete button.dataset.open;
        };
    } catch (error) {
        box.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

PAGES.distill = renderDistillPage;
