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

/* ---------- 桌宠动效 ----------
 * 状态优先级（对齐 TraeBao 的 getTraebaoSrc）：
 *   voice > busy/superbusy（有任务）> hover/drag > idle（默认脸 + 眼神跟随）
 * 动画用 webp 序列帧的 <img> 层，浏览器自动逐帧播放；切换靠显隐对应层。
 */

const PET = {
    idle: null, hover: null, busy: null, superBusy: null, voice: null, shadow: null, canvas: null,
};
let pet3d = null;       // TraebaoRenderer 实例（失败时 null，走 2D fallback）
let petReady = false;   // 3D 模型是否加载完成
let lookTimer = null;
let lastLook = "center";
let lastPointerSum = -1;
let petState = "idle";          // idle / hover / drag / busy / superbusy / voice
let busyTimer = null;
let superBusyTimer = null;
let dragMoved = false;

function cachePetNodes() {
    PET.idle = $("petFace");
    PET.hover = $("petHover");
    PET.busy = $("petBusy");
    PET.superBusy = $("petSuperBusy");
    PET.voice = $("petVoice");
    PET.shadow = $("petShadow");
    PET.canvas = $("pet3d");
}

/** 初始化 3D 桌宠（TraeBao 同款程序化模型）；失败则回退到 2D webp 动画 */
function initPet3D() {
    if (pet3d || typeof window.TraebaoRenderer === "undefined") return;
    console.log("[Exebao] TraebaoRenderer 是否加载:", typeof window.TraebaoRenderer);
    try {
        pet3d = window.TraebaoRenderer.create({
            onError: (err) => {
                console.error("[Exebao] 3D 渲染失败，回退 2D:", err);
                $("ball").dataset.petError = String(err && err.message || err).slice(0, 120);
                // 关键：WebGL 失败后 ready promise 仍可能 resolve，
                // 必须标记失败，阻止 ready.then 把 2D idle 层隐藏掉（否则显示空白）。
                pet3d = null;
                if (PET.idle) PET.idle.hidden = false;
                if (PET.canvas) PET.canvas.hidden = true;
                applyPetState();
            },
            onBlink: () => { /* 眨眼由 renderer 内部驱动 */ },
            onFrame: (canvas) => {
                if (!canvas || !PET.canvas) return;
                // 3D 首帧到达：显示 canvas，隐藏 2D idle 层
                if (PET.canvas.hidden) {
                    if ($("ball").dataset.petError) return;   // WebGL 已失败，不切 3D
                    console.log("[Exebao] 3D 首帧渲染成功");
                    $("ball").dataset.pet3d = "on";
                    PET.canvas.hidden = false;
                    if (PET.idle) PET.idle.hidden = true;
                    if (PET.shadow) PET.shadow.hidden = true;   // 3D 自带阴影
                }
            },
        });
        if (PET.canvas && pet3d.canvas) {
            // 不用 replaceWith：renderer 的 canvas 保留 id="pet3d"，
            // 否则 renderBall 重调 cachePetNodes() 找不到它，误判 3D 未就绪。
            // 保留 renderer 自带的 traebao3d class（Trae 原版 CSS 依赖它定位）。
            pet3d.canvas.id = "pet3d";
            pet3d.canvas.classList.add("pet-3d");
            PET.canvas.replaceWith(pet3d.canvas);
            PET.canvas = pet3d.canvas;
        }
        pet3d.canvas.hidden = true;   // 首帧到达前先隐藏
        // 关键：onFrame 只有在 setActive(true) 后才会触发，必须立即激活
        pet3d.setActive(true);
        // 关键：onFrame 依赖 document.hidden，透明窗口可能一直 hidden 导致不触发。
        // 用 renderer 暴露的 ready promise 作为明确的"模型已加载"信号来显示 canvas。
        console.log("[Exebao] document.hidden =", document.hidden, "| ready =", typeof (pet3d && pet3d.ready));
        if (pet3d && pet3d.ready && typeof pet3d.ready.then === "function") {
            const instance = pet3d;   // 捕获本次实例，防止被 onError 置 null 后误判
            instance.ready.then(() => {
                // WebGL 创建失败的机器（如 Mac 虚拟机）：ready 只等 GLB 解析，
                // 即使失败也会 resolve。此时 onError 已把 pet3d 置 null——绝不能隐藏 2D。
                if (pet3d !== instance || $("ball").dataset.petError) {
                    console.warn("[Exebao] 3D 已判定失败，忽略 ready 回调，保持 2D 显示");
                    return;
                }
                petReady = true;
                console.log("[Exebao] 3D ready 完成，显示 canvas");
                $("ball").dataset.pet3d = "on";
                if (PET.canvas) PET.canvas.hidden = false;
                if (PET.idle) PET.idle.hidden = true;
                if (PET.shadow) PET.shadow.hidden = true;
                applyPetState();
            }).catch((err) => console.error("[Exebao] ready 失败:", err));
        }
        // 首帧兜底：renderer 内嵌 GLB 异步解析最长 10 秒，11 秒还没画面才判定失败
        setTimeout(() => {
            if (!petReady && pet3d && PET.canvas && PET.canvas.hidden) {
                console.warn("[Exebao] 3D 首帧 11 秒未出现，回退 2D");
                pet3d = null;
                $("ball").dataset.pet3d = "off";
                if (PET.idle) PET.idle.hidden = false;
                applyPetState();
            }
        }, 11000);
    } catch (error) {
        pet3d = null;
    }
}

