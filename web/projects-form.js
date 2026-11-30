/* 项目记忆页 · 新建/编辑表单
 *
 * 从 projects.js 拆出来：那边已经 700 行到顶了（单文件硬约束）。
 * 表单包含成员多选（用户列表）、管理员下拉、客户标签 chips（租户名单）、产品标签手输。
 */

/* ---------- 新建 / 编辑表单 ---------- */

/**
 * 打开新建/编辑表单。
 * 成员不再手输名字：从控制台已有的用户列表里勾选。ACL 认的是 user_id，
 * 手输拼错等于给了一个不存在的人，目录建完谁都进不去。
 */
async function openProjectForm(id, preset) {
    PROJECT_STATE.editing = id;
    const source = id ? (PROJECT_STATE.projects.find((p) => p.project_id === id) || {}) : {};
    // 从收件箱「建新项目」时把客户标签带进来，省得再造一遍名字对不上
    const seed = (preset && preset.customers) || [];
    const customers = (source.customers || seed).join(", ");
    const products = (source.products || []).join(", ");
    PROJECT_STATE.formMembers = new Map(
        (source.members || []).map((m) => [m.user, (m.level || "read").toLowerCase()]));
    PROJECT_STATE.formAdmin = source.admin || "";
    // 客户标签也改成从白名单选，避免手打出的名字和租户词表对不上
    PROJECT_STATE.formCustomers = [...(source.customers || seed)];

    el("projectFormHost").innerHTML = `<div class="panel proj-form">
        <div class="panel-head">
            <span class="panel-title">${id ? "编辑项目" : "新建项目"}</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="cancelProject">取消</button>
        </div>
        <div class="panel-note">
            项目 ID 建后不可改（ACL 挂在目录上，改名不能重配）。项目范围里写明「<b>不包含哪些工作</b>」很关键：实测能正确排除同客户的其他业务线（准确率 5/10 → 9/10）。
        </div>
        <div class="proj-form-grid">
            <label>项目 ID<input id="pId" value="${esc(source.project_id || "")}" placeholder="anta-peilian-01" ${id ? "readonly" : ""}></label>
            <label>项目名称<input id="pName" value="${esc(source.name || "")}" placeholder="安踏AI陪练一期上线"></label>
            <label>开始时间<input id="pStart" value="${esc(source.started_at || "")}" placeholder="2026-11-01"></label>
            <label class="proj-wide">项目范围（这次交付做什么 + 明确不做什么）
                <input id="pGoal" value="${esc(source.goal || "")}"
                       placeholder="12月前让课程学习数据在报表里完整可见，修复学时重复计算；不含待办、会员积分等其他业务线"></label>
            <label>客户标签（逗号分隔，≤3）<input id="pCustomers" value="${esc(customers)}" placeholder="安踏, 福耀"></label>
            <label>产品标签（逗号分隔，≤2）<input id="pProducts" value="${esc(products)}" placeholder="AI陪练"></label>
            <div class="proj-wide proj-customers">
                <div class="proj-members-head">
                    <span class="proj-label">客户标签（从租户白名单选，最多 3 个）</span>
                    <span class="grow"></span>
                    <input id="pCustomerSearch" class="member-search" placeholder="搜索客户…">
                </div>
                <div class="customer-chips" id="pCustomerChips"></div>
                <div class="hint" id="pCustomerHint"></div>
            </div>
        </div>
        <div class="proj-members">
            <div class="proj-members-head">
                <span class="proj-label">项目成员（从用户列表勾选）</span>
                <span class="grow"></span>
                <input id="pMemberSearch" class="member-search" placeholder="搜索用户…">
            </div>
            <div class="member-picker" id="pMemberPicker"><div class="empty">加载用户列表…</div></div>
            <div class="proj-members-head" style="margin-top:10px">
                <span class="proj-label">管理员（自动获得 manage，成员全离职也能进）</span>
                <select id="pAdmin" class="admin-select"></select>
            </div>
        </div>
        <div class="proj-form-actions">
            <button class="btn btn-primary" id="saveProject">保存</button>
            <span class="hint" id="projFormHint">保存后即可看到卡片；判定由大模型执行，结论直接落盘，判定依据可在记忆详情里查看。</span>
        </div>
    </div>`;
    el("projectFormHost").scrollIntoView({ behavior: "smooth", block: "nearest" });
    el("saveProject").onclick = saveProjectForm;
    el("cancelProject").onclick = () => { el("projectFormHost").innerHTML = ""; };
    el("pMemberSearch").oninput = () => paintMemberPicker(el("pMemberSearch").value);
    el("pCustomerSearch").oninput = () => paintCustomerChips(el("pCustomerSearch").value);

    await ensureUsers();
    paintMemberPicker("");
    await ensureTenants();
    paintCustomerChips("");
}

