/* 团队页：团队卡片、创建、成员管理、删除 */

let teamState = { teams: [], current: null, detail: null, scope: "all", users: [] };

async function loadTeams() {
    try {
        const data = await api("/api/teams");
        teamState.teams = data.teams || [];
        teamState.current = teamState.current
            ? teamState.teams.find((t) => t.team_id === teamState.current.team_id) || null
            : null;
        const badge = document.getElementById("navTeamCount");
        if (badge) badge.textContent = teamState.teams.length ? String(teamState.teams.length) : "";
    } catch (error) {
        teamState.teams = [];
    }
}

function leaveTeam() {
    teamState.current = null;
    teamState.detail = null;
}

/** 进入团队空间：加载详情、设好当前团队、刷新左栏成员。
 *
 * 左栏过滤依赖 teamState.detail，必须先把它设好再刷成员，
 * 否则 loadUsers 会判定「不在团队」而列出全部账号成员。
 */
async function enterTeam(teamId) {
    teamState.scope = teamId;
    try {
        const detail = await api(`/api/team?team_id=${encodeURIComponent(teamId)}`);
        teamState.current = detail.team;
        teamState.detail = detail;
        setSpaceBadge(detail.team.name, `${(detail.members || []).length} 位成员`, true);
        syncShareTarget();

        // 当前选中的人不在本团队时清空，避免越权读取
        const memberIds = new Set((detail.members || []).map((m) => m.user_id));
        if (!state.user || !memberIds.has(state.user)) {
            state.user = null;
            state.memories = [];
            state.selected.clear();
            el("memories").innerHTML = '<div class="empty">选择一位团队成员查看其记忆</div>';
            el("memCount").textContent = "";
            el("publishBtn").disabled = true;
            setPreviewText("点击中间条目查看正文");
        }
        await loadUsers();
        const first = state.user || (detail.members || [])[0]?.user_id;
        if (first) await selectUser(first);
    } catch (error) {
        setStatus(`进入团队失败：${error.message}`, "err");
    }
}

/* ---------- 团队页 ---------- */

/** 下次回流时间：本地 HH:MM + 距离现在多久。0 表示还没排上（调度未启动）。 */
function nextRunText(epoch, enabled) {
    if (!enabled) return "回流已暂停";
    const at = Number(epoch || 0);
    if (!at) return "回流时间待定";
    const d = new Date(at * 1000);
    const hhmm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    const minutes = Math.max(0, Math.round((at * 1000 - Date.now()) / 60000));
    const when = minutes >= 60 ? `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分` : `${minutes} 分钟`;
    return `${hhmm}（约 ${when}后）`;
}


async function renderTeamsPage() {
    await loadTeams();
    // 一次拉回所有团队的下次回流时间，卡片上直接显示
    let nextByTeam = new Map();
    let syncEnabled = true;
    try {
        const sync = await api("/api/team/sync");
        syncEnabled = sync.enabled !== false;
        nextByTeam = new Map((sync.teams || []).map((t) => [t.team_id, t.next_run_at]));
    } catch { /* 拉不到就不显示，不影响团队页 */ }

    const cards = (teamState.teams || []).map((t) => `
        <article class="tm-card">
            <div class="tm-card-top">
                <span class="tm-card-name">${esc(t.name)}</span>
                <span class="tm-card-people">${t.member_count} 人</span>
            </div>
            <div class="tm-card-meta">下次回流 ${nextRunText(nextByTeam.get(t.team_id), syncEnabled)}</div>
            <div class="tm-card-actions">
                <button class="btn btn-sm" data-open="${esc(t.team_id)}">管理</button>
                <button class="btn btn-sm" data-memories="${esc(t.team_id)}"
                        data-name="${esc(t.name)}">查看团队记忆</button>
            </div>
        </article>`).join("");

    renderPage("teams", `
        <div class="tm-page">
            <header class="tm-page-head">
                <div>
                    <h2 class="tm-page-title">团队</h2>
                    <p class="tm-page-sub">每个团队有一个共享记忆空间；成员由你添加，
                        他们打开 App 就能看到自己在哪些团队，并在 App 里切换记忆归属。</p>
                </div>
                <button class="btn btn-primary" id="newTeamBtn">+ 新建团队</button>
            </header>
            ${cards
                ? `<div class="tm-grid">${cards}</div>`
                : '<div class="tm-empty">还没有团队。团队建好后，成员在 App 里就能看到并切换。</div>'}
        </div>`);

    el("newTeamBtn").onclick = openCreateTeam;
    el("genericBody").querySelectorAll("[data-open]").forEach((btn) => {
        btn.onclick = () => openTeamDetail(btn.dataset.open);
    });
    el("genericBody").querySelectorAll("[data-memories]").forEach((btn) => {
        btn.onclick = () => openTeamMemory(btn.dataset.memories, btn.dataset.name);
    });
}

