/* 使用向导：动画式引导，带用户逐个浏览功能
 *
 * 设计：
 *   · 半透明遮罩 + 高亮框（spotlight）圈住目标元素
 *   · 提示气泡跟随目标定位，带淡入 + 轻微上浮动画
 *   · 每一步「切换视图 → 高亮目标 → 显示说明」，用户能看懂这个按钮是干嘛的
 *   · 跳过 / 下一步 / 上一步；Esc 退出
 *
 * 步骤定义只声明「去哪个页签、高亮哪个元素、讲什么」，不碰业务数据。
 */

(function () {
    "use strict";

    const STEPS = [
        {
            view: "providers", target: "#viewProviders .block-head",
            title: "供应商：你的 AI 工具都在这里",
            body: "这一页列出 Claude Code / Codex / DSH / WorkBuddy 等客户端。" +
                  "每个客户端能选模型、一键写入配置并开启代理。",
        },
        {
            view: "providers", target: "#providerBody",
            title: "选模型，开启代理",
            body: "点进任意客户端，勾选要用的模型，保存后 App 会把网关地址和你的钥匙写进本机配置。" +
                  "之后这个客户端的模型请求就会走 OpenViking 网关。",
        },
        {
            view: "skills", target: "#viewSkills .page-head",
            title: "技能：团队统一分发",
            body: "技能由 TeamAI 统一下发，开关可以决定每个技能装载到哪些客户端。" +
                  "本机没装 TeamAI 时，这里会给你三步安装引导。",
        },
        {
            view: "usage", target: "#viewUsage .usage-tabs",
            title: "统计：网关用量与诊断",
            body: "只统计经过 OpenViking 网关的请求：用量看请求数、缓存命中与成本；" +
                  "诊断看负载、并行会话峰值（同一分钟在途的会话数）、响应耗时、慢会话和异常。",
        },
        {
            view: "sessions", target: "#viewSessions .page-head",
            title: "会话：本机全量会话",
            body: "直接读本机 Agent 的会话文件：模型、token、成本（magpie 同源价目表）；" +
                  "按工作区目录分组，支持搜索 / 选择 / 回收站 / 本机对话正文。没走网关的会话也在这里。",
        },
        {
            view: "identity", target: "#viewIdentity .page-head",
            title: "身份：个人 / 团队钥匙",
            body: "这里决定当前生效的记忆归属。个人钥匙在你本机，团队钥匙由 App 从控制台拉取代管。",
        },
        {
            view: "guide", target: "#viewGuide .page-head",
            title: "使用说明：随时回看",
            body: "完整的图文步骤都在这里。有任何疑问，先翻这一页；" +
                  "想再走一遍本向导，点顶栏的 ✦ 按钮。",
        },
        {
            // 指向设置页里 EXE-Bao 那一行：用户点开就能自己开关
            view: "settings", target: "#exeBaoSetting",
            title: "EXE-Bao：桌面上陪着你的小机器人",
            body: "这里可以显示或隐藏 EXE-Bao。它在桌面上帮你做两件事：" +
                  "切换记忆归属（个人 / 团队，三个客户端同时生效），以及查看案例分享的进度。" +
                  "小球可以拖动，关掉主界面也常驻。",
        },
    ];

    let current = 0;
    let active = false;
    let deps = {};
    let finish = null;

    function $(id) { return document.getElementById(id); }
    function q(selector) { return document.querySelector(selector); }

    function start(onFinish) {
        if (active) return;
        active = true;
        current = 0;
        finish = onFinish || null;
        const overlay = $("wizardOverlay");
        if (!overlay) return;
        overlay.hidden = false;
        document.addEventListener("keydown", onKey);
        bindButtons();
        show(0);
    }

    function stop() {
        active = false;
        const overlay = $("wizardOverlay");
        if (overlay) overlay.hidden = true;
        document.removeEventListener("keydown", onKey);
        if (finish) { const callback = finish; finish = null; callback(); }
    }

    function onKey(event) {
        if (event.key === "Escape") stop();
        if (event.key === "ArrowRight") next();
        if (event.key === "ArrowLeft") previous();
    }

    function bindButtons() {
        const bind = (id, fn) => {
            const el = $(id);
            if (el && !el.dataset.bound) { el.addEventListener("click", fn); el.dataset.bound = "1"; }
        };
        bind("wizardNext", next);
        bind("wizardSkip", stop);
        // 上一步按钮动态创建（只在需要时）
    }

    function show(index) {
        if (index < 0 || index >= STEPS.length) { stop(); return; }
        current = index;
        const step = STEPS[index];
        if (deps.switchView) deps.switchView(step.view, false);

        // 让视图切换先渲染完，再定位高亮框
        requestAnimationFrame(() => requestAnimationFrame(() => locate(step)));

        const stepEl = $("wizardStep");
        const titleEl = $("wizardTitle");
        const bodyEl = $("wizardBody");
        const nextEl = $("wizardNext");
        if (stepEl) stepEl.textContent = `${index + 1} / ${STEPS.length}`;
        if (titleEl) titleEl.textContent = step.title;
        if (bodyEl) bodyEl.textContent = step.body;
        if (nextEl) nextEl.textContent = index === STEPS.length - 1 ? "完成" : "下一步";
    }

    function locate(step) {
        // 不再提层目标：改用遮罩挖洞（clip-path），避免 z-index 层叠上下文遮挡气泡
        document.querySelectorAll(".wizard-focus").forEach((node) => {
            node.classList.remove("wizard-focus");
        });
        const spotlight = $("wizardSpotlight");
        const tip = $("wizardTip");
        if (!spotlight || !tip) return;
        const target = q(step.target);
        let rect;
        if (target) {
            rect = target.getBoundingClientRect();
        } else if (step.fallback) {
            // 目标在主界面 DOM 之外（如独立窗口的悬浮球）→ 按比例圈出屏幕角落
            const box = step.fallback;
            rect = {
                left: Math.round(window.innerWidth * box.left),
                top: Math.round(window.innerHeight * box.top),
                width: Math.round(window.innerWidth * box.width),
                height: Math.round(window.innerHeight * box.height),
            };
        } else {
            // 兜底：高亮整块内容区
            rect = { left: 300, top: 100, width: 520, height: 360 };
        }
        const pad = 8;
        const left = Math.max(8, rect.left - pad);
        const top = Math.max(8, rect.top - pad);
        const width = Math.min(window.innerWidth - left - 8, rect.width + pad * 2);
        const height = Math.min(window.innerHeight - top - 8, rect.height + pad * 2);

        spotlight.style.left = `${left}px`;
        spotlight.style.top = `${top}px`;
        spotlight.style.width = `${width}px`;
        spotlight.style.height = `${height}px`;
        // 四个挡板只压暗「框外」区域，框内完全透明（原色）。
        // 气泡是 overlay 的兄弟节点且 z-index 最高，不会被任何业务元素遮挡。
        const shade = (id, sLeft, sTop, sWidth, sHeight) => {
            const el = $(id);
            if (!el) return;
            el.style.left = `${sLeft}px`;
            el.style.top = `${sTop}px`;
            el.style.width = `${Math.max(0, sWidth)}px`;
            el.style.height = `${Math.max(0, sHeight)}px`;
        };
        const vw = window.innerWidth, vh = window.innerHeight;
        shade("wzShadeTop", 0, 0, vw, top);
        shade("wzShadeBottom", 0, top + height, vw, vh - (top + height));
        shade("wzShadeLeft", 0, top, left, height);
        shade("wzShadeRight", left + width, top, vw - (left + width), height);

        // 气泡放到框外：优先右侧，其次下方，最后上方。不遮挡高亮内容。
        // 气泡宽度按「可用空白」自适应：优先右侧剩余空间，不够就用下方/上方
        const rightRoom = window.innerWidth - (left + width) - 24;
        const belowRoom = window.innerHeight - (top + height) - 24;
        let tipTop, tipLeft;
        if (rightRoom >= 210) {
            // 右侧放得下：气泡窄一点，完全在框外
            const tipWidth = Math.min(340, rightRoom);
            tip.style.width = `${tipWidth}px`;
            tipLeft = left + width + 16;
            tipTop = Math.max(12, Math.min(top, window.innerHeight - 200));
        } else if (belowRoom >= 160) {
            const tipWidth = Math.min(440, window.innerWidth - 32);
            tip.style.width = `${tipWidth}px`;
            tipTop = top + height + 16;
            tipLeft = Math.max(12, Math.min(left, window.innerWidth - tipWidth - 12));
        } else {
            // 上下都不够：气泡盖在框上方但贴顶，尽量少遮挡（按钮仍可点）
            const tipWidth = Math.min(440, window.innerWidth - 32);
            tip.style.width = `${tipWidth}px`;
            tipTop = Math.max(12, top - 200 - 16);
            tipLeft = Math.max(12, window.innerWidth - tipWidth - 12);
        }
        tip.style.left = `${tipLeft}px`;
        tip.style.top = `${tipTop}px`;
        tip.classList.remove("is-in");
        void tip.offsetWidth;
        tip.classList.add("is-in");
    }

    function next() {
        if (current >= STEPS.length - 1) { stop(); return; }
        show(current + 1);
    }

    function previous() {
        if (current <= 0) return;
        show(current - 1);
    }

    window.OVWizard = {
        init(injected) { deps = injected || {}; },
        start,
        stop,
        get active() { return active; },
    };
})();
