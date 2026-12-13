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
    let tab = "stats";          // stats = 用量，sessions = 会话
    let sessionDays = 30;       // 会话默认看最近 30 天（只算走网关的会话，比较稀疏）
    let openSession = "";       // 展开中的会话 id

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

    function barChart(series) {
        if (!series.length) return "";
        const max = Math.max(...series.map((item) => item.requests), 1);
        const bars = series.map((item) => {
            const ratio = item.input_tokens
                ? Math.min(1, item.cached_tokens / Math.max(item.input_tokens, 1)) : 0;
            return `<div class="usage-bar-col"
                    data-count="${item.requests}" data-max="${max}"
                    title="${deps.esc(item.day)}：${item.requests} 次请求，缓存命中 ${fmtPercent(ratio)}">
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

    const TITLE_SOURCE_LABEL = {
        user: "你命名的", provider: "自动命名", fallback: "首条消息",
    };

    function titleSourceBadge(item) {
        if (!item.client_title) return "";
        const label = TITLE_SOURCE_LABEL[item.client_title_source] || "本机会话";
        const CLIENT_LABEL = { dsh: "DSH", codex: "Codex" };
        const client = CLIENT_LABEL[item.client] || item.client || "";
        return `<span class="usage-title-badge">${deps.esc(label)}${
            client ? " · " + deps.esc(client) : ""}</span>`;
    }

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
        return `<div class="usage-session" data-session="${deps.esc(item.session)}">
            <div class="usage-session-main">
                <span class="usage-session-caret" aria-hidden="true">›</span>
                <span class="usage-session-title">${deps.esc(title)}</span>
                ${titleSourceBadge(item)}
                <span class="usage-session-rounds">${item.requests} 轮</span>
                ${statusBadge(item)}
            </div>
            <div class="usage-session-meta">
                ${deps.esc(started)} ${deps.esc(project)}
                · 平均 ${fmtDuration(item.avg_duration_ms)} · 最慢 ${fmtDuration(item.max_duration_ms)}
            </div>
        </div>`;
    }

    function renderSessions(data) {
        const box = $("sessionsBody");
        if (!box) return;
        const items = (data && data.sessions) || [];
        const named = items.filter((i) => i.client_title).length;
        const head = `<div class="usage-session-head">
            <span class="usage-session-range">
                ${[7, 30, 90].map((days) => `<button class="usage-range-btn${days === sessionDays ? " is-active" : ""}"
                    data-session-days="${days}">${days} 天</button>`).join("")}
            </span>
            <span class="usage-session-count" title="慢阈值 ${fmtDuration(data.slow_threshold_ms)}（近 7 天 p95）">
                ${items.length} 个会话 · 命名 ${named}/${items.length}</span>
            <span class="usage-session-actions">
                <button class="usage-link" data-session-sync>刷新</button>
            </span>
        </div>`;
        if (!items.length) {
            box.innerHTML = head + `<div class="usage-empty">
                <div class="usage-empty-title">最近 ${sessionDays} 天还没有会话</div>
                <div class="usage-empty-hint">站里有人用过 AI 工具后，这里会出现会话记录
                    （数据来自网关请求日志，约 1 分钟延迟）。</div>
            </div>`;
            return;
        }
        const abnormal = items.filter((item) => item.status === "error").length;
        // 与徽章同口径（会话级：平均耗时 > p95），不要用「有任一慢请求」计数
        const slow = items.filter((item) => item.status === "slow").length;
        box.innerHTML = head + `
            <div class="usage-session-list">${items.map(sessionRow).join("")}</div>`;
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
        // 刷新后保持原来展开的那条
        if (openSession) {
            const row = box.querySelector(`.usage-session[data-session="${cssEscape(openSession)}"]`);
            if (row) expandSession(row);
            else openSession = "";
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
        closeSessionDetail();
        expandSession(row);
    }

    function closeSessionDetail() {
        document.querySelectorAll(".usage-session-detail").forEach((node) => node.remove());
        document.querySelectorAll(".usage-session.is-open").forEach((node) => {
            node.classList.remove("is-open");
        });
        openSession = "";
    }

    function expandSession(row) {
        const id = row.dataset.session;
        openSession = id;
        row.classList.add("is-open");
        const holder = document.createElement("div");
        holder.className = "usage-session-detail";
        holder.dataset.for = id;
        holder.innerHTML = '<div class="usage-loading">正在读取会话明细…</div>';
        row.insertAdjacentElement("afterend", holder);
        loadSessionDetail(id, holder);
    }

    /** 只做转义，不依赖 CSS.escape（旧内核可能没有） */
    function cssEscape(value) {
        return String(value).replace(/["\\]/g, "\\$&");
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
        box.innerHTML = `<div class="usage-detail-inner">
            <div class="usage-block-head">
                <span class="usage-block-title">会话明细</span>
                <span class="usage-block-hint">${detail.totals.requests} 轮 ·
                    ${detail.totals.errors} 个错误 · 慢 ${detail.totals.slow_requests} 轮</span>
            </div>
            <div class="usage-req-list">${rows}</div>
            <div class="usage-block-head is-spaced">
                <span class="usage-block-title">为什么慢（推断）</span>
            </div>
            <ul class="usage-notes">${signals}</ul>
            <div class="usage-note-line">归因是推断：网关日志没有首字耗时和网关自身开销，
                只能给出「高/中/低」置信度。</div>
        </div>`;
        // CSP 只允许 CSSOM 改样式：柱条宽度在这里落
        box.querySelectorAll(".usage-req-bar i").forEach((bar) => {
            const width = Number(bar.dataset.width || 0);
            bar.style.width = `${width}%`;
        });
    }

    function renderStats(stats) {
        const box = $("usageBody");
        if (!box) return;
        if (!stats || !stats.has_data) {
            box.innerHTML = `<div class="usage-empty">
                <div class="usage-empty-title">还没有统计数据</div>
                <div class="usage-empty-hint">App 会跟随控制台每 10 分钟采集一次网关请求日志；
                    刚开始用（或刚装上）时这里会空一段时间。</div>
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
        const cards = [
            card("请求总数", fmtNumber(totals.requests), `近 ${stats.days} 天`),
            card("缓存命中率", fmtPercent(cache.hit_ratio),
                 "cached / input（首轮无缓存，续轮才高）"),
            card("输出 tokens", fmtNumber(totals.output_tokens), "模型生成量"),
            card("平均耗时", fmtDuration(stats.avg_duration_ms), "单次请求"),
            card("成本", costValue, costHint),
        ].join("");
        const series = stats.series || [];
        box.innerHTML = `
            <div class="usage-cards">${cards}</div>
            <div class="usage-block">
                <div class="usage-block-head">
                    <span class="usage-block-title">每日请求量</span>
                    <span class="usage-block-hint">鼠标悬停看当天的缓存命中率</span>
                </div>
                ${barChart(series)}
            </div>
            ${costRowsHtml(stats)}

            <div class="usage-block">
                <div class="usage-block-head"><span class="usage-block-title">口径说明</span></div>
                <ul class="usage-notes">
                    <li>缓存命中率 = <code>cached_tokens / input_tokens</code>（输入已包含缓存部分，与网关口径一致）。</li>
                    <li>首轮请求通常没有缓存，续轮才会命中 —— 所以不把首轮算 0% 显示。</li>
                    <li>数据来自网关请求日志，由控制台每 10 分钟采集并落本地历史（网关只保留 30 天）。</li>
                    <li>只显示你自己的请求：用你的 ov 钥匙发出的才算。</li>
                    <li>成本口径：未缓存输入 + 输出 + 缓存写（缓存读是否计费按配置开关）。
                        未配置价格的模型记 0，不猜。</li>
                </ul>
            </div>`;
        applyChartMetrics(box);
    }

    async function load() {
        if (loading) return;
        const body = $("usageBody");
        if (body && !body.innerHTML.trim()) {
            body.innerHTML = '<div class="usage-loading">正在读取你的用量…</div>';
        }
        loading = true;
        try {
            const stats = await window.ovAgent.getUsage({ days });
            renderStats(stats);
            const range = $("usageRange");
            if (range) range.textContent = `近 ${days} 天`;
        } catch (error) {
            if (body) {
                body.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
            }
        } finally {
            loading = false;
        }
    }

    function bindRange() {
        document.querySelectorAll("[data-usage-days]").forEach((btn) => {
            btn.addEventListener("click", () => {
                days = Number(btn.dataset.usageDays) || 7;
                document.querySelectorAll("[data-usage-days]").forEach((node) => {
                    node.classList.toggle("is-active", node === btn);
                });
                load();
            });
        });
    }

    async function loadSessions() {
        const box = $("sessionsBody");
        if (box && !box.innerHTML.trim()) {
            box.innerHTML = '<div class="usage-loading">正在读取你的会话…</div>';
        }
        try {
            const data = await window.ovAgent.agentGet({
                path: "api/agent/sessions", params: { days: sessionDays, limit: 50 },
            });
            renderSessions(data);
        } catch (error) {
            if (box) box.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
        }
    }

    async function loadSessionDetail(sessionId, node) {
        const holder = node || $("sessionDetail");
        if (!holder) return;
        try {
            const detail = await window.ovAgent.agentGet({
                path: "api/agent/session", params: { id: sessionId },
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

        const humanTotal = Number(totals.human_requests || 0);
        const agentTotal = Number(totals.agent_requests || 0);
        const auxTotal = Number(totals.aux_requests || 0);
        const perPrompt = humanTotal ? ((agentTotal + auxTotal) / humanTotal).toFixed(1) : "";
        const span = `近 ${data.days} 天`;
        const peakHint = totals.peak_minute ? totals.peak_minute : "";
        box.innerHTML = `
            <div class="usage-cards">
                ${card("用户发起", fmtNumber(totals.human_requests || 0), span)}
                ${card("自动续接", fmtNumber(totals.agent_requests || 0),
                       perPrompt ? `每次发起平均续接 ${perPrompt} 次` : span)}
                ${card("并发峰值", fmtNumber(totals.peak_inflight || 0), peakHint)}
                ${card("异常", fmtNumber(totals.abnormal || 0), span)}
            </div>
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
            </div>` : ""}`;
        applyBars(box);
        applyLoadChart(box);
        applyLatencyChart(box);
    }

    async function loadDiagnostics() {
        const box = $("diagBody");
        if (box && !box.innerHTML.trim()) {
            box.innerHTML = '<div class="usage-loading">正在读取诊断数据…</div>';
        }
        try {
            const data = await window.ovAgent.agentGet({
                path: "api/agent/diagnostics", params: { days: sessionDays, minutes: 30 },
            });
            renderDiagnostics(data);
        } catch (error) {
            if (box) box.innerHTML = `<div class="usage-error">读取失败：${deps.esc(error.message || error)}</div>`;
        }
    }

    function switchTab(name) {
        tab = name === "sessions" || name === "diag" ? name : "stats";
        document.querySelectorAll("[data-usage-tab]").forEach((node) => {
            node.classList.toggle("is-active", node.dataset.usageTab === tab);
        });
        const statsBody = $("usageBody");
        const sessionsBody = $("sessionsBody");
        const diagBody = $("diagBody");
        const head = document.querySelector(".usage-head");
        const range = document.querySelector(".usage-range");
        if (statsBody) statsBody.hidden = tab !== "stats";
        if (sessionsBody) sessionsBody.hidden = tab !== "sessions";
        if (diagBody) diagBody.hidden = tab !== "diag";
        // 会话页签不看 7/30 天，改看「最近 1 天」；标题跟着变
        if (head) head.hidden = tab !== "stats";
        if (range) range.hidden = tab !== "stats";
        if (tab === "sessions") loadSessions();
        else if (tab === "diag") loadDiagnostics();
        else load();
    }

    function bindTabs() {
        document.querySelectorAll("[data-usage-tab]").forEach((node) => {
            node.addEventListener("click", () => switchTab(node.dataset.usageTab));
        });
    }

    function mount() {
        bindRange();
        bindTabs();
        switchTab(tab);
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
        renderSessionsForTest(data) {
            renderSessions(data);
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