function teamDrawerEsc(event) {
    if (event.key === "Escape" && el("teamDrawer")) closeTeamDrawer();
}

function closeTeamDrawer() {
    const node = el("teamDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", teamDrawerEsc);
}

async function openTeamDetail(teamId) {
    try {
        const [detail, usersRes] = await Promise.all([
            api(`/api/team?team_id=${encodeURIComponent(teamId)}`),
            api("/api/users").catch(() => ({ users: [] })),
        ]);
        teamState.current = detail.team;
        teamState.detail = detail;
        teamState.users = usersRes.users || [];
        closeTeamDrawer();
        const node = document.createElement("div");
        node.className = "cmp-drawer";
        node.id = "teamDrawer";
        node.innerHTML = `
            <div class="cmp-drawer-mask" id="teamDrawerMask"></div>
            <aside class="cmp-drawer-panel is-team" role="dialog" aria-modal="true"
                   aria-label="团队详情">${teamDetailHtml()}</aside>`;
        document.body.appendChild(node);
        document.body.style.overflow = "hidden";
        document.addEventListener("keydown", teamDrawerEsc);
        el("teamDrawerMask").onclick = closeTeamDrawer;
        el("teamDrawerClose").onclick = closeTeamDrawer;
        bindTeamDetail();
    } catch (error) {
        setStatus(`加载团队失败：${error.message}`, "err");
    }
}

