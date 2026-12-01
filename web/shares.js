/* 共享清单页（方案 A：按分享者聚合的两栏工作台）
 *
 * 共享只有一个落点：`resources/share/<user>/<category>/`（案例分享在 `_distilled/`）。
 * 所以页面第一维是「谁分享的」，第二维是类别，第三维是条目。
 *
 * 数据：账本（shared_assets）为主——有状态、可撤销；
 * 目录侧只用于「未登记副本」补登（孤儿扫描）。
 */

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
    active: { badge: "生效中", cls: "ok" },
    stale: { badge: "源头已变", cls: "warn" },
    revoked: { badge: "已撤销", cls: "mute" },
};

const SHARE_PAGE_SIZE = 20;

let shareOwner = "";              // "" = 全部人
let shareOwnerQuery = "";         // 左栏搜索
let shareCategory = "all";
let shareIncludeRevoked = false;
let shareQuery = "";              // 右栏条目搜索
let sharePage = 1;
let shareOrphanHtml = "";
let shareDupHtml = "";        // 重复内容提示（团队历史 / 重复登记）
let shareDupChecked = false;  // 首次进页面自动查一次

async function renderSharesPage() {
    let ownersData;
    try {
        ownersData = await api("/api/shares/owners?include_revoked=1");
    } catch (error) {
        renderPage("shares", `<div class="notice err">加载失败：${esc(error.message)}</div>`);
        return;
    }
    const owners = ownersData.owners || [];
    if (!owners.length) {
        renderPage("shares", `<div class="panel"><div class="empty">
            还没有人共享过记忆。在「记忆库」里勾选条目 → 共享，或在「案例分享」里提炼并分享。</div></div>`);
        return;
    }
    if (!shareDupChecked) {
        try {
            shareDupHtml = buildDupNotice(await api("/api/shares/duplicates"));
        } catch (error) {
            shareDupHtml = "";
        }
        shareDupChecked = true;
    }

    // 默认选第一个有生效条目的人
    if (shareOwner && !owners.some((o) => o.owner === shareOwner)) shareOwner = "";
    if (!shareOwner) shareOwner = owners[0].owner;

    const params = new URLSearchParams({
        include_revoked: shareIncludeRevoked ? "1" : "0",
        category: shareCategory,
        page: String(sharePage),
        size: String(SHARE_PAGE_SIZE),
    });
    if (shareOwner) params.set("owner", shareOwner);
    if (shareQuery) params.set("q", shareQuery);
    let data;
    try {
        data = await api(`/api/shares?${params}`);
    } catch (error) {
        renderPage("shares", `<div class="notice err">加载失败：${esc(error.message)}</div>`);
        return;
    }

    const fixed = data.autofix || {};
    if (fixed.ran && fixed.adopted) {
        setStatus(`已登记 ${fixed.adopted} 个未同步副本`, fixed.failed ? "err" : "ok");
    }

    const current = owners.find((o) => o.owner === shareOwner) || {
        owner: shareOwner, active: 0, revoked: 0, categories: {},
    };
    const counts = data.counts || {};
    const totalAll = Object.values(counts).reduce((sum, n) => sum + n, 0);
    const chips = SHARE_CATEGORY_TABS.map((tab) => {
        const n = tab.value === "all" ? totalAll : (counts[tab.value] || 0);
        return `<button class="chip${tab.value === shareCategory ? " is-active" : ""}" data-cat="${tab.value}">
            ${esc(tab.label)}<span class="chip-n">${n}</span></button>`;
    }).join("");

    const shares = data.shares || [];
    const ownerRows = owners
        .filter((o) => !shareOwnerQuery
            || o.owner.toLowerCase().includes(shareOwnerQuery.toLowerCase()))
        .map((o) => `
            <button class="sh-owner${o.owner === shareOwner ? " is-active" : ""}"
                    data-owner="${esc(o.owner)}">
                <span class="sh-owner-avatar">${esc(o.owner.slice(0, 1))}</span>
                <span class="sh-owner-main">
                    <span class="sh-owner-name">${esc(o.owner)}</span>
                    <span class="sh-owner-sub">${o.active} 条生效${
                        o.revoked ? ` · ${o.revoked} 已撤销` : ""}${
                        o.last_shared_at ? ` · ${esc(fmtTime(o.last_shared_at))}` : ""}</span>
                </span>
                <span class="sh-owner-count">${o.active}</span>
            </button>`).join("");

    renderPage("shares", `
        <div class="shares-page">
            <aside class="panel sh-side">
                <div class="sh-side-head">
                    <span class="panel-title">分享者</span>
                    <span class="hint">${owners.length} 人 · ${ownersData.total_active || 0} 条生效</span>
                </div>
                <input id="shareOwnerSearch" class="input sh-search"
                       placeholder="搜索分享者…" value="${esc(shareOwnerQuery)}">
                <div class="sh-owner-list">${ownerRows || '<div class="hint">没有匹配的分享者</div>'}</div>
                <label class="sh-toggle">
                    <input type="checkbox" id="shareShowRevoked" ${shareIncludeRevoked ? "checked" : ""}>
                    显示已撤销记录
                </label>
            </aside>

            <section class="panel sh-main">
                <div class="sh-main-head">
                    <div class="sh-main-title">
                        <span class="sh-owner-avatar is-lg">${esc((shareOwner || "全").slice(0, 1))}</span>
                        <span>
                            <span class="sh-main-name">${esc(shareOwner || "全部人")}</span>
                            <span class="hint">${current.active} 条生效${
                                shareIncludeRevoked ? ` · ${current.revoked} 已撤销` : ""}</span>
                        </span>
                    </div>
                    <span class="grow"></span>
                    ${shTopPagerHtml(data)}
                    <button class="btn btn-sm" id="checkDupes">检查重复</button>
                    <button class="btn btn-sm" id="cleanMissing">清理失效</button>
                    <button class="btn btn-sm" id="checkOrphans">检查未登记副本</button>
                    <button class="btn btn-sm" id="refreshShares">刷新</button>
                </div>
                <div class="sh-main-tools">
                    <div class="tab-chips">${chips}</div>
                    <input id="shareSearch" class="input sh-search is-wide"
                           placeholder="搜索这条分享（文件名/来源路径）…" value="${esc(shareQuery)}">
                </div>
                ${shareDupHtml ? `<div id="dupeSlot">${shareDupHtml}</div>` : ""}
                ${shareOrphanHtml ? `<div id="orphanSlot">${shareOrphanHtml}</div>` : ""}
                ${shares.length
                    ? `<div class="sh-table-wrap">
                        <table class="sh-table">
                            <thead><tr>
                                <th class="sh-th-title">标题</th>
                                <th>类别</th>
                                <th>状态</th>
                                <th>分享时间</th>
                                <th class="sh-th-ops"></th>
                            </tr></thead>
                            <tbody>${shares.map(shRowHtml).join("")}</tbody>
                        </table>
                    </div>`
                    : '<div class="empty">这个人该分类下还没有共享记录</div>'}
                <div class="sh-pager">${pagerHtml(data)}</div>
            </section>
        </div>
        <div class="sh-drawer" id="shareDrawer" hidden>
            <div class="sh-drawer-mask" id="shareDrawerMask"></div>
            <aside class="sh-drawer-panel" role="dialog" aria-modal="true" aria-label="共享副本详情">
                <div class="sh-drawer-head">
                    <div>
                        <div class="sh-drawer-kicker">共享副本</div>
                        <div class="sh-drawer-title" id="shareDrawerTitle"></div>
                    </div>
                    <span class="grow"></span>
                    <button class="btn btn-sm" id="shareDrawerClose">关闭</button>
                </div>
                <div class="sh-drawer-body" id="shareDrawerBody"></div>
            </aside>
        </div>`);

    bindSharesPage(owners, data);
}

