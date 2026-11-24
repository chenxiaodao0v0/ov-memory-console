/* 租户记忆页
 *
 * 一期只做租户维度：按客户看「有哪些经验、谁贡献的」。
 * 不做项目细分——先把「找得到客户」这件事跑通。
 *
 * 数据全部来自服务端实际目录（/api/tenant/*），页面不缓存状态，
 * 免得界面上看到的和 viking:// 里真实存在的对不上。
 */

const TENANT_COLLAPSE_KEY = "ov-console-tenant-open";

/** 上次展开过哪些租户，切走再回来还接着展开 */
function readTenantOpen() {
    try {
        return JSON.parse(localStorage.getItem(TENANT_COLLAPSE_KEY) || "{}");
    } catch (error) {
        return {};
    }
}

function saveTenantOpen(map) {
    localStorage.setItem(TENANT_COLLAPSE_KEY, JSON.stringify(map));
}

function tenantCard(item, open) {
    const owners = (item.owners || [])
        .map((owner) => `${owner.user}(${owner.count})`)
        .join("、") || "—";
    const aliases = (item.aliases || []).join(" / ");
    return `
        <details class="tenant-card" data-tenant="${esc(item.name)}"${open ? " open" : ""}>
            <summary>
                <span class="tenant-name">${esc(item.name)}</span>
                <span class="badge ${item.count ? "ok" : ""}">${item.count} 条</span>
                <span class="tenant-owners">${esc(owners)}</span>
                ${aliases ? `<span class="tenant-alias">${esc(aliases)}</span>` : ""}
            </summary>
            <div class="tenant-body" data-body="${esc(item.name)}">
                <div class="empty">展开后加载…</div>
            </div>
        </details>`;
}

/** 项目记忆卡区：从租户记忆提炼出来的工作线 */
function projectsHtml(tenant, projects) {
    const rows = projects.map((item) => `
        <div class="proj-item" data-proj="${esc(item.uri)}">
            <div class="proj-name">${esc(item.name)}</div>
            <div class="proj-summary">${esc(item.summary || "（无摘要）")}</div>
        </div>`).join("");
    return `
        <div class="tenant-projects">
            <div class="proj-head">
                <span>项目记忆（${projects.length}）</span>
                <span class="grow"></span>
                <button class="btn btn-sm" data-distill="${esc(tenant)}">
                    ${projects.length ? "重新提炼" : "提炼项目"}
                </button>
                <button class="btn btn-sm" data-distill-apply="${esc(tenant)}" hidden>确认写入</button>
            </div>
            ${projects.length
                ? `<div class="proj-list">${rows}</div>`
                : '<div class="empty">还没有提炼过。点「提炼项目」让模型从这些记忆里归纳工作线。</div>'}
        </div>`;
}

/** 单个租户下的记忆条目表 */
function tenantItemsHtml(detail, projects) {
    if (!detail.items.length) {
        return '<div class="empty">这个租户下还没有记忆</div>';
    }
    const weak = detail.items.filter((item) => item.matched_in === "text").length;
    const rows = detail.items.map((item, index) => `
        <tr data-matched="${esc(item.matched_in || "title")}">
            <td class="t-title">${esc(item.title)}</td>
            <td class="t-owner">${esc(item.owner || "—")}</td>
            <td class="t-alias mono">${esc(item.matched_alias || "—")}</td>
            <td class="t-match">${item.matched_in === "text"
                ? '<span class="badge warn" title="正文命中，建议复核">正文</span>'
                : '<span class="badge">标题</span>'}</td>
            <td class="t-time">${esc((item.collected_at || "").slice(0, 10))}</td>
            <td class="t-actions">
                <button class="btn btn-sm" data-view="${esc(item.uri)}">查看</button>
                ${item.source ? `<a class="btn btn-sm" href="#" data-copy="${esc(item.source)}">源</a>` : ""}
            </td>
        </tr>`).join("");
    return `${projectsHtml(detail.tenant, projects || [])}
        <div class="tenant-filter">
            <label><input type="checkbox" class="only-text"> 只看正文命中</label>
            <span class="tenant-filter-hint">${weak
                ? `有 ${weak} 条是正文命中，建议复核`
                : "全部来自标题命中"}</span>
        </div>
        <table class="tenant-table">
        <thead><tr>
            <th>记忆</th><th>贡献者</th><th>命中别名</th><th>匹配方式</th>
            <th>归集日期</th><th></th>
        </tr></thead>
        <tbody>${rows}</tbody>
    </table>`;
}