function teamDetailHtml() {
    const d = teamState.detail;
    const team = d.team;
    const members = d.members || [];
    const memberIds = new Set(members.map((m) => m.user_id));
    const candidates = (teamState.users || []).filter((u) => !memberIds.has(u.user_id));
    const memberRows = members.map((m) => `
        <div class="tm-member">
            <span class="tm-member-name">${esc(m.user_id)}</span>
            ${m.role === "owner" ? '<span class="badge ok">负责人</span>' : ""}
            <span class="grow"></span>
            ${m.role === "owner" ? ""
                : `<button class="btn btn-sm" data-remove="${esc(m.user_id)}">移出</button>`}
        </div>`).join("");

    return `
        <div class="cmp-drawer-head">
            <div class="cmp-drawer-heading">
                <div class="cmp-drawer-kicker">团队</div>
                <div class="cmp-drawer-title">${esc(team.name)}</div>
                <div class="tm-chips">
                    <span class="compose-chip">${members.length} 位成员</span>
                    <span class="compose-chip">负责人 ${esc(team.owner_user_id)}</span>
                    <span class="compose-chip">团队代号 ${esc(team.team_code || "—")}</span>
                </div>
            </div>
            <span class="grow"></span>
            <button class="btn btn-sm" id="teamDrawerClose">关闭</button>
        </div>

        <div class="cmp-drawer-body">
            <section class="tm-sec">
                <div class="tm-sec-head"><span>成员</span>
                    <span class="tm-sec-hint">成员在 App 里自动看到这个团队</span></div>
                <div class="tm-member-list">${memberRows || '<div class="tm-empty-inline">还没有成员，先添加人</div>'}</div>
                ${candidates.length ? `
                    <details class="tm-add">
                        <summary>+ 添加成员</summary>
                        <div class="tm-add-body">
                            <input type="search" id="tmAddSearch" class="tm-search" placeholder="搜索成员…">
                            <div class="tm-add-list" id="tmAddList">
                                ${candidates.map((u) => `
                                    <label class="tm-add-item" data-user="${esc(u.user_id)}">
                                        <input type="checkbox" value="${esc(u.user_id)}"> ${esc(u.user_id)}
                                    </label>`).join("")}
                            </div>
                            <div class="tm-add-actions">
                                <span class="hint" id="tmAddCount">已选 0 人</span>
                                <span class="grow"></span>
                                <button class="btn btn-sm btn-primary" id="tmAddBtn" disabled>添加到团队</button>
                            </div>
                        </div>
                    </details>` : ""}
            </section>

            <section class="tm-sec">
                <div class="tm-sec-head"><span>记忆回流</span>
                    <span class="tm-sec-hint">团队记忆自动复制给成员</span></div>
                <div class="tm-sync" id="syncBox"><div class="tm-empty-inline">读取中…</div></div>
                <div class="tm-sec-actions">
                    <button class="btn btn-sm" id="syncNowBtn">立即回流一次</button>
                    <button class="btn btn-sm" id="syncResetBtn">重置失败记录</button>
                </div>
            </section>

            <section class="tm-sec">
                <div class="tm-sec-head"><span>团队记忆</span></div>
                <div class="tm-sec-body">团队空间里沉淀的记忆，会按上面节奏复制到每位成员的个人记忆。
                    需要核对内容时，可以进控制台按团队视角查看。</div>
                <div class="tm-sec-actions">
                    <button class="btn btn-sm" data-memories="${esc(team.team_id)}"
                            data-name="${esc(team.name)}">查看团队记忆</button>
                </div>
            </section>

            <footer class="tm-danger">
                <div>
                    <div class="tm-danger-title">删除团队</div>
                    <div class="tm-danger-hint">连同团队空间、成员组一起删除，不可恢复。</div>
                </div>
                <button class="btn btn-sm btn-danger" id="deleteTeamBtn">删除</button>
            </footer>
        </div>`;
}

function bindTeamDetail() {
    const box = el("teamDrawer");
    if (!box) return;
    box.querySelectorAll("[data-remove]").forEach((btn) => {
        btn.onclick = () => removeTeamMember(btn.dataset.remove);
    });
    box.querySelectorAll("[data-memories]").forEach((btn) => {
        btn.onclick = () => openTeamMemory(btn.dataset.memories, btn.dataset.name);
    });
    const delBtn = el("deleteTeamBtn");
    if (delBtn) delBtn.onclick = deleteCurrentTeam;

    const syncBtn = el("syncNowBtn");
    if (syncBtn) syncBtn.onclick = () => runTeamSync(true);
    const resetBtn = el("syncResetBtn");
    if (resetBtn) resetBtn.onclick = () => runTeamSync(false);

    // 添加成员：搜索 + 计数 + 提交
    const search = el("tmAddSearch");
    const list = el("tmAddList");
    if (search && list) {
        search.oninput = () => {
            const word = search.value.trim().toLowerCase();
            list.querySelectorAll(".tm-add-item").forEach((item) => {
                item.hidden = Boolean(word) && !(item.dataset.user || "").toLowerCase().includes(word);
            });
        };
    }
    const addBtn = el("tmAddBtn");
    const addCount = el("tmAddCount");
    const paintAdd = () => {
        const chosen = list ? list.querySelectorAll("input:checked").length : 0;
        if (addCount) addCount.textContent = `已选 ${chosen} 人`;
        if (addBtn) addBtn.disabled = chosen === 0;
    };
    if (list) list.addEventListener("change", paintAdd);
    paintAdd();
    if (addBtn) {
        addBtn.onclick = async () => {
            const ids = Array.from(list.querySelectorAll("input:checked")).map((i) => i.value);
            await addTeamMembers(ids);
        };
    }

    if (teamState.detail) refreshSyncBox().catch(() => {});
}

