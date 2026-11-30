/* 记忆代理页 —— 桌面端介绍 + 接入名册
 *
 * 定位（0.52.0 起）：**配置动作全部在 app 里**，本页只做两件事：
 *   1. 告诉新同事「这是什么、怎么装」（下载入口 + 三步上手）；
 *   2. 展示「谁接入了 / 谁没接入」（管理员），点人看各客户端状态与上报事件。
 *
 * 不再做：记忆归属切换、钥匙录入、生成 npx 命令（app 已接管）。
 * 数据只读，全部来自 /api/agent/profile、/api/agent/members、/api/agent/events。
 */

const MA_STATE_META = {
    ok: { text: "正常", cls: "ok" },
    attention: { text: "需关注", cls: "warn" },
    pending: { text: "待生效", cls: "" },
    "not-configured": { text: "未接入", cls: "" },
    configured: { text: "已配置", cls: "ok" },
    stale: { text: "待更新", cls: "warn" },
    drift: { text: "配置被改过", cls: "warn" },
    unconfigured: { text: "未配置", cls: "" },
    error: { text: "出错", cls: "err" },
};

const MA_RESTART_TEXT = {
    none: "不需要重启",
    "new-session": "开新会话生效",
    required: "必须重启客户端",
};

async function renderMemoryAgentPage() {
    const user = (identity && identity.user_id) || "";
    renderPage("memory-agent", '<div class="notice">正在读取接入状态…</div>');
    try {
        const [profile, installer] = await Promise.all([
            user ? api(`/api/agent/profile?user=${encodeURIComponent(user)}`) : null,
            api("/api/agent/installer").catch(() => ({ available: false })),
        ]);
        const overview = isAdmin() ? await api("/api/agent/members").catch(() => null) : null;
        renderPage("memory-agent", maPageHtml(profile, installer, overview));
        bindMaEvents(profile, overview);
    } catch (error) {
        renderPage("memory-agent", `<div class="notice err">读取失败：${esc(error.message)}</div>`);
    }
}

PAGES["memory-agent"] = renderMemoryAgentPage;

/* ---------- 页面 ---------- */

function maPageHtml(profile, installer, overview) {
    const mine = profile ? maMineState(profile) : null;
    return `<div class="ma-page">
        ${maHeroHtml(profile, installer, mine)}
        ${profile ? maMineHtml(profile) : ""}
        ${maStepsHtml()}
        ${overview ? maOverviewHtml(overview) : ""}
        ${maFaqHtml()}
    </div>`;
}

function maMineState(profile) {
    const configured = (profile.clients || []).filter((item) =>
        ["configured", "stale", "drift"].includes(item.state));
    if (!configured.length) return { text: "还没接入", cls: "" };
    const drift = (profile.clients || []).some((item) => item.state === "drift");
    return drift ? { text: `${configured.length} 个客户端 · 配置被改过`, cls: "warn" }
        : { text: `${configured.length} 个客户端已接入`, cls: "ok" };
}

function maHeroHtml(profile, installer, mine) {
    const download = installer && installer.available
        ? `<a class="btn btn-primary ma-download" href="${esc(installer.download_path)}" download>
               下载 Windows 安装包
           </a>
           <div class="ma-download-meta">v${esc(installer.version)} · ${installer.size_mb} MB ·
               ${esc(shortTime(installer.mtime))}</div>`
        : `<div class="notice warn">管理员还没有上传安装包（app/dist 下没有 exe）。</div>`;
    return `<section class="ma-hero panel">
        <div class="ma-hero-main">
            <div class="ma-hero-kicker">记忆代理</div>
            <h2 class="ma-hero-title">让你的 AI 客户端都记得你说过的话</h2>
            <p class="ma-hero-sub">
                一个装在你自己电脑上的托盘小应用。它向控制台问「我该配成什么样」，
                然后帮你把 Claude Code、Codex、DSH、WorkBuddy 接到 OpenViking 网关上——
                配一次，换客户端也认得出你。
            </p>
            <div class="ma-hero-actions">
                ${download}
                ${profile ? `<span class="badge ${mine.cls}">我的状态：${esc(mine.text)}</span>` : ""}
            </div>
        </div>
        <div class="ma-hero-side">
            <div class="ma-kv"><span>网关地址</span><code>${esc(profile ? profile.gateway_url : "—")}</code></div>
            <div class="ma-kv"><span>控制台只做</span><b>下发期望态 · 汇总接入情况</b></div>
            <div class="ma-kv"><span>不经过它</span><b>AI 请求直连网关</b></div>
        </div>
    </section>`;
}

