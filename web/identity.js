/* 身份切换（登录）
 *
 * 不做鉴权：只决定「以谁的身份使用控制台」，据此区分管理员与普通成员。
 * 管理员：可管理团队、查看/修改权限、对账
 * 普通成员：只能看自己的记忆、只共享自己的、只能进自己所在的团队
 *
 * 身份存在 localStorage，刷新后保留。
 */

const IDENTITY_KEY = "ov-console-identity";

let identity = null;          // { user_id, role }
let allUsers = [];            // 来自 /api/users

/* ---------- 读写身份 ---------- */

function loadIdentity() {
    try {
        const raw = localStorage.getItem(IDENTITY_KEY);
        identity = raw ? JSON.parse(raw) : null;
    } catch (error) {
        identity = null;
    }
    return identity;
}

function saveIdentity(user) {
    identity = { user_id: user.user_id, role: user.role || "user" };
    localStorage.setItem(IDENTITY_KEY, JSON.stringify(identity));
}

function clearIdentity() {
    identity = null;
    localStorage.removeItem(IDENTITY_KEY);
}

function isAdmin() {
    return identity?.role === "admin";
}

function currentUserId() {
    return identity?.user_id || null;
}

/* ---------- 登录页 ---------- */

async function renderLogin(fromSwitch = false) {
    el("loginScreen").hidden = false;
    // 从控制台切换过来时，底下的界面先留着，取消可原样返回
    el("spacePicker").hidden = true;
    el("console").hidden = true;

    // 仅在"切换身份"场景给返回入口，首次进入没有可返回的地方
    const cancel = el("loginCancel");
    if (cancel) {
        cancel.hidden = !fromSwitch;
        cancel.onclick = () => {
            el("loginScreen").hidden = true;
            applyIdentity();          // 身份没变，直接回到原来的界面
            el("console").hidden = false;
        };
    }

    try {
        const data = await api("/api/users");
        allUsers = data.users || [];
    } catch (error) {
        el("loginStatus").textContent = `加载成员失败：${error.message}`;
        return;
    }

    const admins = allUsers.filter((u) => u.role === "admin");
    const members = allUsers.filter((u) => u.role !== "admin");
    const sel = el("loginUserSelect");
    sel.innerHTML = [
        admins.length ? `<optgroup label="管理员（${admins.length}）">`
            + admins.map((u) => `<option value="${esc(u.user_id)}">${esc(u.user_id)}</option>`).join("")
            + "</optgroup>" : "",
        members.length ? `<optgroup label="普通成员（${members.length}）">`
            + members.map((u) => `<option value="${esc(u.user_id)}">${esc(u.user_id)}</option>`).join("")
            + "</optgroup>" : "",
    ].join("");

    // 默认选中上次身份
    if (identity?.user_id && allUsers.some((u) => u.user_id === identity.user_id)) {
        sel.value = identity.user_id;
    }
    sel.onchange = updateLoginPreview;
    el("loginBtn").onclick = doLogin;
    updateLoginPreview();
}

function updateLoginPreview() {
    const userId = el("loginUserSelect").value;
    const user = allUsers.find((u) => u.user_id === userId);
    const preview = el("loginPreview");
    const button = el("loginBtn");
    if (!user) {
        preview.innerHTML = "";
        button.disabled = true;
        return;
    }
    button.disabled = false;
    const admin = user.role === "admin";
    preview.innerHTML = `
        <span class="badge ${admin ? "ok" : "mute"}">${admin ? "管理员" : "普通成员"}</span>
        <div class="login-scope">${admin
            ? "可管理团队与权限、查看全部成员的记忆、执行对账"
            : "只能查看与共享自己的记忆，只能进入自己所在的团队"}</div>`;
}

function doLogin() {
    const userId = el("loginUserSelect").value;
    const user = allUsers.find((u) => u.user_id === userId);
    if (!user) return;
    saveIdentity(user);
    applyIdentity();
    el("loginScreen").hidden = true;
    // 换身份后统一落到全员共享区，不让人先面对一个空间选择页
    enterSpace(SPACE_ALL);
}

/* ---------- 身份生效：顶栏 + 导航可见性 ---------- */

/** 空间选择页头部展示当前身份，点击可回登录页换人 */
function refreshPickerIdentity() {
    const name = document.getElementById("pickerUserName");
    const role = document.getElementById("pickerUserRole");
    if (!name || !identity) return;
    name.textContent = identity.user_id;
    role.textContent = isAdmin() ? "管理员" : "成员";
}

function applyIdentity() {
    if (!identity) return;
    refreshPickerIdentity();
    el("userName").textContent = identity.user_id;
    el("userRole").textContent = isAdmin() ? "管理员" : "成员";
    el("userAvatar").textContent = identity.user_id.slice(0, 1).toUpperCase();
    el("userChip").classList.toggle("is-admin", isAdmin());

    // 管理员专属导航
    document.querySelectorAll('[data-tab="acl"], [data-tab="resync"]').forEach((btn) => {
        btn.hidden = !isAdmin();
    });
    // 普通成员的「管理」分组若为空则隐藏分隔与标题
    const hasManage = Array.from(document.querySelectorAll('[data-tab="teams"], [data-tab="acl"], [data-tab="resync"]'))
        .some((btn) => !btn.hidden);
    const sep = document.querySelector(".nav-sep");
    const groupTitle = document.querySelector(".nav-group-title");
    if (sep) sep.hidden = !hasManage;
    if (groupTitle) groupTitle.hidden = !hasManage;
}

/* ---------- 切换身份 ---------- */

/** 返回登录页重新选身份。登录页上有「返回控制台」可反悔，故不再弹确认框。 */
async function switchIdentity() {
    await renderLogin(true);
}

/* ---------- 启动 ---------- */

// 注意：本文件在 app.js 之前加载，el()/api() 尚未定义，
// 顶层不要碰 DOM，绑定统一放到 app.js 的启动块里。
loadIdentity();

document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("pickerUser");
    if (btn) {
        btn.onclick = () => {
            if (!window.confirm(`当前身份：${identity?.user_id || ""}（${isAdmin() ? "管理员" : "成员"}）\n\n要切换身份吗？`)) return;
            renderLogin();
        };
    }
    refreshPickerIdentity();
});