/** 拉一次客户白名单并缓存（来源：/api/tenant/whitelist 的 tenant_tenants） */
/** 从收件箱「建新项目」后，把当时勾选的记忆归入新项目 */
async function movePendingInbox(projectId) {
    const pending = PROJECT_STATE.pendingInboxMove;
    PROJECT_STATE.pendingInboxMove = null;
    if (!pending || !(pending.uris || []).length) return;
    try {
        const res = await api("/api/projects/inbox/move", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ customer: pending.customer, uris: pending.uris,
                                   project_id: projectId }),
        });
        setStatus(`项目已创建，并归入 ${(res.moved || []).length} 条收件箱记忆`
            + ((res.failed || []).length ? `（失败 ${res.failed.length} 条）` : ""), "ok");
        PROJECT_STATE.inboxCustomer = pending.customer;
        await loadProjects();
    } catch (error) {
        setStatus(`项目已创建，但归入收件箱记忆失败：${error.message}`, "err");
    }
}

async function ensureTenants() {
    if (PROJECT_STATE.tenants && PROJECT_STATE.tenants.length) return;
    try {
        const data = await api("/api/tenant/whitelist");
        PROJECT_STATE.tenants = Object.keys(data.tenants || {}).sort();
    } catch (error) {
        PROJECT_STATE.tenants = [];
    }
}

/** 客户标签选择器：点一下选中，再点取消，最多 3 个 */
function paintCustomerChips(keyword) {
    const host = el("pCustomerChips");
    if (!host) return;
    const list = PROJECT_STATE.tenants || [];
    const chosen = PROJECT_STATE.formCustomers || [];
    const word = String(keyword || "").trim().toLowerCase();
    const shown = list.filter((name) => !word || name.toLowerCase().includes(word));
    // 已选但不在白名单里的（历史数据）也要显示出来，否则会被静默丢掉
    const extras = chosen.filter((name) => !list.includes(name));

    host.innerHTML = [...new Set([...extras, ...shown])].map((name) => {
        const on = chosen.includes(name);
        return `<button type="button" class="cust-chip${on ? " is-on" : ""}"
            data-cust="${esc(name)}">${esc(name)}</button>`;
    }).join("") || '<span class="hint">没有匹配的客户</span>';

    host.querySelectorAll("[data-cust]").forEach((btn) => {
        btn.onclick = () => toggleCustomer(btn.dataset.cust);
    });
    const hint = el("pCustomerHint");
    if (hint) {
        hint.textContent = chosen.length
            ? `已选 ${chosen.length}/${PROJ_MAX_CUSTOMERS}：${chosen.join("、")}`
            : `未选客户（产品级项目可以不选）`;
        hint.className = chosen.length >= PROJ_MAX_CUSTOMERS ? "hint warn" : "hint";
    }
}

function toggleCustomer(name) {
    const chosen = PROJECT_STATE.formCustomers || [];
    if (chosen.includes(name)) {
        PROJECT_STATE.formCustomers = chosen.filter((item) => item !== name);
    } else {
        if (chosen.length >= PROJ_MAX_CUSTOMERS) {
            setStatus(`客户标签最多 ${PROJ_MAX_CUSTOMERS} 个`, "warn");
            return;
        }
        PROJECT_STATE.formCustomers = [...chosen, name];
    }
    paintCustomerChips(el("pCustomerSearch") ? el("pCustomerSearch").value : "");
}

/** 拉一次用户列表并缓存 */
async function ensureUsers() {
    if (PROJECT_STATE.users && PROJECT_STATE.users.length) return;
    try {
        const data = await api("/api/users");
        PROJECT_STATE.users = (data.users || []).map((u) => ({
            user_id: String(u.user_id || u.id || ""),
            role: String(u.role || ""),
        })).filter((u) => u.user_id);
    } catch (error) {
        PROJECT_STATE.users = [];
    }
}

/** 成员选择器：复选 + 读/写级别；已选但不在用户列表里的（离职/改名）保留并标出 */
function paintMemberPicker(keyword) {
    const host = el("pMemberPicker");
    if (!host) return;
    const users = PROJECT_STATE.users || [];
    const chosen = PROJECT_STATE.formMembers || new Map();
    const word = String(keyword || "").trim().toLowerCase();

    const extras = [...chosen.keys()].filter((name) => !users.some((u) => u.user_id === name));
    const rows = users
        .filter((u) => !word || u.user_id.toLowerCase().includes(word))
        .map((u) => memberRow(u.user_id, u.role === "admin", chosen))
        .concat(extras.map((name) => memberRow(name, false, chosen, true)))
        .join("");

    host.innerHTML = rows || '<div class="empty">没有匹配的用户</div>';
    host.querySelectorAll("[data-member]").forEach((row) => {
        const name = row.dataset.member;
        const box = row.querySelector("input[type=checkbox]");
        const level = row.querySelector("select");
        box.onchange = () => {
            if (box.checked) chosen.set(name, level.value || "read");
            else chosen.delete(name);
            level.disabled = !box.checked;
            row.classList.toggle("is-picked", box.checked);
            paintAdminOptions();
        };
        level.onchange = () => { if (box.checked) chosen.set(name, level.value); };
    });
    paintAdminOptions();
}

