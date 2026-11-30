/* 技能页：管理 teamai 分发给各 AI 客户端的 skill
 *
 * 两个操作语义不同，页面必须讲清楚：
 *   开关      = 即时生效。同时改 teamai 的排除列表（配置）和各客户端目录（文件），
 *               不跑 pull，一两秒完成。
 *   完整同步  = 跑 teamai pull。拉团队最新资产，同步 docs / learnings / 全部技能，
 *               几分钟。日常改开关不需要点。
 *
 * 为什么开关要同时改两边：只删文件，下次 pull 会装回来；只改配置，文件还在，
 * 用户以为没生效。
 */

(function () {
    const $ = (id) => document.getElementById(id);

    let cached = null;          // 最近一次 listSkills 结果
    let lastInstall = null;     // 最近一次一键安装的结果（重建引导卡片时保留）
    let installProgress = {};   // 安装中每步的实时状态：{ stepIndex: "running"|"ok"|"fail" }
    let keyword = "";

    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    /** 技能条目：折叠行 + 紧跟其后的展开区（详情就地展开，不再跑到页面最下方） */
    function rowHtml(skill) {
        const installed = skill.installedCount;
        const total = (cached && cached.targets ? cached.targets.length : 5);
        const badge = skill.excluded
            ? '<span class="badge warn">已取消载入</span>'
            : (installed === total
                ? '<span class="badge ok">全部已装</span>'
                : `<span class="badge">${installed}/${total} 已装</span>`);
        return `<div class="skill-item${skill.excluded ? " is-off" : ""}" data-item="${esc(skill.name)}">
            <div class="skill-row">
                <div class="skill-main">
                    <div class="skill-line">
                        <span class="skill-name">${esc(skill.name)}</span>
                        ${badge}
                    </div>
                    <div class="skill-desc">${esc(skill.description || "（无描述）")}</div>
                </div>
                <div class="skill-actions">
                    <button class="btn btn-sm skill-open" data-skill-open="${esc(skill.name)}" aria-expanded="false">详情</button>
                    <button class="switch${skill.excluded ? "" : " on"}" data-toggle="${esc(skill.name)}"
                            role="switch" aria-checked="${skill.excluded ? "false" : "true"}"
                            title="${skill.excluded ? "当前不载入，点一下恢复" : "当前载入中，点一下取消"}">
                        <span class="switch-knob"></span>
                    </button>
                </div>
            </div>
            <div class="skill-detail" hidden></div>
        </div>`;
    }

    function filtered() {
        const list = (cached && cached.skills) || [];
        const want = keyword.trim().toLowerCase();
        if (!want) return list;
        return list.filter((item) =>
            `${item.name} ${item.title} ${item.description}`.toLowerCase().includes(want));
    }

    function renderList() {
        const box = $("skillList");
        if (!box) return;
        const list = filtered();
        if (!list.length) {
            box.innerHTML = `<div class="empty">${keyword ? "没有匹配的技能" : "还没有技能数据"}</div>`;
            return;
        }
        box.innerHTML = list.map(rowHtml).join("");
        bindRows();
        restoreOpen();
    }

    function bindRows() {
        const box = $("skillList");
        box.querySelectorAll("[data-toggle]").forEach((btn) => {
            btn.addEventListener("click", () => {
                // 开关语义：亮着=正在载入；点一下变成不载入（加入排除列表）
                const willEnable = !btn.classList.contains("on");
                toggle(btn.dataset.toggle, willEnable);
            });
        });
        // 属性名带 skill 前缀：供应商列表也用了 data-open，混用会互相点错
        box.querySelectorAll("[data-skill-open]").forEach((btn) => {
            btn.addEventListener("click", () => toggleDetail(btn.dataset.skillOpen));
        });
    }

    /** 更新顶部统计 */
    function refreshSummary() {
        if (!cached) return;
        const total = cached.total || 0;
        const off = (cached.skills || []).filter((s) => s.excluded).length;
        const clients = (cached.targets || []).length;
        const summary = $("skillSummary");
        if (summary) {
            summary.innerHTML = `<span class="stat"><b>${total}</b> 个技能</span>`
                + `<span class="stat"><b>${clients}</b> 个客户端</span>`
                + (off ? `<span class="stat is-off">已取消 <b>${off}</b> 个</span>` : "");
        }
    }

    /**
     * TeamAI 未接入时的引导卡片。
     * 不再只丢一句"读不到团队技能目录：<路径>"——同事看不懂，也不知道怎么办。
     */
    function renderInstallGuide(state) {
        const box = $("skillList");
        if (!box) return;
        const steps = (state.steps || []).map((s) => `
            <div class="guide-step">
                <div class="guide-step-title">${esc(s.title)}</div>
                <div class="guide-step-body">
                    <code>${esc(s.cmd)}</code>
                    <button class="btn btn-sm guide-copy" data-cmd="${esc(s.cmd)}">复制</button>
                </div>
            </div>`).join("");
        const notInstalled = state.state === "not-installed";
        const supported = state.supported !== false;
        box.innerHTML = `
            <div class="teamai-guide">
                <div class="teamai-guide-head">
                    <span class="teamai-guide-icon">!</span>
                    <div>
                        <div class="teamai-guide-title">这台电脑还没接入 TeamAI</div>
                        <div class="teamai-guide-sub">${notInstalled
                            ? "技能由 TeamAI 统一分发，没有它技能页无法使用。按下面三步接入即可。"
                            : "TeamAI 命令在，但团队仓库还没初始化。执行第 3 步即可。"}</div>
                    </div>
                </div>
                <div class="teamai-guide-steps">${steps}</div>
                ${supported
                    ? `<div class="teamai-install-progress" id="teamaiInstallProgress"></div>
                       <div class="teamai-guide-actions">
                           <button class="btn btn-primary" id="teamaiInstallBtn">一键安装</button>
                           <span class="hint" id="teamaiInstallHint">安装会执行上面的命令，可能需要几分钟；请确保已连公司内网。</span>
                       </div>
                       <div class="teamai-install-result" id="teamaiInstallResult"></div>`
                    : `<div class="teamai-guide-sub">当前仅支持 Windows，请在 Windows 电脑上按上面步骤手动安装。</div>`}
            </div>`;

        box.querySelectorAll("[data-cmd]").forEach((btn) => {
            btn.addEventListener("click", async () => {
                const cmd = btn.dataset.cmd || "";
                try {
                    await navigator.clipboard.writeText(cmd);
                    btn.textContent = "已复制";
                    setTimeout(() => { btn.textContent = "复制"; }, 1500);
                } catch (error) {
                    btn.textContent = "复制失败";
                }
            });
        });
        const installBtn = $("teamaiInstallBtn");
        if (installBtn) installBtn.addEventListener("click", runInstall);
        renderInstallResult();
    }

    /** 安装中的实时进度条：每步一个圆点，跑完一步点亮一步 */
    function renderProgress() {
        const box = $("teamaiInstallProgress");
        if (!box) return;
        const labels = ["安装 CLI", "指向 GitLab", "初始化"];
        const icons = { running: "◐", ok: "✓", fail: "✗" };
        box.innerHTML = labels.map((label, i) => {
            const status = installProgress[i] || "";
            return `<span class="progress-step ${status}">
                <span class="progress-dot">${icons[status] || "○"}</span>
                <span class="progress-label">${esc(label)}</span>
            </span>`;
        }).join('<span class="progress-line"></span>');
    }

    /** 把安装结果按步骤列出来——之前只改一句 hint，界面看不出发生了什么 */
    function renderInstallResult() {
        const box = $("teamaiInstallResult");
        if (!box) return;
        if (!lastInstall) { box.innerHTML = ""; return; }
        const rows = (lastInstall.results || []).map((r) => {
            const detail = r.ok ? (r.output || "完成") : (r.error || "失败");
            const short = detail.length > 220 ? detail.slice(0, 220) + "…" : detail;
            return `<div class="install-row${r.ok ? "" : " is-err"}">
                <span class="install-flag">${r.ok ? "✓" : "✗"}</span>
                <span class="install-name">${esc(r.title || r.cmd || "")}</span>
                <span class="install-detail">${esc(short)}</span>
            </div>`;
        }).join("");
        box.innerHTML = `<div class="install-summary${lastInstall.ok ? " is-ok" : " is-err"}">
                ${lastInstall.ok ? "全部步骤执行完成" : "安装未完成：" + esc(lastInstall.error || "有步骤失败")}
            </div>${rows}`;
    }

    /** 一键安装：调主进程跑三条命令，逐步展示结果 */
    async function runInstall() {
        const btn = $("teamaiInstallBtn");
        const hint = $("teamaiInstallHint");
        if (!btn || btn.disabled) return;
        btn.disabled = true;
        btn.textContent = "安装中…";
        if (hint) hint.textContent = "正在执行安装命令，可能需要几分钟，请不要关闭 App…";
        lastInstall = null;
        installProgress = {};
        renderProgress();
        const resultBox = $("teamaiInstallResult");
        if (resultBox) resultBox.innerHTML = "";
        // 订阅主进程流式进度：每完成一步立即点亮，不用等全部跑完
        const off = window.ovAgent.onTeamaiInstallProgress((p) => {
            installProgress[p.step] = p.status;
            renderProgress();
        });
        try {
            const result = await window.ovAgent.teamaiInstall();
            lastInstall = result || { ok: false, error: "没有收到安装结果" };
            renderInstallResult();
            if (hint) {
                hint.textContent = lastInstall.ok
                    ? "安装完成，正在检查技能仓库…"
                    : "安装未完成，请看下面的逐步结果";
            }
            if (lastInstall.ok) await load();
        } catch (error) {
            lastInstall = { ok: false, error: error.message, results: [] };
            renderInstallResult();
            if (hint) hint.textContent = "安装失败：" + error.message;
        } finally {
            off();   // 退订进度监听，避免下次点击重复订阅
            if (btn) { btn.disabled = false; btn.textContent = "一键安装"; }
        }
    }
    async function load() {
        const box = $("skillList");
        // 首次进入才显示「加载中」；刷新时保留旧列表（否则每次切换开关都会闪白）
        if (box) {
            if (!cached) {
                box.innerHTML = '<div class="empty">加载中…</div>';
            } else {
                box.classList.add("is-loading");
            }
        }
        // 先检测 TeamAI 是否接入；没接入就显示引导卡片，不去读技能目录
        try {
            const install = await window.ovAgent.teamaiInstallState();
            if (install && install.state && install.state !== "ready") {
                if (box) box.classList.remove("is-loading");
                renderInstallGuide(install);
                if ($("skillSummary")) $("skillSummary").innerHTML = "";
                return;
            }
        } catch (error) { /* 检测接口不可用时继续走老逻辑 */ }

        try {
            cached = await window.ovAgent.listSkills();
        } catch (error) {
            if (box) {
                box.classList.remove("is-loading");
                box.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
            }
            return;
        }
        if (box) box.classList.remove("is-loading");
        if (!cached || !cached.ok) {
            if (box) {
                box.innerHTML = `<div class="notice err">${esc((cached && cached.error) || "读取失败")}</div>`;
            }
            return;
        }
        renderList();
        refreshSummary();
    }

    /** 切换某个技能的载入状态（改的是配置，不是文件） */
    async function toggle(name, enabled) {
        const hint = $("skillHint");
        if (hint) hint.textContent = `正在${enabled ? "恢复" : "取消"} ${name} …`;
        try {
            const result = await window.ovAgent.setSkillEnabled({ name, enabled });
            if (!result.ok) {
                if (hint) hint.textContent = `失败：${result.error}`;
                await load();          // 把开关状态拉回真实值
                return;
            }
            const synced = (result.synced || []).length;
            const skipped = (result.skipped || []).length;
            if (hint) {
                hint.textContent = enabled
                    ? `已恢复载入 ${name}：装到 ${synced} 个客户端`
                        + (skipped ? `（${skipped} 个本来就有或跳过）` : "")
                    : `已取消载入 ${name}：从 ${synced} 个客户端移除`
                        + (skipped ? `（${skipped} 个本来就没有或跳过）` : "");
                if (result.syncError) hint.textContent += ` · ${result.syncError}`;
            }
            await load();
        } catch (error) {
            if (hint) hint.textContent = `失败：${error.message}`;
        }
    }

    /**
     * 完整同步：跑 teamai pull。
     *
     * 开关是即时生效的（改配置 + 直接动目录），所以这里不是"应用改动"，
     * 而是"拉一次团队最新资产并修正所有不一致"。会同步 docs / learnings / 全部 skill。
     */
    async function apply() {
        const btn = $("skillApplyBtn");
        const hint = $("skillHint");
        const ok = window.confirm(
            "会运行 teamai pull：拉取团队最新资产，同步 docs、learnings 和全部技能。\n\n" +
            "比逐个开关慢很多，日常改开关不需要点这个。继续？");
        if (!ok) return;
        btn.disabled = true;
        const original = btn.textContent;
        btn.textContent = "同步中…";
        if (hint) hint.textContent = "正在运行 teamai pull，可能要一会儿…";
        try {
            const result = await window.ovAgent.applySkills();
            if (hint) {
                hint.textContent = result.ok
                    ? "完整同步完成。"
                    : `同步失败：${result.error}`;
            }
            await load();
        } catch (error) {
            if (hint) hint.textContent = `同步失败：${error.message}`;
        } finally {
            btn.textContent = original;
            btn.disabled = false;
        }
    }

    /** 同一时间只展开一条，回到顶部时不会看到一堆错位的面板 */
    let openName = "";
    /** 详情 HTML 缓存：列表重渲染后恢复展开时不用重新读文件 */
    const detailCache = new Map();

    /** 列表重渲染后把之前展开的那条恢复成展开态 */
    function restoreOpen() {
        if (!openName) return;
        const item = itemOf(openName);
        if (!item) { openName = ""; return; }
        const panel = item.querySelector(".skill-detail");
        const btn = item.querySelector("[data-skill-open]");
        item.classList.add("is-open");
        if (btn) { btn.textContent = "收起"; btn.setAttribute("aria-expanded", "true"); }
        panel.hidden = false;
        const html = detailCache.get(openName);
        if (html) { panel.innerHTML = html; panel.dataset.loaded = "1"; }
        else { loadDetail(openName, panel); }
    }

    function itemOf(name) {
        const box = $("skillList");
        return box ? box.querySelector(`[data-item="${CSS.escape(name)}"]`) : null;
    }

    /** 就地展开/收起某条技能的详情 */
    function toggleDetail(name) {
        const item = itemOf(name);
        if (!item) return;
        const panel = item.querySelector(".skill-detail");
        const btn = item.querySelector("[data-skill-open]");
        const expanded = !panel.hidden;
        if (expanded) {
            panel.hidden = true;
            item.classList.remove("is-open");
            if (btn) { btn.textContent = "详情"; btn.setAttribute("aria-expanded", "false"); }
            openName = "";
            return;
        }
        // 收起其它已展开的
        if (openName && openName !== name) {
            const prev = itemOf(openName);
            if (prev) {
                const p = prev.querySelector(".skill-detail");
                if (p) p.hidden = true;
                prev.classList.remove("is-open");
                const b = prev.querySelector("[data-skill-open]");
                if (b) { b.textContent = "详情"; b.setAttribute("aria-expanded", "false"); }
            }
        }
        openName = name;
        item.classList.add("is-open");
        if (btn) { btn.textContent = "收起"; btn.setAttribute("aria-expanded", "true"); }
        panel.hidden = false;
        if (!panel.dataset.loaded) loadDetail(name, panel);
    }

    /** 读 SKILL.md 并渲染成 HTML（不用原文 <pre>，按 Markdown 排版） */
    async function loadDetail(name, panel) {
        panel.innerHTML = '<div class="skill-detail-loading">加载中…</div>';
        try {
            const data = await window.ovAgent.readSkill(name);
            if (!data.ok) {
                panel.innerHTML = `<div class="notice err">${esc(data.error)}</div>`;
                return;
            }
            const files = (data.files || []).map((f) => `<span class="skill-file">${esc(f)}</span>`).join("");
            const rendered = (window.OVMarkdown && window.OVMarkdown.render)
                ? window.OVMarkdown.render(data.content || "")
                : `<pre class="md-pre"><code>${esc(data.content || "")}</code></pre>`;
            panel.innerHTML = `
                <div class="skill-detail-head">
                    <span class="skill-detail-path">${esc(data.name)}/SKILL.md</span>
                    <span class="skill-detail-count">${(data.files || []).length} 个文件</span>
                </div>
                ${files ? `<div class="skill-files">${files}</div>` : ""}
                <div class="md-body">${rendered}</div>`;
            panel.dataset.loaded = "1";
            detailCache.set(name, panel.innerHTML);
        } catch (error) {
            panel.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
        }
    }

    /** 页面渲染入口，由 shell.js 调用 */
    function mount() {
        const search = $("skillSearch");
        if (search && !search.dataset.bound) {
            search.dataset.bound = "1";
            search.addEventListener("input", () => {
                keyword = search.value;
                renderList();
            });
        }
        const applyBtn = $("skillApplyBtn");
        if (applyBtn && !applyBtn.dataset.bound) {
            applyBtn.dataset.bound = "1";
            applyBtn.addEventListener("click", apply);
        }
        const reload = $("skillReloadBtn");
        if (reload && !reload.dataset.bound) {
            reload.dataset.bound = "1";
            reload.addEventListener("click", load);
        }
        load();
    }

    window.OVSkills = { mount };
})();
