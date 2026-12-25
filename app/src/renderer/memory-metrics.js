/* App「统计 → 记忆」：记忆召回 + 检索质量 / 准确性代理（纯渲染，供 usage.js 调用）

数据来源：控制台 `GET /api/agent/memory-metrics?token=...&days=N&scope=...`
  · recall：网关请求日志按身份/天数聚合（首轮召回率、平均条数、召回耗时、按类型/模型、每日）
  · retrieval：OpenViking `/api/v1/observer/retrieval`（系统级、进程累计、重启清零）
口径见控制台 docs/DESIGN-memory-metrics.md；页面底部有完整说明。
CSP 是 style-src 'self'：HTML 里不写 style=""，柱高/宽度全部由 applyChart 走 CSSOM。
*/

(function () {
    const BAR_MAX_PX = 96;
    // OV 检索观测的 queries_by_type 是 context_type（未传时为 unknown）。
    // 页面显示可读名，未知 key 保留原名由调用方转义。
    const QUERY_TYPE_LABELS = {
        unknown: "未指定类型",
        skill: "技能包检索",
        memory: "记忆检索",
        resource: "资源检索",
    };
    const QUERY_TYPE_TIP = "OpenViking 检索按 context_type 分类：未指定类型 = 调用方未传 "
        + "context_type（普通语义检索 / 网关自动召回），不是错误；技能包检索 = 技能包专用检索。";

    function fmtNumber(value) {
        const n = Number(value || 0);
        if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
        if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
        if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
        return String(n);
    }

    function fmtPercent(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
        return (Number(value) * 100).toFixed(1) + "%";
    }

    function fmtScore(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
        return Number(value).toFixed(2);
    }

    function fmtDuration(ms) {
        const n = Number(ms || 0);
        if (!n) return "—";
        if (n >= 3600_000) return (n / 3600_000).toFixed(1) + "h";
        if (n >= 60_000) return (n / 60_000).toFixed(1) + "min";
        return n >= 1000 ? (n / 1000).toFixed(1) + "s" : Math.round(n) + "ms";
    }

    function fmtItems(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
        return Number(value).toFixed(1) + " 条";
    }

    function card(label, value, hint) {
        return `<div class="usage-card mem-card">
            <div class="usage-card-label">${label}</div>
            <div class="usage-card-value">${value}</div>
            <div class="usage-card-hint">${hint}</div>
        </div>`;
    }

    /** 召回率/首轮召回率的小胶囊：≥80% 绿、≥50% 蓝、>0 琥珀、0/无分母 灰 */
    function rateBadge(rate, hasBase) {
        if (!hasBase || rate === null || rate === undefined || Number.isNaN(Number(rate))) {
            return '<span class="mem-rate is-muted">—</span>';
        }
        const pct = Number(rate) * 100;
        const tone = pct >= 80 ? "is-good" : pct >= 50 ? "is-mid" : pct > 0 ? "is-low" : "is-zero";
        return `<span class="mem-rate ${tone}">${pct.toFixed(1)}%</span>`;
    }

    function itemsCell(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) {
            return '<span class="mem-muted">—</span>';
        }
        return `<span class="mem-num">${Number(value).toFixed(1)}</span><span class="mem-unit"> 条</span>`;
    }

    function recallEmptyText(data) {
        const filter = data.scope_filter || null;
        const attr = data.attribution || {};
        const total = Number(attr.total || 0);
        const orphan = Number(attr.orphan || 0);
        const days = Number(data.days || 7);
        if (filter && filter.mode === "team-all") {
            return `团队视角暂时显示团队身份的全部请求，但近 ${days} 天还没有可统计的网关请求。`;
        }
        if (filter && filter.mode === "local-fingerprint" && Number(filter.total || 0) === 0) {
            return `团队身份下近 ${days} 天还没有请求。`;
        }
        if (filter && Number(filter.total || 0) > 0) {
            return `团队身份下近 ${days} 天有 ${filter.total} 条请求，但没有一条能归属到你本人`
                + "（本机指纹没对上，或本机索引还没同步网关指纹）。";
        }
        if (!total) {
            return `近 ${days} 天还没有可统计的网关请求——用任意客户端走 OpenViking 网关发一次请求，再点「刷新」。`;
        }
        if (orphan >= total) {
            return `采到 ${total} 条请求，但全部归不到人：采集时读不到网关钥匙目录（root key 权限或 OV 接口不通）。`;
        }
        return `近 ${days} 天采到 ${total} 条请求，但没有一条属于当前账号——确认客户端用的是本人的网关钥匙。`;
    }

    function chartHtml(series, esc) {
        if (!series || !series.length) {
            return '<div class="usage-cost-empty">本期没有按天数据</div>';
        }
        const cols = series.map((item) => {
            const rate = item.first_recall_rate;
            const pct = rate === null || rate === undefined || Number.isNaN(Number(rate))
                ? null : Math.round(Number(rate) * 100);
            const avg = fmtItems(item.avg_recall_items);
            const tip = `${item.day}：首轮 ${Number(item.first_requests || 0)} 次，召回 `
                + `${Number(item.first_recall_requests || 0)} 次（${pct === null ? "—" : pct + "%"}），`
                + `平均每次 ${avg}`;
            return `<div class="usage-bar-col" data-rate="${pct === null ? 0 : pct}" title="${esc(tip)}">
                <div class="usage-bar-count">${pct === null ? "—" : pct + "%"}</div>
                <div class="usage-bar-track"><div class="usage-bar-fill"></div></div>
                <div class="usage-bar-day">${esc(String(item.day || "").slice(5))}</div>
            </div>`;
        }).join("");
        return `<div class="usage-chart mem-chart">${cols}</div>`;
    }

    function applyChart(root) {
        if (!root || typeof root.querySelector !== "function") return;
        const chart = root.querySelector(".usage-chart.mem-chart");
        if (!chart) return;
        const cols = [...chart.querySelectorAll(".usage-bar-col")];
        if (!cols.length) return;
        const count = cols.length;
        // 按实际可用宽度铺开：天少时柱更宽更饱满，天多时自动收窄；总宽不足时居中
        const available = Math.max(200, Number(chart.clientWidth || 560) - 20);
        const gap = count > 20 ? 4 : count > 10 ? 8 : 12;
        const width = Math.max(10, Math.min(72, Math.floor((available - gap * (count - 1)) / count)));
        const used = count * width + gap * (count - 1);
        chart.style.gap = `${gap}px`;
        chart.style.justifyContent = used < available - 24 ? "center" : "flex-start";
        cols.forEach((col) => {
            col.style.width = `${width}px`;
            const fill = col.querySelector(".usage-bar-fill");
            const rate = Math.max(0, Math.min(100, Number(col.dataset.rate || 0)));
            if (fill) fill.style.height = `${Math.max(3, Math.round((rate / 100) * BAR_MAX_PX))}px`;
        });
    }

    function kindTable(recall, esc) {
        const rows = (recall.by_kind || []).map((item) => {
            const kind = ["user", "continuation", "auxiliary"].includes(item.kind) ? item.kind : "other";
            return `<tr>
            <td><span class="mem-kind-chip mem-kind-chip--${kind}">${esc(item.label || item.kind)}</span></td>
            <td class="mem-num">${fmtNumber(item.requests)}</td>
            <td class="mem-num">${fmtNumber(item.recall_requests)}</td>
            <td>${rateBadge(item.recall_rate, Number(item.requests || 0) > 0)}</td>
            <td>${itemsCell(item.avg_recall_items)}</td>
        </tr>`;
        }).join("");
        return `<div class="mem-table-wrap"><table class="mem-table">
            <thead><tr><th>类型</th><th>请求</th><th>有召回</th><th>召回率</th><th>平均条数</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`;
    }

    function modelTable(recall, esc) {
        const rows = (recall.by_model || []).map((item) => `<tr>
            <td><span class="mem-model-name" title="${esc(item.model)}">${esc(item.model)}</span></td>
            <td class="mem-num">${fmtNumber(item.requests)}</td>
            <td class="mem-num">${fmtNumber(item.first_requests)}</td>
            <td>${rateBadge(item.first_recall_rate, Number(item.first_requests || 0) > 0)}</td>
            <td>${itemsCell(item.avg_recall_items)}</td>
            <td class="mem-num">${fmtDuration(item.avg_recall_ms)}</td>
        </tr>`).join("");
        return `<div class="mem-table-wrap"><table class="mem-table">
            <thead><tr><th>模型</th><th>请求</th><th>首轮</th><th>首轮召回率</th><th>平均条数</th><th>召回耗时</th></tr></thead>
            <tbody>${rows}</tbody></table></div>`;
    }

    function queryTypeEntries(map) {
        return Object.entries(map || {})
            .map(([key, value]) => ({
                key,
                label: QUERY_TYPE_LABELS[key] || key,
                count: Number(value || 0),
                tip: QUERY_TYPE_TIP,
            }))
            .sort((left, right) => right.count - left.count);
    }

    function retrievalBlock(data, esc) {
        const retr = data.retrieval || {};
        let body;
        if (!retr.available) {
            body = `<div class="mem-unavailable"><span class="mem-unavailable-dot"></span>`
                + `<span>检索观测暂不可用：${esc(retr.reason || "未知原因")}</span></div>`;
        } else if (!retr.has_queries) {
            body = `<div class="mem-unavailable"><span class="mem-unavailable-dot"></span>`
                + `<span>${esc(retr.reason || "OpenViking 检索观测暂无查询")}</span></div>`;
        } else {
            const entries = queryTypeEntries(retr.queries_by_type);
            const tiles = [
                ["查询次数", fmtNumber(retr.total_queries), "count"],
                ["命中率（有结果）", fmtPercent(retr.hit_rate), "hit"],
                ["零结果率", fmtPercent(retr.zero_result_rate), "zero"],
                ["平均返回条数", Number(retr.avg_results_per_query || 0).toFixed(2), "count"],
                ["平均相关度", fmtScore(retr.avg_score), "score"],
                ["分数范围", `${fmtScore(retr.min_score)} ~ ${fmtScore(retr.max_score)}`, "score"],
                ["平均检索耗时", fmtDuration(retr.avg_latency_ms), "latency"],
                ["最大检索耗时", fmtDuration(retr.max_latency_ms), "latency"],
                ["重排 使用 / 回退", `${fmtNumber(retr.rerank_used)} / ${fmtNumber(retr.rerank_fallback)}`, "count"],
            ];
            const tileHtml = tiles.map(([label, value, tone]) => `<div class="mem-kv-item mem-kv-item--${tone}">
                <span class="mem-kv-label">${esc(label)}</span>
                <span class="mem-kv-value">${esc(value)}</span>
            </div>`).join("");
            let typeHtml = "";
            if (entries.length) {
                const pills = entries.map((entry) => {
                    const key = /^[a-z0-9-]+$/i.test(entry.key) ? entry.key : "other";
                    return `<span class="mem-type-pill mem-type-pill--${key}" title="${esc(entry.tip)}">`
                        + `<span class="mem-type-dot"></span><span>${esc(entry.label)}</span>`
                        + `<b>${fmtNumber(entry.count)}</b></span>`;
                }).join("");
                typeHtml = `<div class="mem-types">
                    <div class="mem-types-head">
                        <span class="mem-kv-label">查询类型</span>
                        <span class="mem-types-hint">按 OV 检索 context_type 分 · 悬停看说明</span>
                    </div>
                    <div class="mem-type-list">${pills}</div>
                    <div class="mem-note">查询类型：<b>未指定类型</b> = 普通语义检索 / 网关自动召回`
                    + `（调用方未传 <code>context_type</code>，不是错误）；<b>技能包检索</b> = 技能包专用检索。</div>
                </div>`;
            }
            body = `<div class="mem-kv">${tileHtml}</div>${typeHtml}`;
        }
        return `<div class="usage-block mem-block mem-block--retrieval">
            <div class="usage-block-head">
                <span class="usage-block-title">检索质量 · OpenViking 观测</span>
                <span class="usage-block-hint">系统级 · 进程累计 · 重启清零 · 不随身份/天数变化</span>
            </div>
            ${body}
            <div class="mem-note">平均相关度是 OV 检索打分（0–1）的平均，作为「准确性代理」；不是人工标注准确率。</div>
        </div>`;
    }

    function notesBlock(recall, esc) {
        const dynamic = recall && Number(recall.requests || 0) > 0
            ? `<li>全请求召回覆盖率 = 有召回请求 / 全部请求：${esc(fmtPercent(recall.recall_rate))}`
              + `（${esc(fmtNumber(recall.recall_requests))} / ${esc(fmtNumber(recall.requests))}，`
              + "含续轮/辅助请求，天然偏低，仅作参考）。</li>"
            : "";
        return `<div class="usage-block mem-block mem-block--notes">
            <div class="usage-block-head">
                <span class="usage-block-title">口径说明</span>
                <span class="usage-block-hint">公式与准确性边界</span>
            </div>
            <ul class="usage-notes">
                <li><b>首轮召回率</b> = 有记忆召回的首轮请求 / 首轮请求。记忆在会话首轮注入，续轮复用上下文与缓存，通常不再重复召回。</li>
                <li><b>平均召回条数</b> = recall_count 合计 / 有召回请求数；<b>召回耗时</b> = 有召回请求的 recall_ms 平均，
                    <b>召回耗时占比</b> = 这些请求的 recall_ms / duration_ms。</li>
                <li><b>检索命中率</b> = 1 − 零结果率；<b>检索相关度</b> = OV 检索 avg_score（0–1）。它们来自 OpenViking
                    <code>/api/v1/observer/retrieval</code>，是<b>系统级、服务进程累计</b>的观测（重启清零），
                    不随身份/天数变化，只作当前环境检索健康度与准确性的代理参考。</li>
                <li><b>关于「准确性」</b>：真正的记忆准确率（召回内容是否相关/正确）需要人工标注或用户反馈真值，当前没有该数据；
                    这里不把检索相关度伪装成准确率。后续接入反馈/评测集后，会在此页显示真实的准确率。</li>
                ${dynamic}
                <li>只统计经过 OpenViking 网关的请求；按当前身份视角归属——团队视角只算能归属到你本人的请求（本机指纹匹配）。</li>
            </ul>
        </div>`;
    }

    function render(data, opts) {
        const d = data || {};
        const esc = (opts && opts.esc) || ((value) => String(value === null || value === undefined ? "" : value));
        const recall = d.recall || {};
        const retr = d.retrieval || {};
        const scopeNote = opts && typeof opts.scopeFilterNote === "function"
            ? opts.scopeFilterNote(d) : "";
        const scopeHtml = scopeNote
            ? `<div class="usage-scope-note">${esc(scopeNote)}</div>` : "";
        if (!d.has_data || !Number(recall.requests || 0)) {
            return `${scopeHtml}
                <div class="usage-block mem-block mem-block--empty">
                    <div class="usage-block-head">
                        <span class="usage-block-title">记忆召回</span>
                        <span class="usage-block-hint">近 ${esc(d.days || 7)} 天</span>
                    </div>
                    <div class="usage-empty mem-empty">${esc(recallEmptyText(d))}</div>
                </div>
                ${retrievalBlock(d, esc)}
                ${notesBlock(recall, esc)}`;
        }
        const hasQueries = Boolean(retr.available && retr.has_queries);
        const unavailableHint = retr.available ? "OV 检索暂无查询" : "OV 检索观测不可用";
        const cards = [
            card("首轮召回率",
                 Number(recall.first_requests || 0) ? fmtPercent(recall.first_recall_rate) : "—",
                 Number(recall.first_requests || 0)
                     ? `首轮 ${fmtNumber(recall.first_requests)} 次 · 召回 ${fmtNumber(recall.first_recall_requests)} 次`
                     : "本期没有首轮请求"),
            card("平均召回条数", fmtItems(recall.avg_recall_items),
                 `召回 ${fmtNumber(recall.recall_requests)} 次 · 共 ${fmtNumber(recall.recall_items)} 条`),
            card("召回耗时", fmtDuration(recall.avg_recall_ms),
                 recall.recall_ms_share === null || recall.recall_ms_share === undefined
                     ? "有召回请求的平均召回耗时"
                     : `占该请求耗时 ${fmtPercent(recall.recall_ms_share)}`),
            card("检索命中率", hasQueries ? fmtPercent(retr.hit_rate) : "—",
                 hasQueries ? "OV 检索有结果占比 · 系统级" : unavailableHint),
            card("检索相关度", hasQueries ? fmtScore(retr.avg_score) : "—",
                 hasQueries ? "准确性代理 · 检索均分 0–1" : "准确性代理 · 暂无数据"),
            card("检索耗时", hasQueries ? fmtDuration(retr.avg_latency_ms) : "—",
                 hasQueries ? "OV 检索平均耗时 · 系统级" : unavailableHint),
        ].join("");
        return `${scopeHtml}
            <div class="usage-cards mem-cards">${cards}</div>
            <div class="usage-block mem-block mem-block--chart">
                <div class="usage-block-head">
                    <span class="usage-block-title">每日首轮召回率</span>
                    <span class="usage-block-hint">柱高 = 当日首轮召回率 · 悬停看首轮/召回/条数</span>
                </div>
                ${chartHtml(recall.series || [], esc)}
            </div>
            <div class="usage-block mem-block mem-block--kind">
                <div class="usage-block-head">
                    <span class="usage-block-title">召回 · 按请求类型</span>
                    <span class="usage-block-hint">首轮注入记忆，续轮复用上下文</span>
                </div>
                ${kindTable(recall, esc)}
            </div>
            <div class="usage-block mem-block mem-block--model">
                <div class="usage-block-head">
                    <span class="usage-block-title">召回 · 按模型</span>
                    <span class="usage-block-hint">首轮召回率 / 平均条数 / 召回耗时</span>
                </div>
                ${modelTable(recall, esc)}
            </div>
            ${retrievalBlock(d, esc)}
            ${notesBlock(recall, esc)}`;
    }

    window.OVMemoryMetrics = { render, applyChart };
})();
