/* 项目记忆页 · 租户名单面板
 *
 * 原来在「记忆规则设置」页。v2 里客户已降级为「标签」，但标签候选仍需要一份名单
 * ——项目卡片的客户标签 chips 就是从这里取的，判定提示词里也用得上。
 *
 * 所以把名单编辑器搬进项目记忆页，规则卡片和记忆规则设置两个页面一起下线。
 *
 * 状态单一来源：`WL_STATE.tenants` 是唯一事实，输入框的 oninput 直接写回状态，
 * 保存时不再从 DOM 反读 —— 反读既脆弱（选择器/框架差异）又难测。
 */

let WL_STATE = { tenants: null };

/** "njcb, NJCB　银行" → ["njcb", "NJCB", "银行"] */
function parseAliases(text) {
    return String(text || "")
        .split(/[,，\s]+/)
        .map((part) => part.trim())
        .filter(Boolean);
}

async function renderWhitelistPanel(hostId) {
    const host = el(hostId);
    if (!host) return;
    if (!WL_STATE.tenants) {
        host.innerHTML = '<div class="empty">加载中…</div>';
        try {
            const data = await api("/api/tenant/whitelist");
            WL_STATE.tenants = data.tenants || {};
        } catch (error) {
            host.innerHTML = `<div class="notice err">加载租户名单失败：${esc(error.message)}</div>`;
            return;
        }
    }
    paintWhitelist(hostId);
}

function paintWhitelist(hostId) {
    const host = el(hostId);
    if (!host) return;
    const names = Object.keys(WL_STATE.tenants || {}).sort();
    const rows = names.map((name) => `
        <tr data-tenant-row="${esc(name)}">
            <td class="wl-name">${esc(name)}</td>
            <td><input class="wl-alias" data-for="${esc(name)}"
                       value="${esc((WL_STATE.tenants[name] || []).join(", "))}"
                       placeholder="英文简称/别名，逗号分隔"></td>
            <td class="wl-actions-cell">
                <button class="btn btn-sm" data-del-tenant="${esc(name)}">删除</button>
            </td>
        </tr>`).join("");

    host.innerHTML = `
        <details class="wl-config" open>
            <summary>租户名单（${names.length} 个）· 项目卡片的客户标签从这里取</summary>
            <div class="wl-body">
                <table class="wl-table">
                    <thead><tr><th>租户名</th><th>别名（英文简称，逗号分隔）</th><th></th></tr></thead>
                    <tbody id="wlBody">${rows || '<tr><td colspan="3" class="empty">还没有租户</td></tr>'}</tbody>
                </table>
                <div class="wl-add">
                    <input id="wlNewName" class="wl-input" placeholder="中文名，如 南京银行">
                    <input id="wlNewAlias" class="wl-input" placeholder="别名，如 njcb">
                    <button class="btn btn-sm" id="wlAddBtn">添加</button>
                </div>
                <div class="wl-foot">
                    <span class="hint" id="wlHint">别名用于匹配记忆里的英文写法；改完点保存立即生效</span>
                    <span class="grow"></span>
                    <button class="btn btn-sm btn-primary" id="wlSaveBtn">保存名单</button>
                </div>
            </div>
        </details>`;

    // 输入即写回状态，保存时不需要从 DOM 反读
    host.querySelectorAll(".wl-alias").forEach((input) => {
        input.oninput = () => {
            const name = input.dataset.for;
            if (name) WL_STATE.tenants[name] = parseAliases(input.value);
        };
    });
    el("wlAddBtn").onclick = () => addTenant(hostId);
    el("wlSaveBtn").onclick = () => saveWhitelist(hostId);
    host.querySelectorAll("[data-del-tenant]").forEach((btn) => {
        btn.onclick = () => {
            delete WL_STATE.tenants[btn.dataset.delTenant];
            paintWhitelist(hostId);
            setHint("已删除，记得点保存");
        };
    });
}

function setHint(text) {
    const hint = el("wlHint");
    if (hint) hint.textContent = text;
}

function addTenant(hostId) {
    const name = el("wlNewName").value.trim();
    const alias = el("wlNewAlias").value.trim();
    if (!name) {
        setHint("租户名不能为空");
        return;
    }
    if (WL_STATE.tenants[name]) {
        setHint(`${name} 已存在`);
        return;
    }
    WL_STATE.tenants[name] = parseAliases(alias);
    paintWhitelist(hostId);
    setHint(`已添加 ${name}，记得点保存`);
}

async function saveWhitelist(hostId) {
    const tenants = WL_STATE.tenants || {};
    if (!Object.keys(tenants).length) {
        setHint("至少要保留一个租户");
        return;
    }
    setHint("保存中…");
    try {
        await api("/api/tenant/whitelist", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tenants }),
        });
        // 项目表单里的客户标签 chips 依赖这份名单，保存后要重新拉
        if (typeof PROJECT_STATE !== "undefined") PROJECT_STATE.tenants = null;
        setHint("已保存，客户标签候选已更新");
        setStatus(`租户名单已保存（${Object.keys(tenants).length} 个）`, "ok");
    } catch (error) {
        setHint(`保存失败：${error.message}`);
        setStatus(`保存失败：${error.message}`, "err");
    }
}
