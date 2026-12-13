/* 记忆代理桌面端 —— 界面逻辑
 *
 * 这一层很薄：只做展示和转发。所有"能力"（读写文件、访问控制台）都在主进程，
 * 通过 preload 暴露的 window.ovAgent 调用。界面本身拿不到 Node，也拿不到钥匙明文。
 *
 * 页面结构（参照 magpie 的设计语言）：
 *   外壳    侧边栏布局 / 顶栏布局可切换，切换时带过渡动画
 *   视图    供应商（默认）/ 我的身份 / 设置，切换时内容淡入上移
 *   绑定    首次使用或换绑后出现，输入网关钥匙 + 厂商钥匙
 */

const $ = (id) => document.getElementById(id);

const CLIENT_STATE = {
    configured: { text: "已接管", cls: "ok" },
    drift: { text: "待更新", cls: "warn" },
    unconfigured: { text: "未接管", cls: "" },
    error: { text: "出错", cls: "err" },
};

const RESTART_TEXT = {
    none: "不需要重启",
    "new-session": "开新会话生效",
    required: "必须重启客户端",
};

/** 各客户端的官方 logo。文件放在 renderer/assets/ 下，随安装包一起走。 */
const LOGOS = {
    "claude-code": "assets/claude.svg",
    codex: "assets/codex.svg",
    dsh: "assets/dsh.svg",
    workbuddy: "assets/workbuddy.png",
    trae: "assets/trae.png",
};
// detail.js 复用这一份，避免两个文件各维护一套 logo 路径
window.OVLogos = LOGOS;

const NAV = [
    { id: "providers", label: "供应商" },
    { id: "skills", label: "技能" },
    { id: "share", label: "案例分享" },
    { id: "usage", label: "统计" },
    { id: "identity", label: "身份" },
    { id: "guide", label: "使用说明" },
    { id: "settings", label: "设置" },
];

const LAYOUT_KEY = "ovagent.layout";
const VIEW_KEY = "ovagent.view";

const state = {
    models: [],          // 网关支持的模型目录
    bundle: null,        // 控制台下发的期望态
    clients: [],         // 各客户端状态
    detailId: "",        // 当前打开的详情；空=列表视图
    config: null,        // 本机配置（地址 / 令牌 / 用户）
    view: "providers",   // 当前视图
    layout: "topbar",    // 侧边栏 / 顶栏
    teamKeys: {},        // 本机代管的团队钥匙（掩码）
};

/** 供应商详情页（实现在 detail.js）。 */
window.OVDetail.init({
    esc: (v) => esc(v),
    detailId: () => state.detailId,
    currentClient: () => state.clients.find((item) => item.id === state.detailId) || null,
    currentMapping: () => ((state.bundle && state.bundle.client_models) || {})[state.detailId] || {},
    models: () => state.models,
    saveAndToggle: (want) => saveAndToggle(want),
    closeDetail: () => closeDetail(),
    // 详情页里的「刷新目录」：刷完把用户刚才勾选的模型恢复上（只恢复刷新后仍存在的）
    refreshModels: async (options) => {
        const keep = (options && options.keepPicked) || [];
        const result = await refreshModels({ quiet: true });
        if (result && result.ok && keep.length && state.detailId) {
            document.querySelectorAll("#modelList .model-row").forEach((row) => {
                const id = row.dataset.model;
                if (keep.includes(id) && !row.classList.contains("on")) row.click();
            });
        }
        return result;
    },
});

/** 记忆归属列表与切换（实现在 identity.js）。 */
if (window.OVUsage) window.OVUsage.init({ esc: (v) => esc(v) });
if (window.OVWizard) window.OVWizard.init({ switchView });

const identityView = window.OVIdentity.make({
    esc: (v) => esc(v),
    getBundle: () => state.bundle,
    getTeamKeys: () => state.teamKeys,
    refresh: () => refresh(),
    setIdentity: async (identity) => {
        const result = await window.ovAgent.setIdentity({ identity });
        // 换个归属就是换把钥匙，可用模型可能变了（团队钥匙通常更少）
        refreshModels({ quiet: true }).catch(() => {});
        return result;
    },
    getClients: () => state.clients,
});