/** 按状态显隐图层；只有 idle 层显示时眼神跟随才有意义 */
function applyPetState() {
    const wrap = $("ball");
    if (!wrap) return;
    wrap.dataset.state = petState;

    // 3D 尚未画出首帧时（GLB 异步解析中），先显示 2D，避免空白
    if (pet3d && PET.canvas && PET.canvas.hidden && $("ball").dataset.pet3d !== "on") {
        if (PET.idle) PET.idle.hidden = false;
        if (PET.hover) PET.hover.hidden = petState !== "hover" && petState !== "drag";
        if (PET.busy) PET.busy.hidden = petState !== "busy";
        if (PET.superBusy) PET.superBusy.hidden = petState !== "superbusy";
        if (PET.voice) PET.voice.hidden = petState !== "voice";
        return;
    }
    // 3D 模式：直接驱动 renderer 的状态（对齐 TraeBao 的 updatePetMotion）
    if (pet3d) {
        const dragging = petState === "drag" && dragMoved;
        const hovering = petState === "hover" || (petState === "drag" && !dragMoved);
        const using2D = petState === "busy" || petState === "superbusy" || petState === "voice";
        pet3d.setActive(!using2D);
        pet3d.setHover(hovering);
        pet3d.setDrag(dragging);
        // 3D 就绪后：2D 层只在 busy/superbusy/voice 时显示，其余一律隐藏（避免与 3D 叠加）
        if (PET.canvas) PET.canvas.hidden = using2D;
        if (PET.idle) PET.idle.hidden = true;
        if (PET.hover) PET.hover.hidden = true;
        if (PET.busy) PET.busy.hidden = petState !== "busy";
        if (PET.superBusy) PET.superBusy.hidden = petState !== "superbusy";
        if (PET.voice) PET.voice.hidden = petState !== "voice";
        return;
    }

    // 2D fallback：按状态显隐图层
    const idle = petState === "idle";
    if (PET.idle) PET.idle.hidden = !idle;
    if (PET.hover) PET.hover.hidden = petState !== "hover" && petState !== "drag";
    if (PET.busy) PET.busy.hidden = petState !== "busy";
    if (PET.superBusy) PET.superBusy.hidden = petState !== "superbusy";
    if (PET.voice) PET.voice.hidden = petState !== "voice";
    if (PET.shadow) PET.shadow.classList.toggle("lift", petState === "hover" || petState === "drag");
}
function setPetState(next) {
    if (petState === next) return;
    if (petReady) console.log("[Exebao] 状态变化:", petState, "->", next, "| canvas.hidden:", PET.canvas && PET.canvas.hidden);
    petState = next;
    applyPetState();
}

/** 眼神跟随：轮询主进程光标方向，切 idle 层的 look/*.png（hover/drag/busy 时暂停） */
/** 光标相对偏移 → 8 向（2D fallback 用）；3D 直接吃像素偏移 */
function directionOf(dx, dy) {
    if (Math.hypot(dx, dy) < 8) return "center";
    const vertical = dy < -8 ? "top" : dy > 8 ? "down" : "";
    const horizontal = dx < -8 ? "left" : dx > 8 ? "right" : "";
    // 文件名是水平在前：left-top.png / right-down.png（不是 top-left）
    return (vertical && horizontal ? horizontal + "-" + vertical : horizontal || vertical);
}

