/* 记忆条目的共享空间标签与多空间切换
 *
 * 一条记忆可以同时共享到「全员共享区」和多个团队，所以状态是集合不是单选。
 * 列表里用一组 pill 表示，点任意 pill 弹出空间菜单。
 *
 * 交互约定：
 *   - 勾选只改「草稿」，不发请求
 *   - 点「保存」才真正提交（新增/撤销）
 *   - 保存后只重绘这一行的标签，不整列表刷新（避免列表闪烁、滚动位置丢失）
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

/** 只重绘某一行的共享标签，不动整列表 */
function refreshRowPills(uri) {
    const memory = (state.memories || []).find((m) => m.uri === uri);
    const row = document.querySelector(`.mem-row[data-uri="${CSS.escape(uri)}"]`);
    if (!memory || !row) return;
    const old = row.querySelector("[data-scope-menu]");
    if (!old) return;
    const holder = document.createElement("div");
    holder.innerHTML = scopePillsHtml(memory);
    const fresh = holder.firstElementChild;
    old.replaceWith(fresh);
    fresh.onclick = (event) => {
        event.stopPropagation();
        openScopeMenu(fresh, memory);
    };
}

/* ---------- 空间菜单 ---------- */

let scopeMenuNode = null;
let scopeDraft = null;      // { uri, keys:Set, initial:Set, memory }

function closeScopeMenu() {
    if (scopeMenuNode) {
        scopeMenuNode.remove();
        scopeMenuNode = null;
    }
    scopeDraft = null;
}

function updateScopeHint() {
    const hint = document.querySelector("#scopeHint");
    if (!hint || !scopeDraft) return;
    const added = [...scopeDraft.keys].filter((k) => !scopeDraft.initial.has(k)).length;
    const removed = [...scopeDraft.initial].filter((k) => !scopeDraft.keys.has(k)).length;
    hint.textContent = added || removed ? `新增 ${added} · 撤销 ${removed}` : "未修改";
}

async function openScopeMenu(anchor, memory) {
    closeScopeMenu();
    const initial = currentScopeKeys(memory.scopes);
    scopeDraft = { uri: memory.uri, keys: new Set(initial), initial: new Set(initial), memory };

    const box = document.createElement("div");
    box.className = "scope-menu";
    let html = `<div class="scope-menu-title">共享到</div>`;
    html += scopeChoices().map((c) => `
            <label class="scope-menu-item">
                <input type="checkbox" data-key="${esc(c.key)}" ${initial.has(c.key) ? "checked" : ""}>
                <span class="scope-menu-label">${esc(c.label)}</span>
                ${c.sub ? `<span class="scope-menu-sub">${esc(c.sub)}</span>` : ""}
            </label>`).join("");
    if (!(state.teamOptions || []).length) {
        html += `<div class="scope-menu-note">${esc(state.user)} 不在任何团队，只能共享到全员区</div>`;
    }
    html += `<div class="scope-menu-actions">
            <button class="btn btn-sm btn-primary" id="scopeSave">保存</button>
            <button class="btn btn-sm" id="scopeCancel">取消</button>
            <span class="scope-menu-hint" id="scopeHint">未修改</span>
        </div>`;
    box.innerHTML = html;

    document.body.appendChild(box);
    const rect = anchor.getBoundingClientRect();
    const width = 240;
    box.style.left = `${Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))}px`;
    box.style.top = `${rect.bottom + 6}px`;
    box.style.width = `${width}px`;
    scopeMenuNode = box;

    box.querySelectorAll("input[data-key]").forEach((input) => {
        input.onchange = () => {
            const key = input.dataset.key;
            if (input.checked) scopeDraft.keys.add(key);
            else scopeDraft.keys.delete(key);
            updateScopeHint();
        };
    });
    box.querySelector("#scopeSave").onclick = saveScopeChanges;
    box.querySelector("#scopeCancel").onclick = () => closeScopeMenu();
}

/** 点「保存」：按草稿差异提交，然后只更新这一行 */
async function saveScopeChanges() {
    const draft = scopeDraft;
    if (!draft) return;
    const save = document.querySelector("#scopeSave");
    const hint = document.querySelector("#scopeHint");
    const toAdd = [...draft.keys].filter((k) => !draft.initial.has(k));
    const toRemove = [...draft.initial].filter((k) => !draft.keys.has(k));
    if (!toAdd.length && !toRemove.length) {
        closeScopeMenu();
        return;
    }
    if (save) { save.disabled = true; save.textContent = "保存中…"; }
    if (hint) hint.textContent = "提交中…";
    const memory = draft.memory;
    let failed = 0;

    // 分享前查重：命中高相似内容时先让人决定（返回 false 表示放弃这一项）
    if (toAdd.length && typeof checkConflictsBeforeShare === "function") {
        const decision = await checkConflictsBeforeShare(state.user, [memory.uri]);
        if (!decision.proceed) {
            if (save) { save.disabled = false; save.textContent = "保存"; }
            closeScopeMenu();
            setStatus(decision.recordOnly ? "已提交管理员裁决，本次不分享" : "已取消分享", "ok");
            return;
        }
    }

    for (const key of toAdd) {
        const body = { user: state.user, uris: [memory.uri] };
        if (key !== "all") body.team_id = key;
        try {
            const data = await api("/api/share", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const record = (data.results || []).find((r) => r.src_uri === memory.uri) || {};
            const team = (state.teamOptions || []).find((t) => t.team_id === key);
            memory.scopes = memory.scopes || [];
            memory.scopes.push({
                kind: key === "all" ? "all" : "team",
                team_id: key === "all" ? null : key,
                team_name: key === "all" ? undefined : (team ? team.name : key.slice(0, 8)),
                share_id: record.share_id,
            });
            memory.shared = true;
        } catch (error) {
            failed += 1;
        }
    }

    for (const key of toRemove) {
        const scope = (memory.scopes || []).find(
            (s) => (s.kind === "all" ? "all" : s.team_id) === key);
        if (!scope || !scope.share_id) { failed += 1; continue; }
        try {
            await api("/api/share/revoke", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ share_id: scope.share_id }),
            });
            memory.scopes = (memory.scopes || []).filter((s) => s !== scope);
            memory.shared = memory.scopes.length > 0;
        } catch (error) {
            failed += 1;
        }
    }

    // 排序与列表口径保持一致：全员区在前，其余按团队名
    memory.scopes = (memory.scopes || []).sort(
        (a, b) => (a.kind !== "all") - (b.kind !== "all")
            || String(a.team_name || "").localeCompare(String(b.team_name || "")));

    refreshRowPills(memory.uri);
    closeScopeMenu();
    if (failed) setStatus(`保存完成，${failed} 项失败`, "err");
    else setStatus("共享状态已保存", "ok");
}

/* 点击别处关闭菜单 */
document.addEventListener("click", (event) => {
    if (!scopeMenuNode) return;
    if (scopeMenuNode.contains(event.target)) return;
    if (event.target.closest("[data-scope-menu]")) return;
    closeScopeMenu();
});