function esc(value) {
    return String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

/* ---------- 外壳：布局与视图 ---------- */

function applyLayout(mode, save = true) {
    state.layout = mode === "sidebar" ? "sidebar" : "topbar";
    $("shell").dataset.layout = state.layout;
    if (save) localStorage.setItem(LAYOUT_KEY, state.layout);
    // 侧边栏需要更宽的窗口，通知主进程调整最小尺寸
    window.ovAgent.setLayoutMode({ sidebar: state.layout === "sidebar" });
    document.querySelectorAll("#layoutSwitch button").forEach((btn) => {
        btn.classList.toggle("on", btn.dataset.layout === state.layout);
    });
}

function toggleLayout() {
    applyLayout(state.layout === "sidebar" ? "topbar" : "sidebar");
}

/* 侧边栏/顶栏导航图标：内联 SVG，CSP 禁止外部资源，图标必须内嵌。
 * 每个 view 一个简洁的线性图标，选中态由 CSS 上色。 */
const NAV_ICON = {
    providers: '<path d="M4 7h16M4 12h16M4 17h10"/><circle cx="17" cy="17" r="2"/>',
    skills: '<path d="M12 3l2.2 5.8L20 11l-5.8 2.2L12 19l-2.2-5.8L4 11l5.8-2.2z"/>',
    share: '<path d="M4 12v7a1 1 0 001 1h14a1 1 0 001-1v-7"/><path d="M12 3v13M8 7l4-4 4 4"/>',
    identity: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/>',
    guide: '<path d="M4 5a2 2 0 012-2h12v18H6a2 2 0 01-2-2z"/><path d="M8 7h8M8 11h8M8 15h5"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
};

function navIcon(id) {
    return `<svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" `
        + `stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">`
        + (NAV_ICON[id] || '<circle cx="12" cy="12" r="4"/>') + `</svg>`;
}

function renderNav() {
    const html = NAV.map((item) =>
        `<button class="nav-item" data-view="${item.id}">${navIcon(item.id)}`
        + `<span class="nav-label">${esc(item.label)}</span></button>`).join("");
    $("navSide").innerHTML = html;
    $("navTop").innerHTML = html;
    document.querySelectorAll("[data-view]").forEach((btn) => {
        btn.addEventListener("click", () => switchView(btn.dataset.view));
    });
    markActiveNav();
}

function markActiveNav() {
    document.querySelectorAll(".nav-item").forEach((btn) => {
        btn.classList.toggle("on", btn.dataset.view === state.view);
    });
}

function viewElement(id) {
    return $("view" + id.charAt(0).toUpperCase() + id.slice(1));
}

function switchView(name, save = true) {
    if (!NAV.some((item) => item.id === name)) return;
    const changed = state.view !== name;
    state.view = name;
    if (save) localStorage.setItem(VIEW_KEY, name);
    $("shell").dataset.view = name;

    for (const item of NAV) {
        const el = viewElement(item.id);
        if (!el) continue;
        if (item.id === name) {
            el.hidden = false;
            if (changed) {
                // 重新触发一次入场动画（先摘掉类，强制回流，再加回来）
                el.classList.remove("view-in");
                void el.offsetWidth;
                el.classList.add("view-in");
            }
        } else {
            el.hidden = true;
        }
    }
    markActiveNav();
    window.scrollTo({ top: 0, behavior: "smooth" });

    // 悬浮球点「查看草稿」→ 切到案例分享页并弹出草稿抽屉
    if (window.ovAgent.onDraft) {
        window.ovAgent.onDraft((payload) => {
            switchView("share");
            setTimeout(() => { if (window.OVShare) window.OVShare.showDraft(payload); }, 120);
        });
    }
    // 技能页首次进入才拉数据：teamai 的列表要读几十个目录，不该在启动时付这个成本
    if (name === "usage" && window.OVUsage) window.OVUsage.render();
    if (name === "skills" && window.OVSkills) window.OVSkills.mount();
    if (name === "guide" && window.OVGuide) window.OVGuide.render();
    if (name === "share" && window.OVShare) window.OVShare.mount();
}

/* ---------- 顶栏 ---------- */

function renderState(s) {
    const connected = Boolean(s && s.connected);
    $("dot").className = "dot" + (connected ? " ok" : "");
    $("connText").textContent = (s && s.text) || "未绑定";
}

/* ---------- 视图切换（绑定 / 主界面） ---------- */

/**
 * 显示登录/绑定页（整屏，盖住主界面）。
 *
 * reason 决定顶部提示：
 *   ""            首次使用
 *   "unbound"     刚点了换绑——身份已被清除，必须重新绑定才能用
 */
function showBind(reason) {
    $("bindView").hidden = false;
    $("shell").hidden = true;                 // 主界面彻底让位，不是"在下面露出来"
    $("bindEndpoint").textContent = (state.config && state.config.consoleUrl) || "—";

    const hint = $("loginReason");
    if (hint) {
        const unbound = reason === "unbound";
        hint.textContent = unbound
            ? "身份已清除：这台电脑上的令牌和两把钥匙都删掉了。重新绑定后才能继续使用。"
            : "用网关钥匙认一下人，控制台会告诉你属于谁、在哪个团队。";
        hint.classList.toggle("warn", unbound);
    }
    const btn = $("bindBtn");
    if (btn) btn.textContent = reason === "unbound" ? "重新绑定身份" : "绑定身份";
}

function showMain() {
    $("bindView").hidden = true;
    $("shell").hidden = false;
}

/* ---------- 绑定 / 换绑 ---------- */

async function doBind() {
    const gatewayKey = $("bindGatewayKey").value.trim();
    const vendorKey = $("bindVendorKey").value.trim();
    const hint = $("bindHint");
    if (!gatewayKey) { hint.textContent = "请填网关钥匙（ovgw_ 开头）"; return; }
    if (!vendorKey) { hint.textContent = "请填厂商钥匙（sk- 开头）"; return; }

    hint.textContent = "";
    $("bindBtn").disabled = true;
    $("bindBtn").textContent = "正在识别身份…";
    try {
        const result = await window.ovAgent.bindAgent({ gatewayKey, vendorKey });
        if (!result.ok) { hint.textContent = result.error || "绑定失败"; return; }
        $("bindGatewayKey").value = "";
        $("bindVendorKey").value = "";
        showMain();
        await refresh();
        switchView("providers", false);
    } catch (error) {
        hint.textContent = `绑定失败：${error.message}`;
    } finally {
        $("bindBtn").disabled = false;
        $("bindBtn").textContent = "绑定";
    }
}

/* ---------- 使用向导：登录页取 key ---------- */

/** 展开/收起「取钥匙」小面板 */
function toggleKeyLookup() {
    const box = $("keyLookupBox");
    if (!box) return;
    box.hidden = !box.hidden;
    if (!box.hidden) {
        const input = $("keyLookupName");
        if (input) input.focus();
    }
}

/** 输入姓名 → 查询网关钥匙 → 一键填入绑定框 */
async function doKeyLookup() {
    const input = $("keyLookupName");
    const resultBox = $("keyLookupResult");
    const button = $("keyLookupBtn");
    const name = String((input && input.value) || "").trim();
    if (!name) { showLookupResult("请输入中文全名或 user_id", null); return; }
    if (button) { button.disabled = true; button.textContent = "查询中…"; }
    try {
        const data = await window.ovAgent.lookupKey({ name });
        showLookupResult(`找到 ${data.name}（${data.user_id}）`, data.key);
    } catch (error) {
        showLookupResult(error.message || "查询失败", null);
    } finally {
        if (button) { button.disabled = false; button.textContent = "查询"; }
    }
}

function showLookupResult(message, key) {
    const box = $("keyLookupResult");
    if (!box) return;
    box.hidden = false;
    if (key) {
        box.innerHTML = `<div class="lk-result-card">
                <div class="lk-result-head">
                    <span class="lk-result-check">✓</span>
                    <span>${esc(message)}</span>
                </div>
                <div class="lk-key-label">你的网关钥匙</div>
                <div class="key-lookup-key">${esc(key)}</div>
                <button class="btn btn-block btn-primary" id="keyLookupFill">
                    一键填入网关钥匙 <span>→</span>
                </button>
            </div>`;
        const fill = $("keyLookupFill");
        if (fill) {
            fill.addEventListener("click", () => {
                const target = $("bindGatewayKey");
                if (target) {
                    target.value = key;
                    target.type = "text";   // 填入后短暂明文，让用户确认
                }
                const hint = $("bindHint");
                if (hint) hint.textContent = "网关钥匙已填入，请填厂商钥匙后点「绑定身份」";
                const vendor = $("bindVendorKey");
                if (vendor) vendor.focus();
            });
        }
    } else {
        box.innerHTML = `<div class="key-lookup-msg is-error">${esc(message)}</div>`;
    }
}

/**
 * App 内自绘的确认弹窗（不用浏览器原生 confirm：样式割裂、也无法说明后果）。
 *
 * 返回 Promise<boolean>：点确认 true，取消/Esc/点遮罩 false。
 */
function askConfirm(options) {
    const opts = options || {};
    return new Promise((resolve) => {
        const mask = $("confirmModal");
        $("confirmTitle").textContent = opts.title || "确认";
        $("confirmBody").innerHTML = opts.body || "";
        $("confirmOk").textContent = opts.okText || "确认";
        $("confirmOk").className = "btn " + (opts.danger === false ? "btn-primary" : "btn-danger");
        $("confirmCancel").textContent = opts.cancelText || "取消";
        mask.hidden = false;

        let done = false;
        const finish = (value) => {
            if (done) return;
            done = true;
            mask.hidden = true;
            $("confirmOk").removeEventListener("click", onOk);
            $("confirmCancel").removeEventListener("click", onCancel);
            mask.removeEventListener("click", onMask);
            document.removeEventListener("keydown", onKey, true);
            resolve(value);
        };
        const onOk = () => finish(true);
        const onCancel = () => finish(false);
        const onMask = (event) => { if (event.target === mask) finish(false); };
        const onKey = (event) => {
            if (event.key === "Escape") { event.preventDefault(); finish(false); }
            if (event.key === "Enter") { event.preventDefault(); finish(true); }
        };
        $("confirmOk").addEventListener("click", onOk);
        $("confirmCancel").addEventListener("click", onCancel);
        mask.addEventListener("click", onMask);
        document.addEventListener("keydown", onKey, true);
        $("confirmCancel").focus();
    });
}

async function doUnbind() {
    const ok = await askConfirm({
        title: "确认换绑身份？",
        body: `换绑会清空这台电脑上的登录信息：<br>`
            + `· 控制台下发令牌<br>`
            + `· 个人网关钥匙 <b>ovgw_</b><br>`
            + `· 厂商钥匙 <b>sk-</b><br><br>`
            + `清空后会回到登录页，需要重新输入两把钥匙才能继续使用。`,
        okText: "确认换绑",
        danger: true,
    });
    if (!ok) return;
    await window.ovAgent.unbindAgent();
    state.bundle = null;
    state.clients = [];
    state.detailId = "";
    closeDetail();
    // 回到整屏登录页，并明确告诉用户"身份已被清除"
    showBind("unbound");
    $("bindHint").textContent = "";
    renderState({ connected: false, text: "未绑定" });
}

/* ---------- 身份 ---------- */

function keySourceText(source) {
    if (source === "console") return "控制台可下发";
    if (source === "local") return "在你本机";
    return "缺失";
}

function teamChips(bundle, useActive) {
    const teams = (bundle.identity_options || []).filter((item) => item.team_id);
    if (!teams.length) return '<span class="chip-empty">（还没加入团队）</span>';
    const active = useActive ? (bundle.identity || "") : "";
    return teams.map((item) =>
        `<span class="chip${item.identity === active ? " on" : ""}">${esc(item.label)}</span>`).join("");
}

function renderIdentity(bundle) {
    const userId = (bundle && bundle.user_id) || "";
    const hasUser = Boolean(userId);
    const initial = hasUser ? userId.slice(0, 1).toUpperCase() : "·";
    const label = (bundle && (bundle.active_label || bundle.identity_label)) || "个人";
    const teams = ((bundle && bundle.identity_options) || []).filter((item) => item.team_id);

    // 供应商页的简卡
    $("identityAvatar").textContent = initial;
    $("identityName").textContent = hasUser ? userId : "未识别到身份";
    $("identitySub").textContent = hasUser
        ? `记忆归属：${label} · ${teams.length} 个团队`
        : "点「换绑身份」重新输入钥匙";
    $("identityMeta").innerHTML = hasUser ? `
        <div class="kv"><span>网关地址</span><b class="mono">${esc(bundle.gateway_url || "—")}</b></div>
        <div class="kv kv-wide"><span>所属团队</span><b>${teamChips(bundle, true)}</b></div>` : "";

    // 身份页的完整资料
    $("profileAvatar").textContent = initial;
    $("profileName").textContent = hasUser ? userId : "未识别到身份";
    $("profileSub").textContent = hasUser ? `记忆归属：${label}` : "请先绑定身份";
    $("profileBody").innerHTML = hasUser ? `
        <div class="kv"><span>网关地址</span><b class="mono">${esc(bundle.gateway_url || "—")}</b></div>
        <div class="kv"><span>身份钥匙</span><b>${esc(keySourceText(bundle.identity_key_source))}</b></div>
        <div class="kv kv-wide"><span>所属团队</span><b>${teamChips(bundle, true)}</b></div>` : "";

    identityView.renderOptions();
}

/* ---------- 供应商列表 ---------- */

/**
 * 列表行里那行小字。
 *
 * MCP 客户端（WorkBuddy）不选模型——它的模型跟着客户端自己走，
 * 我们只管把 OpenViking 的 MCP 装上，所以文案必须和别的客户端不一样。
 */
function subText(item) {
    if (item.kind === "mcp") {
        return item.enabled ? "MCP 已接入 OpenViking" : "MCP 记忆接入";
    }
    const count = selectedModelCount(item.id);
    return count ? `已选 ${count} 个模型` : "还没选模型";
}

/**
 * 「已选 N 个模型」里的 N。
 *
 * 必须按**去重后的模型 id** 数，不能按槽位数：
 * DSH 的 mapping 同时有 `default: X` 和 `models: ["X"]`，槽位法会数成 2，
 * 于是 DSH 里明明只有 1 个模型，App 列表上却显示"已选 2 个模型"（实测反馈）。
 */
function selectedModelCount(clientId) {
    const mapping = (state.bundle && state.bundle.client_models || {})[clientId] || {};
    const seen = new Set();
    for (const [slot, value] of Object.entries(mapping)) {
        if (slot === "_missing") continue;
        for (const entry of (Array.isArray(value) ? value : [value])) {
            const id = String(entry || "").trim();
            if (id) seen.add(id);
        }
    }
    return seen.size;
}

function providerRowHtml(item, index) {
    const meta = CLIENT_STATE[item.state] || CLIENT_STATE.unconfigured;
    const models = subText(item);
    const logo = LOGOS[item.id] ? `<img src="${LOGOS[item.id]}" alt="">` : "";
    const keep = item.rollbackPolicy === "keep";
    const toggleTitle = item.enabled
        ? (keep ? "正在代理：点一下停止（不改配置文件）" : "正在代理：点一下停止并还原")
        : "未接管：点一下开始代理";
    return `<div class="provider-row" data-row="${esc(item.id)}">
        <span class="provider-logo">${logo}</span>
        <button class="provider-main" data-open="${esc(item.id)}">
            <span class="provider-line">
                <span class="provider-name">${esc(item.name)}</span>
                <span class="badge ${item.enabled ? "ok" : meta.cls}">${item.enabled ? "代理中" : meta.text}</span>
            </span>
            <span class="provider-sub">${esc(models)} · ${esc(RESTART_TEXT[item.restart] || "")}</span>
        </button>
        <button class="switch${item.enabled ? " on" : ""}" data-toggle="${esc(item.id)}"
                role="switch" aria-checked="${item.enabled ? "true" : "false"}"
                title="${esc(toggleTitle)}">
            <span class="switch-knob"></span>
        </button>
        <button class="provider-arrow" data-open="${esc(item.id)}" aria-label="查看详情">›</button>
    </div>`;
}

/** 只更新已有行里的文字与开关状态，不重建 DOM——避免开关时整块闪一下。 */
function updateProviderRows(clients) {
    const body = $("providerBody");
    const byId = {};
    for (const item of clients) byId[item.id] = item;
    for (const row of body.querySelectorAll(".provider-row")) {
        const item = byId[row.dataset.row];
        if (!item) return false;
        const meta = CLIENT_STATE[item.state] || CLIENT_STATE.unconfigured;
        const models = subText(item);

        const badge = row.querySelector(".badge");
        const badgeText = item.enabled ? "代理中" : meta.text;
        const badgeCls = "badge " + (item.enabled ? "ok" : meta.cls);
        if (badge.textContent !== badgeText) badge.textContent = badgeText;
        if (badge.className !== badgeCls.trim()) badge.className = badgeCls.trim();

        const sub = row.querySelector(".provider-sub");
        const subLine = `${models} · ${RESTART_TEXT[item.restart] || ""}`;
        if (sub.textContent !== subLine) sub.textContent = subLine;

        const toggle = row.querySelector(".switch");
        const keep = item.rollbackPolicy === "keep";
        const toggleTitle = item.enabled
            ? (keep ? "正在代理：点一下停止（不改配置文件）" : "正在代理：点一下停止并还原")
            : "未接管：点一下开始代理";
        // 操作进行中（busy）不要被状态回写打断
        if (!toggle.classList.contains("busy")) {
            toggle.classList.toggle("on", Boolean(item.enabled));
            toggle.setAttribute("aria-checked", item.enabled ? "true" : "false");
        }
        if (toggle.title !== toggleTitle) toggle.title = toggleTitle;
    }
    return true;
}

function renderProviders(clients) {
    const body = $("providerBody");
    if (!Array.isArray(clients) || !clients.length) {
        // 轮询过程中状态可能短暂为空，此时保留上一份列表，避免整块闪一下
        if (body.querySelector(".provider-row")) return;
        body.dataset.ids = "";
        body.innerHTML = '<p class="note">连上控制台后，这里列出每个 AI 客户端（供应商）的接入状态。</p>';
        return;
    }
    const ids = clients.map((item) => item.id).join(",");
    // 同样的几行：原地更新，不重排、不重放动画
    if (body.dataset.ids === ids && updateProviderRows(clients)) return;

    body.dataset.ids = ids;
    body.innerHTML = clients.map(providerRowHtml).join("");

    // 入场动画只在结构变化时播一次，播完就摘掉，避免后续刷新反复闪
    body.classList.add("animating");
    window.setTimeout(() => body.classList.remove("animating"), 600);

    document.querySelectorAll("[data-open]").forEach((btn) => {
        btn.addEventListener("click", () => openDetail(btn.dataset.open));
    });
    document.querySelectorAll("[data-toggle]").forEach((btn) => {
        btn.addEventListener("click", (event) => {
            event.stopPropagation();
            toggleClient(btn);
        });
    });
}

/** 切换接管开关：开=写入配置，关=还原（DSH 不回滚，只停管控）。 */
async function toggleClient(btn) {
    const clientId = btn.dataset.toggle;
    const wanted = !btn.classList.contains("on");
    const info = state.clients.find((item) => item.id === clientId) || {};
    const name = info.name || clientId;
    const keepsConfig = info.rollbackPolicy === "keep";
    const withdraws = info.rollbackPolicy === "withdraw";
    if (!wanted) {
        const question = keepsConfig
            ? `停止代理 ${name}？\n\n不会改动它的配置文件。以后想不用，在 ${name} 里切换到别的供应商即可。`
            : (withdraws
                ? `停止代理 ${name}？\n\n会把它里面我们加的那个供应商和钥匙删掉，其它内容（含你装的插件）原样不动。`
                : `停止代理 ${name}？\n\n会把它还原成接管前的样子。`);
        if (!confirm(question)) return;
    }

    btn.disabled = true;
    btn.classList.toggle("busy", true);
    try {
        const result = await window.ovAgent.setClientEnabled({ client: clientId, enabled: wanted });
        if (!result.ok) {
            alert(`${wanted ? "开启" : "关闭"}失败：` + result.error);
            return;
        }
        if (!wanted && result.action === "withdrawn" && withdraws) {
            alert(`已停止代理 ${name}。\n\n我们加的那个供应商和钥匙已删除，其它内容（含你装的插件）没有被改动。`);
        }
        if (!wanted && result.action === "kept" && keepsConfig) {
            alert(`已停止代理 ${name}。\n\n配置文件没有改动，里面我们加的那个供应商还在，` +
                  `想彻底不用就在 ${name} 里切回原来的供应商。`);
        }
        await refresh();
    } finally {
        btn.disabled = false;
        btn.classList.toggle("busy", false);
        // busy 期间跳过了开关状态回写，这里补一次，保证视觉与真实状态一致
        renderProviders(state.clients);
    }
}

/* ---------- 供应商详情 ---------- */

function currentClient() {
    return state.clients.find((item) => item.id === state.detailId) || null;
}

function currentMapping() {
    const all = (state.bundle && state.bundle.client_models) || {};
    return all[state.detailId] || {};
}

function openDetail(clientId) {
    state.detailId = clientId;
    $("providerCard").hidden = true;
    $("identityCard").hidden = true;
    $("detailCard").hidden = false;
    renderDetail();
    window.scrollTo({ top: 0, behavior: "smooth" });
}

function closeDetail() {
    state.detailId = "";
    $("detailCard").hidden = true;
    $("detailBody").innerHTML = "";
    $("providerCard").hidden = false;
    $("identityCard").hidden = false;
    renderProviders(state.clients);
}

/** 供应商详情页（渲染实现在 detail.js）。 */
function renderDetail() {
    window.OVDetail.render();
}

/** 从表单读出选择（实现在 detail.js）。 */
function readSelection() {
    return window.OVDetail.readSelection();
}

/**
 * 详情页的主操作。
 *
 *   wantEnabled = true  → 保存模型选择，并开启接管（写入配置）
 *   wantEnabled = false → 保存模型选择，并保持/回到未接管
 */
async function saveAndToggle(wantEnabled) {
    if (!state.detailId) return;      // 详情已关闭时按钮可能还留在 DOM 里，直接忽略
    const hint = $("detailHint");
    const buttons = [$("saveAndOnBtn"), $("saveOnlyBtn"), $("cancelBtn")];
    buttons.forEach((btn) => { btn.disabled = true; });
    hint.textContent = "保存中…";
    try {
        // MCP 客户端没有模型可选，跳过保存模型那一步
        const client = currentClient();
        if (!client || client.kind !== "mcp") {
            const saved = await window.ovAgent.saveModels({ client: state.detailId, models: readSelection() });
            if (!saved.ok) { hint.textContent = `保存失败：${saved.error}`; return; }
        }

        hint.textContent = wantEnabled ? "正在写入配置…" : "正在还原…";
        const result = await window.ovAgent.setClientEnabled({
            client: state.detailId, enabled: wantEnabled,
        });
        if (!result.ok) { hint.textContent = `操作失败：${result.error}`; return; }

        if (wantEnabled) {
            // 成功后回到供应商列表（"首页"）。详情页关掉后 hint 看不到，
            // 所以把关键提示用 alert 说出来；没有提示就直接静默返回。
            const msg = result.changed === false
                ? "已开启。配置本来就一致，没有改动。"
                : (client.kind === "mcp"
                    ? "已开启，MCP 配置已写入。请到 WorkBuddy 的 MCP 设置里点一下信任。"
                    : "已开启，配置已写入。");
            if (client.kind === "mcp") {
                alert(msg);
            } else if (client && client.restart === "required") {
                alert(msg + "\n\n这个客户端必须重启才会读到新配置。");
            }
            await refresh();
            closeDetail();          // 关详情 → 回到供应商列表
            return;                 // 不要再 renderDetail()，否则又回到详情了
        } else if (result.action === "withdrawn") {
            hint.textContent = "已保存。我们加的供应商和钥匙已删除，其它内容没有被改动。";
        } else if (result.action === "kept") {
            hint.textContent = "已保存。配置文件没有改动；以后想不用，在客户端里切换供应商即可。";
        } else if (result.action === "nothing") {
            hint.textContent = "已保存。当前没有接管，无需还原。";
        } else {
            hint.textContent = "已保存，并已还原成接管前的配置。";
        }
        await refresh();
        renderDetail();
    } catch (error) {
        hint.textContent = `操作失败：${error.message}`;
    } finally {
        buttons.forEach((btn) => { btn.disabled = false; });
    }
}

/* ---------- 重新应用全部客户端 ----------
 *
 * App 自身更新（写配置的逻辑变了）之后，同事机器上的客户端配置不会自动跟着改：
 * 唯一的自动入口是"切换记忆归属"，而只有个人身份时切到个人会被直接 return。
 * 所以给一个显式按钮，把已开启的客户端按当前期望态重写一遍。
 */
async function reapplyClients() {
    const btn = $("reapplyClientsBtn");
    const hint = $("reapplyHint");
    btn.disabled = true;
    const original = btn.textContent;
    btn.textContent = "应用中…";
    try {
        const result = await window.ovAgent.reapplyClients();
        const ok = (result.results || []).filter((item) => item.ok).length;
        const bad = (result.results || []).filter((item) => !item.ok);
        if (result.ok === false) {
            hint.textContent = "无法重写：" + (result.error || "未知原因");
        } else if (!result.results || !result.results.length) {
            hint.textContent = "还没有开启任何客户端，先去「供应商」页开启。";
        } else if (bad.length) {
            hint.textContent = `已更新 ${ok} 个，${bad.length} 个失败：` + bad.map((item) => `${item.id}（${item.error}）`).join("；");
        } else {
            hint.textContent = `已按当前期望态重写 ${ok} 个客户端。改完开新会话即可生效。`;
        }
        if (typeof refresh === "function") await refresh();
    } catch (error) {
        hint.textContent = "重写失败：" + (error && error.message ? error.message : error);
    } finally {
        btn.disabled = false;
        btn.textContent = original;
    }
}

/* ---------- 模型目录 ---------- */

/**
 * 拉一次网关模型目录。
 *
 * 每次打开 App 都会调用（不再只在"目录为空"时拉）：
 *   - 网关模型会随上游配置变化，昨天能用的模型今天可能没了；
 *   - 切到团队归属后可用模型更少（团队钥匙只授权部分上游），必须重拉。
 * 首次启动时 bundle 可能还没就绪，所以失败会重试两次再放弃，避免"进详情页发现没模型可选"。
 */
async function refreshModels(options) {
    const quiet = Boolean(options && options.quiet);
    for (let attempt = 1; attempt <= 3; attempt += 1) {
        let result;
        try {
            result = await window.ovAgent.probeModels();
        } catch (error) {
            result = { ok: false, error: error && error.message ? error.message : String(error) };
        }
        if (result && result.ok) {
            state.models = result.models || [];
            if (state.detailId) renderDetail();
            else renderProviders(state.clients);
            return result;
        }
        if (attempt < 3) await new Promise((resolve) => setTimeout(resolve, 2000));
    }
    if (!quiet) alert("拿不到模型目录，点「刷新模型目录」重试。");
    return { ok: false };
}

async function probe() {
    const btn = $("probeBtn");
    btn.disabled = true;
    btn.textContent = "刷新中…";
    try {
        const result = await refreshModels({ quiet: true });
        if (!result.ok) {
            state.models = [];
            alert("拿不到模型目录：" + (result.error || "网关无响应"));
        }
    } finally {
        btn.disabled = false;
        btn.textContent = "刷新模型目录";
    }
}

/* ---------- 设置 ---------- */

/** 团队钥匙的本地代管情况：{team_id: 掩码}，用于归属列表上标注。 */
async function refreshTeamKeys() {
    try {
        const result = await window.ovAgent.getTeamKeys();
        const map = {};
        for (const item of result.teams || []) map[item.team_id] = item.masked || "";
        state.teamKeys = map;
        if (state.view === "identity") identityView.renderOptions();
    } catch (error) { /* 拉不到不影响主流程 */ }
}

/* ---------- 刷新 ---------- */

async function refresh() {
    const config = await window.ovAgent.getConfig();
    state.config = config;
    $("bindEndpoint").textContent = config.consoleUrl || "—";
    const s = await window.ovAgent.checkNow();
    renderState(s);
    state.bundle = (s && s.bundle) || null;
    state.clients = (s && s.clients) || [];
    renderIdentity(state.bundle);
    if (window.OVSettings) window.OVSettings.renderSettings(state);
    refreshTeamKeys();
    if (state.detailId) renderDetail();
    else renderProviders(state.clients);
    return s;
}

/* ---------- 启动 ---------- */

window.addEventListener("DOMContentLoaded", async () => {
    // 启动过渡：先渲染精密仪器环，数据就绪后淡出
    const boot = $("bootMask"), shell = $("shell");
    if (window.OVLoader && $("bootLoader")) {
        $("bootLoader").innerHTML = window.OVLoader.html("正在准备记忆空间", "cool");
    }
    if (shell) shell.classList.add("booting");
    const finishBoot = () => {
        if (!boot) return;
        boot.classList.add("leaving");
        if (shell) shell.classList.remove("booting");
        setTimeout(() => { boot.hidden = true; }, 500);
    };
    const info = await window.ovAgent.getInfo();
    state.appInfo = info;
    $("appVersion").textContent = "v" + info.version;

    // 布局与视图：记住上次的选择
    state.layout = localStorage.getItem(LAYOUT_KEY) === "sidebar" ? "sidebar" : "topbar";
    state.view = localStorage.getItem(VIEW_KEY) || "providers";
    applyLayout(state.layout, false);
    renderNav();

    $("toggleLayout").addEventListener("click", toggleLayout);
    $("toggleLayoutTop").addEventListener("click", toggleLayout);
    $("toggleLayoutSide").addEventListener("click", toggleLayout);
    document.querySelectorAll("#layoutSwitch button").forEach((btn) => {
        btn.addEventListener("click", () => applyLayout(btn.dataset.layout));
    });
    document.querySelectorAll("#floatSwitch button").forEach((btn) => {
        btn.addEventListener("click", () => {
            if (window.OVSettings) window.OVSettings.setFloatVisible(btn.dataset.float === "on", state);
        });
    });
    $("bindBtn").addEventListener("click", doBind);
$("openKeyLookup").addEventListener("click", toggleKeyLookup);
$("keyLookupBtn").addEventListener("click", doKeyLookup);
$("keyLookupName").addEventListener("keydown", (event) => {
    if (event.key === "Enter") doKeyLookup();
});
document.querySelectorAll(".lk-example-btn").forEach((node) => {
    node.addEventListener("click", () => {
        $("keyLookupName").value = node.dataset.name || "";
        $("keyLookupName").focus();
    });
});
    $("unbindBtn").addEventListener("click", doUnbind);
function startWizard() { if (window.OVWizard) window.OVWizard.start(); }
$("openWizard").addEventListener("click", startWizard);
$("openWizardSide").addEventListener("click", startWizard);
    $("probeBtn").addEventListener("click", probe);
    $("reapplyClientsBtn").addEventListener("click", reapplyClients);
    $("backBtn").addEventListener("click", closeDetail);
    $("viewIdentityBtn").addEventListener("click", () => switchView("identity"));
    $("bindVendorKey").addEventListener("keydown", (event) => {
        if (event.key === "Enter") doBind();
    });
    $("bindGatewayKey").addEventListener("keydown", (event) => {
        if (event.key === "Enter") $("bindVendorKey").focus();
    });

    window.ovAgent.onState((s) => {
        renderState(s);
        state.bundle = (s && s.bundle) || null;
        state.clients = (s && s.clients) || [];
        if ($("shell").hidden) return;
        renderIdentity(state.bundle);
        if (state.detailId) renderDetail();
        else renderProviders(state.clients);
    });

    const config = await window.ovAgent.getConfig();
    state.config = config;
    $("bindEndpoint").textContent = config.consoleUrl || "—";

    // 没绑过身份就先绑定；绑过就直接进主界面
    if (!config.applyToken || !config.userId) {
        showBind("");
        finishBoot();
        $("bindGatewayKey").focus();
        return;
    }

    showMain();
    switchView(state.view, false);
    await refresh();
    finishBoot();

    // 每次打开都刷新一次模型目录（不阻塞主流程，失败会重试）
    await refreshModels({ quiet: true });
});
