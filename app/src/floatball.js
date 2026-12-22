/* 桌面悬浮球：一键切换记忆归属 + 当前状态显示
 *
 * 和主窗口的差别（这是球存在的意义）：
 *   主窗口切归属只影响"已开启"的客户端；
 *   从球上切，会把三个客户端一起接管并全部切到新身份（ensureAll），一键到位。
 *
 * 两个窗口：
 *   ballWin   112×122，桌宠 88px + 当前归属标签
 *   panelWin  258×340，固定尺寸，贴着球放，失焦即关
 *
 * 拖动为什么在主进程做：球窗口会跟着光标移动，渲染进程的 mousemove 事件在
 * 窗口移动瞬间就断了（光标跑到窗口外），这是"拖不动"的根因。
 * 改成主进程每 16ms 读一次系统光标位置来推窗口，光标始终落在球里，mouseup 也能收到。
 */

const path = require("node:path");
const { BrowserWindow, Menu, screen } = require("electron");

const BALL_W = 210;
const BALL_H = 200;
const PANEL_W = 258;
const PANEL_H = 340;
const DRAG_TICK_MS = 16;
const DRAG_START_PX = 3;      // 移动超过这个距离才算拖动
const DRAG_MAX_MS = 60000;    // 单次拖动最长 60 秒，防止 mouseup 丢失后一直跟随

