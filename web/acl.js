/* 权限页：按目录板块设置「谁能查看」，术语收进高级折叠区 */

const LEVEL_CN = { read: "只能看", write: "可以添加", manage: "可以管理" };
const MODE_TEXT = { inherit: "跟随上级", restricted: "独立设置", none: "未设置" };
const RANK = { read: 1, write: 3, manage: 7 };

let boardState = { boards: [], enabled: false, account: null, adminUser: "", busy: false };
const expandedBoards = new Set();

/* ---------- 预设 ---------- */

function presetsFor(board) {
    const admin = boardState.adminUser;
    const adminRule = { principal: `user:${admin}`, level: "manage" };
    const groupRule = board.group_id ? [{ principal: `group:${board.group_id}`, level: "read" }] : [];
    if (board.kind === "team") {
        return [
            { key: "members", label: "仅团队成员", entries: [...groupRule, adminRule] },
            { key: "everyone", label: "账号内所有人可看", entries: [{ principal: "user:*", level: "read" }, adminRule] },
            { key: "admin", label: "只有管理员", entries: [adminRule] },
        ];
    }
    if (board.kind === "member") {
        const selfWrite = { principal: `user:${board.member_id}`, level: "write" };
        const selfRead = { principal: `user:${board.member_id}`, level: "read" };
        return [
            { key: "self_write", label: "本人可添加，团队可看", entries: [selfWrite, ...groupRule, adminRule] },
            { key: "self_read", label: "本人可看，团队可看", entries: [selfRead, ...groupRule, adminRule] },
            { key: "everyone", label: "账号内所有人可看", entries: [{ principal: "user:*", level: "read" }, adminRule] },
        ];
    }
    return [
        { key: "everyone_read", label: "全员可看，只有管理员能改", entries: [{ principal: "user:*", level: "read" }, adminRule] },
        { key: "everyone_write", label: "全员可读可写", entries: [{ principal: "user:*", level: "manage" }] },
        { key: "admin", label: "只有管理员", entries: [adminRule] },
    ];
}

function normalize(entries) {
    const best = new Map();
    (entries || []).forEach((e) => {
        const cur = best.get(e.principal);
        if (!cur || (RANK[e.level] || 0) > (RANK[cur] || 0)) best.set(e.principal, e.level);
    });
    return best;
}

function matchesPreset(actual, expected) {
    if (actual.size !== new Set(expected.map((e) => e.principal)).size) return false;
    return expected.every((e) => (RANK[actual.get(e.principal)] || 0) >= (RANK[e.level] || 0));
}

function detectPreset(board) {
    const actual = normalize(board.effective);
    for (const preset of presetsFor(board)) {
        if (matchesPreset(actual, preset.entries)) return preset.key;
    }
    return "custom";
}

/* ---------- 人话 ---------- */

function principalCn(principal) {
    const text = String(principal || "");
    if (text === "user:*") return "所有人";
    if (text.startsWith("user:")) return text.slice(5);
    if (text.startsWith("group:")) return "团队成员";
    return text;
}

function ruleCn(entry) {
    return `${principalCn(entry.principal)}${LEVEL_CN[entry.level] || entry.level}`;
}

function describeBoard(board) {
    const preset = detectPreset(board);
    if (preset === "custom") {
        const rules = (board.effective || []).map(ruleCn).join("、");
        return rules ? `当前混合设置：${rules}` : "当前没有任何规则：除管理员外都进不去";
    }
    const found = presetsFor(board).find((p) => p.key === preset);
    if (!found) return "";
    if (board.kind === "member") {
        if (preset === "self_write") {
            const others = Math.max(0, (board.member_count || 1) - 1);
            return others ? `${board.member_id} 可以添加，其他 ${others} 位成员可看` : `${board.member_id} 可以添加`;
        }
        return `${board.member_id}：${found.label}`;
    }
    return found.label + (board.member_count ? ` · 团队 ${board.member_count} 位成员` : "");
}

/* ---------- 渲染 ---------- */

// 权限页作用域：默认跟随顶栏当前空间，也可在这里单独切「全部空间」总览
let aclScope = null;   // null=跟随当前空间 | "share" | team_id | "all"

/** 解析出本次要查的作用域参数 */
function aclScopeQuery() {
    const team = (typeof teamState !== "undefined") ? teamState.current : null;
    const scope = aclScope === null ? (team ? team.team_id : "share") : aclScope;
    if (scope === "all") return { q: "&scope=all", label: "全部空间" };
    if (scope === "share") return { q: "&scope=share", label: "全员共享区" };
    return { q: `&scope=${encodeURIComponent(scope)}`, label: team && team.team_id === scope ? team.name : "所选团队" };
}

