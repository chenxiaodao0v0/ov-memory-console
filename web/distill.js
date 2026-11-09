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

/* ---------- 页面 ---------- */

async function renderDistillPage() {
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    if (!me) {
        renderPage("distill", '<div class="notice err">未选择身份</div>');
        return;
    }
    const options = DISTILL_CATEGORIES.map((c) =>
        `<option value="${c.value}">${esc(c.label)}</option>`).join("");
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
    el("distillCategory").onchange = () => loadDistillPreview(me);
    el("distillWindow").onchange = () => {
        const custom = el("distillWindow").value === "custom";
        const box = el("distillCustom");
        if (box) box.hidden = !custom;
        loadDistillPreview(me);
    };
    ["distillSince", "distillUntil"].forEach((id) => {
        const node = el(id);
        if (node) node.onchange = () => loadDistillPreview(me);
    });
    renderDistillPresets();
    renderDistillHistory();
    loadDistillPreview(me);
    // 页面重进时若还有未完任务，继续轮询
    if (distillState.taskId && distillState.user === me) resumeDistillPolling();
}

const DISTILL_INSTRUCTION_PRESETS = [
    "把主题相同的条目合并成一篇，保留各自的复现步骤与结论，不要删除原文件",
    "找出重复或冲突的结论，合并重复项，冲突处标注各自适用条件",
    "补齐缺失的验证方式与注意事项，形成可复用的操作手册",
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
        const over = data.over_limit;
        if (box) {
            if (data.need_baseline) {
                box.className = "distill-scope is-over";
                box.innerHTML = esc(data.message || "还没有成功的提炼记录，无法增量。");
            } else if (over) {
                box.className = "distill-scope is-over";
                box.innerHTML = `<b>${esc(data.window_label)}有 ${selected} 篇</b>，超过单次上限 ${data.safe_limit} 篇。请缩短时间范围。`;
            } else {
                box.className = "distill-scope";
                const extra = data.baseline
                    ? `<div class="hint">上次提炼：${esc(String(data.baseline.at).slice(0, 16).replace("T", " "))}`
                      + `（产出 ${data.baseline.outputs} 篇，本次已排除）</div>`
                    : "";
                box.innerHTML = `<b>将处理 ${selected} 篇</b>（${esc(data.window_label)}，上限 ${data.safe_limit} 篇）${extra}`;
            }
        }
        const btn = el("distillStart");
        if (btn) btn.disabled = over || selected === 0;
    } catch (error) {
        if (box) box.innerHTML = `<span class="hint">预检失败：${esc(error.message)}</span>`;
    }
}

/* ---------- 触发 ---------- */

async function startDistill() {
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    if (!me) return;
    const category = el("distillCategory").value;
    const label = DISTILL_CATEGORIES.find((c) => c.value === category)?.label || category;
    const instruction = (el("distillInstruction").value || "").trim();
    const win = currentWindowParams();
    const windowLabel = DISTILL_WINDOWS.find((w) => w.value === win.window)?.label || win.window;

    const tip = `确认提炼 ${me} 的记忆？\n\n`
        + (instruction ? "" : "提示：未填写整合意图时，模型可能判断无需改动而返回空结果。\n\n")
        + `类型：${label}\n时间：${windowLabel}\n`
        + (instruction ? `要求：${instruction}\n` : "")
        + `\n提炼会改写你的私有记忆：可能新增整合文档、更新已有条目。\n`
        + `此操作不可自动撤销，确认继续？`;
    if (!window.confirm(tip)) return;

    const button = el("distillStart");
    button.disabled = true;
    button.textContent = "提交中…";
    try {
        const data = await api("/api/distill", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                user: me, category, window: win.window,
                since: win.since || undefined, until: win.until || undefined,
                instruction: instruction || undefined,
            }),
        });
        distillState = { taskId: data.task_id, user: me, target: data.target, timer: null, lastResult: null };
        el("distillProgress").innerHTML = distillProgressHtml("pending", null);
        setStatus("提炼已提交，正在后台执行…", "ok");
        resumeDistillPolling();
    } catch (error) {
        setStatus(`提交失败：${error.message}`, "err");
        button.disabled = false;
        button.textContent = "开始提炼";
    }
}

/* ---------- 轮询 ---------- */

function resumeDistillPolling() {
    if (distillState.timer) clearInterval(distillState.timer);
    pollDistillOnce();
    distillState.timer = setInterval(pollDistillOnce, 3000);
}

