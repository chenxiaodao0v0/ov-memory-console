/* 记忆提炼页
 *
 * 复用 OpenViking 原生 `compile --skill memory`：模型会在目标记忆目录内
 * 自行 ls/search/read，把零散经验整合成结构化文档（add/update/delete）。
 *
 * 重要：它会改写用户自己的私有记忆（新增整合文档、更新已有条目），
 * 所以触发前必须明确确认，且只允许对「自己」的记忆做。
 */

const DISTILL_CATEGORIES = [
    { value: "all", label: "全部记忆（一次整合所有类型）" },
    { value: "experiences", label: "经验 experiences" },
    { value: "cases", label: "案例 cases" },
    { value: "events", label: "事件 events" },
    { value: "entities", label: "实体 entities" },
    { value: "preferences", label: "偏好 preferences" },
];

const DISTILL_MEMORY_KEY = "ov-console-distill";

let distillState = { taskId: null, user: null, target: null, timer: null, lastResult: null };

/* ---------- 页面 ---------- */

async function renderDistillPage() {
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    if (!me) {
        renderPage("distill", '<div class="notice err">未选择身份</div>');
        return;
    }
    const options = DISTILL_CATEGORIES.map((c) =>
        `<option value="${c.value}">${esc(c.label)}</option>`).join("");
    renderPage("distill", `
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">提炼我的记忆</span>
                <span class="badge mute">${esc(me)}</span>
            </div>
            <div class="panel-note">
                会让 OpenViking 阅读你指定范围内的经验，合并重复结论、补齐缺失环节，
                产出一份更完整的结构化文档。只处理你自己的记忆。
            </div>

            <div class="distill-form">
                <label class="field">
                    <span class="field-label">范围</span>
                    <div class="field-control">
                        <select id="distillCategory">${options}</select>
                    </div>
                </label>
                <label class="field">
                    <span class="field-label">整合意图 <span class="req">建议填写</span></span>
                    <div class="field-control">
                        <input type="text" id="distillInstruction"
                               placeholder="例：把主题相同的案例合并成一篇，保留各自复现步骤">
                    </div>
                </label>
                <div class="preset-row" id="distillPresets"></div>
                <div class="form-actions">
                    <button class="btn btn-primary" id="distillStart">开始提炼</button>
                    <span class="hint" id="distillHint">正在读取记忆规模…</span>
                </div>
            </div>

            <div class="notice warn distill-warn">
                ⚠ 提炼会<b>改写你的私有记忆</b>：可能新增整合文档、更新已有条目的版本。
                不可自动撤销，建议先用小范围（如单个分类）试一次。
            </div>
        </div>

        <div id="distillProgress"></div>
        <div id="distillHistory"></div>`);

    el("distillStart").onclick = startDistill;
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

/* ---------- 预检：各分类大小 ---------- */

async function loadDistillPreview(me) {
    const select = el("distillCategory");
    if (!select) return;
    try {
        const data = await api(`/api/distill/preview?user=${encodeURIComponent(me)}`);
        const counts = data.counts || {};
        const options = DISTILL_CATEGORIES.map((c) => {
            const n = c.value === "all" ? data.total : (counts[c.value] || 0);
            const over = c.value === "all" && data.total > data.safe_limit;
            return `<option value="${c.value}"${over ? " disabled" : ""}>`
                + `${esc(c.label)}（${n} 篇${over ? "，过多" : ""}）</option>`;
        }).join("");
        select.innerHTML = options;
        select.value = data.recommended || "all";

        const box = el("distillHint");
        if (box) {
            if (data.total > data.safe_limit) {
                box.innerHTML = `你共有 ${data.total} 篇记忆，超过整根提炼的安全上限`
                    + `（${data.safe_limit} 篇）。已为你选中最大的分类，建议逐类提炼。`;
            } else if (data.total) {
                box.textContent = `共有 ${data.total} 篇记忆，可直接提炼。`;
            } else {
                box.textContent = "没有可提炼的记忆。";
            }
        }
    } catch (error) {
        /* 预检失败不阻断，用户仍可手动选 */
    }
}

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

/* ---------- 触发 ---------- */

async function startDistill() {
    const me = (typeof currentUserId === "function") ? currentUserId() : null;
    if (!me) return;
    const category = el("distillCategory").value;
    const label = DISTILL_CATEGORIES.find((c) => c.value === category)?.label || category;
    const instruction = (el("distillInstruction").value || "").trim();

    const tip = `确认提炼 ${me} 的记忆？\n\n`
        + (instruction ? "" : "提示：未填写整合意图时，模型可能判断无需改动而返回空结果。\n\n")
        + `范围：${label}\n`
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
            body: JSON.stringify({ user: me, category, instruction: instruction || undefined }),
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

/* ---------- 本地历史（便于回看） ---------- */

function readDistillHistory() {
    try {
        return JSON.parse(localStorage.getItem(DISTILL_MEMORY_KEY) || "[]");
    } catch (error) {
        return [];
    }
}

function saveDistillHistory(entry) {
    const list = readDistillHistory().slice(0, 19);
    list.unshift(entry);
    localStorage.setItem(DISTILL_MEMORY_KEY, JSON.stringify(list));
}

function renderDistillHistory() {
    const box = el("distillHistory");
    if (!box) return;
    const list = readDistillHistory();
    if (!list.length) { box.innerHTML = ""; return; }

    const rows = list.map((e, index) => {
        const ok = e.status === "completed";
        const meta = [
            new Date(e.at).toLocaleString("zh-CN"),
            e.seconds ? `${Math.round(e.seconds)} 秒` : "",
            ok ? `新增 ${e.adds ?? 0} · 更新 ${e.updates ?? 0}` : "",
            e.error ? esc(e.error) : "",
        ].filter(Boolean).join(" · ");
        return `<div class="distill-record" data-index="${index}">
            <button class="distill-record-head" data-toggle="${index}">
                <span class="badge ${ok ? "ok" : "err"}">${ok ? "完成" : "失败"}</span>
                <span class="distill-record-target">${esc((e.target || "").replace("viking://user/", "~/"))}</span>
                <span class="distill-record-meta">${meta}</span>
                <span class="distill-record-chevron" aria-hidden="true">▾</span>
            </button>
            <div class="distill-record-body" id="distillBody${index}" hidden></div>
        </div>`;
    }).join("");

    box.innerHTML = `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">提炼记录</span>
            <span class="hint">共 ${list.length} 次，点开可看每次产出了什么</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="distillClearHistory">清空</button>
        </div>
        ${rows}
    </div>`;

    box.querySelectorAll("[data-toggle]").forEach((btn) => {
        btn.onclick = () => toggleDistillRecord(Number(btn.dataset.toggle));
    });
    const clear = el("distillClearHistory");
    if (clear) clear.onclick = () => {
        if (!window.confirm("清空本机提炼记录？已产出的文档不受影响。")) return;
        localStorage.removeItem(DISTILL_MEMORY_KEY);
        renderDistillHistory();
    };
}

/** 展开某次提炼的详情：文件清单 + 点击预览正文 */
function toggleDistillRecord(index) {
    const body = el(`distillBody${index}`);
    const head = document.querySelector(`[data-toggle="${index}"]`);
    const record = readDistillHistory()[index];
    if (!body || !record) return;
    if (!body.hidden) {
        body.hidden = true;
        if (head) head.setAttribute("aria-expanded", "false");
        return;
    }
    body.hidden = false;
    if (head) head.setAttribute("aria-expanded", "true");

    const uris = record.uris || {};
    const groups = [
        ["新增", uris.adds || [], "add"],
        ["更新", uris.updates || [], "upd"],
        ["删除", uris.deletes || [], "del"],
    ].filter(([, items]) => items.length);

    if (!groups.length) {
        body.innerHTML = `<div class="distill-detail-empty">`
            + (record.status === "completed"
                ? "这次没有产生改动（该范围内容可能已经整合得足够好）"
                : `失败原因：${esc(record.error || "未知")}`)
            + (record.taskId ? `<div class="hint">任务 ${esc(record.taskId)}</div>` : "")
            + `</div>`;
        return;
    }

    body.innerHTML = groups.map(([label, items, kind]) => `
        <div class="distill-detail-group">
            <div class="distill-detail-title">${label} ${items.length} 篇</div>
            ${items.map((uri) => `
                <button class="distill-file" data-uri="${esc(uri)}" data-kind="${kind}">
                    <span class="distill-file-name">${esc(uri.split("/").pop())}</span>
                    <span class="distill-file-hint">查看</span>
                </button>`).join("")}
        </div>`).join("") + `
        <div class="distill-preview" id="distillPreview${index}" hidden></div>`;

    body.querySelectorAll("[data-uri]").forEach((btn) => {
        btn.onclick = () => previewDistillFile(index, btn.dataset.uri, btn);
    });
}

/** 预览某次提炼产出的文件正文 */
async function previewDistillFile(index, uri, button) {
    const box = el(`distillPreview${index}`);
    if (!box) return;
    const record = readDistillHistory()[index];
    // 已被删除的文件读不到，直接提示
    if ((record?.uris?.deletes || []).includes(uri)) {
        box.hidden = false;
        box.innerHTML = '<div class="hint">该文件已被删除，无正文可看</div>';
        return;
    }
    box.hidden = false;
    box.innerHTML = '<div class="hint">读取中…</div>';
    document.querySelectorAll(".distill-file.is-picked").forEach((b) => b.classList.remove("is-picked"));
    button.classList.add("is-picked");
    try {
        const data = await api(`/api/content?user=${encodeURIComponent(record.user)}&uri=${encodeURIComponent(uri)}`);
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
