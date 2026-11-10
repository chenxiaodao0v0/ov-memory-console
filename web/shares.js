/* 共享清单页：分类查看、查看副本、撤销、孤儿补登记 */

const SHARE_CATEGORY_TABS = [
    { value: "all", label: "全部" },
    { value: "cases", label: "案例" },
    { value: "experiences", label: "经验" },
    { value: "events", label: "事件" },
    { value: "entities", label: "实体" },
    { value: "preferences", label: "偏好" },
];

const FRONT_FIELD_LABELS = {
    share_id: "共享记录 ID",
    owner: "来源用户",
    src_uri: "源记忆路径",
    src_hash: "正文指纹（对账用）",
    src_version: "源版本号",
    shared_at: "首次共享时间",
    synced_at: "最近同步时间",
    synced_by: "写入方",
    category: "分类",
    team_id: "所属团队",
};

const STATUS_META = {
    active: { badge: "已共享", cls: "ok" },
    stale: { badge: "源头已变", cls: "warn" },
    revoked: { badge: "已撤销", cls: "mute" },
};

let shareCategory = "all";
// 两级导航：null = 正在选空间；具体值 = 只看那个空间
//   "__all__" → 全员共享区；其余是 team_id
let shareSpace = null;

const SHARE_PAGE_SIZE = 20;
let sharePage = 1;
let shareOrphanHtml = "";

/** 空间标识 → { key, name, sub, teamId } */
function shareSpaceMeta(key) {
    if (!key) return null;
    if (key === "__all__") {
        return { key, teamId: null, name: "全员共享区", sub: "账号内所有人可见" };
    }
    const team = ((typeof teamState !== "undefined" ? teamState.teams : []) || [])
        .find((t) => t.team_id === key);
    return team
        ? { key, teamId: key, name: team.name, sub: `${team.member_count} 位成员` }
        : { key, teamId: key, name: "已删除团队", sub: "团队已不存在", missing: true };
}

