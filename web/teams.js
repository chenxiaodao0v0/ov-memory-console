/* 团队页：团队卡片、创建、成员管理、删除 */

let teamState = { teams: [], current: null, detail: null, scope: "all" };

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

async function renderTeamsPage() {
    await loadTeams();
    const cards = (teamState.teams || []).map((t) => `
        <div class="team-card${teamState.current && teamState.current.team_id === t.team_id ? " is-current" : ""}">
            <div class="team-name">${esc(t.name)}</div>
            <div class="team-stats">
                <span>${t.member_count} 位成员</span>
                <span>${t.name === (teamState.current || {}).name ? "当前空间" : ""}</span>
            </div>
            <div class="row-sub">${esc(t.team_uri)}</div>
            <div class="team-actions">
                <button class="btn btn-sm" data-open="${esc(t.team_id)}">查看详情</button>
                <button class="btn btn-sm" data-enter="${esc(t.team_id)}">进入空间</button>
            </div>
        </div>`).join("");

    const detail = teamState.detail ? teamDetailHtml() : "";
    renderPage("teams", `
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">全部团队（${(teamState.teams || []).length}）</span>
                <button class="btn btn-sm btn-primary" id="newTeamBtn">+ 新建团队</button>
            </div>
            ${cards ? `<div class="team-grid">${cards}</div>` : '<div class="empty">还没有团队，点右上角创建</div>'}
        </div>
        ${detail}`);

    el("newTeamBtn").onclick = openCreateTeam;
    el("genericBody").querySelectorAll("[data-open]").forEach((btn) => {
        btn.onclick = () => openTeamDetail(btn.dataset.open);
    });
    el("genericBody").querySelectorAll("[data-enter]").forEach((btn) => {
        btn.onclick = () => { enterSpace(btn.dataset.enter); };
    });
    bindTeamDetail();
}

async function openTeamDetail(teamId) {
    try {
        const detail = await api(`/api/team?team_id=${encodeURIComponent(teamId)}`);
        teamState.current = detail.team;
        teamState.detail = detail;
        await renderTeamsPage();
        document.querySelector(".panel:last-child")?.scrollIntoView({ block: "start" });
    } catch (error) {
        setStatus(`加载团队失败：${error.message}`, "err");
    }
}

function teamDetailHtml() {
    const d = teamState.detail;
    const memberRows = (d.members || []).map((m) => `
        <div class="row">
            <div class="row-main">
                <div class="row-title">${esc(m.user_id)}
                    <span class="badge ${m.role === "owner" ? "ok" : "mute"}">${esc(m.role)}</span>
                </div>
            </div>
            <div class="row-actions">
                ${m.role === "owner" ? "" : `<button class="btn btn-sm btn-danger" data-remove="${esc(m.user_id)}">移出</button>`}
            </div>
        </div>`).join("");
    const shares = d.shares || [];
    return `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">${esc(d.team.name)} 详情</span>
            <div class="row-actions">
                <button class="btn btn-sm" data-enter="${esc(d.team.team_id)}">进入空间</button>
                <button class="btn btn-sm btn-danger" id="deleteTeamBtn">删除团队</button>
            </div>
        </div>
        <div class="row-sub">目录 ${esc(d.team_uri)} · group ${esc(d.team.group_id)}</div>
        <div class="panel-note">隔离模型：团队目录组员只读，每人子目录只有本人可写。外部成员完全不可见。</div>

        <div class="panel-title" style="margin-top:14px">成员（${(d.members || []).length}）</div>
        <div>${memberRows || '<div class="empty">暂无成员</div>'}</div>
        <div class="adv-add">
            <select id="addMemberSel"><option value="">加载中…</option></select>
            <button class="btn btn-sm" id="addMemberBtn">加入团队</button>
        </div>

        <div class="panel-title" style="margin-top:14px">团队内共享（${shares.length}）</div>
        <div class="hint">切到「共享清单」页可按分类查看与撤销。</div>
    </div>`;
}