async function renderAclPage(forceRefresh = false) {
    renderPage("acl", '<div class="empty">加载中…</div>');
    try {
        // 板块带服务端缓存；手动刷新时传 refresh=1 跳过缓存
        const scope = aclScopeQuery();
        const params = [scope.q.replace(/^&/, "")];
        if (forceRefresh) params.push("refresh=1");
        const boardsUrl = `/api/acl/boards?${params.filter(Boolean).join("&")}`;
        const [account, data] = await Promise.all([api("/api/acl/account"), api(boardsUrl)]);
        boardState = {
            boards: data.boards || [], enabled: account.enabled, account: account.account,
            adminUser: data.admin_user || "", busy: false,
            // 缓存标记要带到模板里，原来的 data 只在 try 块内可见
            cached: Boolean(data.cached), cacheAge: data.cache_age || 0,
            scopeLabel: scope.label, scopeAll: aclScope === "all",
        };
    } catch (error) {
        renderPage("acl", `<div class="notice err">加载失败：${esc(error.message)}</div>`);
        return;
    }
    const on = boardState.enabled === true;
    const html = `
        ${on ? "" : `<div class="notice warn">
            ⚠ 账号的权限开关还没打开，下面的设置都不会真正生效。
            <button class="btn btn-sm" id="aclEnableNow">现在打开</button>
        </div>`}
        <div class="acl-topbar ${on ? "is-on" : "is-off"}">
            <div>
                <div class="acl-topbar-title">账号权限开关 · ${esc(boardState.account || "")}</div>
                <div class="acl-topbar-note">${on
                    ? "已启用：下面的目录权限真正生效，非成员会被拒绝。"
                    : "已关闭：所有目录权限都不生效，账号内所有人都能读写共享区。"}</div>
            </div>
            <div class="acl-topbar-actions">
                <span class="space-pill" title="当前只显示这个空间的目录权限">
                    ${esc(boardState.scopeLabel || "")}${boardState.scopeAll ? "" : " · 仅本空间"}
                </span>
                <button class="btn btn-sm" id="aclScopeToggle">
                    ${boardState.scopeAll ? "只看本空间" : "查看全部空间"}
                </button>
                ${boardState.cached ? `<span class="hint">快照 ${boardState.cacheAge}s 前</span>` : ""}
                <button class="btn btn-sm" id="aclRefresh">刷新</button>
                <button class="btn btn-sm" id="aclToggle">${on ? "关闭" : "启用"}</button>
            </div>
        </div>
        ${groupBoards(boardState.boards).map((s) => `
            <div class="acl-group">
                <div class="acl-group-title">${esc(s.name)}</div>
                ${s.items.map(boardHtml).join("")}
            </div>`).join("")}`;
    renderPage("acl", html);
    bindAclEvents();
}

function groupBoards(boards) {
    const order = [];
    const map = new Map();
    (boards || []).forEach((b) => {
        if (!map.has(b.section)) { map.set(b.section, []); order.push(b.section); }
        map.get(b.section).push(b);
    });
    return order.map((name) => ({ name, items: map.get(name) }));
}

function boardHtml(b) {
    const real = String(b.uri || "").replace(/\/+$/, "").split("/").pop() || "";
    const folder = (b.kind === "share" || b.kind === "team_root" || b.kind === "team")
        ? (b.label || real) : real;
    // 目录还没建：显示为待创建，给出创建入口，而不是报"读取失败"
    if (b.missing) {
        return `<div class="board is-missing" data-uri="${esc(b.uri)}">
            <div class="board-head">
                <span class="board-folder" title="${esc(b.uri)}">${esc(folder)}</span>
                ${folder !== real ? `<span class="board-real">${esc(real)}</span>` : ""}
                <span class="badge mute">待创建</span>
                <span class="board-result">目录还不存在，创建后即可设置权限</span>
            </div>
            <div class="board-controls">
                <button class="btn btn-sm btn-primary" data-prepare="1">创建并启用保护</button>
            </div>
        </div>`;
    }
    const current = detectPreset(b);
    const options = presetsFor(b).map((p) =>
        `<option value="${p.key}"${p.key === current ? " selected" : ""}>${esc(p.label)}</option>`).join("")
        + (current === "custom" ? '<option value="custom" selected>自定义（保持不动）</option>' : "");
    const open = expandedBoards.has(b.uri);
    const disabled = b.error || String(b.uri || "").replace(/\/+$/, "") === "viking://resources";
    return `<div class="board" data-uri="${esc(b.uri)}">
        <div class="board-head">
            <span class="board-folder" title="${esc(b.uri)}">${esc(folder)}</span>
            ${folder !== real ? `<span class="board-real">${esc(real)}</span>` : ""}
            <span class="board-result">${esc(b.error ? "读取失败：" + b.error : describeBoard(b))}</span>
        </div>
        <div class="board-controls">
            <span class="board-label">谁能查看 / 使用</span>
            <select class="preset-sel" data-uri="${esc(b.uri)}" ${disabled ? "disabled" : ""}>${options}</select>
            <button class="btn btn-sm" data-adv="${esc(b.uri)}">${open ? "收起高级" : "高级"}</button>
        </div>
        ${open ? advancedHtml(b) : ""}
    </div>`;
}

