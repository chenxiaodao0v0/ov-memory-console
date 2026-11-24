/* 设置页：布局切换状态、悬浮球开关、只读信息展示
 *
 * 从 shell.js 拆出来，避免主文件无限膨胀；对外只挂一个 window.OVSettings。
 */
(function () {
    const $ = (id) => document.getElementById(id);

    function renderSettings(state) {
        const config = state.config || {};
        const info = state.appInfo || {};
        $("settingConsole").textContent = config.consoleUrl || "—";
        $("settingPath").textContent = info.configPath || "—";
        const on = config.floatVisible !== false;
        document.querySelectorAll("#floatSwitch button").forEach((btn) => {
            btn.classList.toggle("on", (btn.dataset.float === "on") === on);
        });
    }

    /** 显示 / 隐藏桌面悬浮球。 */
    async function setFloatVisible(visible, state) {
        const result = await window.ovAgent.setFloatVisible({ visible });
        state.config = { ...(state.config || {}), floatVisible: Boolean(result && result.visible) };
        renderSettings(state);
    }

    window.OVSettings = { renderSettings, setFloatVisible };
})();