async function loadTenantDetail(tenant, box) {
    box.innerHTML = '<div class="empty">加载中…</div>';
    try {
        const [detail, projData] = await Promise.all([
            api(`/api/tenant/detail?tenant=${encodeURIComponent(tenant)}`),
            api(`/api/tenant/projects?tenant=${encodeURIComponent(tenant)}`)
                .catch(() => ({ projects: [] })),
        ]);
        box.innerHTML = tenantItemsHtml(detail, projData.projects || []);
    } catch (error) {
        box.innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

/** 触发提炼（dry_run=true 先看，false 才写） */
async function runDistill(tenant, box, apply) {
    const btn = box.querySelector(apply ? "[data-distill-apply]" : "[data-distill]");
    const head = box.querySelector(".proj-head");
    const hint = document.createElement("span");
    hint.className = "proj-hint";
    hint.textContent = apply ? "正在写入（要一两分钟）…" : "正在提炼（要一两分钟）…";
    head.appendChild(hint);
    if (btn) btn.disabled = true;
    try {
        const result = await api("/api/tenant/distill", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tenant, dry_run: !apply }),
        });
        const count = (result.projects || []).length;
        if (!apply) {
            // 预览：把候选列出来，给一个"确认写入"按钮
            hint.textContent = `识别出 ${count} 个项目（未写入）`;
            const preview = box.querySelector(".proj-list");
            const html = (result.projects || []).map((item) =>
                `<div class="proj-item"><div class="proj-name">${esc(item.name)}</div>
                 <div class="proj-summary">${esc(item.summary || "")}</div></div>`).join("");
            if (preview) preview.innerHTML = html;
            const applyBtn = box.querySelector("[data-distill-apply]");
            if (applyBtn) applyBtn.hidden = false;
        } else {
            hint.textContent = `已写入 ${count} 个项目`;
            setTimeout(() => loadTenantDetail(tenant, box), 1200);
        }
    } catch (error) {
        hint.textContent = `失败：${error.message}`;
        hint.classList.add("err-text");
    } finally {
        if (btn) btn.disabled = false;
    }
}

/** 在页面底部展开一份内容 */
async function showTenantContent(uri) {
    const box = el("tenantViewer");
    if (!box) return;
    box.hidden = false;
    box.innerHTML = '<div class="empty">加载中…</div>';
    try {
        const data = await api(`/api/tenant/content?uri=${encodeURIComponent(uri)}`);
        box.innerHTML = `
            <div class="viewer-head">
                <span class="mono">${esc(uri)}</span>
                <button class="btn btn-sm" id="tenantViewerClose">关闭</button>
            </div>
            <pre class="viewer-body">${esc(data.content)}</pre>`;
        el("tenantViewerClose").onclick = () => { box.hidden = true; };
        box.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (error) {
        box.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

/** 当前选中的要归集哪位成员 */
function selectedTenantUser() {
    const sel = el("tenantUserSel");
    return (sel && sel.value) || state.user || "";
}

/** 记住上次选的成员，切走再回来不用重选 */
const TENANT_USER_KEY = "ov-console-tenant-user";

/** 触发一次归集。默认只看不写，必须再点一次确认才真写。 */
async function runTenantCollect(apply) {
    const user = selectedTenantUser();
    if (!user) {
        el("tenantCollectBox").innerHTML = '<div class="notice err">先选择要归集哪位成员</div>';
        return;
    }
    localStorage.setItem(TENANT_USER_KEY, user);
    const box = el("tenantCollectBox");
    box.innerHTML = `<div class="empty">${apply ? "正在写入" : "正在预览"}…</div>`;
    try {
        const data = await api("/api/tenant/collect", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user, dry_run: !apply, limit: 0 }),
        });
        const s = data.stats || {};
        box.innerHTML = `
            <div class="notice ${apply ? "" : "warn"}">
                ${apply ? "已写入" : "仅预览，未写入"} · ${esc(user)}：
                扫描 ${s.scanned} · 命中 ${s.matched} · 复制 ${s.copied}
                · 跳过 ${s.skipped} · 敏感 ${s.indexed} · 失败 ${s.failed} · 疑似 ${s.suspect}
            </div>`;
        if (apply) {
            // 写完刷新：租户条数、批次列表都要立刻对上
            await renderTenantsPage();
        }
    } catch (error) {
        box.innerHTML = `<div class="notice err">失败:${esc(error.message)}</div>`;
    }
}