function advancedHtml(b) {
    const mode = MODE_TEXT[b.acl_mode] || b.acl_mode || "-";
    const rules = (b.effective || []).map((e) => `
        <span class="rule-chip">${esc(principalCn(e.principal))} · ${esc(LEVEL_CN[e.level] || e.level)}
            <button class="rule-del" data-del="${esc(b.uri)}" data-principal="${esc(e.principal)}">×</button>
        </span>`).join("") || '<span class="hint">无规则</span>';
    const masked = (b.inherited || []).length && b.acl_mode === "restricted"
        ? `<span class="hint">上级 ${(b.inherited || []).length} 条规则已被忽略</span>` : "";
    return `<div class="board-adv">
        <div class="adv-line">模式：<b>${esc(mode)}</b> ${masked}</div>
        <div class="adv-line">路径：<code>${esc(b.uri)}</code></div>
        <div class="adv-rules">${rules}</div>
        <div class="adv-actions">
            <button class="btn btn-sm" data-inherit="${esc(b.uri)}">跟随上级</button>
            <button class="btn btn-sm" data-add="${esc(b.uri)}">+ 添加例外</button>
        </div>
        <div class="adv-add" data-add-for="${esc(b.uri)}" hidden></div>
    </div>`;
}

/* ---------- 交互 ---------- */

function bindAclEvents() {
    const enableNow = el("aclEnableNow");
    if (enableNow) enableNow.onclick = () => toggleAccountAcl(true);
    const scopeBtn = el("aclScopeToggle");
    if (scopeBtn) {
        scopeBtn.onclick = () => {
            aclScope = boardState.scopeAll
                ? null                                    // 回到「跟随当前空间」
                : "all";                                  // 总览全部空间
            renderAclPage();
        };
    }
    const refreshBtn = el("aclRefresh");
    if (refreshBtn) refreshBtn.onclick = () => renderAclPage(true);
    const toggle = el("aclToggle");
    if (toggle) toggle.onclick = () => toggleAccountAcl(!boardState.enabled);

    const box = el("genericBody");
    box.querySelectorAll("select.preset-sel").forEach((sel) => {
        sel.onchange = () => applyPreset(sel.dataset.uri, sel.value);
    });
    box.querySelectorAll("button[data-adv]").forEach((btn) => {
        btn.onclick = async () => {
            const uri = btn.dataset.adv;
            if (expandedBoards.has(uri)) expandedBoards.delete(uri); else expandedBoards.add(uri);
            await renderAclPage();
        };
    });
    box.querySelectorAll("button[data-del]").forEach((btn) => {
        btn.onclick = () => removeRule(btn.dataset.del, btn.dataset.principal);
    });
    box.querySelectorAll("button[data-inherit]").forEach((btn) => {
        btn.onclick = () => applyAclRaw(btn.dataset.inherit, [], "inherit");
    });
    box.querySelectorAll("button[data-add]").forEach((btn) => {
        btn.onclick = () => showAddForm(btn.dataset.add);
    });
    box.querySelectorAll("button[data-prepare]").forEach((btn) => {
        btn.onclick = () => prepareWorkspace(btn);
    });
}

/** 一键创建控制台所需目录（team-memory / share）并设全员只读 */
async function prepareWorkspace(button) {
    button.disabled = true;
    button.textContent = "创建中…";
    setStatus("正在创建目录并设置权限…");
    try {
        await api("/api/acl/prepare", { method: "POST" });
        setStatus("目录已创建，可设置权限了", "ok");
    } catch (error) {
        setStatus(`创建失败：${error.message}`, "err");
    }
    await renderAclPage();
}