function createFloatball(options) {
    const { preloadPath, rendererDir, getData, switchIdentity, showMain, readPrefs, writePrefs } = options;

    let ballWin = null;
    let panelWin = null;
    let panelOpen = false;
    let dragTimer = null;
    let drag = null;          // { cursorX, cursorY, originX, originY, moved }
    let pressedToCollapse = false;   // 本次按下是否只是为了收起面板
    let outsideTimer = null;         // 面板打开时监视"点到了外面"

    const htmlUrl = (mode) =>
        "file://" + path.join(rendererDir, "float.html").replace(/\\/g, "/") + "?mode=" + mode;

    /* ---------- 位置 ---------- */

    function defaultPosition() {
        const area = screen.getPrimaryDisplay().workArea;
        return {
            x: area.x + area.width - BALL_W - 24,
            y: area.y + Math.round(area.height * 0.55),
        };
    }

    function clampToScreen(x, y) {
        const area = screen.getDisplayNearestPoint({ x, y }).workArea;
        return {
            x: Math.min(Math.max(x, area.x), area.x + area.width - BALL_W),
            y: Math.min(Math.max(y, area.y), area.y + area.height - BALL_H),
        };
    }

    function currentPosition() {
        if (!ballWin || ballWin.isDestroyed()) return defaultPosition();
        const [x, y] = ballWin.getPosition();
        return { x, y };
    }

    /* ---------- 窗口 ---------- */

    function createBallWindow() {
        const prefs = readPrefs();
        const saved = prefs.floatPos && typeof prefs.floatPos.x === "number" ? prefs.floatPos : null;
        const pos = saved ? clampToScreen(saved.x, saved.y) : defaultPosition();

        ballWin = new BrowserWindow({
            width: BALL_W,
            height: BALL_H,
            x: pos.x,
            y: pos.y,
            frame: false,
            transparent: true,
            resizable: false,
            maximizable: false,
            minimizable: false,
            fullscreenable: false,
            alwaysOnTop: true,
            skipTaskbar: true,
            hasShadow: false,
            acceptFirstMouse: true,
            show: false,
            webPreferences: {
                preload: preloadPath,
                contextIsolation: true,
                nodeIntegration: false,
                sandbox: true,
            },
        });
        ballWin.setAlwaysOnTop(true, "floating");
        ballWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
        ballWin.loadURL(htmlUrl("ball"));
        // 用 show() 而不是 showInactive()：Windows 上非激活窗口收不到真实鼠标按下，
        // 表现就是"球能拖动却点不开面板"。
        // 显示后主动 focus 一次：窗口刚出现时的第一次点击会被系统吃掉用于激活，
        // 先激活就不会出现"第一下点了没反应"。
        ballWin.once("ready-to-show", () => {
            ballWin.show();
            // 抢一次焦点：窗口刚出现时若没有焦点，第一次点击会被系统吃掉用来激活，
            // 表现就是"重启后点第一下没反应"。加载完再补一次，避开时序问题。
            ballWin.focus();
            setTimeout(() => {
                if (ballWin && !ballWin.isDestroyed() && !ballWin.isFocused()) ballWin.focus();
            }, 300);
        });
        ballWin.on("moved", () => { if (panelOpen) positionPanel(); });
        ballWin.on("closed", () => { endDrag(); ballWin = null; });
    }

    function createPanelWindow() {
        panelWin = new BrowserWindow({
            width: PANEL_W,
            height: PANEL_H,
            useContentSize: true,
            show: false,
            frame: false,
            transparent: true,
            resizable: false,
            movable: false,
            minimizable: false,
            maximizable: false,
            fullscreenable: false,
            alwaysOnTop: true,
            skipTaskbar: true,
            hasShadow: false,
            webPreferences: {
                preload: preloadPath,
                contextIsolation: true,
                nodeIntegration: false,
                sandbox: true,
            },
        });
        panelWin.setAlwaysOnTop(true, "floating");
        panelWin.loadURL(htmlUrl("panel"));
        panelWin.on("blur", () => hidePanel());
        panelWin.on("hide", () => { panelOpen = false; });
        panelWin.on("closed", () => { panelWin = null; panelOpen = false; });
    }

    /** 面板贴着球放：优先右侧（球在屏幕右边时自动改左侧），垂直居中对齐球。 */
    function positionPanel() {
        if (!panelWin || panelWin.isDestroyed()) return;
        const { x, y } = currentPosition();
        const display = screen.getDisplayNearestPoint({ x, y }).workArea;
        const ballCenterY = y + 34;

        let px = x + BALL_W + 6;
        if (px + PANEL_W > display.x + display.width - 8) px = x - PANEL_W - 6;
        if (px < display.x + 8) px = display.x + 8;

        let py = ballCenterY - Math.round(PANEL_H * 0.34);
        py = Math.min(Math.max(py, display.y + 8), display.y + display.height - PANEL_H - 8);
        panelWin.setPosition(px, py);
    }

    /* ---------- 显隐 ---------- */

    /**
     * 面板是否开着：只信我们自己维护的标记。
     *
     * 不能用 panelWin.isVisible()——它和 Windows 实际的窗口可见性会不同步，
     * 一旦不一致就会出现"点一下关不掉"或"关掉又被同一次点击打开"。
     */
    function panelVisible() {
        return Boolean(panelOpen && panelWin && !panelWin.isDestroyed());
    }

    /**
     * 面板开着时盯一下鼠标：点到面板和球之外就收起。
     *
     * 为什么要这样：面板不抢焦点后，"点别处"不会产生 blur；
     * 而球窗口在首次激活时会吃掉一次点击，靠 mousedown 判断会漏。
     * 用定时检查光标位置最稳，也不侵入其它程序。
     */
    function startOutsideWatch() {
        stopOutsideWatch();
        outsideTimer = setInterval(() => {
            if (!panelVisible()) { stopOutsideWatch(); return; }
            const c = screen.getCursorScreenPoint();
            const inBall = within(c, currentPosition(), BALL_W, BALL_H);
            const inPanel = panelWin && !panelWin.isDestroyed()
                ? within(c, panelWin.getBounds(), PANEL_W, PANEL_H) : false;
            if (!inBall && !inPanel) hidePanel();
        }, 260);
    }

    function stopOutsideWatch() {
        if (outsideTimer) { clearInterval(outsideTimer); outsideTimer = null; }
    }

    function within(point, rect, width, height) {
        const x = rect.x !== undefined ? rect.x : rect.left;
        const y = rect.y !== undefined ? rect.y : rect.top;
        return point.x >= x && point.x <= x + width && point.y >= y && point.y <= y + height;
    }

    function showPanel() {
        if (!panelWin || panelWin.isDestroyed()) createPanelWindow();
        positionPanel();
        panelOpen = true;
        // 不用 focus()：面板抢走焦点后，下一次点球的 mousedown 会先被系统吃掉，
        // 表现就是"第二次点球关不掉、再点也关不掉"。用 showInactive 保持球可点。
        panelWin.showInactive();
        startOutsideWatch();
        pushData();
    }

    function hidePanel() {
        panelOpen = false;
        stopOutsideWatch();
        if (panelWin && !panelWin.isDestroyed()) panelWin.hide();
    }

    function togglePanel() {
        // 以真实可见性为准：标记与实际不同步会导致"点一下就不见了"或"怎么点都不出来"
        if (panelVisible()) hidePanel();
        else showPanel();
    }

    /**
     * 球被按下：如果面板开着，先收起并标记"这次点击已经用掉了"。
     * 松手时 endDrag 会把 handledPress 带回渲染层，让它别再展开。
     */
    function collapseIfOpen() {
        if (!panelVisible()) return false;
        hidePanel();
        pressedToCollapse = true;
        return true;
    }

    function show() {
        if (!ballWin || ballWin.isDestroyed()) createBallWindow();
        else {
            ballWin.show();
            ballWin.focus();
        }
        writePrefs({ floatVisible: true });
        pushData();
    }

    function hide() {
        hidePanel();
        if (ballWin && !ballWin.isDestroyed()) ballWin.hide();
        writePrefs({ floatVisible: false });
    }

    function isVisible() {
        return Boolean(ballWin && !ballWin.isDestroyed() && ballWin.isVisible());
    }

    /* ---------- 拖动（主进程轮询光标） ---------- */

    function endDrag() {
        if (dragTimer) { clearInterval(dragTimer); dragTimer = null; }
        const handledPress = pressedToCollapse;
        pressedToCollapse = false;
        if (!drag) return { click: false, handledPress };
        const click = !drag.moved;
        drag = null;
        if (!click) writePrefs({ floatPos: currentPosition() });
        return { click, handledPress };
    }

    function startDrag() {
        if (!ballWin || ballWin.isDestroyed()) return;
        const keepCollapse = pressedToCollapse;
        endDrag();
        pressedToCollapse = keepCollapse;   // 保留"这次按下是为了收起"的标记
        const cursor = screen.getCursorScreenPoint();
        const { x, y } = currentPosition();
        drag = { cursorX: cursor.x, cursorY: cursor.y, originX: x, originY: y, moved: false };
        // 注意：不要在这里清 pressedToCollapse——press 是异步到达的，
        // 可能在 startDrag 之后才设置，清掉就会重复展开面板

        const startedAt = Date.now();
        dragTimer = setInterval(() => {
            if (!drag || !ballWin || ballWin.isDestroyed()) { endDrag(); return; }
            // 渲染进程异常时不会有 mouseup，超时自保，避免窗口一直跟着光标跑
            if (Date.now() - startedAt > DRAG_MAX_MS) { endDrag(); return; }
            const now = screen.getCursorScreenPoint();
            const dx = now.x - drag.cursorX;
            const dy = now.y - drag.cursorY;
            if (!drag.moved
                && Math.abs(dx) < DRAG_START_PX && Math.abs(dy) < DRAG_START_PX) return;
            drag.moved = true;
            const pos = clampToScreen(drag.originX + dx, drag.originY + dy);
            ballWin.setPosition(pos.x, pos.y);
        }, DRAG_TICK_MS);
    }

    /* ---------- 数据 ---------- */

    function pushData() {
        const data = getData();
        for (const win of [ballWin, panelWin]) {
            if (win && !win.isDestroyed()) win.webContents.send("ov:ball:data", data);
        }
        return data;
    }

    /* ---------- 右键菜单 ---------- */

    function showContextMenu() {
        const menu = Menu.buildFromTemplate([
            { label: "打开主面板", click: () => { hidePanel(); showMain(); } },
            { label: "切换记忆归属…", click: () => showPanel() },
            { type: "separator" },
            // 调试入口：3D 桌宠出问题时右键能直接开 DevTools 看 Console
            { label: "打开调试窗口（DevTools）", click: () => {
                if (ballWin && !ballWin.isDestroyed()) ballWin.webContents.openDevTools({ mode: "detach" });
            } },
            { type: "separator" },
            { label: "隐藏悬浮球", click: () => hide() },
        ]);
        menu.popup({ window: ballWin || undefined });
    }

    /* ---------- 对外 ---------- */

    function create() {
        createBallWindow();
        createPanelWindow();
        // 万一光标拖出窗口导致 mouseup 丢失，失焦也算结束拖动
        if (ballWin) ballWin.on("blur", () => endDrag());
    }

    function destroy() {
        endDrag();
        stopOutsideWatch();
        hidePanel();
        if (panelWin && !panelWin.isDestroyed()) panelWin.destroy();
        if (ballWin && !ballWin.isDestroyed()) ballWin.destroy();
        panelWin = null;
        ballWin = null;
    }

    async function onSwitch(identity, switchOptions) {
        const result = await switchIdentity(identity, switchOptions);
        pushData();
        return result;
    }

    /** 光标相对宠物中心的偏移；超出跟随范围返回 null（头回正）。
     *  放在 ball 闭包里是因为要用 currentPosition()/screen，registerBallIpc 作用域拿不到。 */
    function lookOffset() {
        const { x, y } = currentPosition();
        const cursor = screen.getCursorScreenPoint();
        const dx = cursor.x - (x + BALL_W / 2);
        const dy = cursor.y - (y + BALL_H / 2);
        // TraeBao 行为：只在宠物附近一定范围内跟随，远了头回正
        const LOOK_RANGE = 220;
        if (Math.hypot(dx, dy) > LOOK_RANGE) return null;
        return [dx, dy];
    }

    return {
        create, destroy, show, hide, isVisible, pushData, stopOutsideWatch,
        startDrag, endDrag, showContextMenu, togglePanel, hidePanel, onSwitch, collapseIfOpen,
        lookOffset, BALL_W, BALL_H,
    };
}