/** 租户名单编辑区：加客户、改别名、删除 */
function whitelistHtml(tenants) {
    const names = Object.keys(tenants).sort();
    const rows = names.map((name) => `
        <tr data-tenant-row="${esc(name)}">
            <td class="wl-name">${esc(name)}</td>
            <td><input class="wl-alias" data-for="${esc(name)}"
                       value="${esc((tenants[name] || []).join(", "))}"
                       placeholder="英文简称，逗号分隔"></td>
            <td class="t-actions"><button class="btn btn-sm btn-danger" data-del-tenant="${esc(name)}">删除</button></td>
        </tr>`).join("");
    return `
        <details class="tenant-wl-config" id="tenantWhitelist">
            <summary>租户名单（${names.length} 个）· 点开可增删</summary>
            <div class="tenant-body">
                <table class="tenant-table wl-table">
                    <thead><tr><th>租户名</th><th>别名（英文简称，逗号分隔）</th><th></th></tr></thead>
                    <tbody id="wlBody">${rows}</tbody>
                </table>
                <div class="wl-add">
                    <span>新增：</span>
                    <input id="wlNewName" placeholder="中文名，如 南京银行" class="wl-input">
                    <input id="wlNewAlias" placeholder="别名，如 njcb" class="wl-input">
                    <button class="btn btn-sm" id="wlAddBtn">添加</button>
                </div>
                <div class="wl-actions">
                    <span class="wl-hint" id="wlHint">改完点保存，下一次归集立即生效（不用重启控制台）</span>
                    <span class="grow"></span>
                    <button class="btn btn-sm btn-primary" id="wlSaveBtn">保存名单</button>
                </div>
            </div>
        </details>`;
}

/** 从表格里收集当前名单（含未保存的编辑） */
function collectWhitelist() {
    const out = {};
    document.querySelectorAll("#wlBody tr[data-tenant-row]").forEach((row) => {
        const name = row.dataset.tenantRow;
        const input = row.querySelector(".wl-alias");
        const aliases = (input ? input.value : "")
            .split(/[,，\s]+/).map((a) => a.trim()).filter(Boolean);
        out[name] = aliases;
    });
    return out;
}

async function saveWhitelist() {
    const tenants = collectWhitelist();
    const hint = el("wlHint");
    if (!Object.keys(tenants).length) {
        hint.textContent = "至少要保留一个租户";
        hint.classList.add("err-text");
        return;
    }
    hint.classList.remove("err-text");
    hint.textContent = "保存中…";
    try {
        await api("/api/tenant/whitelist", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tenants }),
        });
        hint.textContent = "已保存，下一次归集会按新名单识别";
        await renderTenantsPage();
    } catch (error) {
        hint.textContent = `保存失败：${error.message}`;
        hint.classList.add("err-text");
    }
}

function addTenantRow(name, alias) {
    const body = el("wlBody");
    const tr = document.createElement("tr");
    tr.dataset.tenantRow = name;
    tr.innerHTML = `
        <td class="wl-name">${esc(name)}</td>
        <td><input class="wl-alias" data-for="${esc(name)}" value="${esc(alias || "")}"
                   placeholder="英文简称，逗号分隔"></td>
        <td class="t-actions"><button class="btn btn-sm btn-danger" data-del-tenant="${esc(name)}">删除</button></td>`;
    body.appendChild(tr);
}

