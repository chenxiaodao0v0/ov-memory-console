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
    // 从收件箱「建新项目」时把客户标签带进来，省得再挑一遍
    const seed = (preset && preset.customers) || [];
    const products = (source.products || []).join(", ");
    PROJECT_STATE.formMembers = new Map(
        (source.members || []).map((m) => [m.user, (m.level || "read").toLowerCase()]));
    PROJECT_STATE.formAdmin = source.admin || "";
    PROJECT_STATE.formCustomers = [...(source.customers || seed)];

    closeProjectForm();
    const node = document.createElement("div");
    node.className = "proj-modal";
    node.id = "projectModal";
    node.innerHTML = `
        <div class="proj-modal-mask" id="projectModalMask"></div>
        <div class="proj-modal-card" role="dialog" aria-modal="true">
            <div class="proj-modal-head">
                <div>
                    <div class="proj-modal-title">${id ? "编辑项目" : "新建项目"}</div>
                    <div class="proj-modal-sub">一个项目 = 一次有始有终的交付</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="closeProject">关闭</button>
            </div>
            <div class="proj-modal-body">

                <section class="pf-sec">
                    <div class="pf-sec-head"><span class="pf-step">1</span><span>基本信息</span>
                        <span class="pf-sec-hint">项目 ID 建后不可改（权限挂在目录上）</span></div>
                    <div class="pf-grid">
                        <label class="pf-field">项目 ID
                            <input id="pId" value="${esc(source.project_id || "")}"
                                   placeholder="例：anta-peilian-01" ${id ? "readonly" : ""}>
                            <span class="pf-tip">小写字母 / 数字 / 连字符，2~40 位</span></label>
                        <label class="pf-field">项目名称
                            <input id="pName" value="${esc(source.name || "")}"
                                   placeholder="例：安踏 AI 陪练一期上线"></label>
                        <label class="pf-field">开始时间
                            <input id="pStart" type="date" value="${esc(source.started_at || "")}"></label>
                    </div>
                </section>

                <section class="pf-sec">
                    <div class="pf-sec-head"><span class="pf-step">2</span><span>项目依据</span>
                        <span class="pf-sec-hint">大模型据此判断记忆归属，最影响结果</span></div>
                    <label class="pf-field pf-wide">判断依据：这次交付要达成什么、明确不做什么
                        <textarea id="pGoal" rows="4" placeholder="例：12 月前让课程学习数据在报表里完整可见，修复学时重复计算、派生字段为空的问题；不含待办、会员积分等其他业务线">${esc(source.goal || "")}</textarea>
                    </label>
                    <div class="pf-tip">先写「要达成什么」，再补一句「不做什么」（哪些客户或业务线之外）。判不出的记忆会进收件箱，不会硬塞进别的项目。</div>
                </section>

                <section class="pf-sec">
                    <div class="pf-sec-head"><span class="pf-step">3</span><span>干系人与产品</span>
                        <span class="pf-sec-hint">可只填一项；都空则只按项目依据判断</span></div>
                    <div class="pf-two">
                        <div class="pf-col">
                            <div class="pf-label-row">
                                <span class="pf-label">客户标签<span class="pf-count">（可多选）</span></span>
                                <input id="pCustomerSearch" class="pf-search"
                                    placeholder="搜索或输入新客户，回车添加">
                            </div>
                            <div class="customer-chips" id="pCustomerChips"></div>
                            <div class="hint" id="pCustomerHint"></div>
                        </div>
                        <label class="pf-field pf-col">产品标签<span class="pf-count">（逗号分隔，可多个）</span>
                            <input id="pProducts" value="${esc(products)}" placeholder="例：AI陪练">
                        </label>
                    </div>
                </section>

                <section class="pf-sec">
                    <div class="pf-sec-head"><span class="pf-step">4</span><span>成员与权限</span>
                        <span class="pf-sec-hint">目录权限按成员生效，管理员必须有 manage</span></div>
                    <div class="pf-label-row">
                        <span class="pf-label">项目成员</span>
                        <input id="pMemberSearch" class="pf-search" placeholder="搜索成员">
                    </div>
                    <div class="proj-member-picker" id="pMemberPicker"><div class="empty">加载用户列表…</div></div>
                    <div class="pf-label-row pf-admin-row">
                        <span class="pf-label">管理员<span class="pf-count">（自动获得 manage，成员全离职也能进）</span></span>
                        <select id="pAdmin" class="admin-select"></select>
                    </div>
                </section>

            </div>
            <div class="proj-modal-foot">
                <span class="hint" id="projFormHint">保存后即可看到卡片；判定结论直接落盘，依据可在记忆详情里查看。</span>
                <span class="grow"></span>
                <button class="btn" id="cancelProject">取消</button>
                <button class="btn btn-primary" id="saveProject">保存项目</button>
            </div>
        </div>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";

    el("saveProject").onclick = saveProjectForm;
    el("cancelProject").onclick = closeProjectForm;
    el("closeProject").onclick = closeProjectForm;
    el("projectModalMask").onclick = closeProjectForm;
    document.addEventListener("keydown", projectFormEsc);
    el("pMemberSearch").oninput = () => paintMemberPicker(el("pMemberSearch").value);
    const custSearch = el("pCustomerSearch");
    custSearch.oninput = () => paintCustomerChips(custSearch.value);
    custSearch.onkeydown = (event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();                 // 别让回车触发表单里的默认动作
        const typed = custSearch.value.trim();
        if (typed) addCustomCustomer(typed);
    };

    await ensureUsers();
    paintMemberPicker("");
    await ensureTenants();
    paintCustomerChips("");
    el("pName").focus();
}

/** Esc 关闭表单 */
function projectFormEsc(event) {
    if (event.key === "Escape" && el("projectModal")) closeProjectForm();
}

function closeProjectForm() {
    const node = el("projectModal");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", projectFormEsc);
}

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

/** 拉一次客户白名单并缓存（来源：/api/tenant/whitelist） */
async function ensureTenants() {
    if (PROJECT_STATE.tenants && PROJECT_STATE.tenants.length) return;
    try {
        const data = await api("/api/tenant/whitelist");
        PROJECT_STATE.tenants = Object.keys(data.tenants || {}).sort();
    } catch (error) {
        PROJECT_STATE.tenants = [];
    }
}

/** 客户标签选择器：点一下选中，再点取消（不限个数）；输入新名字可自定义 */
function paintCustomerChips(keyword) {
    const host = el("pCustomerChips");
    if (!host) return;
    const list = PROJECT_STATE.tenants || [];
    const chosen = PROJECT_STATE.formCustomers || [];
    const word = String(keyword || "").trim().toLowerCase();
    const shown = list.filter((name) => !word || name.toLowerCase().includes(word));
    // 已选但不在白名单里的（自定义 / 历史数据）也要显示，否则会被静默丢掉
    const extras = chosen.filter((name) => !list.includes(name));
    const typed = String(keyword || "").trim();

    const chips = [...new Set([...extras, ...shown])].map((name) => {
        const on = chosen.includes(name);
        const custom = !list.includes(name);
        return `<button type="button" class="cust-chip${on ? " is-on" : ""}${
            custom ? " is-custom" : ""}" data-cust="${esc(name)}"${
            custom ? ' title="自定义客户（不在预置白名单里）"' : ""}>${esc(name)}${
            custom ? '<span class="cust-chip-x">×</span>' : ""}</button>`;
    });

    // 输入了白名单里没有、也还没选的名字 → 给一个「添加」入口
    const canAdd = typed && !list.some((name) => name.toLowerCase() === word)
        && !chosen.some((name) => name.toLowerCase() === word);
    if (canAdd) {
        chips.push(`<button type="button" class="cust-chip cust-add" id="pCustomerAdd"
            title="把「${esc(typed)}」作为自定义客户标签">+ 添加「${esc(typed)}」</button>`);
    }

    host.innerHTML = chips.join("") || '<span class="hint">没有匹配的客户</span>';

    host.querySelectorAll("[data-cust]").forEach((btn) => {
        btn.onclick = () => toggleCustomer(btn.dataset.cust);
    });
    const addBtn = el("pCustomerAdd");
    if (addBtn) addBtn.onclick = () => addCustomCustomer(typed);
    const hint = el("pCustomerHint");
    if (hint) {
        hint.textContent = chosen.length
            ? `已选 ${chosen.length} 个：${chosen.join("、")}`
            : `未选客户（产品级项目可以不选）`;
        hint.className = "hint";
    }
}

/** 把输入的名字加成客户标签（不在白名单里也允许，后端不限） */
function addCustomCustomer(raw) {
    const name = String(raw || "").trim();
    if (!name) return;
    const chosen = PROJECT_STATE.formCustomers || [];
    if (chosen.some((item) => item.toLowerCase() === name.toLowerCase())) {
        setStatus(`客户「${name}」已经选过了`, "warn");
        return;
    }
    PROJECT_STATE.formCustomers = [...chosen, name];
    const search = el("pCustomerSearch");
    if (search) search.value = "";            // 加完清空，方便继续输入
    paintCustomerChips("");
    setStatus(`已添加自定义客户「${name}」`, "ok");
}

function toggleCustomer(name) {
    const chosen = PROJECT_STATE.formCustomers || [];
    if (chosen.includes(name)) {
        PROJECT_STATE.formCustomers = chosen.filter((item) => item !== name);
    } else {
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
        customers: [...(PROJECT_STATE.formCustomers || [])],
        products: projSplitWords(el("pProducts").value),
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
        closeProjectForm();
        const aclNote = data.acl_changed ? "，可见范围已更新" : "";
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
