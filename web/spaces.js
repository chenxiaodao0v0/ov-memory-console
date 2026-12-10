/* 空间选择器 + 顶栏空间切换 */

const SPACE_ALL = "all";

function showSpacePicker() {
    // 空间选择页已废弃，这里只剩「新建团队」的表单容器
    el("spacePicker").hidden = false;
    el("console").hidden = true;
}

function hideSpacePicker() {
    // 进入控制台时恢复未结束的批量任务，刷新页面后仍能看到进度
    if (typeof resumeJobBoard === "function") resumeJobBoard();
    el("spacePicker").hidden = true;
    el("console").hidden = false;
}

/* ---------- 卡片 ---------- */

async function enterSpace(spaceId) {
    setPickerStatus("");
    if (spaceId === SPACE_ALL) {
        if (typeof leaveTeam === "function") leaveTeam();
        teamState.scope = SPACE_ALL;
        setSpaceBadge("全员共享区", "账号内所有人可见", false);
        hideSpacePicker();
        if (typeof syncShareTarget === "function") syncShareTarget();
        await loadUsers();
        state.user = null;
        state.memories = [];
        state.selected.clear();
        el("memories").innerHTML = '<div class="empty">先在左侧选择一位成员</div>';
        el("memCount").textContent = "";
        setPreviewText("点击中间条目查看正文");
        if (state.tab !== "memory") switchTab("memory");
        return;
    }
    const team = (teamState.teams || []).find((t) => t.team_id === spaceId);
    hideSpacePicker();
    setSpaceBadge(team ? team.name : "团队空间", team ? `${team.member_count} 位成员` : "", true);
    await enterTeam(spaceId);
    if (state.tab !== "memory") switchTab("memory");
}

function setSpaceBadge(name, sub, isTeam) {
    el("spaceName").textContent = name;
    el("spaceSub").textContent = sub || "";
    el("spaceAvatar").textContent = (name || "空").slice(0, 1);
    el("spaceAvatar").classList.toggle("team", !!isTeam);
}

/* ---------- 绑定 ---------- */

el("spaceTrigger").onclick = (event) => {
    event.stopPropagation();
    openSpaceMenu(el("spaceTrigger"));
};

/* ---------- 顶栏空间下拉 ---------- */

let spaceMenuNode = null;

function closeSpaceMenu() {
    if (spaceMenuNode) { spaceMenuNode.remove(); spaceMenuNode = null; }
}

/** 顶栏空间按钮的下拉：全员共享区 + 各团队 + 新建团队 */
async function openSpaceMenu(anchor) {
    closeSpaceMenu();
    let teams = teamState.teams || [];
    if (!teams.length) {
        try { await loadTeams(); teams = teamState.teams || []; } catch (error) { /* 保持空 */ }
    }
    const current = teamState.scope === SPACE_ALL || !teamState.current ? SPACE_ALL : teamState.current.team_id;
    const item = (id, name, sub, isCurrent) => `
        <button class="space-menu-item${isCurrent ? " is-current" : ""}" data-pick="${esc(id)}">
            <span class="space-menu-name">${esc(name)}</span>
            <span class="space-menu-sub">${esc(sub)}</span>
            ${isCurrent ? '<span class="space-menu-tick">✓</span>' : ""}
        </button>`;

    const box = document.createElement("div");
    box.className = "space-menu";
    box.innerHTML = item(SPACE_ALL, "全员共享区", "账号内所有人可见", current === SPACE_ALL)
        + teams.map((t) => item(t.team_id, t.name, `${t.member_count} 位成员`, current === t.team_id)).join("")
        + `<div class="space-menu-sep"></div>
           <button class="space-menu-item" data-pick="__create__">
               <span class="space-menu-name">＋ 新建团队</span>
               <span class="space-menu-sub">建组、建目录、配权限</span>
           </button>`;

    document.body.appendChild(box);
    const rect = anchor.getBoundingClientRect();
    box.style.left = `${Math.max(8, rect.left)}px`;
    box.style.top = `${rect.bottom + 6}px`;
    spaceMenuNode = box;

    box.querySelectorAll("[data-pick]").forEach((btn) => {
        btn.onclick = () => {
            const id = btn.dataset.pick;
            closeSpaceMenu();
            if (id === "__create__") openCreateTeam();
            else enterSpace(id);
        };
    });
}

document.addEventListener("click", (event) => {
    if (!spaceMenuNode) return;
    if (spaceMenuNode.contains(event.target)) return;
    if (event.target.closest("#spaceTrigger")) return;
    closeSpaceMenu();
});
