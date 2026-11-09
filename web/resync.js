/* 对账页：比对源记忆与共享副本的正文 hash */

const RESYNC_BADGES = {
    refreshed: { text: "已同步", cls: "ok" },
    marked_stale: { text: "已标过期", cls: "warn" },
};

async function renderResyncPage() {
    renderPage("resync", `<div class="panel">
        <div class="panel-head">
            <span class="panel-title">共享副本对账</span>
            <button class="btn btn-sm btn-primary" id="runDry">开始对账</button>
        </div>
        <div class="panel-note">
            对账口径：只比对正文的 hash。源记忆里的 links / backlinks 元数据变化不算差异。
        </div>
    </div>
    <div id="resyncResult"></div>`);
    el("runDry").onclick = () => runResync(true);
}

async function runResync(dryRun) {
    const isDry = dryRun !== false;
    setStatus(isDry ? "对账中（只比对不写入）…" : "同步中（会重写副本）…");
    try {
        const data = await api("/api/resync", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: isDry }),
        });
        el("resyncResult").innerHTML = resyncReportHtml(data);
        const applyBtn = el("applyResync");
        if (applyBtn) applyBtn.onclick = () => runResync(false);
        if (data.changed) {
            setStatus(isDry
                ? `${data.checked} 条里有 ${data.changed} 条正文已变，可点「同步差异」写入`
                : `${data.checked} 条检查完毕，已同步 ${data.refreshed} 条、标记过期 ${data.stale} 条`,
            isDry ? "err" : "ok");
        } else {
            setStatus(`${data.checked} 条全部与源一致，无需处理`, "ok");
        }
    } catch (error) {
        setStatus(`对账失败：${error.message}`, "err");
    }
}

function resyncReportHtml(data) {
    const details = Array.isArray(data.details) ? data.details : [];
    const errs = details.filter((d) => d.error);
    const changedRows = details.filter((d) => d.action
        && (d.action.startsWith("would_") || d.action === "refreshed" || d.action === "marked_stale"));

    const stat = (label, hint, value, color) => `<div class="stat-card">
        <div class="stat-label">${label}</div>
        <div class="stat-value"${color ? ` style="color:${color}"` : ""}>${value}</div>
        <div class="stat-hint">${hint}</div>
    </div>`;

    let html = `<div class="panel">
        <div class="stat-grid">
            ${stat("已检查", "生效中的共享条数", data.checked)}
            ${stat("正文有变化", "源改了、副本还是旧的", data.changed, data.changed ? "var(--danger)" : "")}
            ${stat("已同步", "已重写副本", data.refreshed || 0, data.refreshed ? "var(--success)" : "")}
            ${stat("标记过期", "只标记不动内容", data.stale || 0, data.stale ? "var(--warning)" : "")}
        </div>`;

    if (errs.length) {
        html += `<div class="notice err"><b>${errs.length} 条读取失败</b><br>${errs.map((e) => esc(e.src_uri)).join("<br>")}</div>`;
    }
    if (!data.changed && !errs.length) {
        return html + `<div class="notice ok">✓ 所有共享副本与源经验完全一致，无需处理。</div></div>`;
    }
    if (changedRows.length) {
        html += `<div class="panel-title" style="margin:4px 0 8px">差异明细（${changedRows.length}）</div>`;
        html += changedRows.map(diffRowHtml).join("");
    }
    if (data.dry_run && data.changed) {
        html += `<div class="apply-bar">
            <button class="btn btn-primary" id="applyResync">同步差异（写入副本）</button>
            <span class="hint">按每条共享的策略处理：follow 重写、freeze 只标记过期</span>
        </div>`;
    }
    return html + "</div>";
}

function diffRowHtml(d) {
    const meta = RESYNC_BADGES[d.action];
    const badge = meta
        ? `<span class="badge ${meta.cls}">${meta.text}</span>`
        : '<span class="badge warn">待同步</span>';
    let ver = "";
    if (d.new_version) {
        ver = d.old_version && d.old_version !== d.new_version
            ? `<span class="diff-ver">v${d.old_version} → v${d.new_version}</span>`
            : `<span class="diff-ver">v${d.new_version}（正文已改）</span>`;
    }
    return `<div class="diff-row">
        <div class="diff-main">
            <div class="diff-name">${esc((d.src_uri || "").split("/").pop())}</div>
            <div class="diff-src">${esc(d.src_uri)}</div>
        </div>
        ${ver}${badge}
    </div>`;
}

PAGES.resync = renderResyncPage;
