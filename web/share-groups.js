/* 共享清单：按团队分组展开
 *
 * 原实现只显示"当前空间"的共享；本模块把全部共享按归属空间分组，
 * 支持逐组折叠/展开，并保留原有的分类筛选、查看正文、撤销能力。
 */

const SHARE_GROUP_STORAGE = "ov-console-share-groups";

/** 上次的折叠状态，按空间 id 记录（默认全部展开） */
function readGroupCollapsed() {
    try {
        return JSON.parse(localStorage.getItem(SHARE_GROUP_STORAGE) || "{}");
    } catch (error) {
        return {};
    }
}

function saveGroupCollapsed(state) {
    localStorage.setItem(SHARE_GROUP_STORAGE, JSON.stringify(state));
}

function groupKeyOf(teamId) {
    return teamId || "__all__";
}

/**
 * 把共享记录按空间分组。
 * 团队可能已被删除（历史残留），单独归到「已删除团队」，避免无声无息消失。
 */
function groupShares(shares, teams) {
    const nameOf = {};
    (teams || []).forEach((t) => { nameOf[t.team_id] = t; });

    const groups = new Map();
    (shares || []).forEach((s) => {
        const key = groupKeyOf(s.team_id);
        if (!groups.has(key)) {
            groups.set(key, {
                key,
                teamId: s.team_id || null,
                name: s.team_id ? (nameOf[s.team_id]?.name || "已删除团队") : "全员共享区",
                sub: s.team_id
                    ? (nameOf[s.team_id] ? `${nameOf[s.team_id].member_count} 位成员` : "团队已不存在")
                    : "账号内所有人可见",
                missing: Boolean(s.team_id) && !nameOf[s.team_id],
                items: [],
            });
        }
        groups.get(key).items.push(s);
    });

    // 排序：全员共享区置顶，其余按条数降序，已删除团队置底
    return Array.from(groups.values()).sort((a, b) => {
        if (!a.teamId !== !b.teamId) return a.teamId ? 1 : -1;
        if (a.missing !== b.missing) return a.missing ? 1 : -1;
        return b.items.length - a.items.length;
    });
}

/** 单个分组：标题（可折叠）+ 内容 */
function shareGroupHtml(group, collapsed) {
    const active = group.items.filter((s) => s.status !== "revoked").length;
    const rows = group.items.map(shareRowHtml).join("");
    const badge = group.missing
        ? '<span class="badge warn">团队已删除</span>'
        : (!group.teamId ? '<span class="badge mute">全员</span>' : "");
    return `<section class="share-group" data-group="${esc(group.key)}">
        <button class="share-group-head" data-toggle-group="${esc(group.key)}"
                aria-expanded="${collapsed ? "false" : "true"}">
            <span class="share-group-chevron" aria-hidden="true">▾</span>
            <span class="share-group-name">${esc(group.name)}</span>
            ${badge}
            <span class="share-group-sub">${esc(group.sub)}</span>
            <span class="grow"></span>
            <span class="share-group-count">生效 ${active} / 共 ${group.items.length}</span>
        </button>
        <div class="share-group-body" ${collapsed ? "hidden" : ""}>
            ${rows || '<div class="empty">该空间下没有共享记录</div>'}
        </div>
    </section>`;
}

/** 折叠/展开一个分组，状态记到 localStorage 供下次渲染沿用 */
function toggleShareGroup(button) {
    const key = button.dataset.toggleGroup;
    const body = button.parentElement.querySelector(".share-group-body");
    if (!body) return;
    const collapsed = !body.hidden;   // 当前展开 → 收起
    body.hidden = collapsed;
    button.setAttribute("aria-expanded", collapsed ? "false" : "true");
    const state = readGroupCollapsed();
    if (collapsed) state[key] = true;
    else delete state[key];
    saveGroupCollapsed(state);
}

/** 全部折叠 / 全部展开 */
function setAllShareGroups(collapsed) {
    const state = readGroupCollapsed();
    document.querySelectorAll("[data-toggle-group]").forEach((btn) => {
        const key = btn.dataset.toggleGroup;
        const body = btn.parentElement.querySelector(".share-group-body");
        if (body) body.hidden = collapsed;
        btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
        if (collapsed) state[key] = true;
        else delete state[key];
    });
    saveGroupCollapsed(state);
}