async function addTeamMembers(userIds) {
    if (!userIds.length) return;
    const teamId = teamState.detail.team.team_id;
    const button = el("tmAddBtn");
    if (button) { button.disabled = true; button.textContent = "添加中…"; }
    try {
        for (const userId of userIds) {
            await api("/api/team/members", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ team_id: teamId, user_id: userId, action: "add" }),
            });
        }
        setStatus(`已添加 ${userIds.length} 位成员`, "ok");
        await openTeamDetail(teamId);
        await loadTeams();
    } catch (error) {
        setStatus(`添加失败：${error.message}`, "err");
        if (button) { button.disabled = false; button.textContent = "添加到团队"; }
    }
}

async function removeTeamMember(userId) {
    if (!window.confirm(`确认把 ${userId} 移出团队？移出后他将无法访问团队内容。`)) return;
    setStatus("移出中…");
    try {
        await api("/api/team/members", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ team_id: teamState.detail.team.team_id, user_id: userId, action: "remove" }),
        });
        setStatus(`${userId} 已移出团队`, "ok");
        await openTeamDetail(teamState.detail.team.team_id);
    } catch (error) {
        setStatus(`移出失败：${error.message}`, "err");
    }
}

async function deleteCurrentTeam() {
    const d = teamState.detail;
    if (!d) return;
    const shares = (d.shares || []).length;
    const tip = `确认删除团队「${d.team.name}」？\n\n`
        + `会删除：\n· 团队目录 ${d.team_uri}\n· OpenViking 组 ${d.team.group_id}\n`
        + (shares ? `· ${shares} 条团队内共享\n` : "")
        + `\n此操作不可恢复。`;
    if (!window.confirm(tip)) return;
    try {
        await api("/api/team/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ team_id: d.team.team_id }),
        });
        setStatus(`团队「${d.team.name}」已删除`, "ok");
        leaveTeam();
        await loadTeams();
        await renderTeamsPage();
    } catch (error) {
        setStatus(`删除失败：${error.message}`, "err");
    }
}

/* ---------- 新建团队 ---------- */