/* ---------- 绑定 ---------- */

function bindSharesPage(owners, data) {
    const ownerSearch = el("shareOwnerSearch");
    if (ownerSearch) {
        let timer = null;
        ownerSearch.oninput = () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                shareOwnerQuery = ownerSearch.value.trim();
                renderSharesPage();
                const fresh = el("shareOwnerSearch");
                if (fresh) { fresh.focus(); fresh.setSelectionRange(fresh.value.length, fresh.value.length); }
            }, 250);
        };
    }
    document.querySelectorAll(".sh-owner").forEach((btn) => {
        btn.onclick = () => {
            shareOwner = btn.dataset.owner;
            sharePage = 1;
            shareCategory = "all";
            shareOrphanHtml = "";
            renderSharesPage();
        };
    });
    const showRevoked = el("shareShowRevoked");
    if (showRevoked) showRevoked.onchange = () => {
        shareIncludeRevoked = showRevoked.checked;
        sharePage = 1;
        renderSharesPage();
    };
    document.querySelectorAll("button.chip[data-cat]").forEach((btn) => {
        btn.onclick = () => { shareCategory = btn.dataset.cat; sharePage = 1; renderSharesPage(); };
    });
    const search = el("shareSearch");
    if (search) {
        let timer = null;
        search.oninput = () => {
            clearTimeout(timer);
            timer = setTimeout(() => {
                shareQuery = search.value.trim();
                sharePage = 1;
                renderSharesPage();
            }, 300);
        };
    }
    document.querySelectorAll("[data-page]").forEach((btn) => {
        btn.onclick = () => {
            const next = Number(btn.dataset.page);
            if (!Number.isFinite(next) || next === sharePage) return;
            sharePage = next;
            renderSharesPage();
        };
    });
    document.querySelectorAll("[data-share-open]").forEach((card) => {
        card.onclick = (event) => {
            if (event.target.closest("button")) return;
            openShareDrawer(card.dataset.shareOpen, card.dataset.shareTitle);
        };
    });
    document.querySelectorAll("[data-share-view]").forEach((btn) => {
        btn.onclick = () => openShareDrawer(btn.dataset.shareView, btn.dataset.shareTitle);
    });
    document.querySelectorAll("[data-revoke]").forEach((btn) => {
        btn.onclick = () => revokeShare(btn.dataset.revoke);
    });
    document.querySelectorAll("[data-adopt]").forEach((btn) => {
        btn.onclick = () => adoptOrphan(btn.dataset.adopt, btn);
    });
    const adoptAllBtn = el("adoptAllBtn");
    if (adoptAllBtn) adoptAllBtn.onclick = () => adoptAllOrphans(adoptAllBtn);
    const close = el("shareDrawerClose");
    if (close) close.onclick = closeShareDrawer;
    const mask = el("shareDrawerMask");
    if (mask) mask.onclick = closeShareDrawer;
    document.addEventListener("keydown", shareDrawerEsc);

    el("refreshShares").onclick = () => { shareOrphanHtml = ""; renderSharesPage(); };
    const missBtn = el("cleanMissing");
    if (missBtn) {
        missBtn.onclick = async () => {
            missBtn.disabled = true;
            const label = missBtn.textContent;
            missBtn.textContent = "检查中…";
            let data;
            try {
                data = await api("/api/shares/missing");
            } catch (error) {
                setStatus(`检查失败：${error.message}`, "err");
                missBtn.disabled = false;
                missBtn.textContent = label;
                return;
            }
            missBtn.textContent = label;
            missBtn.disabled = false;
            if (!data.count) {
                setStatus("没有失效记录：所有共享文件都还在", "ok");
                return;
            }
            const sample = (data.missing || []).slice(0, 3)
                .map((item) => item.share_uri.split("/").slice(-2).join("/")).join("\n");
            if (!window.confirm(
                `发现 ${data.count} 条失效记录（账本还在，共享区文件已不存在）：\n\n`
                + `${sample}\n\n确认把它们从清单里清掉？\n（只改登记表状态，不删除任何文件）`)) {
                return;
            }
            missBtn.disabled = true;
            missBtn.textContent = "清理中…";
            try {
                const res = await api("/api/shares/missing/clean", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({}),
                });
                setStatus(`已清理 ${res.revoked} 条失效记录`, "ok");
                await renderSharesPage();
            } catch (error) {
                setStatus(`清理失败：${error.message}`, "err");
            }
            missBtn.disabled = false;
            missBtn.textContent = label;
        };
    }

    const dupBtn = el("checkDupes");
    if (dupBtn) {
        dupBtn.onclick = async () => {
            dupBtn.disabled = true;
            const label = dupBtn.textContent;
            dupBtn.textContent = "检查中…";
            try {
                const data = await api("/api/shares/duplicates");
                shareDupHtml = buildDupNotice(data);
                if (!shareDupHtml) setStatus("没有发现重复内容", "ok");
            } finally {
                dupBtn.disabled = false;
                dupBtn.textContent = label;
            }
            await renderSharesPage();
        };
    }
    const dedupeBtn = el("dedupeAll");
    if (dedupeBtn) {
        dedupeBtn.onclick = async () => {
            if (!window.confirm("确认清理重复？\n\n只改登记表状态，不删除共享区文件。")) return;
            dedupeBtn.disabled = true;
            dedupeBtn.textContent = "清理中…";
            try {
                const data = await api("/api/shares/dedupe", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({}),
                });
                setStatus(`已清理：团队历史 ${data.team_revoked} 条、重复登记 ${data.dupe_revoked} 条`,
                    "ok");
                shareDupHtml = "";
                shareDupChecked = true;
                await renderSharesPage();
            } catch (error) {
                setStatus(`清理失败：${error.message}`, "err");
                dedupeBtn.disabled = false;
                dedupeBtn.textContent = "全部清理";
            }
        };
    }

    const checkBtn = el("checkOrphans");
    if (checkBtn) {
        checkBtn.onclick = async () => {
            checkBtn.disabled = true;
            const label = checkBtn.textContent;
            checkBtn.textContent = "检查中…";
            try {
                shareOrphanHtml = await buildOrphanNotice(null);
                if (!shareOrphanHtml) setStatus("没有未登记的副本", "ok");
            } finally {
                checkBtn.disabled = false;
                checkBtn.textContent = label;
            }
            await renderSharesPage();
        };
    }
}