/** 定时归集开关区：默认关闭，由人手动开 */
function scheduleHtml(sched) {
    const on = Boolean(sched.enabled);
    const hours = Number(sched.interval_hours || 24);
    const options = [6, 12, 24, 72].map((h) =>
        `<option value="${h}"${Math.abs(hours - h) < 0.5 ? " selected" : ""}>${
            h === 24 ? "每天" : h === 72 ? "每 3 天" : `每 ${h} 小时`}</option>`).join("");
    return `
        <div class="tenant-schedule">
            <label class="tenant-toggle">
                <input type="checkbox" id="schedToggle"${on ? " checked" : ""}>
                <span>定时归集</span>
            </label>
            <label class="tenant-interval">
                <span>间隔</span>
                <select id="schedInterval" class="select-sm">${options}</select>
            </label>
            <span class="tenant-sched-state" id="schedState">
                ${on ? `已开启 · 下次 ${esc(sched.next_run_at ? sched.next_run_at.replace("T", " ").slice(5, 16) : "待定")}`
                     : "已关闭"}
                ${sched.last_run_at ? ` · 上次 ${esc(sched.last_run_at.replace("T", " ").slice(5, 16))}` : ""}
            </span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="schedRunBtn"${sched.running ? " disabled" : ""}>
                ${sched.running ? "正在跑…" : "立即跑一轮"}
            </button>
        </div>`;
}

/** 开关/间隔变化：立刻落配置，后台线程跟着启停 */
async function saveSchedule() {
    const enabled = el("schedToggle").checked;
    const hours = Number(el("schedInterval").value);
    const state = el("schedState");
    state.textContent = "保存中…";
    try {
        const sched = await api("/api/tenant/schedule", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled, interval_hours: hours }),
        });
        state.textContent = sched.enabled
            ? `已开启 · 间隔 ${sched.interval_hours} 小时 · 下次 ${
                sched.next_run_at ? sched.next_run_at.replace("T", " ").slice(5, 16) : "待定"}`
            : "已关闭";
    } catch (error) {
        state.textContent = `保存失败：${error.message}`;
    }
}

async function runScheduleNow() {
    const btn = el("schedRunBtn");
    btn.disabled = true;
    btn.textContent = "正在跑…";
    try {
        const report = await api("/api/tenant/schedule/run", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        });
        const copied = report.copied || 0;
        const failed = report.failed || 0;
        window.alert(`跑完一轮：${report.users || 0} 位成员，复制 ${copied} 条` +
            (failed ? `，${failed} 人失败` : ""));
        await renderTenantsPage();
    } catch (error) {
        window.alert(`执行失败：${error.message}`);
    } finally {
        btn.disabled = false;
        btn.textContent = "立即跑一轮";
    }
}

/** 归集批次：撤销的入口 */
function batchRowsHtml(batches) {
    if (!batches.length) {
        return '<div class="empty">还没有归集过。点「归集并写入」会生成一个批次，可在这里撤销。</div>';
    }
    const statusText = {
        done: "已完成", running: "进行中", failed: "失败",
        rolled_back: "已撤销", rolling_back: "撤销中…", partial: "部分撤销",
    };
    const rows = batches.map((b) => {
        const s = b.stats || {};
        const can = b.can_rollback;
        return `<tr>
            <td class="mono">#${b.id}</td>
            <td>${esc((b.started_at || "").replace("T", " ").slice(0, 16))}</td>
            <td>${esc(b.user_id)}</td>
            <td>复制 ${s.copied || 0} · 跳过 ${s.skipped || 0}</td>
            <td><span class="badge ${b.status === "done" ? "ok" : ""}">${statusText[b.status] || b.status}</span></td>
            <td class="t-actions">${can
                ? `<button class="btn btn-sm btn-danger" data-rollback="${b.id}">撤销</button>`
                : ""}</td>
        </tr>`;
    }).join("");
    return `<table class="tenant-table">
        <thead><tr><th>批次</th><th>时间</th><th>成员</th><th>结果</th><th>状态</th><th></th></tr></thead>
        <tbody>${rows}</tbody>
    </table>`;
}

/** 撤销后轮询批次状态：OV 删一个文件约 7 秒，一批要一两分钟 */
async function waitRollback(batchId) {
    const box = document.getElementById("tenantBatchHint");
    for (let i = 0; i < 60; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 3000));
        const data = await api("/api/tenant/batches").catch(() => ({ batches: [] }));
        const batch = data.batches.find((item) => item.id === batchId);
        const left = 60 - i;
        if (box) {
            box.textContent = batch && batch.status === "rolling_back"
                ? `正在撤销批次 #${batchId}…（OV 侧删除较慢，请稍候）`
                : "";
        }
        if (!batch || (batch.status !== "rolling_back" && batch.status !== "running")) {
            if (box) box.textContent = "";
            await renderTenantsPage();
            return batch ? batch.status : "";
        }
        if (!left) break;
    }
    if (box) box.textContent = "撤销耗时较长，稍后刷新页面查看结果";
}

