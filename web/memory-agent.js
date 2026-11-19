/* 记忆代理页
 *
 * 站的位置：控制台只负责「期望态」——这个人现在用哪把身份钥匙、记忆归属哪边、
 * 配置版本是多少、哪些客户端已经生效。真正去改文件的，是成员机器上的小工具。
 *
 * 两条硬约束（改代码前先看）：
 * 1. 厂商钥匙（sk-…）永远不上传到控制台，页面上只解释、不收集；
 * 2. 控制台不碰成员机器的文件，所以「下发」靠一条带令牌的命令，不靠浏览器。
 */

const AGENT_STATE_META = {
    configured: { text: "已配置", cls: "ok" },
    unconfigured: { text: "未配置", cls: "" },
    stale: { text: "待更新", cls: "warn" },
    drift: { text: "配置被改过", cls: "warn" },
    error: { text: "出错", cls: "err" },
};

const AGENT_OVERVIEW_META = {
    ok: { text: "正常", cls: "ok" },
    attention: { text: "需关注", cls: "warn" },
    pending: { text: "待生效", cls: "" },
    "not-configured": { text: "未接入", cls: "" },
};

const AGENT_RESTART_TEXT = {
    none: "不需要重启",
    "new-session": "开新会话生效",
    required: "必须重启客户端",
};

async function renderMemoryAgentPage() {
    const user = (identity && identity.user_id) || "";
    if (!user) {
        renderPage("memory-agent", `<div class="notice err">请先在右上角「切换身份」里选择你要查看的成员。</div>`);
        return;
    }
    renderPage("memory-agent", `<div class="notice">正在读取接入状态…</div>`);
    try {
        const profile = await api(`/api/agent/profile?user=${encodeURIComponent(user)}`);
        const overview = isAdmin() ? await api("/api/agent/members").catch(() => null) : null;
        renderPage("memory-agent", agentPageHtml(profile, overview));
        bindAgentEvents(profile);
    } catch (error) {
        renderPage("memory-agent", `<div class="notice err">读取失败：${esc(error.message)}</div>`);
    }
}

/* ---------- 渲染 ---------- */

function agentPageHtml(profile, overview) {
    return `<div class="ma-hero panel">
        <div class="ma-hero-text">
            <div class="ma-hero-title">让你的 AI 客户端都记得你说过的话</div>
            <div class="ma-hero-sub">
                配一次，Claude Code、DSH、Codex 就会经过 OpenViking 网关：
                对话被记住，换客户端也认得出你。网关地址 <code>${esc(profile.gateway_url)}</code>
            </div>
        </div>
        <div class="ma-hero-side">
            <div class="ma-kv"><span>配置版本</span><b>v${profile.config_version}</b></div>
            <div class="ma-kv"><span>上次变更</span><b>${esc(shortTime(profile.updated_at)) || "—"}</b></div>
        </div>
    </div>
    ${agentIdentityHtml(profile)}
    ${agentKeysHtml(profile)}
    ${agentCommandHtml(profile)}
    ${agentClientsHtml(profile)}
    ${overview ? agentOverviewHtml(overview) : ""}`;
}

function agentIdentityHtml(profile) {
    const rows = (profile.identity_options || []).map((item) => {
        const checked = item.identity === profile.active_identity;
        return `<label class="ma-choice${checked ? " is-active" : ""}">
            <input type="radio" name="maIdentity" value="${esc(item.identity)}" ${checked ? "checked" : ""}>
            <span class="ma-choice-main">
                <span class="ma-choice-label">${esc(item.label)}</span>
                <span class="ma-choice-detail">${esc(item.detail)}</span>
            </span>
            ${item.key_available
                ? '<span class="badge ok">控制台可下发钥匙</span>'
                : '<span class="badge">钥匙在你本机</span>'}
        </label>`;
    }).join("");
    return `<div class="panel ma-block">
        <div class="panel-head">
            <span class="panel-title">① 记忆归属</span>
            <span class="hint">决定你的对话记进谁的空间</span>
        </div>
        <div class="panel-note">
            这不是控制台的登录身份。切换后，之后新产生的对话会写进新的空间；切换那一刻正在进行的会话可能横跨两边。
        </div>
        <div class="ma-choices">${rows}</div>
        <div class="ma-actions">
            <button class="btn btn-sm btn-primary" id="maSaveIdentity">切换记忆归属</button>
            <span class="hint" id="maIdentityHint"></span>
        </div>
    </div>`;
}

function agentKeysHtml(profile) {
    const sourceText = {
        console: "控制台保管，可自动下发",
        local: "只在你本机，控制台不持有",
        unavailable: "团队钥匙缺失，请让管理员重建",
    }[profile.identity_key_source] || "未知";
    const sourceCls = profile.identity_key_source === "console" ? "ok"
        : (profile.identity_key_source === "unavailable" ? "err" : "");
    return `<div class="panel ma-block">
        <div class="panel-head">
            <span class="panel-title">② 两把钥匙</span>
            <span class="hint">一把证明你是谁，一把决定花谁的钱</span>
        </div>
        <div class="ma-keys">
            <div class="ma-key-row">
                <div class="ma-key-name">身份钥匙 <code>ovgw_…</code></div>
                <div class="ma-key-desc">证明"我是谁"，决定记忆进谁的空间。团队身份时由控制台保管；个人身份时只在你本机。</div>
                <div class="ma-key-state"><span class="badge ${sourceCls}">${esc(sourceText)}</span></div>
            </div>
            <div class="ma-key-row">
                <div class="ma-key-name">厂商钥匙 <code>sk-…</code></div>
                <div class="ma-key-desc">真正调用模型、真正花钱的那把。它决定 token 消耗记在谁头上，所以每个人必须是自己的。</div>
                <div class="ma-key-state"><span class="badge ok">不上传控制台</span></div>
            </div>
        </div>
        <div class="notice">${esc(profile.vendor_key_note)}。小工具第一次运行时会提示你粘贴一次，之后它自己保管。</div>
    </div>`;
}

