/* 悬浮球界面逻辑
 *
 * 一个页面服务两个窗口，?mode=ball / ?mode=panel：
 *   ball   球 + 当前归属标签（状态显示），可拖、可点、可右键
 *   panel  归属列表，点一项 = 一键切换（三个客户端同时生效）
 *
 * 界面不判断业务，数据与切换都在主进程。
 */

const $ = (id) => document.getElementById(id);
const MODE = new URLSearchParams(location.search).get("mode") || "ball";

let data = {
    connected: false, userId: "", active: "personal", activeLabel: "未绑定",
    isTeam: false, teams: 0, options: [], clients: 0,
};
let switching = false;
/** 上一次切换的结果：{cls, text}。面板不自动关了，结果要一直留着。 */
let lastResult = null;

function esc(value) {
    return String(value == null ? "" : value)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

/* ---------- 球 ---------- */

function renderBall() {
    $("ball").hidden = false;
    // 个人用姓名首字母，团队用团队名首字——一眼看出当前是哪种归属
    let letter = "·";
    if (data.isTeam && data.activeLabel) letter = data.activeLabel.slice(0, 1);
    else if (data.userId) letter = data.userId.slice(0, 1).toUpperCase();
    $("ballLetter").textContent = letter;
    $("ballLabel").textContent = data.activeLabel || "未绑定";
    $("ball").classList.toggle("team", Boolean(data.isTeam));
    $("ballRing").className = "ball-ring" + (data.connected ? " ok" : "");
}

function bindBall() {
    const wrap = $("ball");
    let down = false;

    wrap.addEventListener("mousedown", (event) => {
        if (event.button !== 0) return;
        down = true;
        // 主进程在同一个函数里完成三件事：面板开着就收起、标记本次已用掉、开始跟踪拖动。
        // 一次 IPC 调用完成，避免 press/dragStart 的异步竞态。
        window.ovBall.press();
    });

    // 松手：主进程据此判断是点击还是拖动
    const release = () => {
        if (!down) return;
        down = false;
        const result = window.ovBall.dragEnd();
        if (!result || !result.click) return;
        // 按下时若刚收起过面板，这次就不该再展开（否则看着像"关不掉"）
        if (result.handledPress) return;
        window.ovBall.togglePanel();
    };
    window.addEventListener("mouseup", release);
    window.addEventListener("blur", () => {
        if (!down) return;
        down = false;
        window.ovBall.dragEnd();      // 丢失 mouseup 时也别把拖动挂着
    });

    wrap.addEventListener("contextmenu", (event) => {
        event.preventDefault();
        window.ovBall.contextMenu();
    });
}

/* ---------- 面板 ---------- */

function renderPanel() {
    $("panel").hidden = false;
    const options = data.options || [];
    $("panelSub").textContent = data.userId
        ? `${data.userId} · ${data.teams} 个团队 · 切换后 ${data.clients} 个客户端同时生效`
        : "还没绑定身份";

    $("panelList").innerHTML = options.map((item) => {
        const on = item.identity === data.active;
        const isTeam = Boolean(item.team_id);
        const note = isTeam
            ? (item.key_available ? "团队空间 · 钥匙已在本机" : "团队还没配钥匙")
            : "只有我能看到";
        const disabled = !on && isTeam && !item.key_available;
        return `<button class="item${on ? " on" : ""}" data-identity="${esc(item.identity)}"
                        ${disabled ? "disabled" : ""}>
            <span class="item-radio"></span>
            <span class="item-main">
                <span class="item-name">${esc(item.label)}</span>
                <span class="item-note">${esc(note)}</span>
            </span>
            ${on ? '<span class="item-now">当前</span>' : ""}
        </button>`;
    }).join("") || '<div class="item-note" style="padding:12px 10px;">连上控制台后才能切换</div>';

    $("panelList").querySelectorAll("[data-identity]").forEach((btn) => {
        btn.addEventListener("click", () => doSwitch(btn.dataset.identity));
    });

    if (!switching) {
        const foot = $("panelFoot");
        if (lastResult) {
            // 切换过就把结果留在这里，而不是被默认文案冲掉
            foot.className = lastResult.cls;
            foot.textContent = lastResult.text;
        } else {
            foot.className = "panel-foot";
            foot.textContent = "点一下就切换，三个客户端会一起跟上";
        }
    }
}

async function doSwitch(identity) {
    if (switching || identity === data.active) return;
    switching = true;
    const foot = $("panelFoot");
    foot.className = "panel-foot busy";
    foot.textContent = "切换中，正在改三个客户端…";
    $("panelList").querySelectorAll("[data-identity]").forEach((btn) => { btn.disabled = true; });

    try {
        // 这是悬浮球的特权：一次切换把所有客户端都接管并切到新身份
        const result = await window.ovBall.switchIdentity(identity, { ensureAll: true });
        if (!result || !result.ok) {
            lastResult = { cls: "panel-foot err", text: (result && result.error) || "切换失败" };
            foot.className = lastResult.cls;
            foot.textContent = lastResult.text;
            $("panelList").querySelectorAll("[data-identity]").forEach((btn) => { btn.disabled = false; });
            switching = false;
            return;
        }
        // applied 里已包含"刚被接管并改写"的那些，所以直接数就是生效总数
        const updated = (result.applied || []).filter((item) => item.ok).length;
        const enabled = (result.enabled || []).length;
        const failed = (result.applied || []).filter((item) => !item.ok);
        const note = failed.length
            ? `已切换，但有 ${failed.length} 个客户端没改成功：` + failed.map((item) => item.id).join("、")
            : (enabled
                ? `已切换，${updated} 个客户端全部生效（新接管 ${enabled} 个）`
                : `已切换，${updated} 个客户端全部生效`);
        lastResult = { cls: failed.length ? "panel-foot err" : "panel-foot ok", text: note };
        foot.className = lastResult.cls;
        foot.textContent = note;
        // 切换完成后不自动关面板：留着让用户看结果，点小球或点桌面其它位置才收
    } catch (error) {
        lastResult = { cls: "panel-foot err", text: `切换失败：${error.message}` };
        foot.className = lastResult.cls;
        foot.textContent = lastResult.text;
    } finally {
        switching = false;
    }
}

/* ---------- 启动 ---------- */

window.addEventListener("DOMContentLoaded", async () => {
    window.addEventListener("keydown", (event) => {
        if (event.key === "Escape") window.ovBall.closePanel();
    });

    // 只保留当前模式要用的节点：球窗口里不该有面板的 DOM，
    // 否则它会盖在球上面把点击吃掉（这正是"点了没反应"的原因）
    if (MODE === "ball") {
        const panel = $("panel");
        if (panel) panel.remove();
        bindBall();
        renderBall();
    } else {
        const ball = $("ball");
        if (ball) ball.remove();
        renderPanel();
    }

    window.ovBall.onData((next) => {
        data = next || data;
        if (MODE === "ball") renderBall();
        else renderPanel();
    });

    const first = await window.ovBall.getData();
    if (first) data = first;
    if (MODE === "ball") renderBall();
    else renderPanel();
});