function startLook() {
    if (lookTimer) return;
    const tick = async () => {
        try {
            if (petState === "busy" || petState === "superbusy" || petState === "voice") return;
            const offset = await window.ovBall.getLook();
            // null = 光标离宠物太远，头回正（TraeBao 只在附近范围跟随）
            const dx = Array.isArray(offset) ? offset[0] : null;
            const dy = Array.isArray(offset) ? offset[1] : null;
            if (pet3d) {
                const sum = dx == null ? -1 : Math.abs(dx) + Math.abs(dy);
                if (sum !== lastPointerSum) {
                    console.log("[Exebao] setPointer:", dx, dy);
                    lastPointerSum = sum;
                }
                pet3d.setPointer(dx, dy);
            } else {
                // 2D fallback：换算成 8 向切 look/*.png
                const key = dx == null ? "center" : directionOf(dx, dy);
                if (key !== lastLook) {
                    lastLook = key;
                    if (PET.idle) {
                        PET.idle.src = key === "center" ? "assets/pet/default.png"
                            : `assets/pet/look/${key}.png`;
                    }
                }
            }
        } catch (error) { if (!window.__lookErr) { console.warn("[Exebao] getLook 异常:", error && error.message); window.__lookErr = true; } }
    };
    lookTimer = setInterval(tick, 100);
}
/** 切换身份：busy 动画循环（对齐 Trae 的 runningTasks 驱动） */
function startBusy(durationMs) {
    clearTimeout(busyTimer);
    setPetState("busy");
    busyTimer = setTimeout(() => { if (petState === "busy") setPetState("idle"); }, durationMs);
}

/** 超忙：长时间任务时 busy 与 super-busy 交替（Trae 的 startSuperBusyCycle） */
function startSuperBusy() {
    clearInterval(superBusyTimer);
    let on = false;
    setPetState("busy");   // 立即进入忙碌，不等 3 秒后的第一次 toggle
    superBusyTimer = setInterval(() => {
        on = !on;
        setPetState(on ? "superbusy" : "busy");
    }, 3000);
}function stopSuperBusy() {
    clearInterval(superBusyTimer);
    superBusyTimer = null;
}
/** 显式播放标签切换动画（切换成功时调用，不依赖 pushData 的 data 变化） */
function flashLabel() {
    const label = $("petLabel");
    if (!label) return;
    label.classList.remove("switching");
    void label.offsetWidth;
    label.classList.add("switching");
    setTimeout(() => label.classList.remove("switching"), 900);
}

function renderBall() {
    $("ball").hidden = false;
    cachePetNodes();
    initPet3D();
    const label = $("petLabel");
    const identity = data.active || "personal";
    label.textContent = data.activeLabel || "未绑定";
    $("ball").classList.toggle("team", Boolean(data.isTeam));
    $("ball").dataset.identity = identity;
    applyPetState();
    startLook();
}
function bindBall() {
    const wrap = $("ball");
    let down = false;

    // 悬停 / 拖拽：对齐 TraeBao 的 setHover / setDrag 状态
    wrap.addEventListener("mouseenter", () => { if (!down) setPetState("hover"); });
    wrap.addEventListener("mouseleave", () => { if (!down && petState === "hover") setPetState("idle"); });

    wrap.addEventListener("mousedown", (event) => {
        if (event.button !== 0) return;
        down = true;
        dragMoved = false;
        setPetState("drag");
        // 主进程在同一个函数里完成三件事：面板开着就收起、标记本次已用掉、开始跟踪拖动。
        window.ovBall.press();
    });

    const release = () => {
        if (!down) return;
        down = false;
        // 拖完回到 hover（若光标还在身上）或 idle
        setPetState(petState === "drag" ? "hover" : "idle");
        const result = window.ovBall.dragEnd();
        if (!result || !result.click) return;
        if (result.handledPress) return;
        window.ovBall.togglePanel();
    };
    window.addEventListener("mouseup", release);
    window.addEventListener("blur", () => {
        if (!down) return;
        down = false;
        setPetState("idle");
        window.ovBall.dragEnd();
    });

    const taskEl = $("petTask");
    if (taskEl) {
        // 气泡在 wrap 内部：mousedown 会冒泡触发球的 press/drag→togglePanel，
        // 所以三个事件都要拦，点气泡只查看任务，不弹归属面板
        ["mousedown", "click", "contextmenu"].forEach((evt) =>
            taskEl.addEventListener(evt, (e) => { e.stopPropagation(); if (evt === "click") onTaskClick(); }));
    }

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
    startBusy(4000);
    const foot = $("panelFoot");
    foot.className = "panel-foot busy";
    foot.textContent = "切换中…";
    $("panelList").querySelectorAll("[data-identity]").forEach((btn) => { btn.disabled = true; });

    try {
        // 只切换当前已开启（正在代理）的客户端；没开的不会被接管、不会被改文件
        const result = await window.ovBall.switchIdentity(identity);
        if (!result || !result.ok) {
            lastResult = { cls: "panel-foot err", text: (result && result.error) || "切换失败" };
            foot.className = lastResult.cls;
            foot.textContent = lastResult.text;
            $("panelList").querySelectorAll("[data-identity]").forEach((btn) => { btn.disabled = false; });
            switching = false;
            return;
        }
        const updated = (result.applied || []).filter((item) => item.ok).length;
        const failed = (result.applied || []).filter((item) => !item.ok);
        const note = failed.length
            ? `已切换，但有 ${failed.length} 个客户端没改成功：` + failed.map((item) => item.id).join("、")
            : (updated ? `已切换，${updated} 个正在代理的客户端已生效` : "已切换，当前没有正在代理的客户端");
        flashLabel();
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
        if (petState === "busy" || petState === "superbusy") { clearTimeout(busyTimer); stopSuperBusy(); setPetState("idle"); }
    }
}