/**
 * 注册悬浮球相关的 IPC。放在这个模块里，主进程只调用一次即可。
 *
 * deps: { ipcMain, getBall, setBall, ballData, applyIdentitySwitch, showMain }
 */
function registerBallIpc(deps) {
    const { ipcMain, getBall, ballData, applyIdentitySwitch, showMain, getJobResult, showDraft } = deps;
    ipcMain.handle("ov:ball:data", () => ballData());
    ipcMain.handle("ov:ball:jobResult", (_event, payload) =>
        ({ ok: true, result: typeof getJobResult === "function" ? getJobResult(payload && payload.id) : null }));
    // 桌宠眼神：返回光标相对宠物中心的像素偏移 [dx, dy]。
    // 3D renderer 的 setPointer 内部按屏幕坐标算朝向（Math.hypot>=8 才转），
    // 2D fallback 再按同样的偏移换算成 8 向 look/*.png。
    ipcMain.handle("ov:ball:look", () => {
        const b = getBall();
        if (!b || !b.isVisible()) return null;
        return b.lookOffset ? b.lookOffset() : null;
    });
    ipcMain.on("ov:ball:dragStart", () => { const b = getBall(); if (b) b.startDrag(); });
    ipcMain.on("ov:ball:dragEnd", (event) => {
        const b = getBall();
        event.returnValue = (b && b.endDrag()) || { click: false, handledPress: false };
    });
    ipcMain.on("ov:ball:togglePanel", () => { const b = getBall(); if (b) b.togglePanel(); });
    // 按下球：先收起面板（若开着），再开始跟踪拖动——一次调用完成，避免 press/dragStart 的竞态
    ipcMain.on("ov:ball:press", () => {
        const b = getBall();
        if (!b) return;
        b.collapseIfOpen();
        b.startDrag();
    });
    ipcMain.on("ov:ball:closePanel", () => { const b = getBall(); if (b) b.hidePanel(); });
    ipcMain.on("ov:ball:contextMenu", () => { const b = getBall(); if (b) b.showContextMenu(); });
    ipcMain.on("ov:ball:openMain", () => showMain());
    ipcMain.handle("ov:ball:openDraft", async (_event, payload) => {
        showMain();
        const id = payload && payload.id;
        const box = typeof getJobResult === "function" ? getJobResult(id) : null;
        const result = box && box.result;
        if (result && (result.content || (result.result && result.result.content))) {
            const d = result.result || result;
            showDraft({ name: d.title || d.name || "案例草稿", content: d.content || "",
                        case_uri: d.case_uri || "" });
        }
        return { ok: true };
    });
    ipcMain.handle("ov:ball:switch", async (_event, payload) => {
        const identity = String((payload && payload.identity) || "").trim();
        if (!identity) return { ok: false, error: "缺少 identity" };
        // 悬浮球特权：一键把三个客户端一起接管并切到新身份
        const result = await applyIdentitySwitch(identity, {
            ensureAll: Boolean(payload && payload.ensureAll),
        });
        const b = getBall();
        if (b) b.pushData();
        return result;
    });
    ipcMain.handle("ov:float:get", () => {
        const b = getBall();
        return { visible: Boolean(b && b.isVisible()) };
    });
    ipcMain.handle("ov:float:setVisible", (_event, payload) => {
        const visible = Boolean(payload && payload.visible);
        const b = getBall();
        if (!b) return { ok: false, visible: false };
        if (visible) b.show();
        else b.hide();
        return { ok: true, visible: b.isVisible() };
    });
}

module.exports = { createFloatball, registerBallIpc, BALL_W, BALL_H, PANEL_W, PANEL_H };
