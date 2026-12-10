/* 案例分享页：列出本人个人空间的案例/经验，支持两种分享方式。
 *
 *  - 分享原件：把记忆副本写到全员共享区（不经大模型）
 *  - 提炼并分享：案例 + 关联 experience 交给大模型生成新文档（后台任务）
 * 只显示个人记忆、只分享个人记忆——服务端从 apply_token 反查 user 并校验 URI。
 */

(function () {
    const PAGE = 10;

    const state = {
        page: 1,
        q: "",
        data: null,
        busy: false,
        prefix: "",
    };

    const $ = (id) => document.getElementById(id);

    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function setHint(text, cls) {
        const hint = $("shareHint");
        if (!hint) return;
        hint.textContent = text || "";
        hint.className = "share-hint" + (cls ? " " + cls : "");
        hint.hidden = !text;              // 空提示不占位，工具栏与列表间距稳定
    }

    async function load({ refresh = false } = {}) {
        if (state.busy) return;
        state.busy = true;
        setHint("正在读取案例目录…");
        // 首次加载（还没有数据）时列表区放动画，避免空白闪烁
        if (!state.data) {
            const box = $("shareList");
            if (box) box.innerHTML = window.OVLoader.html("正在读取案例目录", "warm");
        }
        try {
            const result = await window.ovAgent.shareCases({
                page: state.page, size: PAGE, q: state.q, refresh, prefix: state.prefix,
            });
            if (!result || !result.ok) {
                state.data = null;
                setHint((result && result.error) || "加载失败", "err-text");
                render();
                return;
            }
            // IPC 返回的是 { ok, status, body }，真正的案例列表在 body 里
            state.data = result.body || result;
            setHint("");
            render();
        } catch (error) {
            state.data = null;
            setHint(error.message || "加载失败", "err-text");
            render();
        } finally {
            state.busy = false;
        }
    }

    function caseRow(item) {
        const name = item.name || (item.uri || "").split("/").pop();
        return `<div class="share-row">
            <div class="share-row-main">
                <div class="share-row-name" data-detail="${esc(item.uri)}" title="点击查看案例详情">${esc(name)}</div>
                <div class="share-row-meta">
                    ${esc(item.signature || "")}
                    ${item.linked_count ? `<span class="share-linked">关联经验 ${item.linked_count}</span>` : ""}
                    ${item.shared ? `<span class="share-badge">已分享</span>` : ""}
                </div>
            </div>
            <div class="share-row-actions">
                <button class="btn btn-sm" data-original="${esc(item.uri)}">分享原件</button>
                <button class="btn btn-sm btn-primary" data-distill="${esc(item.uri)}">提炼并分享</button>
            </div>
        </div>`;
    }

    /** 有团队前缀才显示筛选器；团队 chip 传前缀（如 team-console-verify） */
    function renderFilter() {
        const bar = $("shareFilter");
        const chips = $("shareTeamChips");
        if (!bar || !chips) return;
        const prefixes = (state.data && state.data.prefixes) || [];
        bar.hidden = prefixes.length === 0;   // 没有团队前缀的人看不到筛选器
        chips.innerHTML = prefixes.map((p) =>
            `<button class="share-filter-chip" data-team="${esc(p)}">${esc(p.replace(/^team-/, ""))}</button>`).join("");
        bar.querySelectorAll("[data-team]").forEach((btn) => {
            btn.classList.toggle("on", btn.dataset.team === state.prefix);
            btn.addEventListener("click", () => {
                state.prefix = btn.dataset.team;
                state.page = 1;
                load();
            });
        });
    }
    function render() {
        renderFilter();
        const box = $("shareList");
        if (!box) return;
        const items = (state.data && state.data.cases) || [];
        const total = (state.data && state.data.total) || 0;
        const pages = Math.max(1, Math.ceil(total / PAGE));
        if (!items.length) {
            box.innerHTML = `<div class="empty">${state.q ? "没有匹配的记忆" : "个人空间还没有案例或经验"}</div>`;
        } else {
            box.innerHTML = items.map(caseRow).join("");
            box.querySelectorAll("[data-detail]").forEach((el) => {
                el.addEventListener("click", () => openDetail(el.dataset.detail));
            });
            box.querySelectorAll("[data-original]").forEach((btn) => {
                btn.addEventListener("click", () => shareOriginal(btn.dataset.original));
            });
            box.querySelectorAll("[data-distill]").forEach((btn) => {
                btn.addEventListener("click", () => shareDistill(btn.dataset.distill));
            });
        }
        const pager = $("sharePager");
        if (pager) {
            pager.innerHTML = `第 ${state.page} / ${pages} 页 · 共 ${total} 条
                <button class="btn btn-sm" id="sharePrev" ${state.page <= 1 ? "disabled" : ""}>上一页</button>
                <button class="btn btn-sm" id="shareNext" ${state.page >= pages ? "disabled" : ""}>下一页</button>`;
            const prev = $("sharePrev"), next = $("shareNext");
            if (prev) prev.addEventListener("click", () => { state.page -= 1; load(); });
            if (next) next.addEventListener("click", () => { state.page += 1; load(); });
        }
    }

    async function withBusy(btn, fn) {
        if (state.busy) return;
        state.busy = true;
        const original = btn.textContent;
        btn.disabled = true;
        btn.textContent = "处理中…";
        try {
            await fn();
        } finally {
            btn.disabled = false;
            btn.textContent = original;
            state.busy = false;
        }
    }

    /** 打开案例详情抽屉：正文用 markdown.js 渲染，关联经验名单独列出 */
    async function openDetail(uri) {
        const mask = $("caseDrawerMask");
        if (!mask) return;
        mask.hidden = false;
        $("caseDrawerBody").innerHTML = window.OVLoader.html("正在读取案例正文", "warm");
        $("caseDrawerTitle").textContent = "案例详情";
        $("caseDrawerMeta").textContent = "";
        try {
            const result = await window.ovAgent.shareContent({ uri });
            if (!result || !result.ok) {
                $("caseDrawerBody").innerHTML = `<div class="empty">${esc((result && result.error) || "加载失败")}</div>`;
                return;
            }
            const d = result.body || result;
            $("caseDrawerTitle").textContent = d.name || "案例详情";
            $("caseDrawerMeta").textContent = d.linked && d.linked.length
                ? `关联经验 ${d.linked.length} 条 · ${d.chars || 0} 字`
                : `${d.chars || 0} 字`;
            const body = $("caseDrawerBody");
            if (window.OVMarkdown && window.OVMarkdown.render) {
                body.innerHTML = window.OVMarkdown.render(d.content || "");
            } else {
                body.textContent = d.content || "";
            }
            if (d.linked && d.linked.length) {
                const tail = document.createElement("div");
                tail.className = "case-linked";
                tail.innerHTML = "<b>关联经验</b> " + d.linked.map((n) => esc(n)).join(" · ");
                body.appendChild(tail);
            }
        } catch (error) {
            $("caseDrawerBody").innerHTML = `<div class="empty">${esc(error.message || "加载失败")}</div>`;
        }
    }

    function closeDetail() {
        const mask = $("caseDrawerMask");
        if (mask) mask.hidden = true;
    }
    async function shareOriginal(uri) {
        const btn = document.querySelector(`[data-original="${CSS.escape(uri)}"]`);
        if (!btn) return;
        await withBusy(btn, async () => {
            const result = await window.ovAgent.shareOriginal({ uris: [uri] });
            if (result && result.ok) {
                setHint("已分享原件到全员共享区", "ok-text");
                await load({ refresh: true });
            } else {
                setHint((result && result.error) || "分享失败", "err-text");
            }
        });
    }

    async function shareDistill(uri) {
        const btn = document.querySelector(`[data-distill="${CSS.escape(uri)}"]`);
        if (!btn) return;
        await withBusy(btn, async () => {
            const result = await window.ovAgent.shareDistill({ caseUri: uri });
            if (result && result.ok) {
                setHint("提炼任务已提交，可到任务悬浮球查看进度", "ok-text");
            } else {
                setHint((result && result.error) || "提交失败", "err-text");
            }
        });
    }

    function bind() {
        const search = $("shareSearch");
        if (search && !search.dataset.bound) {
            search.dataset.bound = "1";
            search.addEventListener("keydown", (e) => {
                if (e.key === "Enter") { state.q = search.value.trim(); state.page = 1; load(); }
            });
        }
        const refresh = $("shareRefresh");
        if (refresh && !refresh.dataset.bound) {
            refresh.dataset.bound = "1";
            refresh.addEventListener("click", () => load({ refresh: true }));
        }        const close = $("caseDrawerClose");
        if (close && !close.dataset.bound) {
            close.dataset.bound = "1";
            close.addEventListener("click", closeDetail);
        }
        const mask = $("caseDrawerMask");
        if (mask && !mask.dataset.bound) {
            mask.dataset.bound = "1";
            mask.addEventListener("click", (e) => { if (e.target === mask) closeDetail(); });
        }
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && !$("caseDrawerMask").hidden) closeDetail();
        });
    }

    function mount() {
        bind();
        if (!state.data) load();
    }

    window.OVShare = { mount };
})();
