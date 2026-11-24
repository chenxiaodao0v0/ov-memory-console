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
    let keyword = "";

    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    /** 技能行：名字 + 描述 + 安装情况 + 开关 */
    function rowHtml(skill) {
        const installed = skill.installedCount;
        const total = (cached && cached.targets ? cached.targets.length : 8);
        const badge = skill.excluded
            ? '<span class="badge warn">已取消载入</span>'
            : (installed === total
                ? '<span class="badge ok">全部已装</span>'
                : `<span class="badge">${installed}/${total} 已装</span>`);
        return `<div class="skill-row${skill.excluded ? " is-off" : ""}" data-skill="${esc(skill.name)}">
            <div class="skill-main">
                <div class="skill-line">
                    <span class="skill-name">${esc(skill.name)}</span>
                    ${badge}
                </div>
                <div class="skill-desc">${esc(skill.description || "（无描述）")}</div>
            </div>
            <div class="skill-actions">
                <button class="btn btn-sm" data-skill-open="${esc(skill.name)}">详情</button>
                <button class="switch${skill.excluded ? "" : " on"}" data-toggle="${esc(skill.name)}"
                        role="switch" aria-checked="${skill.excluded ? "false" : "true"}"
                        title="${skill.excluded ? "当前不载入，点一下恢复" : "当前载入中，点一下取消"}">
                    <span class="switch-knob"></span>
                </button>
            </div>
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
            btn.addEventListener("click", () => showDetail(btn.dataset.skillOpen));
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
            summary.innerHTML = `<b>${total}</b> 个技能 · <b>${clients}</b> 个客户端`
                + ` · 已取消 <b>${off}</b> 个`;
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

    /** 详情：展开 SKILL.md 与文件清单 */
    async function showDetail(name) {
        const viewer = $("skillViewer");
        if (!viewer) return;
        viewer.hidden = false;
        viewer.innerHTML = '<div class="empty">加载中…</div>';
        try {
            const data = await window.ovAgent.readSkill(name);
            if (!data.ok) {
                viewer.innerHTML = `<div class="notice err">${esc(data.error)}</div>`;
                return;
            }
            const files = (data.files || []).map((f) => `<span class="skill-file">${esc(f)}</span>`).join("");
            viewer.innerHTML = `
                <div class="viewer-head">
                    <span class="mono">${esc(data.name)}/SKILL.md</span>
                    <span class="skill-file-count">${(data.files || []).length} 项</span>
                    <button class="btn btn-sm" id="skillViewerClose">关闭</button>
                </div>
                <div class="skill-files">${files}</div>
                <pre class="viewer-body">${esc(data.content)}</pre>`;
            $("skillViewerClose").addEventListener("click", () => { viewer.hidden = true; });
            viewer.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } catch (error) {
            viewer.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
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
