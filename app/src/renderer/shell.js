/* 记忆代理桌面端 —— 界面逻辑
 *
 * 这一层很薄：只做展示和转发。所有"能力"（读写文件、访问控制台）都在主进程，
 * 通过 preload 暴露的 window.ovAgent 调用。界面本身拿不到 Node，也拿不到钥匙明文。
 */

const $ = (id) => document.getElementById(id);

const CLIENT_STATE = {
    configured: { text: "已接管", cls: "ok" },
    drift: { text: "待更新", cls: "warn" },
    unconfigured: { text: "未接管", cls: "" },
    error: { text: "出错", cls: "err" },
};

function esc(value) {
    return String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

/* ---------- 渲染 ---------- */

function renderState(state) {
    const connected = Boolean(state && state.connected);
    $("dot").className = "dot" + (connected ? " ok" : "");
    $("connText").textContent = (state && state.text) || "未配置";
}

function renderSummary(config, state) {
    if (!config.consoleUrl || !config.applyToken) {
        $("summaryText").textContent = "还没有配置。点右上角「修改」填入控制台地址和令牌。";
        return;
    }
    const masked = config.applyToken.length > 12
        ? config.applyToken.slice(0, 8) + "…" + config.applyToken.slice(-4)
        : "…";
    const lines = [
        `控制台：${config.consoleUrl}`,
        `令牌：${masked}`,
        `状态：${(state && state.text) || "检查中"}`,
    ];
    if (state && state.detail) lines.push(`原因：${state.detail}`);
    $("summaryText").textContent = lines.join("\n");
}

function renderBundle(bundle) {
    if (!bundle || !bundle.user_id) {
        $("bundleBody").innerHTML = '<p class="note">连上控制台后这里会显示：网关地址、记忆归属、可用模型。</p>';
        return;
    }
    const identity = bundle.identity_label || bundle.identity || "—";
    const keySource = bundle.identity_key_source === "console"
        ? "控制台可下发"
        : (bundle.identity_key_source === "local" ? "在你本机" : "缺失");
    const models = Array.isArray(bundle.models) ? bundle.models : [];
    const modelText = models.length
        ? models.slice(0, 6).map(esc).join("、") + (models.length > 6 ? ` 等 ${models.length} 个` : "")
        : "（控制台暂未取到）";

    $("bundleBody").innerHTML = `
        <div class="kv"><span>成员</span><b>${esc(bundle.user_id)}</b></div>
        <div class="kv"><span>网关地址</span><b class="mono">${esc(bundle.gateway_url || "—")}</b></div>
        <div class="kv"><span>记忆归属</span><b>${esc(identity)}</b></div>
        <div class="kv"><span>身份钥匙</span><b>${esc(keySource)}</b></div>
        <div class="kv"><span>配置版本</span><b>v${esc(bundle.config_version ?? "—")}</b></div>
        <div class="kv kv-block"><span>可用模型</span><b>${esc(modelText)}</b></div>
    `;
}

function renderClients(clients) {
    if (!Array.isArray(clients) || !clients.length) {
        $("clientsBody").innerHTML = '<p class="note">连上控制台后这里会显示每个客户端的状态。</p>';
        return;
    }
    $("clientsBody").innerHTML = clients.map((item) => {
        const meta = CLIENT_STATE[item.state] || CLIENT_STATE.unconfigured;
        const canApply = item.state !== "error";
        return `
        <div class="client">
            <div class="client-main">
                <div class="client-line">
                    <span class="client-name">${esc(item.name)}</span>
                    <span class="badge ${meta.cls}">${meta.text}</span>
                </div>
                <div class="client-detail">${esc(item.detail || "")}</div>
                ${item.file ? `<div class="client-file mono">${esc(item.file)}</div>` : ""}
            </div>
            <div class="client-actions">
                <button class="btn btn-sm btn-primary" data-apply="${esc(item.id)}" ${canApply ? "" : "disabled"}>应用</button>
                <button class="btn btn-sm" data-rollback="${esc(item.id)}">还原</button>
            </div>
        </div>`;
    }).join("");

    document.querySelectorAll("[data-apply]").forEach((btn) => {
        btn.addEventListener("click", () => applyClient(btn));
    });
    document.querySelectorAll("[data-rollback]").forEach((btn) => {
        btn.addEventListener("click", () => rollbackClient(btn));
    });
}

/* ---------- 动作 ---------- */

async function refresh() {
    const config = await window.ovAgent.getConfig();
    $("consoleUrl").value = config.consoleUrl || "";
    $("applyToken").value = config.applyToken || "";
    const state = await window.ovAgent.checkNow();
    renderState(state);
    renderSummary(config, state);
    renderBundle(state && state.bundle);
    renderClients(state && state.clients);
    await refreshCredentials();
    if (state && state.bundle) {
        $("settingsBody").hidden = true;
        $("summaryBody").hidden = false;
    }
}

async function refreshCredentials() {
    const creds = await window.ovAgent.getCredentials();
    $("pkState").textContent = creds.hasPersonalGatewayKey ? `已存 ${creds.personalGatewayKey}` : "未存";
    $("vkState").textContent = creds.hasVendorKey ? `已存 ${creds.vendorKey}` : "未存";
    $("footInfo").textContent = `配置与钥匙保存在 ${creds.path}`;
}

async function save() {
    const consoleUrl = $("consoleUrl").value.trim();
    const applyToken = $("applyToken").value.trim();
    if (!consoleUrl) { $("saveHint").textContent = "请填控制台地址"; return; }
    if (!applyToken) { $("saveHint").textContent = "请填下发令牌"; return; }
    $("saveHint").textContent = "保存中…";
    await window.ovAgent.saveConfig({ consoleUrl, applyToken });
    $("saveHint").textContent = "已保存";
    await refresh();
}

async function saveCredentials() {
    const personal = $("personalKey").value.trim();
    const vendor = $("vendorKey").value.trim();
    if (!personal && !vendor) { $("credHint").textContent = "没有要保存的内容"; return; }
    $("credHint").textContent = "保存中…";
    const payload = {};
    if (personal) payload.personalGatewayKey = personal;
    if (vendor) payload.vendorKey = vendor;
    await window.ovAgent.saveCredentials(payload);
    $("personalKey").value = "";
    $("vendorKey").value = "";
    $("credHint").textContent = "已保存到本机";
    await refresh();
}

async function applyClient(btn) {
    const id = btn.dataset.apply;
    if (id !== "claude-code") return;
    btn.disabled = true;
    btn.textContent = "写入中…";
    const result = await window.ovAgent.claudeApply();
    btn.disabled = false;
    btn.textContent = "应用";
    if (!result.ok) {
        alert("写入失败：" + result.error);
        return;
    }
    if (!result.result.changed) {
        alert("本来就已经一致，没有改动。");
    } else if (result.result.backupPath) {
        alert("已写入。原文件备份在：\n" + result.result.backupPath);
    } else {
        alert("已写入（原先没有配置文件，属于新建）。");
    }
    await refresh();
}

async function rollbackClient(btn) {
    if (!confirm("还原会把该客户端最近一次被改动前的配置放回去，继续吗？")) return;
    btn.disabled = true;
    const result = await window.ovAgent.claudeRollback();
    btn.disabled = false;
    if (!result.ok) {
        alert("还原失败：" + result.error);
        return;
    }
    alert("已还原。\n来源备份：" + result.result.from);
    await refresh();
}

/* ---------- 启动 ---------- */

window.addEventListener("DOMContentLoaded", async () => {
    const info = await window.ovAgent.getInfo();
    $("appVersion").textContent = "v" + info.version;

    $("toggleSettings").addEventListener("click", () => {
        const body = $("settingsBody");
        body.hidden = !body.hidden;
        $("summaryBody").hidden = !body.hidden;
    });
    $("saveBtn").addEventListener("click", save);
    $("saveCredBtn").addEventListener("click", saveCredentials);
    $("refreshBtn").addEventListener("click", async () => {
        $("refreshBtn").disabled = true;
        await refresh();
        $("refreshBtn").disabled = false;
    });

    window.ovAgent.onState((state) => {
        renderState(state);
        renderBundle(state && state.bundle);
        if (state && state.clients) renderClients(state.clients);
    });

    await refresh();
});
