/* 空间选择器 + 顶栏空间切换 */

const SPACE_ALL = "all";
let spaceCounts = { all: 0, byTeam: {}, orphanAll: 0, orphanByTeam: {} };

function showSpacePicker() {
    el("spacePicker").hidden = false;
    el("console").hidden = true;
    renderSpacePicker();
}

function hideSpacePicker() {
    el("spacePicker").hidden = true;
    el("console").hidden = false;
}

/* ---------- 卡片 ---------- */

async function renderSpacePicker() {
    const grid = el("pickerGrid");
    if (!grid) return;
    try {
        const [shareData, orphanData] = await Promise.all([
            api("/api/shares?include_revoked=0"),
            api("/api/share/orphans").catch(() => ({ orphans: [] })),
        ]);
        spaceCounts = groupShareCounts(shareData.shares || [], orphanData.orphans || []);
        await loadTeams();
    } catch (error) {
        setPickerStatus(`空间加载失败：${error.message}`, true);
        return;
    }
    grid.innerHTML = spaceCardHtml(SPACE_ALL, "全员共享区", "账号内全部成员可见", spaceCounts.all, true, spaceCounts.orphanAll)
        + (teamState.teams || []).map((t) => spaceCardHtml(
            t.team_id, t.name, `${t.member_count} 位成员`,
            spaceCounts.byTeam[t.team_id] || 0, false, spaceCounts.orphanByTeam[t.team_id] || 0,
        )).join("")
        + createTeamCardHtml();
    grid.querySelectorAll("[data-space]").forEach((card) => {
        const activate = () => {
            const id = card.dataset.space;
            if (id === "__create__") openCreateTeam();
            else enterSpace(id);
        };
        card.onclick = activate;
        card.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") { event.preventDefault(); activate(); }
        };
    });
    showEnvWarning();
}

/** 新环境首次使用：ACL 未开启时在选择器底部提示，避免建团队时才被拒 */
async function showEnvWarning() {
    const box = el("pickerStatus");
    if (!box) return;
    try {
        const pf = await api("/api/preflight");
        const blocking = (pf.checks || []).filter((c) => c.fatal && !c.ok);
        if (pf.ok || !blocking.length) {
            box.textContent = "";
            box.className = "";
            return;
        }
        box.className = "err";
        box.textContent = `环境未就绪：${blocking.map((c) => c.name).join("、")}。进入后到「权限」页开启即可。`;
    } catch (error) {
        box.textContent = "";
        box.className = "";
    }
}

function groupShareCounts(shares, orphans) {
    const result = { all: 0, byTeam: {}, orphanAll: 0, orphanByTeam: {} };
    shares.forEach((s) => {
        if (!s.team_id) result.all += 1;
        else result.byTeam[s.team_id] = (result.byTeam[s.team_id] || 0) + 1;
    });
    orphans.forEach((o) => {
        const slug = teamSlugOf(o.uri);
        if (!slug) {
            result.all += 1;
            result.orphanAll += 1;
            return;
        }
        const team = (teamState.teams || []).find((t) => t.slug === slug);
        if (team) {
            result.byTeam[team.team_id] = (result.byTeam[team.team_id] || 0) + 1;
            result.orphanByTeam[team.team_id] = (result.orphanByTeam[team.team_id] || 0) + 1;
        }
    });
    return result;
}

function teamSlugOf(uri) {
    const text = String(uri || "");
    const marker = "/team-memory/";
    const at = text.indexOf(marker);
    if (at < 0) return null;
    return text.slice(at + marker.length).split("/")[0] || null;
}

function spaceCardHtml(id, name, meta, count, isPrimary, orphanCount) {
    const pending = orphanCount > 0
        ? `<span class="space-pending" title="磁盘上存在但未登记在清单里">${orphanCount} 未登记</span>`
        : "";
    return `<div class="space-card${isPrimary ? " primary" : ""}" role="button" tabindex="0" data-space="${esc(id)}">
        <div class="space-card-top">
            <span>${isPrimary ? "公共空间" : "团队空间"}</span>
            <span>${count} 条共享 ${pending}</span>
        </div>
        <div class="space-card-name">${esc(name)}</div>
        <div class="space-card-meta">${esc(meta)}</div>
        <div class="space-card-enter">进入<span aria-hidden="true">→</span></div>
    </div>`;
}

function createTeamCardHtml() {
    return `<div class="space-card create" role="button" tabindex="0" data-space="__create__">
        <div class="create-plus" aria-hidden="true">+</div>
        <div class="space-card-name">新建团队</div>
        <div class="space-card-meta">选几个人组成团队，共享只对成员可见</div>
    </div>`;
}

/* ---------- 进入空间 ---------- */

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

el("spaceTrigger").onclick = () => showSpacePicker();