async function revokeBatch(batchId) {
    const ok = window.confirm(
        `撤销批次 #${batchId}？\n\n会删掉这一批复制到租户共享空间的副本。\n` +
        `源记忆不受影响，随时可以重新归集。\n\n` +
        `注意：OpenViking 删除较慢，一批可能要一两分钟。`);
    if (!ok) return;
    try {
        const result = await api("/api/tenant/rollback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ batch_id: batchId }),
        });
        if (result.already) {
            window.alert("这个批次已经撤销过了");
            return;
        }
        const hint = document.getElementById("tenantBatchHint");
        if (hint) hint.textContent = `正在撤销批次 #${batchId}…`;
        await waitRollback(batchId);
    } catch (error) {
        window.alert(`撤销失败：${error.message}`);
    }
}

async function renderTenantsPage() {
    const [data, userData, batchData, sched, wlData] = await Promise.all([
        api("/api/tenant/list"),
        api("/api/users").catch(() => ({ users: [] })),
        api("/api/tenant/batches").catch(() => ({ batches: [] })),
        api("/api/tenant/schedule").catch(() => ({ enabled: false, interval_hours: 24 })),
        api("/api/tenant/whitelist").catch(() => ({ tenants: {} })),
    ]);
    const whitelist = wlData.tenants || {};
    const open = readTenantOpen();

    // 成员直接给下拉选：让人手打 user_id 是设计错误。
    // 排除服务账号（svc- 开头）——归集它们没有意义，只会让下拉变脏。
    const users = (userData.users || [])
        .filter((item) => item.has_key !== false)
        .filter((item) => !String(item.user_id || "").startsWith("svc-"));
    const remembered = localStorage.getItem(TENANT_USER_KEY) || "";
    const current = users.some((item) => item.user_id === remembered)
        ? remembered
        : (users.some((item) => item.user_id === state.user) ? state.user
           : (users[0] ? users[0].user_id : ""));
    // 团队记忆账号（如 TeamRD）不是自然人，但也是有效记忆空间，标出来免得看着奇怪
    const teamAccounts = new Set(
        (data.tenants || []).flatMap((item) => item.owners || []).map((o) => o.user))
    const options = users.map((item) => {
        const tag = item.role === "admin" ? "（管理员）" : "";
        return `<option value="${esc(item.user_id)}"${item.user_id === current ? " selected" : ""}>`
            + `${esc(item.user_id)}${tag}</option>`;
    }).join("");

    const actions = `
        <button class="btn" id="tenantDryBtn">预览归集</button>
        <button class="btn btn-primary" id="tenantApplyBtn">归集并写入</button>
        <button class="btn" id="tenantReindexBtn" title="租户索引（_tenant.md）条数对不上时点这个">重建索引</button>`;

    const cards = data.tenants.length
        ? data.tenants.map((item) => tenantCard(item, open[item.name])).join("")
        : '<div class="empty">还没有租户记忆。先点「预览归集」看看能识别出什么。</div>';

    const body = `
        <div class="tenant-toolbar">
            <label class="tenant-pick">
                <span>归集哪位成员</span>
                <select id="tenantUserSel" class="select-sm">${options || '<option value="">（没有可用成员）</option>'}</select>
            </label>
            <span class="tenant-pick-hint">只扫描这位成员的记忆；命中的复制到租户共享空间</span>
        </div>
        ${scheduleHtml(sched)}
        ${whitelistHtml(whitelist)}
        <div class="tenant-summary">
            <span>共 <b>${data.total}</b> 条记忆，分布在 <b>${data.tenants.length}</b> 个租户</span>
            <span class="tenant-whitelist">白名单 ${data.whitelist.length} 个：${esc(data.whitelist.join("、"))}</span>
        </div>
        <div id="tenantCollectBox"></div>
        <div class="tenant-list">${cards}</div>
        <details class="tenant-batches" id="tenantBatches">
            <summary>归集批次（可撤销）</summary>
            <div class="tenant-body">
                <div class="tenant-batch-hint" id="tenantBatchHint"></div>
                ${batchRowsHtml(batchData.batches || [])}
            </div>
        </details>
        <div id="tenantViewer" class="tenant-viewer" hidden></div>`;

    renderPage("tenants", body, actions);

    document.querySelectorAll("[data-rollback]").forEach((btn) => {
        btn.addEventListener("click", () => revokeBatch(Number(btn.dataset.rollback)));
    });

    el("tenantReindexBtn").addEventListener("click", async () => {
        const btn = el("tenantReindexBtn");
        btn.disabled = true;
        btn.textContent = "重建中…";
        try {
            const result = await api("/api/tenant/reindex", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({}),
            });
            const errors = result.errors || [];
            if (errors.length) {
                window.alert(`重建了 ${result.rebuilt.length} 个，失败 ${errors.length} 个：\n` +
                    errors.join("\n") + "\n\n刚写完文件时索引会被占用，稍等再试。");
            }
            await renderTenantsPage();
        } catch (error) {
            window.alert(`重建失败：${error.message}`);
        } finally {
            btn.disabled = false;
            btn.textContent = "重建索引";
        }
    });

    // 白名单编辑：删除 / 添加 / 保存
    document.querySelectorAll("[data-del-tenant]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const row = btn.closest("tr");
            if (row) row.remove();
            const left = document.querySelectorAll("#wlBody tr").length;
            el("wlHint").textContent = `已删除该行，剩 ${left} 个；点保存生效`;
        });
    });
    el("wlAddBtn").addEventListener("click", () => {
        const name = (el("wlNewName").value || "").trim();
        const alias = (el("wlNewAlias").value || "").trim();
        if (!name) { el("wlHint").textContent = "先填租户中文名"; return; }
        if (document.querySelector(`#wlBody tr[data-tenant-row="${name}"]`)) {
            el("wlHint").textContent = `「${name}」已在名单里`;
            return;
        }
        addTenantRow(name, alias);
        el("wlNewName").value = "";
        el("wlNewAlias").value = "";
        el("wlHint").textContent = `已加「${name}」，点保存生效`;
    });
    el("wlSaveBtn").addEventListener("click", saveWhitelist);

    el("schedToggle").addEventListener("change", saveSchedule);
    el("schedInterval").addEventListener("change", saveSchedule);
    el("schedRunBtn").addEventListener("click", runScheduleNow);

    el("tenantDryBtn").onclick = () => runTenantCollect(false);
    el("tenantApplyBtn").onclick = () => {
        if (!window.confirm("会把命中的记忆复制到租户共享空间（全员可见）。\n\n源记忆不受影响，可以撤销。继续？")) return;
        runTenantCollect(true);
    };

    // 展开时才加载明细；记住展开状态
    document.querySelectorAll(".tenant-card").forEach((card) => {
        const tenant = card.dataset.tenant;
        const box = card.querySelector(".tenant-body");
        card.addEventListener("toggle", () => {
            const map = readTenantOpen();
            map[tenant] = card.open;
            saveTenantOpen(map);
            if (card.open && !box.dataset.loaded) {
                box.dataset.loaded = "1";
                loadTenantDetail(tenant, box);
            }
        });
        if (card.open) {
            box.dataset.loaded = "1";
            loadTenantDetail(tenant, box);
        }
        box.addEventListener("change", (event) => {
            const box2 = event.target.closest(".only-text");
            if (!box2) return;
            const table = box.querySelector(".tenant-table");
            if (table) table.classList.toggle("only-text", box2.checked);
        });
        box.addEventListener("click", (event) => {
            const distill = event.target.closest("[data-distill]");
            if (distill) { runDistill(distill.dataset.distill, box, false); return; }
            const applyBtn = event.target.closest("[data-distill-apply]");
            if (applyBtn) { runDistill(applyBtn.dataset.distillApply, box, true); return; }
            const proj = event.target.closest("[data-proj]");
            if (proj) { showTenantContent(proj.dataset.proj); return; }
            const view = event.target.closest("[data-view]");
            if (view) { showTenantContent(view.dataset.view); return; }
            const copy = event.target.closest("[data-copy]");
            if (copy) {
                event.preventDefault();
                navigator.clipboard?.writeText(copy.dataset.copy);
            }
        });
    });
}

PAGES.tenants = renderTenantsPage;
