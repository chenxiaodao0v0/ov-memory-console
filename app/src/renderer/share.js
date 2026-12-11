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
        // 清除上一次的错误提示，但不再显示"正在读取"文字（加载动画自带标签）
        setHint("");
        // 首次加载（还没有数据）时列表区放动画，避免空白闪烁
        const box = $("shareList");
        if (!state.data) {
            if (box) box.innerHTML = window.OVLoader.html("正在读取案例目录", "warm");
        } else if (box) {
            box.classList.add("is-loading");   // 已有数据：淡出旧列表，避免刷新无反馈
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

    /** 有团队就显示筛选器；团队 chip 有前缀用前缀，否则用 __team__<团队名> 走正文标记 */
    function renderFilter() {
        const bar = $("shareFilter");
        const chips = $("shareTeamChips");
        if (!bar || !chips) return;
        const teams = (state.data && state.data.teams) || [];
        bar.hidden = teams.length === 0;   // 有团队的人才看得到，与有没有前缀无关
        chips.innerHTML = teams.map((t) => {
            const value = t.prefix || ("__team__" + t.name);
            const label = t.prefix ? t.prefix.replace(/^team-/, "") : t.name;
            return `<button class="share-filter-chip" data-team="${esc(value)}">${esc(label)}</button>`;
        }).join("");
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
            // 逐行错峰淡入，切换筛选/翻页时不再生硬跳变
            box.classList.remove("is-loading");
            box.classList.remove("swap-in"); void box.offsetWidth; box.classList.add("swap-in");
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
            if ($("caseDrawerFoot")) $("caseDrawerFoot").hidden = true;
        const ov = $("publishOverlay"); if (ov) { ov.classList.remove("show", "done"); ov.hidden = true; }
        draftContext = null;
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

    /** 供悬浮球调用：在主窗口展示提炼草稿（复用详情抽屉结构 + 确认/取消） */
    let draftContext = null;
    function showDraftExternal(payload) {
        const name = (payload && payload.name) || "案例草稿";
        const content = (payload && payload.content) || "";
        const caseUri = (payload && payload.case_uri) || "";
        const mask = $("caseDrawerMask");
        if (!mask) return;
        draftContext = { title: name, content, caseUri };
        mask.hidden = false;
        $("caseDrawerTitle").textContent = name;
        $("caseDrawerMeta").textContent = "提炼草稿 · 确认后分享到全员共享区";
        $("caseDrawerFoot").hidden = false;
        $("caseDraftHint").textContent = "";
        const body = $("caseDrawerBody");
        if (window.OVMarkdown && window.OVMarkdown.render) {
            body.innerHTML = window.OVMarkdown.render(content);
        } else {
            body.textContent = content;
        }
    }

    /** 确认分享草稿：同步执行 + 高级过渡动画 */
    async function publishDraft() {
        if (!draftContext) return;
        const overlay = $("publishOverlay");
        if (!overlay) return;
        // 重复检测：团队记忆可能已被其他成员分享过
        if (draftContext.caseUri && !await confirmIfDuplicate(draftContext.caseUri)) {
            setHint("已取消分享"); return;
        }
        // 进入动画：先显示"正在分享"，进度环转起来
        overlay.hidden = false;
        overlay.classList.remove("done");
        $("publishTitle").textContent = "正在分享…";
        $("publishSub").textContent = "正在写入全员共享区";
        // 强制回流让 .show 过渡生效
        void overlay.offsetWidth;
        overlay.classList.add("show");
        try {
            const r = await window.ovAgent.sharePublish(draftContext);
            if (r && r.ok) {
                // 成功：进度环补满 + 勾号 + 光环扩散
                overlay.classList.add("done");
                $("publishTitle").textContent = "已分享到全员共享区";
                $("publishSub").textContent = "同事现在可以检索到这份案例";
                // 刷新列表：让对应案例的「已分享」徽章立刻出现
                load({ refresh: true });
                setTimeout(() => { closeDetail(); overlay.classList.remove("show"); }, 1500);
                return;   // 成功后不再走 finally 的恢复
            }
            $("publishSub").textContent = (r && r.error) || "分享失败，请重试";
        } catch (error) {
            $("publishSub").textContent = error.message || "分享失败，请重试";
        }
        // 失败：退回抽屉，保留草稿
        overlay.classList.remove("show");
        setTimeout(() => { overlay.hidden = true; }, 320);
    }
    function closeDetail() {
        const mask = $("caseDrawerMask");
        if (mask) mask.hidden = true;
        if ($("caseDrawerFoot")) $("caseDrawerFoot").hidden = true;
        const ov = $("publishOverlay"); if (ov) { ov.classList.remove("show", "done"); ov.hidden = true; }
        draftContext = null;
    }
    /** 分享前检测是否已被自己或同团队其他人分享；有重复则弹确认，返回是否继续 */
    async function confirmIfDuplicate(uri) {
        try {
            const r = await window.ovAgent.shareCheckDuplicate({ uri });
            const box = (r && r.ok && r.body) || {};
            // 服务端返回的是按 uri 索引的对象：{duplicates:{uri:[...]}, selfShared:{uri:bool}}
            const others = (box.duplicates && box.duplicates[uri]) || [];
            const selfShared = box.selfShared ? Boolean(box.selfShared[uri]) : false;
            if (!others.length && !selfShared) return true;
            const mask = $("dupConfirmMask");
            if (!mask) return true;
            const who = others.length ? `团队成员 ${others.join("、")}` : "你";
            $("dupConfirmTitle").textContent = selfShared && !others.length
                ? "这个案例你已经分享过" : "这个案例已被分享过";
            $("dupConfirmBody").textContent =
                `${who}已经分享过这个案例。确定要重复分享吗？`;
            mask.hidden = false;
            return await new Promise((resolve) => {
                const ok = $("dupConfirmOk"), cancel = $("dupConfirmCancel");
                const done = (v) => {
                    ok.onclick = null; cancel.onclick = null;
                    mask.hidden = true;
                    resolve(v);
                };
                ok.onclick = () => done(true);
                cancel.onclick = () => done(false);
            });
        } catch (error) {
            return true;   // 检测失败不阻塞分享
        }
    }
    async function shareOriginal(uri) {
        const btn = document.querySelector(`[data-original="${CSS.escape(uri)}"]`);
        if (!btn) return;
        await withBusy(btn, async () => {
            if (!await confirmIfDuplicate(uri)) { setHint("已取消分享"); return; }
            const result = await window.ovAgent.shareOriginal({ uris: [uri] });
            if (result && result.ok) {
                setHint("共享任务已提交，可通过 ExeBao 查看进度", "ok-text");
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
                setHint("提炼任务已提交，可通过 ExeBao 查看进度", "ok-text");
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
            // 清空搜索框立即恢复全量，不用再按 Enter
            let searchTimer = null;
            search.addEventListener("input", () => {
                clearTimeout(searchTimer);
                searchTimer = setTimeout(() => {
                    const q = search.value.trim();
                    if (q === state.q) return;
                    state.q = q;
                    state.page = 1;
                    load();
                }, 300);
            });
        }
        const pub = $("caseDraftPublish");
        if (pub && !pub.dataset.bound) {
            pub.dataset.bound = "1";
            pub.addEventListener("click", publishDraft);
        }
        const cancel = $("caseDraftCancel");
        if (cancel && !cancel.dataset.bound) {
            cancel.dataset.bound = "1";
            cancel.addEventListener("click", closeDetail);
        }        const refresh = $("shareRefresh");
        if (refresh && !refresh.dataset.bound) {
            refresh.dataset.bound = "1";
            // 刷新 = 以当前输入框内容为准，穿透服务端缓存重拉（清空后点它即恢复全量）
            refresh.addEventListener("click", () => {
                state.q = (search && search.value.trim()) || "";
                state.page = 1;
                load({ refresh: true });
            });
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

    window.OVShare = { mount, showDraft: showDraftExternal };
})();