/** 顶部紧凑翻页：‹ 第 x/y 页 ›（列表长时不用滚到底） */
function shTopPagerHtml(data) {
    const pages = data.pages || 1;
    const page = data.page || 1;
    if (pages <= 1) return "";
    return `<div class="sh-topnav">
        <button class="pager-btn" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""} title="上一页">‹</button>
        <span class="sh-topnav-info">${page} / ${pages}</span>
        <button class="pager-btn" data-page="${page + 1}" ${page >= pages ? "disabled" : ""} title="下一页">›</button>
    </div>`;
}

/* ---------- 条目表格 ---------- */

function shareIsDistilled(share) {
    return String(share.share_uri || "").includes("/_distilled/");
}

function shRowHtml(s) {
    const meta = STATUS_META[s.status] || STATUS_META.revoked;
    const title = baseName(s.share_uri);
    const category = shareIsDistilled(s) ? "提炼文档" : (s.category || "记忆");
    const revoked = s.status === "revoked";
    return `<tr class="sh-row${revoked ? " is-revoked" : ""}"
                data-share-open="${esc(s.share_id)}" data-share-title="${esc(title)}"
                title="${esc(s.src_uri || s.share_uri)}">
        <td class="sh-cell-title"><span class="sh-title">${esc(title)}</span></td>
        <td><span class="sh-tag">${esc(category)}</span></td>
        <td><span class="badge ${meta.cls}">${meta.badge}</span></td>
        <td class="sh-cell-time">${esc(fmtTime(s.shared_at))}</td>
        <td class="sh-cell-ops">
            ${revoked ? "" : `<button class="btn btn-sm btn-danger" data-revoke="${esc(s.share_id)}">撤销</button>`}
        </td>
    </tr>`;
}