function memberRow(name, isAdmin, chosen, missing) {
    const picked = chosen.has(name);
    const level = chosen.get(name) || "read";
    return `<label class="member-row${picked ? " is-picked" : ""}${missing ? " is-missing" : ""}" data-member="${esc(name)}">
        <input type="checkbox" ${picked ? "checked" : ""}>
        <span class="member-name">${esc(name)}</span>
        ${isAdmin ? '<span class="badge">系统管理员</span>' : ""}
        ${missing ? '<span class="badge err">不在用户列表</span>' : ""}
        <span class="grow"></span>
        <select ${picked ? "" : "disabled"}>
            <option value="read" ${level === "read" ? "selected" : ""}>只读</option>
            <option value="write" ${level === "write" ? "selected" : ""}>可写</option>
        </select>
    </label>`;
}

/** 管理员下拉只列已勾选成员，避免「选了成员却没给权限」的困惑 */
function paintAdminOptions() {
    const select = el("pAdmin");
    if (!select) return;
    const chosen = [...(PROJECT_STATE.formMembers || new Map()).keys()];
    const current = PROJECT_STATE.formAdmin || "";
    const names = [...new Set([...chosen, ...(current ? [current] : [])])].sort();
    select.innerHTML = '<option value="">（未指定）</option>' + names
        .map((name) => `<option value="${esc(name)}" ${name === current ? "selected" : ""}>${esc(name)}</option>`)
        .join("");
    if (!current && names.length) {
        PROJECT_STATE.formAdmin = names[0];
        select.value = names[0];
    }
    select.onchange = () => { PROJECT_STATE.formAdmin = select.value; };
}

function projSplitWords(value) {
    return String(value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
}

async function saveProjectForm() {
    const id = el("pId").value.trim();
    const name = el("pName").value.trim();
    // 与后端 projects.PROJECT_ID_RE 保持一致：首尾必须是字母或数字
    if (!/^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])$/.test(id)) {
        el("projFormHint").textContent = "项目 ID 需 2-40 位小写字母/数字/连字符，且首尾不能是连字符";
        return;
    }
    if (!name) {
        el("projFormHint").textContent = "项目名称不能为空";
        return;
    }
    const picked = PROJECT_STATE.formMembers || new Map();
    const members = [...picked.entries()].map(([user, level]) => ({ user, level }));
    const admin = (PROJECT_STATE.formAdmin || "").trim();
    if (!members.length) {
        el("projFormHint").textContent = "至少选一个项目成员";
        return;
    }
    if (!admin) {
        el("projFormHint").textContent = "必须指定管理员（成员全部离职后，没有 manage 就进不去了）";
        return;
    }
    if (!picked.has(admin)) {
        el("projFormHint").textContent = "管理员必须在项目成员里";
        return;
    }

    const edited = PROJECT_STATE.editing;
    const previous = edited ? PROJECT_STATE.projects.find((p) => p.project_id === edited) : null;
    const record = {
        project_id: id,
        name,
        // 编辑时保留原状态和结束时间：改名称不该把已结项的项目悄悄改回进行中
        status: previous ? previous.status : "active",
        goal: el("pGoal").value.trim(),
        started_at: el("pStart").value.trim(),
        ended_at: previous ? (previous.ended_at || "") : "",
        customers: (PROJECT_STATE.formCustomers || []).slice(0, PROJ_MAX_CUSTOMERS),
        products: projSplitWords(el("pProducts").value).slice(0, 2),
        members,
        admin,
    };

    el("projFormHint").textContent = "保存中…";
    el("saveProject").disabled = true;
    try {
        const data = await api("/api/projects", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(record),
        });
        el("projectFormHost").innerHTML = "";
        const aclNote = data.acl_changed ? "，目录权限已更新" : "";
        setStatus(`项目「${name}」已保存${aclNote}`, "ok");
        PROJECT_STATE.detail = null;
        await loadProjects();
        if (data.created) {
            PROJECT_STATE.open = id;
            paintProjects();
            loadProjectDetail(id);
            await movePendingInbox(id);
        } else if (PROJECT_STATE.open === id) {
            loadProjectDetail(id);
        }
    } catch (error) {
        el("saveProject").disabled = false;
        el("projFormHint").textContent = `保存失败：${error.message}`;
        setStatus(`保存失败：${error.message}`, "err");
    }
}