async function renderSharesPage() {
    // 第一级：先选空间
    if (!shareSpace) {
        await renderShareSpacePicker();
        return;
    }

    let data;
    const meta = shareSpaceMeta(shareSpace);
    try {
        const me = (typeof currentUserId === "function") ? currentUserId() : null;
        const admin = (typeof isAdmin === "function") ? isAdmin() : true;
        const ownerParam = (!admin && me) ? `&owner=${encodeURIComponent(me)}` : "";
        // 只取所选空间的共享：全员共享区不带 team_id，团队带 team_id
        const teamParam = meta && meta.teamId ? `&team_id=${encodeURIComponent(meta.teamId)}` : "";
        data = await api(`/api/shares?include_revoked=1&category=${encodeURIComponent(shareCategory)}`
            + `${teamParam}${ownerParam}&page=${sharePage}&size=${SHARE_PAGE_SIZE}`);
    } catch (error) {
        renderPage("shares", `<div class="notice err">加载失败：${esc(error.message)}</div>`);
        return;
    }

    const fixed = data.autofix || {};
    if (fixed.ran && fixed.adopted) {
        setStatus(`已登记 ${fixed.adopted} 个未同步副本` + (fixed.failed ? `，${fixed.failed} 个失败` : ""),
            fixed.failed ? "err" : "ok");
    } else if (fixed.error) {
        setStatus(`登记失败：${fixed.error}`, "err");
    }

    const counts = data.counts || {};
    const totalAll = Object.values(counts).reduce((sum, n) => sum + n, 0);
    const chips = SHARE_CATEGORY_TABS.map((tab) => {
        const n = tab.value === "all" ? totalAll : (counts[tab.value] || 0);
        return `<button class="chip${tab.value === shareCategory ? " is-active" : ""}" data-cat="${tab.value}">
            ${esc(tab.label)}<span class="chip-n">${n}</span></button>`;
    }).join("");

    const shares = data.shares || [];
    const total = data.total != null ? data.total : shares.length;
    const orphanHtml = shareOrphanHtml ? `<div id="orphanSlot">${shareOrphanHtml}</div>` : "";

    renderPage("shares", `
        <div class="panel">
            <div class="panel-head">
                <button class="link-back" id="backToSpaces">← 切换空间</button>
                <span class="panel-title">${esc(meta ? meta.name : "共享清单")}</span>
                <span class="space-pill">${esc(meta ? meta.sub : "")}</span>
                <span class="grow"></span>
                <span class="panel-title">共 ${total} 条 · 本页 ${shares.length} 条</span>
                <button class="btn btn-sm" id="checkOrphans">检查未登记副本</button>
                <button class="btn btn-sm" id="refreshShares">刷新</button>
            </div>
            <div class="tab-chips">${chips}</div>
            ${orphanHtml}
            ${shares.length
                ? `<div class="share-list">${shares.map(shareRowHtml).join("")}</div>`
                : '<div class="empty">该空间该分类下还没有共享记录</div>'}
            ${pagerHtml(data)}
        </div>`);

    el("backToSpaces").onclick = () => {
        shareSpace = null;
        sharePage = 1;
        shareOrphanHtml = "";
        renderSharesPage();
    };
    el("refreshShares").onclick = () => {
        shareOrphanHtml = "";
        renderSharesPage();
    };
    const checkBtn = el("checkOrphans");
    if (checkBtn) {
        checkBtn.onclick = async () => {
            checkBtn.disabled = true;
            const label = checkBtn.textContent;
            checkBtn.textContent = "检查中…";
            try {
                shareOrphanHtml = await buildOrphanNotice(
                    meta && meta.teamId ? { team_id: meta.teamId } : null);
                if (!shareOrphanHtml) setStatus("没有未登记的副本", "ok");
            } finally {
                checkBtn.disabled = false;
                checkBtn.textContent = label;
            }
            await renderSharesPage();
        };
    }
    el("genericBody").querySelectorAll("[data-page]").forEach((btn) => {
        btn.onclick = () => {
            const next = Number(btn.dataset.page);
            if (!Number.isFinite(next) || next === sharePage) return;
            sharePage = next;
            renderSharesPage();
        };
    });
    el("genericBody").querySelectorAll("button.chip[data-cat]").forEach((btn) => {
        btn.onclick = () => { shareCategory = btn.dataset.cat; sharePage = 1; renderSharesPage(); };
    });
    el("genericBody").querySelectorAll("button[data-view]").forEach((btn) => {
        btn.onclick = () => toggleShareBody(btn.dataset.view, btn);
    });
    el("genericBody").querySelectorAll("button[data-revoke]").forEach((btn) => {
        btn.onclick = () => revokeShare(btn.dataset.revoke);
    });
    el("genericBody").querySelectorAll("button[data-adopt]").forEach((btn) => {
        btn.onclick = () => adoptOrphan(btn.dataset.adopt, btn);
    });
    const adoptAllBtn = el("adoptAllBtn");
    if (adoptAllBtn) adoptAllBtn.onclick = () => adoptAllOrphans(adoptAllBtn);
}

/** 第一级：选择要查看哪个记忆空间的共享清单 */
async function renderShareSpacePicker() {
    let teams = [];
    try {
        if (typeof loadTeams === "function") await loadTeams();
        teams = (typeof teamState !== "undefined" ? teamState.teams : []) || [];
    } catch (error) {
        /* 团队拉不到时至少还能看全员共享区 */
    }
    // 每个空间各取一次条数，用于卡片上的计数
    let allCount = 0;
    const byTeam = {};
    try {
        const base = await api("/api/shares?include_revoked=1&size=200");
        allCount = (base.counts && Object.values(base.counts).reduce((a, b) => a + b, 0)) || 0;
        const per = await Promise.all(teams.map((t) =>
            api(`/api/shares?include_revoked=1&team_id=${encodeURIComponent(t.team_id)}&size=1`)
                .then((d) => [t.team_id, d.total || 0])
                .catch(() => [t.team_id, 0])));
        per.forEach(([id, n]) => { byTeam[id] = n; });
        // 全员共享区的条数 = 总数 - 各团队之和
        const teamSum = Object.values(byTeam).reduce((a, b) => a + b, 0);
        allCount = Math.max(0, allCount - teamSum);
    } catch (error) {
        /* 计数失败不影响进入 */
    }

    const card = (key, name, sub, count, isTeam) => `
        <button class="space-pick-card${isTeam ? " is-team" : ""}" data-pick-space="${esc(key)}">
            <span class="space-pick-avatar">${esc((name || "空").slice(0, 1))}</span>
            <span class="space-pick-main">
                <span class="space-pick-name">${esc(name)}</span>
                <span class="space-pick-sub">${esc(sub)}</span>
            </span>
            <span class="space-pick-count">${count} 条</span>
        </button>`;

    renderPage("shares", `
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">查看哪个空间的共享清单</span>
                <span class="grow"></span>
                <button class="btn btn-sm" id="refreshSpaces">刷新</button>
            </div>
            <div class="space-pick-grid">
                ${card("__all__", "全员共享区", "账号内所有人可见", allCount, false)}
                ${teams.map((t) => card(t.team_id, t.name, `${t.member_count} 位成员`,
                    byTeam[t.team_id] || 0, true)).join("")}
            </div>
        </div>`);

    el("refreshSpaces").onclick = () => renderSharesPage();
    el("genericBody").querySelectorAll("[data-pick-space]").forEach((btn) => {
        btn.onclick = () => {
            shareSpace = btn.dataset.pickSpace;
            sharePage = 1;
            shareCategory = "all";
            shareOrphanHtml = "";
            renderSharesPage();
        };
    });
}