async function applyPreset(uri, key) {
    if (key === "custom" || boardState.busy) return;
    const board = boardState.boards.find((b) => b.uri === uri);
    if (!board) return;
    const preset = presetsFor(board).find((p) => p.key === key);
    if (!preset) return;
    boardState.busy = true;
    setStatus(`正在设为「${preset.label}」…`);
    await applyAclRaw(uri, preset.entries, "restricted");
}

async function applyAclRaw(uri, entries, mode) {
    try {
        const data = await api("/api/acl", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ uri, acl_mode: mode, entries }),
        });
        const re = data.reindex || {};
        if (re.triggered) setStatus("已保存，搜索结果正在后台同步（约 1 分钟）", "ok");
        else if (re.error) setStatus(`已保存，但索引同步失败：${re.error}`, "err");
        else setStatus("已保存", "ok");
    } catch (error) {
        setStatus(`保存失败：${error.message}`, "err");
    } finally {
        boardState.busy = false;
    }
    await renderAclPage();
}

async function removeRule(uri, principal) {
    const board = boardState.boards.find((b) => b.uri === uri);
    if (!board) return;
    const keep = (board.effective || []).filter((e) => e.principal !== principal)
        .map((e) => ({ principal: e.principal, level: e.level }));
    if (!keep.length && !window.confirm("删掉最后一条后，除管理员外任何人都访问不了。确定？")) return;
    await applyAclRaw(uri, keep, "restricted");
}

async function showAddForm(uri) {
    const box = el("genericBody").querySelector(`[data-add-for="${CSS.escape(uri)}"]`);
    if (!box) return;
    if (!box.hidden) { box.hidden = true; box.innerHTML = ""; return; }
    box.hidden = false;
    box.innerHTML = `<select class="add-type">
            <option value="user">指定成员</option>
            <option value="group">团队组</option>
            <option value="everyone">所有人</option>
        </select>
        <select class="add-principal"><option value="">加载中…</option></select>
        <select class="add-level">${Object.keys(LEVEL_CN).map((l) => `<option value="${l}">${LEVEL_CN[l]}</option>`).join("")}</select>
        <button class="btn btn-sm btn-primary">确定</button>`;
    const typeSel = box.querySelector(".add-type");
    typeSel.onchange = () => fillAddPrincipals(box, typeSel.value);
    box.querySelector(".btn-primary").onclick = () => confirmAdd(uri, box);
    await fillAddPrincipals(box, "user");
}

async function fillAddPrincipals(box, kind) {
    const sel = box.querySelector(".add-principal");
    if (kind === "everyone") {
        sel.innerHTML = '<option value="user:*">所有人</option>';
        sel.disabled = true;
        return;
    }
    sel.disabled = false;
    sel.innerHTML = '<option value="">加载中…</option>';
    try {
        if (kind === "group") {
            const groups = (await api("/api/groups")).groups || [];
            sel.innerHTML = groups.length
                ? groups.map((g) => `<option value="group:${esc(g.group_id)}">${esc(g.group_id)}（${g.member_count} 人）</option>`).join("")
                : '<option value="">账号下还没有组</option>';
        } else {
            const users = (await api("/api/users")).users || [];
            sel.innerHTML = users.map((u) =>
                `<option value="user:${esc(u.user_id)}">${esc(u.user_id)}${u.role === "admin" ? "（管理员）" : ""}</option>`).join("");
        }
    } catch (error) {
        sel.innerHTML = '<option value="">加载失败</option>';
    }
}

async function confirmAdd(uri, box) {
    const principal = box.querySelector(".add-principal").value;
    const level = box.querySelector(".add-level").value;
    if (!principal) { setStatus("请先选择成员", "err"); return; }
    const board = boardState.boards.find((b) => b.uri === uri);
    const keep = ((board && board.effective) || []).filter((e) => e.principal !== principal)
        .map((e) => ({ principal: e.principal, level: e.level }));
    await applyAclRaw(uri, keep.concat([{ principal, level }]), "restricted");
}

async function toggleAccountAcl(target) {
    const tip = target
        ? "打开账号权限开关？\n\n打开后，下面每个目录的设置才会真正生效。"
        : "关闭账号权限开关？\n\n关闭后所有目录设置立即失效，账号内所有人都能读写共享区。";
    if (!window.confirm(tip)) return;
    try {
        await api("/api/acl/account", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: target }),
        });
        setStatus(target ? "权限开关已打开" : "权限开关已关闭", "ok");
    } catch (error) {
        setStatus(`操作失败：${error.message}`, "err");
    }
    await renderAclPage();
}

PAGES.acl = renderAclPage;