function agentCommandHtml(profile) {
    const command = profile.has_apply_token ? "" : "# 先点下面的按钮生成一条只属于你的命令";
    return `<div class="panel ma-block">
        <div class="panel-head">
            <span class="panel-title">③ 一键配置</span>
            <span class="hint">在你自己的电脑上运行一次</span>
        </div>
        <div class="panel-note">
            命令里带着只属于你的下发令牌，不要发给别人。重新生成会让旧命令立即失效。
        </div>
        <div class="ma-cmd-row">
            <input class="ma-cmd" id="maCommand" readonly value="${command}" placeholder="点右侧按钮生成">
            <button class="btn btn-sm btn-primary" id="maMakeToken">${profile.has_apply_token ? "重新生成" : "生成命令"}</button>
            <button class="btn btn-sm" id="maCopyCmd" disabled>复制</button>
        </div>
        <div class="hint" id="maTokenHint"></div>
    </div>`;
}

function agentClientsHtml(profile) {
    const rows = (profile.clients || []).map((item) => {
        const meta = AGENT_STATE_META[item.state] || AGENT_STATE_META.unconfigured;
        const when = item.reported_at ? shortTime(item.reported_at) : "从未上报";
        return `<div class="ma-client-row">
            <div class="ma-client-name">${esc(item.name)}</div>
            <div class="ma-client-state"><span class="badge ${meta.cls}">${meta.text}</span></div>
            <div class="ma-client-when">${esc(when)}${item.client_version ? ` · v${esc(item.client_version)}` : ""}</div>
            <div class="ma-client-hint">${esc(item.detail || item.hint)}</div>
            <div class="ma-client-restart">${esc(AGENT_RESTART_TEXT[item.restart] || "")}</div>
        </div>`;
    }).join("");
    return `<div class="panel ma-block">
        <div class="panel-head">
            <span class="panel-title">④ 我的客户端</span>
            <span class="hint">状态由小工具回报</span>
        </div>
        <div class="ma-clients">${rows}</div>
    </div>`;
}

function agentOverviewHtml(overview) {
    const rows = (overview.members || []).map((item) => {
        const meta = AGENT_OVERVIEW_META[item.state] || AGENT_OVERVIEW_META.pending;
        const clients = (item.clients_configured || []).length
            ? item.clients_configured.map((id) => esc(agentClientName(overview, id))).join("、")
            : "无";
        return `<tr>
            <td>${esc(item.user_id)}</td>
            <td>${esc(item.active_identity || "—")}</td>
            <td>${clients}</td>
            <td>${esc(shortTime(item.last_report_at) || "—")}</td>
            <td><span class="badge ${meta.cls}">${meta.text}</span></td>
        </tr>`;
    }).join("");
    return `<div class="panel ma-block">
        <div class="panel-head">
            <span class="panel-title">团队接入总览</span>
            <span class="hint">仅管理员可见</span>
        </div>
        <table class="ma-table">
            <thead><tr><th>成员</th><th>记忆归属</th><th>已配置客户端</th><th>最近上报</th><th>状态</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="5" class="hint">还没有成员接入</td></tr>'}</tbody>
        </table>
    </div>`;
}

function agentClientName(overview, id) {
    const hit = (overview.clients || []).find((item) => item.id === id);
    return hit ? hit.name : id;
}

/* ---------- 交互 ---------- */

function bindAgentEvents(profile) {
    const saveBtn = el("maSaveIdentity");
    if (saveBtn) {
        saveBtn.onclick = async () => {
            const picked = document.querySelector('input[name="maIdentity"]:checked');
            if (!picked) return;
            saveBtn.disabled = true;
            try {
                await api("/api/agent/identity", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ user: profile.user_id, identity: picked.value }),
                });
                setStatus("记忆归属已切换，小工具下一轮会跟着改", "ok");
                await renderMemoryAgentPage();
            } catch (error) {
                setStatus(`切换失败：${error.message}`, "err");
                saveBtn.disabled = false;
            }
        };
    }

    const tokenBtn = el("maMakeToken");
    if (tokenBtn) {
        tokenBtn.onclick = async () => {
            tokenBtn.disabled = true;
            try {
                const data = await api("/api/agent/token", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ user: profile.user_id }),
                });
                const input = el("maCommand");
                input.value = agentCommandText(data.token);
                el("maCopyCmd").disabled = false;
                el("maTokenHint").textContent = "命令已生成。旧命令（如果还有）已失效。";
            } catch (error) {
                setStatus(`生成失败：${error.message}`, "err");
            } finally {
                tokenBtn.disabled = false;
            }
        };
    }

    const copyBtn = el("maCopyCmd");
    if (copyBtn) {
        copyBtn.onclick = async () => {
            const value = el("maCommand").value;
            if (!value) return;
            try {
                await navigator.clipboard.writeText(value);
                el("maTokenHint").textContent = "已复制。在你自己的电脑上粘贴运行即可。";
            } catch (error) {
                el("maTokenHint").textContent = "复制失败，请手动选中复制。";
            }
        };
    }
}

function agentCommandText(token) {
    return `npx @openviking/memory-agent apply --token ${token}`;
}

function shortTime(value) {
    if (!value) return "";
    const text = String(value);
    return text.length >= 16 ? text.slice(0, 16).replace("T", " ") : text;
}

PAGES["memory-agent"] = renderMemoryAgentPage;
