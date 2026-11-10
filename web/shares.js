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
let shareView = "grouped";   // grouped=按团队分组 | current=只看当前空间

const SHARE_PAGE_SIZE = 20;
let sharePage = 1;
let shareOrphanHtml = "";   // 手动检查后的孤儿提示内容

async function renderSharesPage() {
    let data;
    try {
        const team = (typeof teamState !== "undefined") ? teamState.current : null;
        // 分组模式要看到所有空间，故不按 team_id 过滤
        const teamParam = (shareView === "current" && team)
            ? `&team_id=${encodeURIComponent(team.team_id)}` : "";
        // 普通成员只显示自己的共享
        const me = (typeof currentUserId === "function") ? currentUserId() : null;
        const admin = (typeof isAdmin === "function") ? isAdmin() : true;
        const ownerParam = (!admin && me) ? `&owner=${encodeURIComponent(me)}` : "";
        data = await api(`/api/shares?include_revoked=1&category=${encodeURIComponent(shareCategory)}${teamParam}${ownerParam}`
            + `&page=${sharePage}&size=${SHARE_PAGE_SIZE}`);
        if (shareView === "grouped" && typeof loadTeams === "function") {
            await loadTeams();   // 分组标题要团队名与成员数
        }
    } catch (error) {
        renderPage("shares", `<div class="notice err">加载失败：${esc(error.message)}</div>`);
        return;
    }
    // 自愈已改为手动触发（放在孤儿提示条里），这里只在真的跑过时反馈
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
    const activeCount = shares.filter((s) => s.status !== "revoked").length;
    const team = (typeof teamState !== "undefined") ? teamState.current : null;
    const scope = team ? `团队「${team.name}」` : "全员共享区";
    // 孤儿检测要扫共享区全盘（实测 0.6-1.5 秒），不放在首屏，改由按钮触发
    const orphanHtml = shareOrphanHtml ? `<div id="orphanSlot">${shareOrphanHtml}</div>` : "";

    const views = [
        { value: "grouped", label: "按团队分组" },
        { value: "current", label: team ? `只看「${team.name}」` : "只看全员共享区" },
    ].map((v) => `<button class="view-btn${shareView === v.value ? " is-active" : ""}"
        data-view-mode="${v.value}">${esc(v.label)}</button>`).join("");

    let contentHtml;
    let summary;
    if (shareView === "grouped") {
        const groups = groupShares(shares, (typeof teamState !== "undefined" ? teamState.teams : []) || []);
        const collapsed = readGroupCollapsed();
        summary = `${groups.length} 个空间 · 共 ${data.total || shares.length} 条 · 本页 ${shares.length} 条`;
        contentHtml = groups.length
            ? groups.map((g) => shareGroupHtml(g, Boolean(collapsed[g.key]))).join("")
            : '<div class="empty">该分类下还没有共享记录</div>';
    } else {
        summary = `${esc(scope)} · 共 ${data.total || shares.length} 条 · 本页 ${shares.length} 条`;
        contentHtml = shares.length
            ? shares.map(shareRowHtml).join("")
            : '<div class="empty">该分类下还没有共享记录</div>';
    }

    renderPage("shares", `
        ${orphanHtml}
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">${summary}</span>
                <span class="grow"></span>
                <div class="view-toggle">${views}</div>
                <button class="btn btn-sm" id="checkOrphans">检查未登记副本</button>
                <button class="btn btn-sm" id="refreshShares">刷新</button>
            </div>
            <div class="tab-chips">${chips}</div>
            ${contentHtml}
            ${pagerHtml(data)}
        </div>`);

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
                shareOrphanHtml = await buildOrphanNotice((typeof teamState !== "undefined") ? teamState.current : null);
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
    el("genericBody").querySelectorAll("[data-view-mode]").forEach((btn) => {
        btn.onclick = () => { shareView = btn.dataset.viewMode; sharePage = 1; renderSharesPage(); };
    });
    el("genericBody").querySelectorAll("[data-toggle-group]").forEach((btn) => {
        btn.onclick = () => toggleShareGroup(btn);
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