function bindTeamDetail() {
    const box = el("genericBody");
    box.querySelectorAll("[data-remove]").forEach((btn) => {
        btn.onclick = () => removeTeamMember(btn.dataset.remove);
    });
    const delBtn = el("deleteTeamBtn");
    if (delBtn) delBtn.onclick = deleteCurrentTeam;
    const addBtn = el("addMemberBtn");
    if (addBtn) addBtn.onclick = addTeamMember;
    if (teamState.detail) fillMemberSelect();
}

async function fillMemberSelect() {
    const sel = el("addMemberSel");
    if (!sel || !teamState.detail) return;
    try {
        const users = await api("/api/users");
        const existing = new Set((teamState.detail.members || []).map((m) => m.user_id));
        const candidates = (users.users || []).filter((u) => !existing.has(u.user_id));
        sel.innerHTML = candidates.length
            ? candidates.map((u) => `<option value="${esc(u.user_id)}">${esc(u.user_id)}</option>`).join("")
            : '<option value="">（没有可加入的成员）</option>';
    } catch (error) {
        sel.innerHTML = '<option value="">加载失败</option>';
    }
}

async function addTeamMember() {
    const userId = el("addMemberSel").value;
    if (!userId || !teamState.detail) return;
    setStatus(`正在把 ${userId} 加入团队…`);
    try {
        await api("/api/team/members", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ team_id: teamState.detail.team.team_id, user_id: userId, action: "add" }),
        });
        setStatus(`${userId} 已加入团队`, "ok");
        await openTeamDetail(teamState.detail.team.team_id);
    } catch (error) {
        setStatus(`加入失败：${error.message}`, "err");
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
    let users = [];
    try {
        users = (await api("/api/users")).users || [];
    } catch (error) {
        setPickerStatus(`用户列表加载失败：${error.message}`, true);
        return;
    }
    const acl = await api("/api/acl/account").catch(() => ({ enabled: false }));
    const grid = el("pickerGrid");
    grid.innerHTML = `<div class="panel" style="grid-column:1/-1">
        <div class="panel-head">
            <button class="link-back" id="createBack">← 返回空间列表</button>
            <span class="hint">账号权限：${acl.enabled ? "已启用" : "未启用（团队隔离需要它）"}</span>
        </div>
        <div class="field">
            <span class="field-label">团队名</span>
            <div class="field-control"><input type="text" id="newTeamName" placeholder="例：研发团队" autocomplete="off"></div>
        </div>
        <div class="field">
            <span class="field-label">负责人</span>
            <div class="field-control"><select id="newTeamOwner">
                ${users.map((u) => `<option value="${esc(u.user_id)}">${esc(u.user_id)}${u.role === "admin" ? "（管理员）" : ""}</option>`).join("")}
            </select></div>
        </div>
        <div class="field">
            <span class="field-label">成员</span>
            <div class="field-control">
                <div class="member-picker" id="memberPicker">
                    ${users.map((u) => `<label class="member-item"><input type="checkbox" value="${esc(u.user_id)}"> ${esc(u.user_id)}</label>`).join("")}
                </div>
            </div>
        </div>
        ${acl.enabled ? "" : '<div class="notice err">账号权限开关未启用，创建会被拒绝。请先到「权限」页开启。</div>'}
        <div class="form-actions">
            <button class="btn btn-primary" id="createTeamBtn">创建团队</button>
            <span class="hint">创建后会建组、建目录并配好权限</span>
        </div>
    </div>`;
    el("createBack").onclick = () => renderSpacePicker();
    el("createTeamBtn").onclick = createTeam;
    el("newTeamName").focus();
}

async function createTeam() {
    const name = (el("newTeamName").value || "").trim();
    const owner = el("newTeamOwner").value;
    if (!name) { setPickerStatus("请填写团队名", true); el("newTeamName").focus(); return; }
    const members = Array.from(el("memberPicker").querySelectorAll("input:checked")).map((i) => i.value);
    setPickerStatus("创建中：建组、建目录、配权限…", false);
    const button = el("createTeamBtn");
    button.disabled = true;
    try {
        const data = await api("/api/teams", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, owner, members }),
        });
        await loadTeams();
        setPickerStatus(`团队「${data.team.name}」已创建`, false);
        await enterSpace(data.team.team_id);
    } catch (error) {
        setPickerStatus(`创建失败：${error.message}`, true);
        button.disabled = false;
    }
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