/* ---------- 正文抽屉 ---------- */

const SHARE_BODY_CACHE = new Map();

function shareDrawerEsc(event) {
    if (event.key === "Escape") closeShareDrawer();
}

function closeShareDrawer() {
    const node = el("shareDrawer");
    if (node) node.hidden = true;
    document.body.style.overflow = "";
}

async function openShareDrawer(shareId, title) {
    const node = el("shareDrawer");
    if (!node) return;
    node.hidden = false;
    document.body.style.overflow = "hidden";
    el("shareDrawerTitle").textContent = title || "共享副本";
    const body = el("shareDrawerBody");
    if (SHARE_BODY_CACHE.has(shareId)) {
        body.innerHTML = SHARE_BODY_CACHE.get(shareId);
        return;
    }
    body.innerHTML = skList(3);
    try {
        const data = await api(`/api/share/content?share_id=${encodeURIComponent(shareId)}`);
        const html = data.content
            ? shareContentHtml(data.content)
            : `<div class="hint">${esc(data.note || "没有可读内容")}</div>`;
        SHARE_BODY_CACHE.set(shareId, html);
        body.innerHTML = html;
    } catch (error) {
        const text = String(error.message || "");
        const gone = /not found|404/i.test(text);
        body.innerHTML = gone
            ? `<div class="notice err">
                这条共享已失效：共享区文件已不存在（可能来自已删除的团队目录）。<br>
                可在页面顶部点「清理失效」把它从清单里清掉。
               </div>`
            : `<div class="notice err">读取失败：${esc(text)}</div>`;
    }
}