/* ---------- 异步任务通知（exebao 驱动） ----------
 * data.tasks 由主进程推来：分享原件 / 提炼等后台任务。
 * 有在跑的任务 → 桌宠 busy（多任务或长任务 superbusy），气泡显示进度；
 * 刚完成 → 气泡显示结果，点头像查看提炼草稿。
 */

const TASK_LABEL = {
    share_original: "案例共享",
    compose: "案例提炼",
};

let shownTaskId = "";
let taskHideTimer = null;   // 完成任务标签静默消失的定时器
const shownDoneIds = new Set();   // 已展示过的完成任务，不重复弹标签

function taskText(job) {
    const name = TASK_LABEL[job.kind] || "任务";
    if (job.status === "running") {
        return job.total > 1
            ? `${name} ${job.done}/${job.total}`
            : `${name}中…`;
    }
    if (job.status === "failed") return `${name}失败`;
    return job.kind === "compose" ? "草稿已就绪 · 点击查看" : `${name}完成`;
}

function applyTasks(tasks) {
    const el = $("petTask");
    if (!el) return;
    const list = Array.isArray(tasks) ? tasks : [];
    const running = list.filter((j) => j.status === "running");
    // 显示在跑的；否则显示最近完成的（按 finishedAt 倒序，compose 草稿优先）
    const finished = list.filter((j) =>
        (j.status === "done" || j.status === "failed") && !shownDoneIds.has(j.id))
        .sort((a, b) => (b.finishedAt || 0) - (a.finishedAt || 0));
    const shown = running[0] || finished.find((j) => j.kind === "compose") || finished[0] || null;
    if (shown && shown.status !== "running") shownDoneIds.add(shown.id);

    // 桌宠状态：有任务在跑就忙，多任务/提炼用 superbusy 循环
    if (running.length) {
        const heavy = running.length > 1 || running.some((j) => j.kind === "compose");
        if (heavy) { if (petState !== "superbusy") startSuperBusy(); }
        else { stopSuperBusy(); if (petState !== "busy") setPetState("busy"); }
    } else {
        stopSuperBusy();
        if (petState === "busy" || petState === "superbusy") setPetState("idle");
    }

    clearTimeout(taskHideTimer);
    if (!shown) {
        el.hidden = true;
        shownTaskId = "";
        return;
    }
    el.hidden = false;
    el.dataset.status = shown.status;
    el.dataset.id = shown.id;
    $("petTaskText").textContent = taskText(shown);
    shownTaskId = shown.id;
    // 完成任务：显示 4 秒后静默淡出（运行中不隐藏）
    if (!running.length && (shown.status === "done" || shown.status === "failed")) {
        taskHideTimer = setTimeout(() => {
            el.classList.add("fade-out");
            setTimeout(() => { el.hidden = true; el.classList.remove("fade-out"); shownTaskId = ""; }, 400);
        }, 4000);
    }
}

/** 点任务气泡：读结果；compose 草稿弹窗展示，其它回主面板 */
async function onTaskClick() {
    const el = $("petTask");
    if (!el || !shownTaskId) return;
    try {
        const r = await window.ovBall.getJobResult(shownTaskId);
        const result = r && r.result;
        if (!result) { window.ovBall.openMain(); return; }
        if (result.error) { window.ovBall.openMain(); return; }
        if (result.result && result.result.content) {
            window.ovBall.openDraft(shownTaskId);   // 打开主窗口展示草稿
        } else {
            window.ovBall.openMain();
        }
    } catch (error) {
        window.ovBall.openMain();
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
        if (MODE === "ball") { renderBall(); applyTasks(data.tasks); }
        else renderPanel();
    });

    const first = await window.ovBall.getData();
    if (first) data = first;
    if (MODE === "ball") renderBall();
    else renderPanel();
});
