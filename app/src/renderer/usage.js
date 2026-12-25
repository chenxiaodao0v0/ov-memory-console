/* App「统计」页：个人用量（请求数 / 缓存命中率 / token / 耗时）

数据来源：控制台 `GET /api/agent/usage?token=<下发令牌>&days=N`
—— 服务端从下发令牌反查 user，只回本人数据（前端传不了别人的 user）。

产品口径（页面上必须写清楚，否则数字会误导）：
  · 缓存命中率 = cached_tokens / input_tokens（input 已含 cached，与网关口径一致）
  · 首轮请求基本没有缓存（冷启动），续轮才高 —— 所以不显示「首轮命中率 0%」
  · 日边界按东八区
*/

(function () {
    const $ = (id) => document.getElementById(id);
    let deps = {};
    let days = 7;
    let loading = false;
    let memoryLoading = false;
    let tab = "stats";          // stats = 网关用量，memory = 记忆指标，diag = 诊断（旧「网关会话」已下线，本机会话见一级「会话」页）
    let sessionDays = 30;       // 诊断页天数（只算走网关的数据）
    let concHours = 24;         // 并行会话曲线的小时数（24/72/168/720）
    const CONC_RANGES = [
        { hours: 24, label: "24 小时" },
        { hours: 72, label: "3 天" },
        { hours: 168, label: "7 天" },
        { hours: 720, label: "30 天" },
    ];
    let diagBound = false;      // 诊断页事件委托只绑一次
    let openSession = "";       // 展开中的会话 id
    // 当前按哪个客户端看会话（空 = 全部）。像 magpie 的客户端切换。
    let sessionClient = "";
    // 身份视角："" = 本人；"team:<id>" = 团队身份（团队钥匙的请求记在团队名下）
    // 用 try/catch 包一层：冒烟测试的 vm 沙箱里没有 localStorage
    const SCOPE_KEY = "ov.usage.scope";
    const scopeStore = {
        get() { try { return localStorage.getItem(SCOPE_KEY) || ""; } catch (error) { return ""; } },
        set(value) {
            try {
                if (value) localStorage.setItem(SCOPE_KEY, value);
                else localStorage.removeItem(SCOPE_KEY);
            } catch (error) { /* 沙箱里没有 localStorage */ }
        },
    };
    // 服务端把个人视角的 scope 值给成 "personal"；前端内部统一成 ""（空=本人），
    // 否则「个人」会被当成非空 scope 传给后端，触发团队视角的过滤/提示。
    const normalizeScope = (value) => {
        const raw = String(value || "").trim();
        return raw === "personal" ? "" : raw;
    };
    let viewScope = normalizeScope(scopeStore.get());
    let scopeOptions = [];
    let lastSessionsData = null;   // 供客户端切换时重渲染
    let lastClientsData = null;
    let tabsBound = false;         // 页签只绑一次：mount() 每次切视图都会调用

    function fmtNumber(value) {
        const n = Number(value || 0);
        if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
        if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
        if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
        return String(n);
    }

    function fmtPercent(value) {
        if (value === null || value === undefined) return "—";
        return (Number(value) * 100).toFixed(1) + "%";
    }

    function fmtMoney(value, currency) {
        const n = Number(value || 0);
        const unit = currency === "USD" ? "$" : currency === "CNY" ? "¥" : "";
        if (!n) return `${unit}0`;
        if (n < 0.01) return `${unit}${n.toFixed(4)}`;
        if (n < 1) return `${unit}${n.toFixed(3)}`;
        return `${unit}${n.toFixed(2)}`;
    }

    function fmtDuration(ms) {
        const n = Number(ms || 0);
        if (!n) return "—";
        if (n >= 3600_000) return (n / 3600_000).toFixed(1) + "h";
        if (n >= 60_000) return (n / 60_000).toFixed(1) + "min";
        return n >= 1000 ? (n / 1000).toFixed(1) + "s" : Math.round(n) + "ms";
    }

    function card(label, value, hint) {
        return `<div class="usage-card">
            <div class="usage-card-label">${deps.esc(label)}</div>
            <div class="usage-card-value">${deps.esc(value)}</div>
            ${hint ? `<div class="usage-card-hint">${deps.esc(hint)}</div>` : ""}
        </div>`;
    }

    // 柱子高度用**像素**算：百分比高度在 flex 容器里会算成 0（实测踩过）。
    // 注意：App 的 CSP 是 style-src 'self'，**HTML 里的 style="..." 会被静默丢弃**，
    // 所以尺寸必须用 CSSOM（element.style）设置，不能写进 innerHTML。
    const BAR_MAX_PX = 96;

    function barChart(series, speed) {
        if (!series.length) return "";
        const max = Math.max(...series.map((item) => item.requests), 1);
        const tpsByDay = {};
        ((speed && speed.series) || []).forEach((row) => {
            if (row && row.day) tpsByDay[row.day] = row.output_tps;
        });
        const bars = series.map((item) => {
            const ratio = item.input_tokens
                ? Math.min(1, item.cached_tokens / Math.max(item.input_tokens, 1)) : 0;
            const tps = tpsByDay[item.day];
            const tpsText = tps !== null && tps !== undefined && !Number.isNaN(Number(tps))
                ? `，输出 ${Number(tps).toFixed(1)} tok/s` : "";
            return `<div class="usage-bar-col"
                    data-count="${item.requests}" data-max="${max}"
                    title="${deps.esc(item.day)}：${item.requests} 次请求，缓存命中 ${fmtPercent(ratio)}${tpsText}">
                <div class="usage-bar-count">${item.requests}</div>
                <div class="usage-bar-track">
                    <div class="usage-bar-fill" data-count="${item.requests}"></div>
                </div>
                <div class="usage-bar-day">${deps.esc(item.day.slice(5))}</div>
            </div>`;
        }).join("");
        return `<div class="usage-chart">${bars}</div>`;
    }

    /** 用 CSSOM 落尺寸（CSP 下内联 style 无效）：限宽 + 像素高度 + 稀疏时收紧间距 */
    function applyChartMetrics(root) {
        if (!root || typeof root.querySelector !== "function") return;
        const chart = root.querySelector(".usage-chart");
        if (!chart) return;
        const cols = [...root.querySelectorAll(".usage-bar-col")];
        if (!cols.length) return;
        const count = cols.length;
        const width = Math.max(12, Math.min(44, Math.round(560 / count) - 8));
        chart.style.gap = `${count > 15 ? 4 : 10}px`;
        cols.forEach((col) => {
            col.style.width = `${width}px`;
            const fill = col.querySelector(".usage-bar-fill");
            const requests = Number(col.dataset.count || 0);
            const max = Number(col.dataset.max || 1);
            if (fill) {
                fill.style.height = `${Math.max(3, Math.round((requests / max) * BAR_MAX_PX))}px`;
            }
        });
    }

    /** 成本按模型明细：只列有价格的模型；没有就给出配置指引 */
    function costRowsHtml(stats) {
        const cost = stats.cost || {};
        const rows = cost.by_model || [];
        if (!rows.length) return "";
        const priced = rows.filter((row) => row.covered);
        const unknown = rows.filter((row) => !row.covered);
        const body = priced.map((row) => `<div class="usage-cost-row">
                <span class="usage-cost-model" title="${deps.esc(row.matched || row.model)}">
                    ${deps.esc(row.model)}</span>
                <span class="usage-cost-requests">${row.requests} 次</span>
                <span class="usage-cost-value">${fmtMoney(row.cost, cost.currency)}</span>
            </div>`).join("");
        const unknownNote = unknown.length
            ? `<div class="usage-cost-unknown">未配置价格：
                ${deps.esc(unknown.map((row) => `${row.model}（${row.requests} 次）`).join("、"))}
                —— 这些请求成本记为 0，不会被估算。</div>`
            : "";
        return `<div class="usage-block">
            <div class="usage-block-head">
                <span class="usage-block-title">成本 · 按模型</span>
                <span class="usage-block-hint">每 ${deps.esc(cost.unit || 1000000)} tokens 计价，
                    币种 ${deps.esc(cost.currency || "CNY")}</span>
            </div>
            ${body || '<div class="usage-cost-empty">还没有可计价的请求</div>'}
            ${unknownNote}
        </div>`;
    }

    // ---------------- 会话页签 ----------------

    const STATUS_LABEL = { ok: "正常", slow: "偏慢", error: "异常" };

    // 标题来源徽章（「你命名的 · DSH」）已按使用方要求去掉：
    // 客户端归属由顶部卡片筛选表达，行内不再重复。

    function statusBadge(item) {
        // 只有客户端明确说「最后一个回合没结束」才标中断；关联不上就不猜
        if (item.interrupted === true) {
            return '<span class="usage-badge is-warn" title="客户端回合没有正常收尾（DSH turn/end 或 Codex task_complete 缺失）">中断</span>';
        }
        const cls = item.status === "error" ? "is-error"
            : item.status === "slow" ? "is-warn" : "is-ok";
        return `<span class="usage-badge ${cls}">${STATUS_LABEL[item.status] || "正常"}</span>`;
    }

    function sessionRow(item) {
        const started = (item.started_at || "").slice(11, 19);
        // 本地索引有标题就用标题，没有就退回时间（不硬编造名字）
        const title = item.client_title || `${started} 的会话`;
        const project = item.client_project ? `· ${item.client_project}` : "";
        const ownedTotal = Number(item.scope_total_requests || 0);
        const roundsText = ownedTotal > Number(item.requests || 0)
            ? `${item.requests} 轮 <span class="usage-session-owned" title="团队视角只统计能归属到你的请求（同会话另有 ${ownedTotal - Number(item.requests || 0)} 条属于同事）">仅你 ${item.requests}/${ownedTotal}</span>`
            : `${item.requests} 轮`;
        return `<div class="usage-session" data-session="${deps.esc(item.session)}">
            <div class="usage-session-main">
                <span class="usage-session-caret" aria-hidden="true">›</span>
                <span class="usage-session-title">${deps.esc(title)}</span>
                <span class="usage-session-rounds">${roundsText}</span>
                ${statusBadge(item)}
            </div>
            <div class="usage-session-meta">
                ${deps.esc(started)} ${deps.esc(project)}
                · 平均 ${fmtDuration(item.avg_duration_ms)} · 最慢 ${fmtDuration(item.max_duration_ms)}
            </div>
        </div>`;
    }

    const CLIENT_LABEL = {
        dsh: "DSH", codex: "Codex", claude: "Claude Code", "claude-code": "Claude Code",
        workbuddy: "WorkBuddy", trae: "Trae", unknown: "未识别",
        anonymous: "未带会话 id",
    };

    /**
     * 客户端切换卡：**从合并后的会话列表**统计，而不是另调一次接口。
     *
     * 为什么：团队视角下列表只保留「能对上本机文件」的会话，而
     * /api/agent/sessions/clients 返回的是团队身份的全部会话——两边口径不一致，
     * 就会出现「全部 2 个会话」但卡片写「unknown 7 会话」这种自相矛盾。
     */
    function clientStrip(items) {
        const groups = new Map();
        for (const item of items || []) {
            const key = item.client || "unknown";
            const group = groups.get(key) || {
                client: key, sessions: 0, requests: 0, duration_ms: 0,
                slow_requests: 0, errors: 0, input_tokens: 0, output_tokens: 0,
            };
            const requests = Number(item.requests || 0);
            group.sessions += 1;
            group.requests += requests;
            group.duration_ms += Number(item.avg_duration_ms || 0) * requests;
            group.slow_requests += Number(item.slow_requests || 0);
            group.errors += Number(item.errors || 0);
            group.input_tokens += Number(item.input_tokens || 0);
            group.output_tokens += Number(item.output_tokens || 0);
            groups.set(key, group);
        }
        const list = [...groups.values()].map((group) => ({
            ...group,
            avg_duration_ms: group.requests ? group.duration_ms / group.requests : 0,
        }));
        list.sort((a, b) => b.requests - a.requests);
        const totalSessions = (items || []).length;
        if (!list.length) return "";
        const all = `<button class="client-card${sessionClient ? "" : " is-active"}"
                data-client="" title="看全部客户端">
            <div class="client-name">全部</div>
            <div class="client-main">${fmtNumber(totalSessions || 0)} 个会话</div>
            <div class="client-sub">点客户端卡片可只看它</div>
        </button>`;
        const cards = list.map((item) => {
            const key = item.client || "unknown";
            return `<button class="client-card${sessionClient === key ? " is-active" : ""}"
                    data-client="${deps.esc(key)}"
                    title="只看 ${deps.esc(CLIENT_LABEL[key] || item.label || key)} 的会话">
                <div class="client-name">${deps.esc(CLIENT_LABEL[item.client] || item.label || item.client)}</div>
                <div class="client-main">${fmtNumber(item.sessions)} 会话${
                    item.requests ? ` · ${fmtNumber(item.requests)} 请求` : ""}</div>
                <div class="client-sub">
                    平均 ${fmtDuration(item.avg_duration_ms)}
                    ${item.slow_requests ? ` · 慢 ${fmtNumber(item.slow_requests)}` : ""}
                    ${item.errors ? ` · 错 ${fmtNumber(item.errors)}` : ""}
                </div>
                <div class="client-sub">输入 ${fmtNumber(item.input_tokens)} · 输出 ${fmtNumber(item.output_tokens)}</div>
            </button>`;
        }).join("");
        return `<div class="client-strip">${all}${cards}</div>`;
    }

    /** 卡片点击：切换客户端筛选（纯前端，立即生效） */
    function bindClientStrip(box) {
        box.querySelectorAll("[data-client]").forEach((node) => {
            node.addEventListener("click", () => {
                const key = node.dataset.client || "";
                sessionClient = sessionClient === key ? "" : key;
                renderSessions(lastSessionsData, lastClientsData);
            });
        });
    }

    function renderSessions(data, clients) {
        const box = $("sessionsBody");
        if (!box) return;
        lastSessionsData = data;
        lastClientsData = clients;
        const all = (data && data.sessions) || [];
        // 后台刷新 / 30 秒自动刷新会重渲染整个列表。已展开的明细如果被 innerHTML
        // 带走再重建，就会「骨架屏 → 内容」闪一下（实测点开 300ms 后就被闪一次）。
        // 这里先把当前明细节点摘下来，渲染完原样放回，不重新请求、不再出骨架屏。
        const existingDetail = box.querySelector(".usage-session-detail");
        const keepDetail = existingDetail && openSession
            && existingDetail.dataset.for === openSession ? existingDetail : null;
        if (existingDetail) existingDetail.remove();
        // 按客户端筛选（点卡片切换）；筛选后仍保持「最后活动倒序」
        const items = sessionClient
            ? all.filter((item) => (item.client || "unknown") === sessionClient)
            : all;
        const named = items.filter((i) => i.client_title).length;
        // 团队视角只列「能归属到本人」的行（这样每条都能打开正文）；
        // 被挡掉的必须说清楚，否则会被当成「统计漏数据」
        const filtered = Number((data && data.filtered) || 0);
        const indexTotal = Number((data && data.index && data.index.total) || 0);
        const scopeFilter = (data && data.scope_filter) || null;
        let filteredHint = "";
        // 以响应里的 scope_filter 为准（只有团队视角才会带）；viewScope 兜底兼容旧服务端
        if (viewScope || scopeFilter) {
            if (scopeFilter && scopeFilter.mode === "local-fingerprint") {
                const owned = Number(scopeFilter.matched || 0);
                const total = Number(scopeFilter.total || 0);
                filteredHint = ` · 团队视角：仅显示可归属到你本人的 ${owned}/${total} 条请求`
                    + (filtered ? `（已隐藏 ${filtered} 个别的同事的会话）` : "");
            } else if (scopeFilter && scopeFilter.mode === "team-all") {
                filteredHint = " · 团队视角：本机索引还没有网关指纹，暂显示团队身份全部请求";
            } else if (filtered) {
                filteredHint = ` · 另有 ${filtered} 条团队会话本机没有对应文件（别的同事的），已隐藏`;
            }
            filteredHint += ` · 本机索引 ${indexTotal} 条`;
        }
        const head = `<div class="usage-session-head">
            <span class="usage-session-range">
                ${[7, 30, 90].map((days) => `<button class="usage-range-btn${days === sessionDays ? " is-active" : ""}"
                    data-session-days="${days}">${days} 天</button>`).join("")}
            </span>
            <span class="usage-session-count" title="慢阈值 ${fmtDuration(data.slow_threshold_ms)}（近 7 天 p95）">
                ${items.length} 个会话 · 命名 ${named}/${items.length}${sessionClient ? ` · 只看 ${deps.esc(sessionClient)}` : ""}${filteredHint}</span>
            <span class="usage-session-actions">
                <button class="usage-link" data-session-sync>刷新</button>
            </span>
        </div>`;
        const strip = clientStrip(all);
        if (!items.length) {
            const filteredOut = sessionClient && all.length > 0;
            box.innerHTML = head + strip + `<div class="usage-empty">
                <div class="usage-empty-title">${filteredOut
                    ? `「${deps.esc(sessionClient)}」最近 ${sessionDays} 天没有会话`
                    : `最近 ${sessionDays} 天还没有会话`}</div>
                <div class="usage-empty-hint">${filteredOut
                    ? "点上面「全部」看其它客户端的会话。"
                    : "站里有人用过 AI 工具后，这里会出现会话记录（数据来自网关请求日志，约 1 分钟延迟）。"}</div>
            </div>`;
            bindClientStrip(box);
            if (keepDetail) keepDetail.remove();
            openSession = "";
            return;
        }
        const abnormal = items.filter((item) => item.status === "error").length;
        // 与徽章同口径（会话级：平均耗时 > p95），不要用「有任一慢请求」计数
        const slow = items.filter((item) => item.status === "slow").length;
        box.innerHTML = head + strip + `
            <div class="usage-session-list">${items.map(sessionRow).join("")}</div>`;
        bindClientStrip(box);
        box.querySelectorAll(".usage-session").forEach((node) => {
            node.addEventListener("click", () => toggleSession(node));
        });
        box.querySelectorAll("[data-session-days]").forEach((node) => {
            node.addEventListener("click", (event) => {
                event.stopPropagation();
                sessionDays = Number(node.dataset.sessionDays) || 30;
                loadSessions();
            });
        });
        const syncButton = box.querySelector("[data-session-sync]");
        if (syncButton) {
            syncButton.addEventListener("click", (event) => {
                event.stopPropagation();
                syncSessionTitles(syncButton);
            });
        }
        // 刷新后保持原来展开的那条：明细节点还在就原样放回（不重拉、不出骨架屏）
        if (openSession) {
            const row = box.querySelector(`.usage-session[data-session="${cssEscape(openSession)}"]`);
            if (row) {
                row.classList.add("is-open");
                if (keepDetail) {
                    keepDetail.classList.remove("is-new");   // 重插不重播入场动画
                    row.insertAdjacentElement("afterend", keepDetail);
                } else {
                    expandSession(row);
                }
            } else {
                if (keepDetail) keepDetail.remove();
                openSession = "";
            }
        }
    }

    /** 手动同步本机会话名称（读 DSH 等客户端的会话标题），然后重新拉列表 */
    async function syncSessionTitles(button) {
        const original = button ? button.textContent : "";
        if (button) { button.disabled = true; button.textContent = "同步中…"; }
        try {
            const result = await window.ovAgent.syncSessionIndex();
            if (button) {
                button.textContent = result && result.ok
                    ? `已同步 ${result.sent || 0} 个` : "同步失败";
                setTimeout(() => { button.textContent = original; button.disabled = false; }, 1800);
            }
            await loadSessions();
        } catch (error) {
            if (button) { button.textContent = "同步失败"; }
        } finally {
            if (button) setTimeout(() => { button.disabled = false; }, 2000);
        }
    }

    /** 展开/收起某条会话的明细（明细插在这条下方，不追加到列表末尾） */
    function toggleSession(row) {
        const id = row.dataset.session;
        if (openSession === id) { closeSessionDetail(); return; }
        closeSessionDetail();          // 切换时移除旧明细，避免两条并存
        expandSession(row);
    }

    function closeSessionDetail() {
        document.querySelectorAll(".usage-session-detail").forEach((node) => node.remove());
        document.querySelectorAll(".usage-session.is-open").forEach((node) => {
            node.classList.remove("is-open");
        });
        openSession = "";
    }

    /**
     * 换内容时让容器高度**平滑过渡**。
     *
     * 之前「正在读取…」的占位和真正明细的高度差很多，一加载就跳一下，很生硬。
     * 这里用 Web Animations 把 height 从旧值补间到新值（180ms），结束再交还 auto。
     */
    function setHtmlAnimated(box, html) {
        const measure = () => (typeof box.getBoundingClientRect === "function"
            ? box.getBoundingClientRect().height : 0);
        const from = measure();
        box.innerHTML = html;
        // 测试桩 / 老内核没有 WAAPI：直接渲染，不做补间
        if (typeof box.animate !== "function") return;
        const to = measure();
        if (!from || !to || Math.abs(to - from) < 2) return;
        box.style.height = `${from}px`;
        box.style.overflow = "hidden";
        let cleared = false;
        const done = () => {
            if (cleared) return;
            cleared = true;
            box.style.height = "";
            box.style.overflow = "";
        };
        try {
            const anim = box.animate(
                [{ height: `${from}px` }, { height: `${to}px` }],
                { duration: 180, easing: "cubic-bezier(0.2, 0, 0.2, 1)" });
            anim.addEventListener("finish", done);
            anim.addEventListener("cancel", done);
        } catch (error) {
            done();                       // 老内核不支持 WAAPI：直接到位
        }
        // 兜底：动画事件偶尔不触发（元素被替换/隐藏），超时也清掉内联样式
        setTimeout(done, 260);
    }

    /**
     * 加载占位：只保留标题行占位，**高度必须等于加载完成后的折叠态**（实测 57px）。
     * 之前多画了 3 条骨架条（117px），加载完成后缩到 57px，容器明显塌一下。
     */
    function detailSkeleton() {
        return `<div class="usage-detail-inner">
            <div class="usage-session-head">
                <span class="usage-block-title">会话明细</span>
                <span class="usage-session-count is-skeleton">正在读取…</span>
                <span class="usage-session-actions">
                    <span class="usage-skeleton-link"></span>
                    <span class="usage-skeleton-link"></span>
                </span>
            </div>
        </div>`;
    }

    function expandSession(row) {
        const id = row.dataset.session;
        openSession = id;
        row.classList.add("is-open");
        const holder = document.createElement("div");
        holder.className = "usage-session-detail is-new";
        holder.dataset.for = id;
        holder.innerHTML = detailSkeleton();
        row.insertAdjacentElement("afterend", holder);
        // 入场动画只跑一次；之后列表刷新保留节点重插时不再触发（否则会反复闪）
        setTimeout(() => holder.classList.remove("is-new"), 220);
        loadSessionDetail(id, holder);
    }

    /** 只做转义，不依赖 CSS.escape（旧内核可能没有） */
    function cssEscape(value) {
        return String(value).replace(/["\\]/g, "\\$&");
    }

    // 对话正文：只在本机读、只在本机显示（magpie 的 transcript 同理）
    const TALK_ROLE_LABEL = { user: "你", assistant: "助手", tool: "工具", system: "系统" };
    const TALK_KIND_LABEL = { thinking: "思考", tool_call: "工具调用", tool_result: "工具结果" };

    function talkPartHtml(part) {
        const head = [TALK_ROLE_LABEL[part.role] || part.role || "",
                      TALK_KIND_LABEL[part.kind] || "",
                      part.name ? part.name : ""].filter(Boolean).join(" · ");
        return `<div class="usage-talk-part is-${deps.esc(part.role || "other")}">
            <div class="usage-talk-head">${deps.esc(head)}</div>
            <pre class="usage-talk-text">${deps.esc(part.text)}</pre>
        </div>`;
    }

    async function loadTranscript(detail, box) {
        const node = box.querySelector("#usageTalk");
        const note = box.querySelector("#usageTalkNote");
        const button = box.querySelector("#usageTalkBtn");
        if (!node) return;
        if (!node.hidden) { node.hidden = true; return; }   // 再点一下收起
        // 互斥：打开对话就先收起明细
        const detailBody = box.querySelector("#usageDetailBody");
        const detailToggle = box.querySelector("#usageDetailToggle");
        if (detailBody && !detailBody.hidden) {
            detailBody.hidden = true;
            if (detailToggle) detailToggle.textContent = "展开明细";
        }
        const item = ((lastSessionsData && lastSessionsData.sessions) || [])
            .find((row) => row.session === detail.session);
        const client = (item && item.client) || "";
        // 网关 session id 可能不等于本机会话 id（anonymous-*），优先用匹配到的那一个
        const localId = (item && item.client_session_id) || detail.session;
        if (!client) {
            if (note) note.textContent = "这个会话没关联到本机客户端（可能不是本机跑的）";
            return;
        }
        if (button) { button.disabled = true; button.textContent = "读取中…"; }
        try {
            const result = await window.ovAgent.readTranscript({ client, sessionId: localId });
            if (!result.found) {
                if (note) note.textContent = "本机找不到这个会话文件";
                return;
            }
            node.innerHTML = (result.omitted
                ? `<div class="usage-talk-cut">前面 ${fmtNumber(result.omitted)} 条省略，只看最近部分</div>`
                : "")
                + result.parts.map(talkPartHtml).join("")
                + (result.cut ? '<div class="usage-talk-cut">正文过长，后面部分未显示</div>' : "");
            node.hidden = false;
            if (note) note.textContent = `${fmtNumber(result.parts.length)} 条 · 来自 ${result.file}`;
        } catch (error) {
            if (note) note.textContent = `读取失败：${error.message}`;
        } finally {
            if (button) { button.disabled = false; button.textContent = "查看对话"; }
        }
    }

    function renderSessionDetail(detail, node) {
        const box = node || $("sessionDetail");
        if (!box) return;
        if (!detail || !detail.found) {
            box.innerHTML = '<div class="usage-error">没找到这个会话</div>';
            return;
        }
        const slowThreshold = detail.slow_threshold_ms || 0;
        const rows = (detail.requests || []).map((row) => {
            // 宽度不能写在 HTML 的 style 里（CSP 会丢弃），先出 data-*，稍后用 CSSOM 落
            const scale = Math.max(slowThreshold * 2, 1);
            const width = Math.min(Math.round((row.duration_ms / scale) * 100), 100);
            return `<div class="usage-req ${row.slow ? "is-slow" : ""}">
                <span class="usage-req-at">${deps.esc(row.at.slice(11, 19))}</span>
                <span class="usage-req-kind">${deps.esc(row.kind || "—")}</span>
                <span class="usage-req-bar"><i data-width="${Math.max(width, 2)}"></i></span>
                <span class="usage-req-ms">${fmtDuration(row.duration_ms)}</span>
            </div>`;
        }).join("");
        const signals = (detail.attribution || []).map((item) =>
            `<li><span class="usage-signal-kind">${deps.esc(item.kind)}</span>
                ${deps.esc(item.text)}
                <span class="usage-signal-conf">${deps.esc(item.confidence)}</span></li>`).join("");
        // 每模型明细（对齐 magpie 的 Models / Unpriced）：花了 token 但没配价格显示「—」
        const modelRows = (detail.models || []).map((item) => `
            <tr>
                <td class="usage-model-name">${deps.esc(item.model)}</td>
                <td class="usage-num">${fmtNumber(item.requests)}</td>
                <td class="usage-num">${fmtNumber(item.input_tokens)}</td>
                <td class="usage-num">${fmtNumber(item.output_tokens)}</td>
                <td class="usage-num">${item.cached_tokens ? fmtNumber(item.cached_tokens) : "—"}</td>
                <td class="usage-num${item.cost === null ? " is-unpriced" : ""}">${item.cost === null
                    ? `<span title="价格表里没有这个模型，不能算成 0 元">—</span>`
                    : `¥${Number(item.cost).toFixed(4)}`}</td>
            </tr>`).join("");
        const unpriced = Number(detail.unpriced_models || 0);
        const modelsBlock = modelRows ? `
            <div class="usage-block-head is-spaced">
                <span class="usage-block-title">按模型</span>
                <span class="usage-block-hint">${(detail.models || []).length} 个模型${unpriced
                    ? ` · ${unpriced} 个未配价格` : ""}</span>
            </div>
            <table class="usage-model-table">
                <thead><tr><th>模型</th><th>请求</th><th>输入</th><th>输出</th><th>缓存</th><th>成本</th></tr></thead>
                <tbody>${modelRows}</tbody>
            </table>` : "";
        // 上下文占用曲线（magpie 的 Context 行）：每轮一个点，峰值标百分比
        const ctx = detail.context_series || [];
        const peak = Number(detail.context_peak || 0);
        const peakTone = peak >= 0.9 ? "is-danger" : peak >= 0.7 ? "is-warn" : "";
        const ctxBlock = ctx.length ? `
            <div class="usage-block-head is-spaced">
                <span class="usage-block-title">上下文占用</span>
                <span class="usage-block-hint">峰值 ${(peak * 100).toFixed(0)}% ·
                    ${fmtNumber(ctx[0].context_window || 0)} 窗口</span>
            </div>
            <div class="ctx-chart">
                ${ctx.map((point) => `<i data-fill="${Math.max(Math.round(point.fill * 100), 1)}"
                    class="ctx-bar ${peakTone}" title="${deps.esc(point.at.slice(11, 19))} ·
                        ${fmtNumber(point.context_tokens)} / ${fmtNumber(point.context_window)}"></i>`).join("")}
            </div>` : "";
        // 先只给一行摘要：明细默认折叠，点「展开明细」才铺开（避免一屏全是数据）
        const peakFill = Number(detail.context_peak || 0);
        const teamTotal = Number(detail.scope_total_requests || 0);
        const roundsLabel = teamTotal > Number(detail.totals.requests || 0)
            ? `仅你 ${detail.totals.requests}/${teamTotal} 轮`
            : `${detail.totals.requests} 轮`;
        const summary = [
            roundsLabel,
            detail.totals.errors ? `错误 ${detail.totals.errors}` : "",
            detail.totals.slow_requests ? `慢 ${detail.totals.slow_requests} 轮` : "",
            (detail.models || []).length ? `${detail.models.length} 个模型` : "",
            peakFill ? `上下文峰值 ${(peakFill * 100).toFixed(0)}%` : "",
        ].filter(Boolean).join(" · ");
        setHtmlAnimated(box, `<div class="usage-detail-inner">
            <div class="usage-session-head">
                <span class="usage-block-title">会话明细</span>
                <span class="usage-session-count">${deps.esc(summary)}</span>
                <span class="usage-session-actions">
                    <button class="usage-link" id="usageDetailToggle">展开明细</button>
                    <button class="usage-link" id="usageTalkBtn">查看对话</button>
                </span>
            </div>
            <div class="usage-detail-body" id="usageDetailBody" hidden>
                <div class="usage-req-list">${rows}</div>
                ${modelsBlock}
                ${ctxBlock}
                <div class="usage-block-head is-spaced">
                    <span class="usage-block-title">为什么慢（推断）</span>
                </div>
                <ul class="usage-notes">${signals}</ul>
                <div class="usage-note-line">归因是推断：网关日志没有首字耗时和网关自身开销，
                    只能给出「高/中/低」置信度。</div>
            </div>
            <div class="usage-talk-note" id="usageTalkNote"></div>
            <div class="usage-talk" id="usageTalk" hidden></div>
        </div>`);
        const talkButton = box.querySelector("#usageTalkBtn");
        if (talkButton) {
            talkButton.addEventListener("click", async (event) => {
                event.stopPropagation();
                await loadTranscript(detail, box);
            });
        }
        const toggle = box.querySelector("#usageDetailToggle");
        if (toggle) {
            toggle.addEventListener("click", (event) => {
                event.stopPropagation();
                const body = box.querySelector("#usageDetailBody");
                if (!body) return;
                // 互斥：明细和对话正文同一时间只展开一个
                const talk = box.querySelector("#usageTalk");
                const note = box.querySelector("#usageTalkNote");
                if (!body.hidden || !talk) { /* 即将展开 */ }
                if (body.hidden) {
                    if (talk) talk.hidden = true;
                    if (note) note.textContent = "";
                }
                body.hidden = !body.hidden;
                toggle.textContent = body.hidden ? "展开明细" : "收起明细";
                // 展开后再落柱条尺寸（隐藏时算不出高度）
                if (!body.hidden) {
                    box.querySelectorAll(".usage-req-bar i").forEach((bar) => {
                        bar.style.width = `${Number(bar.dataset.width || 0)}%`;
                    });
                    box.querySelectorAll(".ctx-bar").forEach((bar) => {
                        bar.style.height = `${Math.min(Number(bar.dataset.fill || 0), 100)}%`;
                    });
                }
            });
        }
    }

    /** 团队视角的覆盖提示：只统计能归属到本人（本机指纹）的请求 */
    function scopeFilterNote(stats) {
        const filter = stats && stats.scope_filter;
        if (!filter) return "";
        const matched = Number(filter.matched || 0);
        const total = Number(filter.total || 0);
        if (filter.mode === "team-all") {
            return "团队视角暂时显示团队身份的全部请求（本机索引还没有网关指纹，升级 App 并同步后会自动只算你本人的）。";
        }
        if (!total) {
            return `团队视角：近 ${stats.days || 7} 天团队身份下没有请求。`;
        }
        const base = `团队视角：仅统计可归属到你本人的 ${matched}/${total} 条团队请求`
            + `（本机指纹：结束 ±${(Number(filter.tolerance_ms || 1000) / 1000)} 秒 + 耗时 ±${(Number(filter.duration_tolerance_ms || 5000) / 1000)} 秒）；`
            + "其余同事的请求已隐藏。";
        return filter.fingerprint_steps
            ? base
            : `${base} 本机会话没有网关 step 指纹（当前客户端可能不支持归属）。`;
    }

    function renderStats(stats) {
        const box = $("usageBody");
        if (!box) return;
        if (!stats || !stats.has_data) {
                // 空不能只说「没数据」：要分清「这个账号确实还没请求」和「请求归不到人」
                const attr = stats.attribution || {};
                const total = Number(attr.total || 0);
                const orphan = Number(attr.orphan || 0);
                const filter = stats.scope_filter || null;
                const who = stats.user_id ? `「${stats.user_id}」` : "这个账号";
                const collected = (stats.freshness && stats.freshness.collected_at)
                    || (stats.attribution && stats.attribution.collected_at) || "";
                let reason;
                if (filter && filter.mode === "team-all") {
                    reason = `团队视角暂时显示团队身份的全部请求，但近 ${stats.days || 7} 天`
                        + "还没有可显示的统计数据（等控制台采集/回算后点「刷新」）。";
                } else if (filter && filter.mode === "local-fingerprint"
                        && Number(filter.total || 0) === 0) {
                    reason = `团队身份下近 ${stats.days || 7} 天还没有请求。`;
                } else if (filter && Number(filter.total || 0) > 0) {
                    reason = `团队身份下近 ${stats.days || 7} 天有 ${filter.total} 条请求，但没有一条能归属到你本人：`
                        + "本机指纹没对上（同事跑的请求已隐藏），或本机索引还没同步网关指纹。"
                        + (filter.fingerprint_steps
                            ? ""
                            : " 当前本机会话没有网关 step 指纹（Claude/WorkBuddy 等暂不支持归属）。");
                } else if (!total) {
                    reason = "控制台还没采到任何请求日志——先用任意客户端发一次请求，再点「刷新」。";
                } else if (orphan >= total) {
                    reason = `采到 ${total} 条请求，但全部归不到人：采集时读不到网关钥匙目录`
                        + "（root key 权限或 OV 接口不通），请管理员看控制台日志里的「读网关钥匙目录失败」。";
                } else {
                    reason = `近 ${stats.days || 7} 天采到 ${total} 条请求，但没有一条属于${who}——`
                        + "确认客户端用的是本人的网关钥匙；换绑后需要重开客户端会话。";
                }
                box.innerHTML = `<div class="usage-empty">
                    <div class="usage-empty-title">还没有${who}的统计数据</div>
                    <div class="usage-empty-hint">${deps.esc(reason)}</div>
                    <div class="usage-empty-meta">${collected ? `数据采集到 ${collected.replace("T", " ").slice(0, 16)}` : "控制台尚未采集"} · 每 60 秒自动采集，打开本页也会立即拉一次</div>
                </div>`;
                return;
        }
        const totals = stats.totals || {};
        const cache = stats.cache || {};
        const cost = stats.cost || {};
        const uncovered = Number(cost.uncovered_requests || 0);
        const covered = Number(cost.covered_requests || 0);
        // 一条都没覆盖时不显示金额（显示 ¥0 会让人误以为免费）
        const costValue = covered > 0
            ? fmtMoney(cost.total, cost.currency)
            : "未配置价格";
        const costHint = covered > 0
            ? `近 ${stats.days} 天 · 覆盖 ${covered} 条请求`
            + (uncovered ? ` · ${uncovered} 条无价格` : "")
            : "在 config.json 的 pricing.models 里填单价后显示";
        // 总 Token = 输入 + 输出（输入已含缓存读，不再另加 cached，避免重复计）。
        // 输入/输出都是网关日志记录的模型厂商口径 token。
        const inputTokens = Number(totals.input_tokens || 0);
        const outputTokens = Number(totals.output_tokens || 0);
        const totalTokens = inputTokens + outputTokens;
        const cards = [
            card("总 Token", fmtNumber(totalTokens),
                 `输入 ${fmtNumber(inputTokens)} · 输出 ${fmtNumber(outputTokens)}`),
            card("请求总数", fmtNumber(totals.requests), `近 ${stats.days} 天`),
            card("缓存命中率", fmtPercent(cache.hit_ratio),
                 "cached / input（首轮无缓存，续轮才高）"),
            card("输出 tokens", fmtNumber(outputTokens), "模型生成量"),
            card("平均耗时", fmtDuration(stats.avg_duration_ms), "单次请求"),
            card("成本", costValue, costHint),
        ].join("");
        const series = stats.series || [];
        const filterNote = scopeFilterNote(stats);
        const speedHtml = window.OVSpeedMetrics
            ? window.OVSpeedMetrics.render(stats, deps.esc) : "";
        box.innerHTML = `
            <div class="usage-cards">${cards}</div>
            ${filterNote ? `<div class="usage-scope-note">${deps.esc(filterNote)}</div>` : ""}
            <div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">每日请求量</span>
                    <span class="usage-block-hint">悬停看当天缓存命中率与输出速度</span>
                </div>
                ${barChart(series, stats.speed)}
            </div>
            ${speedHtml}
            ${costRowsHtml(stats)}

            <div class="usage-block">
                <div class="usage-block-head"><span class="usage-block-title">口径说明</span></div>
                <ul class="usage-notes">
                    <li>缓存命中率 = <code>cached_tokens / input_tokens</code>（输入已包含缓存部分，与网关口径一致）。</li>
                    <li>首轮请求通常没有缓存，续轮才会命中 —— 所以不把首轮算 0% 显示。</li>
                    <li>输出速度 TPS = 成功且有输出请求的 <code>Σoutput_tokens / (Σduration_ms / 1000)</code>（端到端，含首 token 等待与工具轮次；排除错误、空输出与辅助请求），不是纯解码速度。</li>
                    <li>首 token 耗时 TTFT 当前无数据：OV 网关日志只有总耗时，未记录首 token 到达时间；页面显示「—」，不拿总耗时冒充。需网关在流式首块记录 <code>ttft_ms</code> 后才能统计。</li>
                    <li>数据来自网关请求日志，由控制台定时采集并落本地历史（网关只保留 30 天）。打开本页会自动拉取一次。</li>
                    <li>只统计经过 OpenViking 网关的请求（当前身份：个人或团队）；没走网关的本机会话不在统计里，去左侧「会话」页看全量。</li>
                    <li>团队身份下只统计能归属到你本人的请求（本机指纹：结束 ±1 秒 + 耗时 ±5 秒，一对一匹配），所以是下限。</li>
                    <li>成本口径：未缓存输入 + 输出 + 缓存写（缓存读是否计费按配置开关）。
                        未配置价格的模型记 0，不猜。</li>
                </ul>
            </div>`;
        applyChartMetrics(box);
    }

    /** 「数据更新于 X 前」：让用户知道这个数是什么时候的，不用猜 */
    function showFreshness(freshness) {
        const node = $("usageFreshness");
        if (!node) return;
        const stamp = Date.parse((freshness && freshness.collected_at) || "");
        if (!stamp) { node.textContent = ""; return; }
        const minutes = Math.max(0, Math.round((Date.now() - stamp) / 60000));
        const interval = Math.round(((freshness && freshness.interval_seconds) || 60) / 60);
        const ago = minutes < 1 ? "刚刚" : minutes < 60 ? `${minutes} 分钟前` : `${Math.round(minutes / 60)} 小时前`;
        node.textContent = `数据更新于 ${ago}`;
        node.title = `控制台每 ${interval} 分钟从网关采集一次；点「刷新」可立即拉取`;
        node.classList.toggle("is-stale", minutes > Math.max(2, interval * 2));
    }

    async function load() {
        if (loading) return;
        const body = $("usageBody");
        if (body && !body.innerHTML.trim()) {
            body.innerHTML = '<div class="usage-loading">正在读取你的用量…</div>';
        }
        loading = true;
        try {
            // 两段式：先渲染缓存，再后台刷新（打开即出数，不干等网关）
            const cached = await window.ovAgent.getUsage({ days, scope: viewScope });
            renderStats(cached);
            const range = $("usageRange");
            if (range) range.textContent = `近 ${days} 天`;
            showFreshness(cached.freshness);
            window.ovAgent.getUsage({ days, refresh: true, scope: viewScope }).then((fresh) => {
                if (!fresh || !fresh.totals) return;
                renderStats(fresh);
                showFreshness(fresh.freshness);
            }).catch(() => { /* 后台刷新失败就继续显示缓存 */ });
        } catch (error) {
            if (body) {
                body.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
            }
        } finally {
            loading = false;
        }
    }

    function renderMemory(data) {
        const body = $("memoryBody");
        if (!body) return;
        if (!window.OVMemoryMetrics) {
            body.innerHTML = '<div class="usage-error">记忆指标模块未加载</div>';
            return;
        }
        body.innerHTML = window.OVMemoryMetrics.render(data || {}, {
            esc: deps.esc,
            scopeFilterNote,
        });
        window.OVMemoryMetrics.applyChart(body);
    }

    async function loadMemory() {
        if (memoryLoading) return;
        const body = $("memoryBody");
        if (!body) return;
        if (!body.innerHTML.trim()) {
            body.innerHTML = '<div class="usage-loading">正在读取记忆指标…</div>';
        }
        memoryLoading = true;
        const fetchMemory = (extra) => window.ovAgent.agentGet({
            path: "api/agent/memory-metrics",
            params: Object.assign({ days, scope: viewScope }, extra || {}),
        });
        try {
            // 两段式：先出已有数据（毫秒级），再后台触发一次网关采集并刷新
            const cached = await fetchMemory();
            renderMemory(cached);
            const range = $("usageRange");
            if (range) range.textContent = `近 ${days} 天`;
            showFreshness(cached.freshness);
            fetchMemory({ refresh: true }).then((fresh) => {
                if (fresh && fresh.recall) {
                    renderMemory(fresh);
                    showFreshness(fresh.freshness);
                }
            }).catch(() => { /* 后台刷新失败就继续显示缓存 */ });
        } catch (error) {
            if (body) {
                body.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
            }
        } finally {
            memoryLoading = false;
        }
    }

    function bindRange() {
        const refreshBtn = $("usageRefresh");
        if (refreshBtn && !refreshBtn.dataset.bound) {
            refreshBtn.addEventListener("click", () => {
                const original = refreshBtn.textContent;
                refreshBtn.disabled = true;
                refreshBtn.textContent = "拉取中…";
                // 强制刷新：清掉 loading 锁，允许重复拉取
                loading = false;
                memoryLoading = false;
                const task = tab === "diag" ? loadDiagnostics()
                    : tab === "memory" ? loadMemory() : load();
                task.finally(() => {
                    refreshBtn.textContent = original;
                    refreshBtn.disabled = false;
                });
            });
            refreshBtn.dataset.bound = "1";
        }
        document.querySelectorAll("[data-usage-days]").forEach((btn) => {
            btn.addEventListener("click", () => {
                days = Number(btn.dataset.usageDays) || 7;
                document.querySelectorAll("[data-usage-days]").forEach((node) => {
                    node.classList.toggle("is-active", node === btn);
                });
                if (tab === "memory") {
                    memoryLoading = false;
                    loadMemory();
                } else {
                    load();
                }
            });
        });
    }

    /** 后台补一次最新（触发一次网关采集），新会话不用等 60 秒采集间隔 */
    async function refreshSessionsInBackground() {
        try {
            const [fresh, clients] = await Promise.all([
                window.ovAgent.agentGet({
                    path: "api/agent/sessions",
                    params: { days: sessionDays, limit: 50, scope: viewScope, refresh: true },
                }),
                window.ovAgent.agentGet({
                    path: "api/agent/sessions/clients",
                    params: { days: sessionDays, scope: viewScope, refresh: true },
                }),
            ]);
            if (fresh) renderSessions(fresh, clients || lastClientsData);
        } catch (error) {
            /* 后台刷新失败就继续显示缓存 */
        }
    }

    async function loadSessions() {
        const box = $("sessionsBody");
        if (box && !box.innerHTML.trim()) {
            box.innerHTML = '<div class="usage-loading">正在读取你的会话…</div>';
        }
        try {
            const [data, clients] = await Promise.all([
                window.ovAgent.agentGet({
                    path: "api/agent/sessions",
                params: { days: sessionDays, limit: 50, scope: viewScope },
                }),
                // 按客户端分解（口径对齐 magpie：会话 = 客户端 + 会话 id；空会话不计）
                window.ovAgent.agentGet({
                    path: "api/agent/sessions/clients",
                    params: { days: sessionDays, scope: viewScope },
                }).catch(() => ({ clients: [] })),
            ]);
            renderSessions(data, clients);
            // 后台再采一次（refresh=1）：新会话最多等一次采集就能出现，不用手动刷新
            refreshSessionsInBackground();
        } catch (error) {
            if (box) box.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
        }
    }

    async function loadSessionDetail(sessionId, node) {
        const holder = node || $("sessionDetail");
        if (!holder) return;
        try {
            const detail = await window.ovAgent.agentGet({
                // 团队视角必须带 scope：否则服务端按个人身份查不到这条会话（404）
            path: "api/agent/session",
            params: { id: sessionId, days: sessionDays, scope: viewScope },
            });
            renderSessionDetail(detail, holder);
        } catch (error) {
            holder.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
        }
    }

    // ---------------- 诊断页签 ----------------

    /** 负载图：堆叠柱（人 / agent）+ 时间刻度，空窗口显示提示 */
    function loadChart(series, minutes) {
        const items = (series || []).slice(-Math.max(10, Number(minutes) || 30));
        if (!items.length) return '<div class="usage-cost-empty">这段时间没有请求</div>';
        const maxReq = Math.max(1, ...items.map((item) => item.requests));
        const bars = items.map((item) => {
            const human = Number(item.human || 0);
            const agent = Number(item.agent || 0);
            const total = Math.max(item.requests || 0, 1);
            return `<div class="load-col" data-height="${Math.max(item.requests ? 3 : 0, Math.round((item.requests / maxReq) * 100))}"
                    title="${deps.esc(item.minute)} · 用户发起 ${human} / 自动续接 ${agent} · 并发 ${item.inflight}">
                <div class="load-track">
                    <div class="load-stack">
                        <div class="load-fill" data-pct="${Math.round((human / total) * 100)}"></div>
                        <div class="load-fill is-agent" data-pct="${Math.round((agent / total) * 100)}"></div>
                    </div>
                </div>
            </div>`;
        }).join("");
        const step = Math.max(1, Math.round(items.length / 5));
        const ticks = items.map((item, index) =>
            (index % step === 0 || index === items.length - 1)
                ? `<span class="load-tick" data-pos="${Math.round(index / Math.max(items.length - 1, 1) * 100)}">${deps.esc(item.minute)}</span>`
                : "").join("");
        return `<div class="load-chart">
            <div class="load-yaxis"><span>${maxReq}</span><span>0</span></div>
            <div class="load-plot">${bars}</div>
        </div>
        <div class="load-xaxis">${ticks}</div>`;
    }

    /** 响应耗时图：柱上直接标秒数，一眼知道每天多慢（之前只有日期+柱子，看不懂） */
    function latencyChart(buckets, days) {
        if (!buckets.length) return '<div class="usage-cost-empty">这段时间没有数据</div>';
        const max = Math.max(...buckets.map((item) => item.p95_ms), 1);
        const bars = buckets.map((item) => {
            const seconds = (item.p95_ms / 1000).toFixed(1);
            const height = Math.max(4, Math.round((item.p95_ms / max) * 100));
            return `<div class="lat-col" data-height="${height}"
                    title="${deps.esc(item.label)}：95% 的请求在 ${seconds}s 内返回，共 ${item.requests} 次请求">
                <div class="lat-value">${seconds}s</div>
                <div class="lat-track"><div class="lat-fill"></div></div>
            </div>`;
        }).join("");
        const step = Math.max(1, Math.round(buckets.length / 7));
        const ticks = buckets.map((item, index) =>
            (index % step === 0 || index === buckets.length - 1)
                ? `<span class="lat-tick" data-pos="${Math.round(index / Math.max(buckets.length - 1, 1) * 100)}">${deps.esc(item.label)}</span>`
                : "").join("");
        return `<div class="lat-chart">
            <div class="lat-plot">${bars}</div>
            <div class="lat-xaxis">${ticks}</div>
        </div>
        <div class="lat-note">每根柱子上的数字 = 当天 95% 的请求都在这个时间内返回（近 ${days} 天）</div>`;
    }

    function applyLatencyChart(root) {
        root.querySelectorAll(".lat-col").forEach((col) => {
            const fill = col.querySelector(".lat-fill");
            if (fill) fill.style.height = `${Number(col.dataset.height || 0)}%`;
        });
        root.querySelectorAll(".lat-tick").forEach((tick) => {
            tick.style.left = `${Number(tick.dataset.pos || 0)}%`;
        });
    }

    function applyLoadChart(root) {
        root.querySelectorAll(".load-col").forEach((col) => {
            const totalHeight = Number(col.dataset.height || 0);
            col.querySelectorAll(".load-fill").forEach((seg) => {
                const pct = Number(seg.dataset.pct || 0);
                seg.style.height = `${Math.round((totalHeight * pct) / 100)}%`;
            });
        });
        root.querySelectorAll(".load-tick").forEach((tick) => {
            tick.style.left = `${Number(tick.dataset.pos || 0)}%`;
        });
    }

    /** 柱子图（CSSOM 落尺寸，CSP 不允许内联 style） */
    function miniBars(items, options) {
        const opts = options || {};
        if (!items.length) return '<div class="usage-cost-empty">这段时间没有数据</div>';
        const max = Math.max(...items.map((item) => item.value), 1);
        const bars = items.map((item) => `<div class="diag-bar-col"
                data-height="${Math.max(2, Math.round((item.value / max) * 100))}"
                title="${deps.esc(item.label)}：${deps.esc(item.hint || item.value)}">
                <div class="diag-bar-track"><div class="diag-bar-fill"></div></div>
                <div class="diag-bar-label">${deps.esc(item.short || item.label)}</div>
            </div>`).join("");
        return `<div class="diag-bars" data-gap="${opts.gap || 4}">${bars}</div>`;
    }

    function applyBars(root) {
        root.querySelectorAll(".diag-bar-col").forEach((col) => {
            const height = Number(col.dataset.height || 0);
            const fill = col.querySelector(".diag-bar-fill");
            if (fill) fill.style.height = `${height}%`;
        });
        root.querySelectorAll(".diag-bars").forEach((node) => {
            node.style.gap = `${Number(node.dataset.gap || 4)}px`;
        });
    }

    function reasonLine(reason) {
        if (!reason) return '<span class="diag-reason is-unknown">未知</span>';
        const cls = reason.confidence === "高" ? "is-high"
            : reason.confidence === "中" ? "is-mid" : "is-low";
        const label = REASON_LABEL[reason.kind] || reason.text;
        return `<span class="diag-reason ${cls}" title="${deps.esc(reason.text)}">${deps.esc(label)}</span>`;
    }

    // 慢原因 → 极短标签（完整解释放悬停）
    const REASON_LABEL = {
        output: "输出长", context: "上下文长", auxiliary: "辅助请求",
        ours: "召回慢", cache: "冷启动", unknown: "未知",
    };

    /** 「最近一次请求在 23 分钟前」这类提示 */
    function lastSeen(data) {
        const raw = data && data.totals && data.totals.last_request_at;
        if (!raw) return "";
        const stamp = Date.parse(raw);
        if (!stamp) return "";
        const minutes = Math.round((Date.now() - stamp) / 60000);
        if (minutes < 1) return "（刚刚还有）";
        if (minutes < 60) return ` · 最近一次在 ${minutes} 分钟前`;
        const hours = Math.round(minutes / 60);
        if (hours < 24) return ` · 最近一次在 ${hours} 小时前`;
        return ` · 最近一次在 ${Math.round(hours / 24)} 天前`;
    }

    function concSpanLabel(hours) {
        const h = Number(hours) || 24;
        if (h % 24 === 0 && h > 24) return `近 ${h / 24} 天`;
        return `近 ${h} 小时`;
    }

    function concTimeLabel(minute) {
        const stamp = Number(minute) * 1000;
        if (!stamp) return "";
        const d = new Date(stamp);
        const pad = (value) => String(value).padStart(2, "0");
        return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }

    /** 24h 分钟级并行会话曲线（月/天范围点数太多时按桶取最大值，保住峰值形状） */
    function concChart(conc) {
        const series = Array.isArray(conc.series) ? conc.series : [];
        if (!series.length) return `<div class="diag-empty">这段时间没有并行会话数据</div>`;
        let points = series;
        if (series.length > 2000) {
            const size = Math.ceil(series.length / 1440);
            points = [];
            for (let i = 0; i < series.length; i += size) {
                const slice = series.slice(i, i + size);
                points.push(slice.reduce((a, b) => (Number(b.sessions) || 0) > (Number(a.sessions) || 0) ? b : a, slice[0]));
            }
        }
        const max = Math.max(1, Number(conc.peak) || 0, ...points.map((item) => Number(item.sessions) || 0));
        const W = 1000;
        const H = 120;
        const top = 8;
        const bottom = 112;
        const n = points.length;
        const step = n > 1 ? W / (n - 1) : W;
        const coords = points.map((item, index) => {
            const y = bottom - ((Number(item.sessions) || 0) / max) * (bottom - top);
            return `${(index * step).toFixed(1)},${y.toFixed(1)}`;
        });
        const line = coords.join(" ");
        const area = `0,${bottom} ${line} ${W},${bottom}`;
        return `<div class="diag-conc-chart">
            <svg class="diag-conc-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img"
                 aria-label="并行会话曲线：${deps.esc(String(conc.hours || 24))} 小时每分钟在途会话数">
                <line class="diag-conc-grid" x1="0" y1="${top}" x2="${W}" y2="${top}"></line>
                <line class="diag-conc-grid" x1="0" y1="${(top + bottom) / 2}" x2="${W}" y2="${(top + bottom) / 2}"></line>
                <line class="diag-conc-grid" x1="0" y1="${bottom}" x2="${W}" y2="${bottom}"></line>
                <line class="diag-conc-grid-mid" x1="${W / 2}" y1="${top}" x2="${W / 2}" y2="${bottom}"></line>
                <polygon class="diag-conc-area" points="${area}"></polygon>
                <polyline class="diag-conc-line" points="${line}" vector-effect="non-scaling-stroke"></polyline>
            </svg>
            <span class="diag-conc-ymax">峰值 ${max} 条</span>
        </div>`;
    }

    function bindDiagnostics() {
        const box = $("diagBody");
        if (!box || diagBound) return;
        diagBound = true;
        box.addEventListener("click", (event) => {
            const button = event.target.closest("[data-conc-hours]");
            if (!button) return;
            const next = Number(button.dataset.concHours) || 24;
            if (next === concHours) return;
            concHours = next;
            loadDiagnostics();
        });
    }

    function renderDiagnostics(data) {
        const box = $("diagBody");
        if (!box) return;
        const totals = data.totals || {};
        const load = data.load || {};
        const latency = data.latency || {};
        const series = (load.series || []).map((item) => ({
            label: item.minute, short: item.minute.slice(3),
            value: item.requests, hint: `${item.requests} 请求 / ${item.sessions} 会话 / 在途 ${item.inflight}`,
        }));
        const latencyBars = (latency.buckets || []).map((item) => ({
            label: item.label, short: item.label.slice(-5),
            value: item.p95_ms, hint: `p95 ${(item.p95_ms / 1000).toFixed(1)}s · 平均 ${(item.avg_ms / 1000).toFixed(1)}s · ${item.requests} 请求`,
        }));
        const slowRows = (data.slow_sessions || []).slice(0, 5).map((item) => `<div class="diag-row">
                <span class="diag-name">${deps.esc(item.client_title || item.session.slice(0, 14))}</span>
                <span class="diag-ms">${fmtDuration(item.max_duration_ms)}</span>
                ${reasonLine(item.top_reason)}
            </div>`).join("");
        const abnormal = data.abnormal_sessions || [];
        const abnormalRows = abnormal.slice(0, 5).map((item) => `<div class="diag-row">
                <span class="diag-name">${deps.esc(item.client_title || item.session.slice(0, 14))}</span>
                <span class="diag-ms">${item.requests} 轮</span>
                <span class="diag-reason ${item.interrupted ? "is-mid" : "is-high"}">
                    ${item.interrupted ? "中断" : `错误 ${item.errors}`}</span>
            </div>`).join("");

        // 并行会话（领导关心）：同一分钟有几条会话在跑；没有就退回请求级在途
        const conc = data.concurrency || {};
        const hasConc = Number.isFinite(Number(conc.peak)) && Number(conc.sessions_considered) > 0;
        const shownHours = Number(conc.hours) || concHours;
        const concSeries = Array.isArray(conc.series) ? conc.series : [];
        const concButtons = CONC_RANGES.map((item) =>
            `<button type="button" data-conc-hours="${item.hours}" class="${item.hours === shownHours ? "is-on" : ""}">${item.label}</button>`).join("");
        const peakValue = hasConc ? conc.peak : Number(totals.peak_inflight || 0);
        const peakTitle = hasConc ? "并行会话峰值" : "并发峰值";
        const peakSub = hasConc
            ? `${concSpanLabel(shownHours)} · 平均 ${conc.average} 条`
            : (totals.peak_minute ? String(totals.peak_minute) : `近 ${data.days} 天`);
        const humanTotal = Number(totals.human_requests || 0);
        const agentTotal = Number(totals.agent_requests || 0);
        const auxTotal = Number(totals.aux_requests || 0);
        const perPrompt = humanTotal ? ((agentTotal + auxTotal) / humanTotal).toFixed(1) : "";
        const span = `近 ${data.days} 天`;
        const peakHint = totals.peak_minute ? totals.peak_minute : "";
        const concNote = !hasConc ? ""
            : (conc.mode === "inflight"
                ? "口径：同一分钟有请求在途的去重会话数（网关 ts 为完成时间，在途区间 [ts-duration, ts]；只统计 OpenViking 网关，空闲等待不计入）。"
                : "当前控制台仍是旧口径（会话首末跨度）；部署 0.95.14 后变为「同一分钟在途会话」口径。");
        const scopeFilter = data.scope_filter || null;
        const scopeNote = !scopeFilter ? ""
            : (scopeFilter.mode === "team-all"
                ? "团队视角暂时显示团队身份的全部请求（本机索引还没有网关指纹，升级 App 并同步后会自动只算你本人的）。"
                : `团队视角：仅统计可归属到你本人的 ${Number(scopeFilter.matched || 0)}/${Number(scopeFilter.total || 0)} 条团队请求`
                  + "（本机指纹：结束 ±1 秒 + 耗时 ±5 秒）；其余同事的请求已隐藏。");
        box.innerHTML = `
            <div class="usage-cards">
                ${card("用户发起", fmtNumber(totals.human_requests || 0), span)}
                ${card("自动续接", fmtNumber(totals.agent_requests || 0),
                       perPrompt ? `每次发起平均续接 ${perPrompt} 次` : span)}
                ${card(peakTitle, fmtNumber(peakValue), peakSub)}
                ${card("异常", fmtNumber(totals.abnormal || 0), span)}
            </div>
            ${scopeNote ? `<div class="diag-note usage-scope-note">${deps.esc(scopeNote)}</div>` : ""}
            ${concNote ? `<div class="diag-note">${deps.esc(concNote)}</div>` : ""}
            <div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">负载<span class="diag-unit">30 分钟</span></span>
                    ${load.total_requests ? `<span class="diag-legend-inline"
                          title="用户发起 = 用户显式发出的请求；自动续接 = agent 调工具后自动续出的请求。">
                        <i class="is-human"></i>${load.human_requests || 0}
                        <i class="is-agent"></i>${load.agent_requests || 0}
                    </span>` : ""}
                </div>
                ${totals.load_empty
                    ? `<div class="diag-empty">最近 ${data.minutes} 分钟没有请求${lastSeen(data)}</div>`
                    : loadChart(load.series || [], data.minutes)}
            </div>
            <div class="usage-block diag-conc-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">并行会话<span class="diag-unit">${concSpanLabel(shownHours)} · 每分钟</span></span>
                    <span class="diag-conc-tools">${concButtons}</span>
                </div>
                ${concChart(conc)}
                ${concSeries.length ? `<div class="diag-conc-axis">
                    <span>${deps.esc(concTimeLabel(concSeries[0].minute))}</span>
                    <span>${deps.esc(concTimeLabel(concSeries[Math.floor(concSeries.length / 2)].minute))}</span>
                    <span>${deps.esc(concTimeLabel(concSeries[concSeries.length - 1].minute))}</span>
                </div>` : ""}
            </div>
            <div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">
                        响应耗时<span class="diag-unit">近 ${data.days} 天</span></span>
                </div>
                ${latencyChart(latency.buckets || [], data.days)}
            </div>
            <div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">最慢的会话</span>
                    <span class="diag-unit">${totals.slow_requests || 0} 条慢请求中取前 5</span>
                </div>
                ${slowRows || '<div class="usage-cost-empty">没有明显慢的会话</div>'}
            </div>
            ${abnormal.length ? `<div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">异常</span>
                </div>
                ${abnormalRows}
            </div>` : ""}
            `;
        applyBars(box);
        applyLoadChart(box);
        applyLatencyChart(box);
    }

    async function loadDiagnostics() {
        bindDiagnostics();
        const box = $("diagBody");
        if (box && !box.innerHTML.trim()) {
            box.innerHTML = '<div class="usage-loading">正在读取诊断数据…</div>';
        }
        try {
            // 两段式：先渲染已有数据（毫秒级），再后台拉最新（网关慢也不挡页面）
            const cached = await window.ovAgent.agentGet({
                path: "api/agent/diagnostics",
                params: { days: sessionDays, minutes: 30, hours: concHours, scope: viewScope },
            });
            renderDiagnostics(cached);
            window.ovAgent.agentGet({
                path: "api/agent/diagnostics",
                params: { days: sessionDays, minutes: 30, hours: concHours, refresh: true, scope: viewScope },
            }).then((fresh) => {
                if (fresh && fresh.totals) renderDiagnostics(fresh);
            }).catch(() => { /* 后台刷新失败就继续显示缓存 */ });
        } catch (error) {
            if (box) box.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
        }
    }

    function switchTab(name) {
        tab = name === "diag" ? "diag" : name === "memory" ? "memory" : "stats";
        document.querySelectorAll("[data-usage-tab]").forEach((node) => {
            node.classList.toggle("is-active", node.dataset.usageTab === tab);
        });
        const statsBody = $("usageBody");
        const memoryBody = $("memoryBody");
        const diagBody = $("diagBody");
        const head = document.querySelector(".usage-head");
        const range = document.querySelector(".usage-range");
        const title = document.querySelector(".usage-title");
        if (statsBody) statsBody.hidden = tab !== "stats";
        if (memoryBody) memoryBody.hidden = tab !== "memory";
        if (diagBody) diagBody.hidden = tab !== "diag";
        // 诊断页签不看 7/30 天；标题跟着变（记忆页签也用 7/30 天）
        if (head) head.hidden = tab === "diag";
        if (range) range.hidden = tab === "diag";
        if (title) {
            title.textContent = tab === "memory" ? "记忆指标" : "网关用量";
            title.title = tab === "memory"
                ? "网关记忆召回 + OpenViking 检索质量（系统级）"
                : "只统计经过 OpenViking 网关的请求";
        }
        if (tab === "diag") loadDiagnostics();
        else if (tab === "memory") loadMemory();
        else load();
    }

    function bindTabs() {
        // 切到「统计」会再次 mount()。不幂等的话每进一次多绑一份，
        // 之后点一下页签触发 N 次 loadSessions → 会话列表和展开的明细连续闪。
        if (tabsBound) return;
        tabsBound = true;
        document.querySelectorAll("[data-usage-tab]").forEach((node) => {
            node.addEventListener("click", () => switchTab(node.dataset.usageTab));
        });
    }

    let autoTimer = null;

    /** 自动刷新：统计/诊断页停留时每 30 秒清一次缓存并重拉，用户不用切页 */
    function startAutoRefresh() {
        if (autoTimer) return;
        if (typeof setInterval !== "function") return;   // 冒烟用的 vm 沙箱没有定时器

        autoTimer = setInterval(() => {
            if (document.hidden) return;
            loading = false;
            memoryLoading = false;
            if (tab === "diag") loadDiagnostics().catch(() => {});
            else if (tab === "memory") loadMemory().catch(() => {});
            else if (tab === "stats") load().catch(() => {});
        }, 30000);
    }

    /** 身份视角切换条：只有当他属于某个已配网关身份的团队时才有内容 */
    async function loadScopes() {
        const box = $("usageScopes");
        if (!box) return;
        try {
            const data = await window.ovAgent.agentGet({ path: "api/agent/usage/scopes", params: {} });
            scopeOptions = (data && data.options) || [];
        } catch (error) {
            scopeOptions = [];
        }
        const teams = scopeOptions.filter((item) => item.kind === "team");
        if (!teams.length) {
            box.hidden = true;
            if (viewScope) { viewScope = ""; scopeStore.set(""); }
            return;
        }
        // 之前选的团队可能已被移出（不再是成员）→ 回落到个人
        if (viewScope && !scopeOptions.some((item) => normalizeScope(item.scope) === viewScope)) {
            viewScope = "";
            scopeStore.set("");
        }
        box.hidden = false;
        box.innerHTML = scopeOptions.map((item) => `
            <button class="usage-scope${normalizeScope(item.scope) === viewScope ? " is-active" : ""}"
                    data-scope="${deps.esc(item.scope)}">${deps.esc(item.label)}</button>`).join("");
        box.querySelectorAll("[data-scope]").forEach((node) => {
            node.addEventListener("click", () => {
                viewScope = normalizeScope(node.dataset.scope);
                scopeStore.set(viewScope);
                loadScopes();
                switchTab(tab);              // 切换后重拉当前页签
            });
        });
    }

    function mount() {
        bindRange();
        bindTabs();
        loadScopes();
        switchTab(tab);
        startAutoRefresh();
    }

    window.OVUsage = {
        init(injected) {
            deps = injected;
        },
        render: mount,
        // 给冒烟测试用：直接调 CSSOM 尺寸计算，断言「柱高是像素、宽度有限、间距是像素」
        applyChartMetricsForTest(root) {
            applyChartMetrics(root);
        },
        // 给冒烟测试用：会话页签的两个渲染函数
        renderSessionsForTest(data, clients) {
            renderSessions(data, clients);
        },
        renderSessionDetailForTest(detail, node) {
            renderSessionDetail(detail, node);
        },
        // 给冒烟测试用：诊断页渲染
        renderDiagnosticsForTest(data) {
            renderDiagnostics(data);
            applyBars($("diagBody"));
        },
    };
})();