async function openCreateTeam() {
    showSpacePicker();
    const teamCodes = new Set((teamState.teams || []).map((t) => t.team_code).filter(Boolean));        // 表单需要容器可见（空间选择页已废弃，容器只承载这张表单）
    let users = [];
    try {
        users = (await api("/api/users")).users || [];
    } catch (error) {
        setPickerStatus(`用户列表加载失败：${error.message}`, true);
        return;
    }
    const acl = await api("/api/acl/account").catch(() => ({ enabled: false }));
    // 这个选择页现在只服务于「新建团队」，标题跟着改，别再显示「选择要进入的空间」
    const titleEl = document.querySelector(".picker-title");
    const subEl = document.querySelector(".picker-sub");
    if (titleEl) titleEl.textContent = "新建团队";
    if (subEl) {
        subEl.textContent = "团队 = 一个共享记忆空间 + 自动回流给成员。"
            + "团队里的会话会沉淀成团队记忆，再复制进每位成员的个人记忆。";
    }

    const grid = el("pickerGrid");
    grid.innerHTML = `<section class="tm-create">
        <header class="tm-head">
            <button class="link-back" id="createBack">← 返回</button>
            <div>
                <h2 class="tm-title">新建团队</h2>
                <p class="tm-sub">一个团队 = 一个共享记忆空间 + 一批成员持续回流</p>
            </div>
            <span class="grow"></span>
            <span class="tm-acl ${acl.enabled ? "is-on" : "is-off"}">
                账号权限${acl.enabled ? "已启用" : "未启用"}
            </span>
        </header>

        <div class="tm-points">
            <div class="tm-point">
                <span class="tm-point-title">共享记忆</span>
                <span class="tm-point-body">团队里的会话会提炼成团队记忆，统一存在团队空间</span>
            </div>
            <div class="tm-point">
                <span class="tm-point-title">自动回流</span>
                <span class="tm-point-body">每 30 分钟把团队记忆复制给成员，不重复调模型</span>
            </div>
            <div class="tm-point">
                <span class="tm-point-title">仅成员可见</span>
                <span class="tm-point-body">团队空间只对成员开放，依赖账号级权限开关</span>
            </div>
        </div>

        <section class="tm-sec">
            <div class="tm-sec-head"><span class="tm-step">1</span><span>基本信息</span></div>
            <div class="tm-grid">
                <label class="tm-field">团队名
                    <input type="text" id="newTeamName" placeholder="例：研发团队" autocomplete="off">
                    <span class="tm-tip">展示用，可以写中文</span>
                </label>
                <label class="tm-field">团队标识
                    <input type="text" id="newTeamCode" placeholder="例：rd-team" autocomplete="off">
                    <span class="tm-tip">建后不可改，团队空间地址：<code id="teamSpacePreview">viking://user/…</code></span>
                </label>
                <label class="tm-field tm-wide">负责人（人类管理员）
                    <select id="newTeamOwner">
                        ${users.map((u) => `<option value="${esc(u.user_id)}"${u.role === "admin" ? " selected" : ""}>${esc(u.user_id)}${u.role === "admin" ? "（管理员）" : ""}</option>`).join("")}
                    </select>
                    <span class="tm-tip">负责这个团队的人，不代表权限等级</span>
                </label>
            </div>
        </section>

        <section class="tm-sec">
            <div class="tm-sec-head"><span class="tm-step">2</span><span>首批成员</span>
                <span class="tm-sec-hint">可以先建团队，之后再拉人</span></div>
            <div class="tm-members-bar">
                <input type="search" id="teamMemberSearch" class="tm-search" placeholder="搜索成员…">
                <span class="grow"></span>
                <span class="tm-count" id="teamMemberCount">已选 0 人</span>
                <button class="btn btn-sm" id="teamMemberClear" disabled>清空</button>
            </div>
            <div class="member-picker" id="memberPicker">
                ${users.filter((u) => !teamCodes.has(u.user_id)).map((u) => `<label class="member-item" data-user="${esc(u.user_id)}"><input type="checkbox" value="${esc(u.user_id)}"> ${esc(u.user_id)}</label>`).join("")}
            </div>
            <div class="tm-tip">成员加进来后在 App 里自动看到这个团队；后加入的从加入当天开始回流</div>
        </section>

        <section class="tm-sec">
            <div class="tm-sec-head"><span class="tm-step">3</span><span>创建后会发生什么</span></div>
            <ol class="tm-steps">
                <li>建团队组，把首批成员加进去</li>
                <li>开通团队空间（团队记忆的存放处）</li>
                <li>把团队目录权限收紧成「仅成员可见」</li>
                <li>挂上回流任务，首轮约 1 分钟后开始，之后每 30 分钟一轮</li>
            </ol>
            <div class="tm-eta">整个过程通常 30~60 秒，按钮下方会显示每一步的进度。</div>
        </section>

        ${acl.enabled ? "" : '<div class="notice err">账号权限开关未启用，创建会被拒绝：请先到「权限」页开启账号 ACL。</div>'}

        <div class="tm-actions">
            <button class="btn btn-primary" id="createTeamBtn">创建团队</button>
            <span class="hint">创建完成后会自动进入这个团队空间</span>
        </div>

        <div class="create-progress" id="createProgress" hidden>
            <span class="spinner" aria-hidden="true"></span>
            <div class="create-progress-main">
                <div class="create-progress-step" id="createStep">正在创建…</div>
                <div class="create-progress-hint" id="createHint">建组、建目录、配 ACL，通常需要几十秒</div>
            </div>
            <span class="create-progress-time" id="createTime">0s</span>
        </div>
    </section>`;

    const nameInput = el("newTeamName");
    const codeInput = el("newTeamCode");
    const spacePreview = el("teamSpacePreview");
    let codeTouched = false;
    codeInput.addEventListener("input", () => { codeTouched = true; });
    nameInput.addEventListener("input", () => {
        const mirrored = /^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}$/.test(nameInput.value.trim());
        if (!codeTouched || !codeInput.value.trim()) {
            codeInput.value = mirrored ? nameInput.value.trim() : "";
        }
        paintSpacePreview();
    });
    codeInput.addEventListener("input", paintSpacePreview);

    function paintSpacePreview() {
        if (!spacePreview) return;
        const code = (codeInput.value || "").trim();
        spacePreview.textContent = code ? `viking://user/${code}` : "viking://user/…";
    }

    // 成员：搜索过滤 + 已选计数 + 清空
    const picker = el("memberPicker");
    const countNode = el("teamMemberCount");
    const clearBtn = el("teamMemberClear");
    const searchInput = el("teamMemberSearch");

    function paintMemberState() {
        const boxes = Array.from(picker.querySelectorAll("input[type=checkbox]"));
        const chosen = boxes.filter((box) => box.checked).length;
        if (countNode) countNode.textContent = `已选 ${chosen} 人`;
        if (clearBtn) clearBtn.disabled = chosen === 0;
    }

    function filterMembers() {
        const word = (searchInput.value || "").trim().toLowerCase();
        picker.querySelectorAll(".member-item").forEach((item) => {
            const name = (item.dataset.user || "").toLowerCase();
            item.hidden = Boolean(word) && !name.includes(word);
        });
    }

    picker.addEventListener("change", paintMemberState);
    if (searchInput) searchInput.addEventListener("input", filterMembers);
    if (clearBtn) {
        clearBtn.onclick = () => {
            picker.querySelectorAll("input[type=checkbox]").forEach((box) => { box.checked = false; });
            paintMemberState();
        };
    }
    paintMemberState();
    paintSpacePreview();

    el("createBack").onclick = () => { hideSpacePicker(); };
    el("createTeamBtn").onclick = createTeam;
    el("newTeamName").focus();
}