function maMineHtml(profile) {
    const clients = (profile.clients || []).map((item) => {
        const meta = MA_STATE_META[item.state] || MA_STATE_META.unconfigured;
        return `<div class="ma-client${item.state === "drift" || item.state === "error" ? " is-warn" : ""}">
            <div class="ma-client-top">
                <span class="ma-client-name">${esc(item.name)}</span>
                <span class="badge ${meta.cls}">${meta.text}</span>
            </div>
            <div class="ma-client-meta">
                ${item.reported_at ? esc(shortTime(item.reported_at)) : "从未上报"}
                ${item.client_version ? ` · v${esc(item.client_version)}` : ""}
            </div>
            <div class="ma-client-hint">${esc(item.detail || item.hint || "")}</div>
            <div class="ma-client-restart">${esc(MA_RESTART_TEXT[item.restart] || "")}</div>
        </div>`;
    }).join("");
    return `<section class="ma-block panel">
        <div class="panel-head">
            <span class="panel-title">我的接入状态</span>
            <span class="hint">只读；切换归属、配置客户端请在 app 里操作</span>
        </div>
        <div class="ma-facts">
            <div class="ma-fact"><span>记忆归属</span><b>${esc(profile.active_label || "—")}</b></div>
            <div class="ma-fact"><span>配置版本</span><b>v${profile.config_version}</b></div>
            <div class="ma-fact"><span>最近变更</span><b>${esc(shortTime(profile.updated_at)) || "—"}</b></div>
            <div class="ma-fact"><span>厂商钥匙</span><b>只在你本机</b></div>
        </div>
        <div class="ma-clients">${clients}</div>
    </section>`;
}

function maStepsHtml() {
    return `<section class="ma-block panel">
        <div class="panel-head"><span class="panel-title">三步接入</span></div>
        <ol class="ma-steps">
            <li><b>下载安装</b><span>点上面的按钮下载安装包，双击安装（Windows）。</span></li>
            <li><b>绑定身份</b><span>打开 app，点「绑定」，用你的控制台账号确认身份。</span></li>
            <li><b>选择客户端</b><span>在 app 里勾选要接管的客户端与可用模型，保存即生效。</span></li>
        </ol>
        <div class="hint ma-steps-note">
            配错不用怕：app 里可以一键回滚；卸载 app 也不会影响你的 AI 客户端继续使用。
        </div>
    </section>`;
}

function maOverviewHtml(overview) {
    const members = overview.members || [];
    const connected = members.filter((item) => item.state === "ok" || item.state === "attention").length;
    const idle = members.filter((item) => item.state === "not-configured").length;
    const pending = members.filter((item) => item.state === "pending").length;
    const rows = members.map((item) => {
        const meta = MA_STATE_META[item.state] || MA_STATE_META.pending;
        const clients = (item.clients_configured || []).length
            ? item.clients_configured.map((id) => maClientName(overview, id)).join("、")
            : "—";
        return `<tr class="ma-row" data-member="${esc(item.user_id)}" tabindex="0"
                    title="点击查看该成员的客户端与上报记录">
            <td class="ma-cell-name">${esc(item.user_id)}${item.role === "admin"
                ? '<span class="badge">管理员</span>' : ""}</td>
            <td>${esc(item.active_identity || "—")}</td>
            <td class="ma-cell-clients">${esc(clients)}</td>
            <td>${esc(shortTime(item.last_report_at)) || "—"}</td>
            <td><span class="badge ${meta.cls}">${meta.text}</span></td>
        </tr>`;
    }).join("");
    return `<section class="ma-block panel">
        <div class="panel-head">
            <span class="panel-title">团队接入情况</span>
            <span class="hint">仅管理员可见 · 点成员看详情</span>
        </div>
        <div class="ma-summary">
            <span class="ma-chip is-ok">已接入 ${connected}</span>
            <span class="ma-chip">待生效 ${pending}</span>
            <span class="ma-chip is-idle">未接入 ${idle}</span>
            <span class="ma-chip">共 ${members.length} 人</span>
        </div>
        <table class="ma-table">
            <thead><tr><th>成员</th><th>记忆归属</th><th>已配置客户端</th><th>最近上报</th><th>状态</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="5" class="hint">还没有成员接入</td></tr>'}</tbody>
        </table>
    </section>`;
}

function maFaqHtml() {
    return `<section class="ma-block panel">
        <div class="panel-head"><span class="panel-title">常见问题</span></div>
        <details class="ma-faq">
            <summary>两把钥匙是什么？</summary>
            <p><b>身份钥匙</b>（<code>ovgw_…</code>）证明「我是谁」，决定记忆进谁的空间；
               <b>厂商钥匙</b>（<code>sk-…</code>）决定花谁的钱。厂商钥匙<strong>不会上传控制台</strong>，
               只保存在你自己的电脑上。</p>
        </details>
        <details class="ma-faq">
            <summary>改完配置为什么没生效？</summary>
            <p>多数客户端需要<b>重启</b>才会重新读配置；DSH 这类开新会话即可。app 里每个客户端后面会标「需要重启 / 开新会话生效」。</p>
        </details>
        <details class="ma-faq">
            <summary>不想用了怎么卸载？</summary>
            <p>在 app 里点「恢复原配置」再卸载即可，客户端会回到直连状态；卸载 app 本身不影响 AI 客户端继续使用。</p>
        </details>
    </section>`;
}

