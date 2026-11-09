/* 记忆条目的共享空间标签与多空间切换
 *
 * 一条记忆可以同时共享到「全员共享区」和多个团队，所以状态是集合不是单选。
 * 列表里用一组 pill 表示，点任意 pill 弹出空间菜单，可一次勾选多个空间。
 */

/** 菜单选项：全员区 + 该成员「本人所在」的团队
 *
 * 只列他所在的团队——把某人的记忆共享到他不在的团队属于越权，
 * 后端也会拒绝。
 */
function scopeChoices() {
    const teams = state.teamOptions || [];
    return [
        { kind: "all", key: "all", label: "全员共享区" },
        ...teams.map((t) => ({
            kind: "team",
            key: t.team_id,
            label: t.name,
            sub: `${t.member_count} 人`,
        })),
    ];
}

/** 该记忆当前共享到哪些空间（key 集合） */
function currentScopeKeys(scopes) {
    return new Set((scopes || []).map((s) => (s.kind === "all" ? "all" : s.team_id)));
}

/** 标签组 HTML */
function scopePillsHtml(memory) {
    const scopes = memory.scopes || [];
    if (!scopes.length) {
        return `<button class="pill" data-scope-menu="${esc(memory.uri)}">私有</button>`;
    }
    const pills = scopes.map((s) => {
        const text = s.kind === "all" ? "全员" : esc(s.team_name);
        const cls = s.kind === "all" ? "pill is-global" : "pill is-team";
        return `<span class="${cls}">${text}</span>`;
    }).join("");
    return `<button class="pill-group" data-scope-menu="${esc(memory.uri)}" title="点击管理共享空间">
        ${pills}<span class="pill pill-caret">▾</span>
    </button>`;
}

/* ---------- 空间菜单 ---------- */

let scopeMenuNode = null;

function closeScopeMenu() {
    if (scopeMenuNode) {
        scopeMenuNode.remove();
        scopeMenuNode = null;
    }
}

async function openScopeMenu(anchor, memory) {
    closeScopeMenu();
    const chosen = currentScopeKeys(memory.scopes);
    const box = document.createElement("div");
    box.className = "scope-menu";
    box.innerHTML = `<div class="scope-menu-title">共享到</div>`
        + scopeChoices().map((c) => `
            <label class="scope-menu-item">
                <input type="checkbox" data-key="${esc(c.key)}" ${chosen.has(c.key) ? "checked" : ""}>
                <span class="scope-menu-label">${esc(c.label)}</span>
                ${c.sub ? `<span class="scope-menu-sub">${esc(c.sub)}</span>` : ""}
            </label>`).join("");

    if (!(state.teamOptions || []).length) {
        box.innerHTML += `<div class="scope-menu-note">${esc(state.user)} 不在任何团队，只能共享到全员区</div>`;
    }
    document.body.appendChild(box);
    const rect = anchor.getBoundingClientRect();
    const width = 220;
    let left = rect.right - width;
    if (left < 8) left = 8;
    box.style.left = `${left}px`;
    box.style.top = `${rect.bottom + 6}px`;
    box.style.width = `${width}px`;
    scopeMenuNode = box;

    box.querySelectorAll("input[data-key]").forEach((input) => {
        input.onchange = async () => {
            const key = input.dataset.key;
            input.disabled = true;
            try {
                await applyScopeChange(memory, key, input.checked);
            } catch (error) {
                input.checked = !input.checked;
                setStatus(`操作失败：${error.message}`, "err");
            } finally {
                input.disabled = false;
            }
        };
    });
}

/** 共享/撤销到某个空间 */
async function applyScopeChange(memory, key, wantShared) {
    const scope = (memory.scopes || []).find(
        (s) => (s.kind === "all" ? "all" : s.team_id) === key);
    if (wantShared) {
        if (scope) return;
        const body = { user: state.user, uris: [memory.uri] };
        if (key !== "all") body.team_id = key;
        await api("/api/share", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
    } else {
        if (!scope) return;
        await api("/api/share/revoke", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ share_id: scope.share_id }),
        });
    }
    // 重新拉一次该成员记忆，拿到最新 scopes
    await selectUser(state.user);
    closeScopeMenu();
}

/* 点击别处关闭菜单 */
document.addEventListener("click", (event) => {
    if (!scopeMenuNode) return;
    if (scopeMenuNode.contains(event.target)) return;
    if (event.target.closest("[data-scope-menu]")) return;
    closeScopeMenu();
});
