/* 高级加载动画：精密仪器感的旋转环 + 呼吸核心 + 反向弧段。
 *
 * 仅用 transform/opacity（GPU 加速）；prefers-reduced-motion 降级为静态。
 * 用法：<div class="ov-loader" data-tone="cool|warm">
 *         <div class="ov-loader-orbit"><span class="ov-loader-arc a"></span><span class="ov-loader-arc b"></span></div>
 *         <span class="ov-loader-core"></span>
 *       </div>
 *       <p class="ov-loader-label">加载中…</p>
 */

(function () {
    function svg() {
        return `<svg class="ov-loader-svg" viewBox="0 0 64 64" aria-hidden="true">
            <circle class="ov-loader-track" cx="32" cy="32" r="26"/>
            <circle class="ov-loader-sweep" cx="32" cy="32" r="26"/>
        </svg>`;
    }

    /** 生成一段完整加载动画 HTML。label 可选，tone 区分冷/暖主题。 */
    function html(label, tone) {
        return `<div class="ov-loader-wrap" data-tone="${tone || "cool"}">
            <div class="ov-loader">
                ${svg()}
                <span class="ov-loader-core"></span>
                <span class="ov-loader-spark s1"></span>
                <span class="ov-loader-spark s2"></span>
            </div>
            ${label ? `<p class="ov-loader-label">${label}</p>` : ""}
        </div>`;
    }

    window.OVLoader = { html };
})();