function maClientName(overview, id) {
    const hit = (overview.clients || []).find((item) => item.id === id);
    return hit ? hit.name : id;
}

/* ---------- 成员详情抽屉 ---------- */

function maDrawerEsc(event) {
    if (event.key === "Escape" && el("maDrawer")) maCloseDrawer();
}

function maCloseDrawer() {
    const node = el("maDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", maDrawerEsc);
}

async function maOpenMember(userId) {
    maCloseDrawer();
    const node = document.createElement("div");
    node.className = "ma-drawer";
    node.id = "maDrawer";
    node.innerHTML = `
        <div class="ma-drawer-mask" id="maDrawerMask"></div>
        <aside class="ma-drawer-panel" role="dialog" aria-modal="true" aria-label="成员接入详情">
            <div class="ma-drawer-head">
                <div>
                    <div class="ma-drawer-kicker">成员接入详情</div>
                    <div class="ma-drawer-title">${esc(userId)}</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="maDrawerClose">关闭</button>
            </div>
            <div class="ma-drawer-body" id="maDrawerBody"><div class="empty">读取中…</div></div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", maDrawerEsc);
    el("maDrawerClose").onclick = maCloseDrawer;
    el("maDrawerMask").onclick = maCloseDrawer;

    try {
        const [profile, events] = await Promise.all([
            api(`/api/agent/profile?user=${encodeURIComponent(userId)}`),
            api("/api/agent/events?limit=200").catch(() => ({ events: [] })),
        ]);
        const body = el("maDrawerBody");
        if (!body) return;
        const mine = (events.events || []).filter((item) => item.user_id === userId).slice(0, 10);
        body.innerHTML = `
            <div class="ma-drawer-section">
                <div class="ma-drawer-label">配置</div>
                <div class="ma-facts">
                    <div class="ma-fact"><span>记忆归属</span><b>${esc(profile.active_label || "—")}</b></div>
                    <div class="ma-fact"><span>配置版本</span><b>v${profile.config_version}</b></div>
                    <div class="ma-fact"><span>最近变更</span><b>${esc(shortTime(profile.updated_at)) || "—"}</b></div>
                </div>
            </div>
            <div class="ma-drawer-section">
                <div class="ma-drawer-label">客户端</div>
                <div class="ma-clients">${(profile.clients || []).map((item) => {
                    const meta = MA_STATE_META[item.state] || MA_STATE_META.unconfigured;
                    return `<div class="ma-client">
                        <div class="ma-client-top">
                            <span class="ma-client-name">${esc(item.name)}</span>
                            <span class="badge ${meta.cls}">${meta.text}</span>
                        </div>
                        <div class="ma-client-meta">${item.reported_at
                            ? esc(shortTime(item.reported_at)) : "从未上报"}${
                            item.client_version ? ` · v${esc(item.client_version)}` : ""}</div>
                        <div class="ma-client-hint">${esc(item.detail || item.hint || "")}</div>
                    </div>`;
                }).join("")}</div>
            </div>
            <div class="ma-drawer-section">
                <div class="ma-drawer-label">最近上报（${mine.length} 条）</div>
                ${mine.length ? `<ul class="ma-events">${mine.map((item) => `
                    <li>
                        <span class="ma-event-at">${esc(shortTime(item.at))}</span>
                        <span class="ma-event-action">${esc(item.action || "")}</span>
                        <span class="ma-event-result ${item.result === "ok" ? "is-ok" : "is-err"}">
                            ${esc(item.result || "")}</span>
                        <span class="ma-event-detail">${esc(item.detail || item.target || "")}</span>
                    </li>`).join("")}</ul>`
                    : '<div class="hint">这个成员还没有上报记录。</div>'}
            </div>`;
    } catch (error) {
        const body = el("maDrawerBody");
        if (body) body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

/* ---------- 事件 ---------- */

function bindMaEvents(profile, overview) {
    document.querySelectorAll(".ma-row").forEach((row) => {
        const open = () => maOpenMember(row.dataset.member);
        row.onclick = open;
        row.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                open();
            }
        };
    });
}

function shortTime(value) {
    if (!value) return "";
    if (typeof value === "number") {
        return new Date(value * 1000).toLocaleString("zh-CN", { hour12: false });
    }
    return fmtTime(String(value));
}