async function createTeam() {
    const name = (el("newTeamName").value || "").trim();
    const owner = el("newTeamOwner").value;
    if (!name) { setPickerStatus("请填写团队名", true); el("newTeamName").focus(); return; }
    const members = Array.from(el("memberPicker").querySelectorAll("input:checked")).map((i) => i.value);
    const team_code = (el("newTeamCode").value || "").trim();
    setPickerStatus("", false);
    const button = el("createTeamBtn");
    button.disabled = true;
    const stopProgress = startCreateProgress();
    try {
        const data = await api("/api/teams", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, owner, members, team_code }),
        });
        await loadTeams();
        stopProgress(true);
        setPickerStatus(`团队「${data.team.name}」已创建`, false);
        hideSpacePicker();
        await renderTeamsPage();
        openTeamDetail(data.team.team_id);
    } catch (error) {
        stopProgress(false);
        setPickerStatus(`创建失败：${error.message}`, true);
        button.disabled = false;
    }
}

/** 创建团队的加载动画：分步提示 + 计时，长时间等待时给出可知进度 */
function startCreateProgress() {
    const box = el("createProgress");
    const step = el("createStep");
    const hint = el("createHint");
    const time = el("createTime");
    const button = el("createTeamBtn");
    if (!box) return () => {};

    const steps = [
        ["正在建组…", "把成员加进团队组"],
        ["正在建团队目录…", "准备 team-memory 下的空间"],
        ["正在配置权限…", "组员只读、成员各自可写"],
        ["正在等待索引就绪…", "新目录需要索引后才能设 ACL，稍等"],
        ["即将完成…", "登记团队并刷新空间列表"],
    ];
    box.hidden = false;
    button.textContent = "创建中…";
    const started = Date.now();
    let index = 0;

    const paint = () => {
        const seconds = Math.floor((Date.now() - started) / 1000);
        if (time) time.textContent = `${seconds}s`;
        // 前 40 秒按节奏推进，之后停在最后一步
        const target = Math.min(Math.floor(seconds / 8), steps.length - 1);
        if (target !== index) {
            index = target;
            if (step) step.textContent = steps[index][0];
            if (hint) hint.textContent = steps[index][1];
        }
    };
    if (step) step.textContent = steps[0][0];
    if (hint) hint.textContent = steps[0][1];
    if (time) time.textContent = "0s";
    const timer = setInterval(paint, 1000);

    return (ok) => {
        clearInterval(timer);
        box.hidden = true;
        button.textContent = "创建团队";
        button.disabled = !ok;
    };
}