/* ---------- 内容解析 ---------- */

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
        html += `<details class="sh-src">
            <summary>副本溯源信息（写入时自动生成）</summary>
            <div class="meta-card">
            ${parsed.meta.map((item) => `
                <div class="meta-field${item.key === "share_id" || item.key === "src_hash" ? " is-wrap" : ""}">
                    <span class="meta-label">${esc(item.label)}</span>
                    <span class="meta-value">${esc(item.value)}</span>
                </div>`).join("")}
            </div>
        </details>`;
    }
    const body = String(parsed.body || "").trim();
    const rendered = (typeof renderMarkdown === "function" && body)
        ? renderMarkdown(body)
        : `<div class="content-block">${esc(body)}</div>`;
    html += `<div class="md-body sh-md-body">${rendered}</div>`;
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
        SHARE_BODY_CACHE.delete(shareId);
        closeShareDrawer();
        setStatus("已收回：内容已删除，搜索索引约 1 分钟后清理完毕", "ok");
        await renderSharesPage();
    } catch (error) {
        setStatus(`撤销失败：${error.message}`, "err");
    }
}

/* ---------- 重复内容 ---------- */

function buildDupNotice(data) {
    const teamCount = data.team_count || 0;
    const groupCount = data.group_count || 0;
    if (!teamCount && !groupCount) return "";
    const reasons = [];
    if (teamCount) {
        reasons.push(`<b>${teamCount} 条团队历史共享</b>：团队共享入口已下线，这些记录指向已删除的团队目录，
            和「全员共享区」的同名记忆叠在一起，看起来就是重复。`);
    }
    if (groupCount) {
        const samples = (data.groups || []).slice(0, 3)
            .map((g) => g.src_uri.split("/").pop()).join("、");
        reasons.push(`<b>${groupCount} 组重复登记</b>：同一份记忆在账本里有 ${samples}
            等多条生效记录。`);
    }
    return `<div class="sh-dupe-box">
        <div class="sh-dupe-head">
            <div>
                <div class="sh-dupe-title">发现重复内容，需要清理</div>
                ${reasons.map((text) => `<div class="hint">${text}</div>`).join("")}
            </div>
            <button class="btn btn-sm btn-primary" id="dedupeAll">全部清理</button>
        </div>
    </div>`;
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
        button.textContent = "登记";
    }
}

/* ---------- 分页 ---------- */

function pagerHtml(data) {
    const pages = data.pages || 1;
    const page = data.page || 1;
    const total = data.total || 0;
    if (pages <= 1) {
        return total ? `<div class="pager"><span class="pager-info">共 ${total} 条</span></div>` : "";
    }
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

PAGES.shares = renderSharesPage;