async function pollDistillOnce() {
    const { taskId, user } = distillState;
    if (!taskId) return;
    try {
        const data = await api(`/api/distill/status?user=${encodeURIComponent(user)}`
            + `&task_id=${encodeURIComponent(taskId)}`);
        const done = ["completed", "failed", "cancelled"].includes(data.status);
        el("distillProgress").innerHTML = distillProgressHtml(data.status, data);
        if (!done) return;
        clearInterval(distillState.timer);
        distillState.timer = null;
        if (data.status === "completed") {
            const res = data.result || {};
            const adds = (res.adds || []).length;
            const updates = (res.updates || []).length;
            setStatus(`提炼完成：新增 ${adds} 篇、更新 ${updates} 篇`, "ok");
            saveDistillHistory({
                at: new Date().toISOString(), user, target: distillState.target,
                status: "completed", adds: adds, updates: updates,
                taskId,
                seconds: data.processing_seconds || null,
                uris: {
                    adds: res.adds || [],
                    updates: res.updates || [],
                    deletes: res.deletes || [],
                },
            });
        } else {
            setStatus(`提炼失败：${data.error || "未知原因"}`, "err");
            saveDistillHistory({
                at: new Date().toISOString(), user, target: distillState.target,
                status: "failed", error: data.error || "未知原因",
                taskId, seconds: data.processing_seconds || null,
            });
        }
        distillState.taskId = null;
        renderDistillHistory();
        const btn = el("distillStart");
        if (btn) { btn.disabled = false; btn.textContent = "开始提炼"; }
    } catch (error) {
        clearInterval(distillState.timer);
        distillState.timer = null;
        el("distillProgress").innerHTML = `<div class="notice err">查询进度失败：${esc(error.message)}</div>`;
    }
}

function distillProgressHtml(status, data) {
    if (status === "pending" && !data) {
        return `<div class="panel"><div class="panel-head">
            <span class="panel-title">执行中</span>
            <span class="badge warn">排队中</span>
        </div><div class="panel-note">已提交，等待 OpenViking 开始处理…</div></div>`;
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
            <span class="badge ${cls}">${esc(label)}</span>
            <span class="hint">${esc(secs)}</span>
        </div>
        ${data && data.error ? `<div class="notice err">${esc(data.error)}</div>` : ""}
        ${(res.adds || []).length ? `<div class="distill-block">
            <div class="distill-block-title">新增 ${res.adds.length} 篇</div>${list(res.adds)}</div>` : ""}
        ${(res.updates || []).length ? `<div class="distill-block">
            <div class="distill-block-title">更新 ${res.updates.length} 篇</div>${list(res.updates)}</div>` : ""}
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
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    const admin = (typeof isAdmin === "function") ? isAdmin() : true;
    try {
        const query = new URLSearchParams({ limit: "20" });
        if (!admin && me) query.set("user", me);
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
                ok ? `新增 ${r.adds} · 更新 ${r.updates}` : "",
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
        const me = (typeof currentUserId === "function") ? currentUserId() : null;
        const admin = (typeof isAdmin === "function") ? isAdmin() : true;
        if (!admin && me) query.set("user", me);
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
        body.innerHTML = `<div class="distill-detail-empty">
            ${lines.map((x) => `<div>${esc(x)}</div>`).join("")}
            ${run.instruction ? `<div class="hint" style="margin-top:6px">指令：${esc(run.instruction)}</div>` : ""}
        </div>
        ${outputs.length ? `<div class="distill-detail-group">
            <div class="distill-detail-title">本次产出 ${outputs.length} 篇（点开看正文）</div>
            ${outputs.map((uri) => `<button class="distill-file" data-uri="${esc(uri)}">
                <span class="distill-file-name">${esc(uri.split("/").pop())}</span>
                <span class="distill-file-hint">查看</span>
            </button>`).join("")}
        </div><div class="distill-preview" hidden></div>` : ""}`;
        body.querySelectorAll("[data-uri]").forEach((btn) => {
            btn.onclick = () => previewRunOutput(run, btn.dataset.uri, btn, body.querySelector(".distill-preview"));
        });
    } catch (error) {
        body.innerHTML = `<div class="hint">读取失败：${esc(error.message)}</div>`;
    }
}

/** 预览某次提炼的产出文件正文 */
async function previewRunOutput(run, uri, button, box) {
    if (!box) return;
    box.hidden = false;
    box.innerHTML = '<div class="hint">读取中…</div>';
    box.parentElement.querySelectorAll(".distill-file.is-picked")
        .forEach((b) => b.classList.remove("is-picked"));
    button.classList.add("is-picked");
    try {
        const data = await api(`/api/content?user=${encodeURIComponent(run.user_id)}&uri=${encodeURIComponent(uri)}`);
        box.innerHTML = `<div class="distill-preview-head">
                <span>${esc(uri.split("/").pop())}</span>
                <button class="btn btn-sm" data-close="1">收起</button>
            </div>
            <pre class="distill-preview-body">${esc(data.content || "")}</pre>`;
        const close = box.querySelector("[data-close]");
        if (close) close.onclick = () => { box.hidden = true; };
    } catch (error) {
        box.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

PAGES.distill = renderDistillPage;