/* ---------- 共享目标同步 ---------- */

function syncShareTarget() {
    const input = el("targetRoot");
    if (!input) return;
    if (teamState.current) {
        input.value = `${teamState.current.name} → team-memory/${teamState.current.slug}/<成员>/`;
    } else {
        const root = (state.config && (state.config.share_root || state.config.publish_root)) || "viking://resources/share";
        input.value = root;
    }
}

PAGES.teams = renderTeamsPage;


// ---------- 团队记忆回流 ----------

async function refreshSyncBox() {
    const box = el("syncBox");
    if (!box || !teamState.detail) return;
    const data = await api("/api/team/sync");
    const teamId = teamState.detail.team.team_id;
    const mine = (data.teams || []).find((t) => t.team_id === teamId);
    if (!mine) {
        box.innerHTML = '<div class="tm-empty-inline">这个团队还没有记忆空间。</div>';
        return;
    }
    const state = data.running ? "进行中" : data.enabled ? "自动回流中" : "已暂停";
    const stateClass = data.running ? "is-running" : data.enabled ? "is-on" : "is-off";
    const report = data.last_report || {};
    const copied = (data.memcopies || {})[teamId] || 0;
    const last = report.mode === "products"
        ? `复制 ${report.copied || 0} · 跳过 ${report.skipped || 0} · 失败 ${report.failed || 0}`
        : `会话 ${mine.sessions || 0} · 完成 ${mine.done || 0} · 失败 ${mine.failed || 0}`;
    const interval = Math.round((data.interval_seconds || 0) / 60);
    box.innerHTML = `
        <div class="tm-kv"><span>状态</span><b class="tm-state ${stateClass}">${state}</b></div>
        <div class="tm-kv"><span>成员</span><b>${mine.members.length} 人</b></div>
        <div class="tm-kv"><span>已回流</span><b>${copied} 份记忆</b></div>
        <div class="tm-kv"><span>上一轮</span><b>${esc(last)}</b></div>
        <div class="tm-kv"><span>下次</span><b>${nextRunText(mine.next_run_at, data.enabled)}${
            interval ? ` · 每 ${interval} 分钟` : ""}</b></div>`;
}

async function runTeamSync(start) {
    const teamId = teamState.detail?.team?.team_id || "";
    const buttons = [el("syncNowBtn"), el("syncResetBtn")].filter(Boolean);
    buttons.forEach((btn) => { btn.disabled = true; });
    try {
        const payload = await api("/api/team/sync", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action: start ? "run" : "reset", team_id: teamId }),
        });
        if (!start) {
            setStatus(`已重置 ${payload.reset} 条失败记录`, "ok");
            buttons.forEach((btn) => { btn.disabled = false; });
            await refreshSyncBox();
            return;
        }
        if (!payload.started) {
            setStatus(payload.reason || "上一轮还在跑", "warn");
            buttons.forEach((btn) => { btn.disabled = false; });
            await refreshSyncBox();
            return;
        }
        setStatus("回流已启动，正在重放并 commit…", "ok");
        // commit 要等抽取，30 秒内每 5 秒刷一次状态
        for (let i = 0; i < 6; i += 1) {
            await new Promise((resolve) => setTimeout(resolve, 5000));
            await refreshSyncBox();
        }
        setStatus("回流这一轮已跑完，可以看上面的台账", "ok");
    } catch (error) {
        setStatus(`回流失败：${error.message}`, "err");
    } finally {
        buttons.forEach((btn) => { btn.disabled = false; });
    }
}