function shareRowHtml(s) {
    const meta = STATUS_META[s.status] || STATUS_META.revoked;
    const actions = s.status === "revoked"
        ? '<span class="hint">—</span>'
        : `<button class="btn btn-sm" data-view="${esc(s.share_id)}">查看</button>
           <button class="btn btn-sm btn-danger" data-revoke="${esc(s.share_id)}">撤销</button>`;
    return `<div class="row">
        <div class="row-main">
            <div class="row-title">
                ${esc(baseName(s.share_uri))}
                <span class="badge ${meta.cls}">${meta.badge}</span>
                <span class="hint">v${s.src_version} · ${esc(s.category)}</span>
            </div>
            <div class="row-sub">来源 ${esc(s.owner_user_id)}：${esc(s.src_uri)}</div>
        </div>
        <div class="row-actions">${actions}</div>
    </div>
    <div class="share-body" data-body="${esc(s.share_id)}" hidden></div>`;
}

/* ---------- 查看副本 ---------- */

async function toggleShareBody(shareId, button) {
    const box = el("genericBody").querySelector(`[data-body="${shareId}"]`);
    if (!box) return;
    if (!box.hidden) {
        box.hidden = true;
        button.textContent = "查看";
        return;
    }
    button.textContent = "收起";
    box.hidden = false;
    if (box.dataset.loaded) return;
    box.textContent = "读取中…";
    try {
        const data = await api(`/api/share/content?share_id=${encodeURIComponent(shareId)}`);
        box.dataset.loaded = "1";
        if (!data.content) {
            box.innerHTML = `<div class="hint">${esc(data.note || "无内容")}</div>`;
            return;
        }
        box.innerHTML = shareContentHtml(data.content);
    } catch (error) {
        box.textContent = `读取失败：${error.message}`;
    }
}

function parseShareContent(raw) {
    const text = String(raw || "");
    const match = text.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?/);
    if (!match) return { meta: [], body: text };
    const meta = [];
    match[1].split(/\r?\n/).forEach((line) => {
        const at = line.indexOf(":");
        if (at > 0) {
            const key = line.slice(0, at).trim();
            meta.push({ key, label: FRONT_FIELD_LABELS[key] || key, value: line.slice(at + 1).trim() });
        }
    });
    return { meta, body: text.slice(match[0].length) };
}

function shareContentHtml(raw) {
    const parsed = parseShareContent(raw);
    let html = "";
    if (parsed.meta.length) {
        html += `<div class="meta-card">
            <div class="meta-card-title">副本溯源信息（写入时自动生成）</div>
            ${parsed.meta.map((item) => `
                <div class="meta-field${item.key === "share_id" || item.key === "src_hash" ? " is-wrap" : ""}">
                    <span class="meta-label">${esc(item.label)}</span>
                    <span class="meta-value">${esc(item.value)}</span>
                </div>`).join("")}
        </div>`;
    }
    html += `<div class="block-label">正文（团队检索命中的内容）</div>
        <div class="content-block">${esc(parsed.body.trim())}</div>`;
    return html;
}

