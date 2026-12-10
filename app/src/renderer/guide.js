/* 使用说明页：7 步图文，静态内容，无 IPC 依赖。 */
(function () {
    const STEPS = [
        {
            img: "assets/guide/step1-overview.png",
            title: "1. 认识主界面",
            text: "打开 App 后看到的主面板。左侧/顶栏是四个菜单：供应商、技能、身份、设置。首次使用请按下面顺序走一遍。",
        },
        {
            img: "assets/guide/step2-login.png",
            title: "2. 绑定身份",
            text: "首次启动会进入身份绑定页。填入两把钥匙：网关钥匙（ovgw_ 开头，用来认你是谁）与厂商钥匙（sk- 开头，用来调用模型）。两把都只存在本机，不会上传控制台。绑定后 App 会自动识别你的身份与所属团队。",
        },
        {
            img: "assets/guide/step3-refresh-models.png",
            title: "3. 刷新模型目录",
            text: "绑定成功后进入供应商页。点「刷新模型目录」，从 OpenViking 网关拉取当前可用的模型列表。首次进来如果某个供应商没有模型，直接点进它的详情页，点里面的「刷新模型目录」即可，不用返回首页；详情页顶部也有「刷新目录」，随时可以重拉。",
        },
        {
            img: "assets/guide/step4-save-enable.png",
            title: "4. 选模型并开启代理",
            text: "在每个供应商的详情页勾选要用的模型，点「保存配置并开启」，App 会把配置写到本机对应客户端，然后自动回到供应商列表。注意：DSH 在开启代理后，还需要在 DSH 里手动把 openviking 供应商的模型切换成你选的那个。",
        },
        {
            img: "assets/guide/step5-skills.png",
            title: "5. 技能（TeamAI）",
            text: "技能页展示由 TeamAI 统一分发的技能，开关可以决定某个技能装载到哪些客户端。如果本机还没接入 TeamAI，页面会显示三步安装引导，也能一键安装。",
        },
        {
            img: "assets/guide/step6-identity-switch.png",
            title: "6. 切换记忆归属",
            text: "在「身份」页可以切换记忆归属：个人空间（只有你能读）或团队空间（团队成员共享）。切换时，当前正在代理的客户端会换成对应身份的钥匙；没有开启的客户端不会被动。",
        },
        {
            img: "assets/guide/step7-floatball.png",
            title: "7. 悬浮球快捷切换",
            text: "开启桌面悬浮小球后，不用打开主界面也能快速切换记忆归属。小球常驻桌面，点开就是当前身份与可切换的团队列表。",
        },
    ];

    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function render() {
        const box = document.getElementById("guideSteps");
        if (!box || box.dataset.rendered) return;
        box.innerHTML = STEPS.map((s, i) => `
            <section class="guide-item">
                <div class="guide-item-head">
                    <span class="guide-num">${i + 1}</span>
                    <h3>${esc(s.title)}</h3>
                </div>
                <p class="guide-text">${esc(s.text)}</p>
                <figure class="guide-figure">
                    <img src="${esc(s.img)}" alt="${esc(s.title)}" loading="lazy">
                    <figcaption>点击图片可放大查看</figcaption>
                </figure>
            </section>`).join("");
        // CSP 是 script-src 'self'，内联 onclick 会被拦，必须用 addEventListener
        box.querySelectorAll(".guide-figure img").forEach((img) => {
            img.addEventListener("click", () => {
                const viewer = document.createElement("div");
                viewer.className = "guide-viewer";
                viewer.innerHTML = `<img src="${img.getAttribute("src")}" alt="放大预览">`;
                viewer.addEventListener("click", () => viewer.remove());
                document.body.appendChild(viewer);
            });
        });
        box.dataset.rendered = "1";
    }

    window.OVGuide = { render };
})();