/* ---------- 撤销 ---------- */

async function revokeShare(shareId) {
    if (!window.confirm("确认撤销这条共享？会删除共享副本。")) return;
    setStatus("撤销中…");
    try {
        await api("/api/share/revoke", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ share_id: shareId }),
        });
        setStatus("已收回：内容已删除，搜索索引约 1 分钟后清理完毕", "ok");
        await renderSharesPage();
    } catch (error) {
        setStatus(`撤销失败：${error.message}`, "err");
    }
}

/* ---------- 孤儿副本 ---------- */

async function buildOrphanNotice(team) {
    let data;
    try {
        data = await api("/api/share/orphans");
    } catch (error) {
        return "";
    }
    let orphans = data.orphans || [];
    if (team) orphans = orphans.filter((o) => o.uri.includes("/team-memory/"));
    else orphans = orphans.filter((o) => !o.uri.includes("/team-memory/"));
    if (!orphans.length) return "";
    const rows = orphans.map((o) => `
        <div class="orphan-row">
            <span class="orphan-uri">${esc(o.uri.split("/").slice(-3).join("/"))}</span>
            <button class="btn btn-sm" data-adopt="${esc(o.uri)}">登记</button>
        </div>`).join("");
    return `<div class="orphan-box">
        <div class="orphan-head">
            <div>
                <div class="orphan-title">磁盘上有 ${orphans.length} 个副本未登记在清单里</div>
                <div class="hint">这些文件确实存在于共享区，但登记表里没有记录（通常是登记表被重建过）。补登记后可正常对账与撤销。</div>
            </div>
            <button class="btn btn-sm btn-primary" id="adoptAllBtn">全部登记</button>
        </div>
        ${rows}
    </div>`;
}

async function adoptAllOrphans(button) {
    if (!window.confirm("确认把磁盘上所有未登记的副本补登记回清单？\n\n只写登记表，不会改动文件内容。")) return;
    button.disabled = true;
    button.textContent = "登记中…";
    setStatus("批量补登记中…");
    try {
        const data = await api("/api/share/orphans", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ all: true }),
        });
        const failed = (data.results || []).filter((r) => !r.ok);
        setStatus(
            failed.length
                ? `登记完成 ${data.ok}/${data.total}，${data.failed} 条失败：${failed[0].error || ""}`
                : `已全部登记 ${data.ok} 条`,
            failed.length ? "err" : "ok",
        );
        await renderSharesPage();
    } catch (error) {
        setStatus(`批量登记失败：${error.message}`, "err");
        button.disabled = false;
        button.textContent = "全部登记";
    }
}

async function adoptOrphan(uri, button) {
    button.disabled = true;
    button.textContent = "登记中…";
    try {
        await api("/api/share/orphans", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ uri }),
        });
        setStatus("已补登记", "ok");
        await renderSharesPage();
    } catch (error) {
        setStatus(`补登记失败：${error.message}`, "err");
        button.disabled = false;
        button.textContent = "登记到清单";
    }
}

PAGES.shares = renderSharesPage;

/* ---------- 分页 ---------- */

function pagerHtml(data) {
    const pages = data.pages || 1;
    const page = data.page || 1;
    const total = data.total || 0;
    if (pages <= 1) {
        return total ? `<div class="pager"><span class="pager-info">共 ${total} 条</span></div>` : "";
    }
    // 页码：首页、末页、当前前后各 1，其余用省略号
    const nums = [];
    for (let i = 1; i <= pages; i += 1) {
        if (i === 1 || i === pages || Math.abs(i - page) <= 1) nums.push(i);
        else if (nums[nums.length - 1] !== "…") nums.push("…");
    }
    const buttons = nums.map((n) => (n === "…"
        ? '<span class="pager-gap">…</span>'
        : `<button class="pager-btn${n === page ? " is-current" : ""}" data-page="${n}">${n}</button>`)).join("");
    return `<div class="pager">
        <button class="pager-btn" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>‹ 上一页</button>
        ${buttons}
        <button class="pager-btn" data-page="${page + 1}" ${page >= pages ? "disabled" : ""}>下一页 ›</button>
        <span class="pager-info">共 ${total} 条 · 第 ${page}/${pages} 页</span>
    </div>`;
}
