/* App「统计 → 用量」响应速度块：输出速度 TPS（端到端）+ TTFT 现状 + 按模型。

数据来自 `/api/agent/usage` 的 `speed` 对象（src/domain/usage_speed.py）。
CSP 是 style-src 'self'：HTML 不写内联 style；全部走 speed.css 类。
TTFT 现在没有数据（OV v0.5.3 日志只有总耗时），接口返回 ttft_available=false / null，
页面显示「—」+ 原因；以后接口给出 ttft_ms/ttft_available=true 时本渲染器自动显示数值。
*/

(function () {
    function fmtNumber(value) {
        const n = Number(value || 0);
        if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
        if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
        if (n >= 1e3) return (n / 1e3).toFixed(1) + "K";
        return String(n);
    }

    function fmtDuration(ms) {
        const n = Number(ms || 0);
        if (!n) return "—";
        if (n >= 3600_000) return (n / 3600_000).toFixed(1) + "h";
        if (n >= 60_000) return (n / 60_000).toFixed(1) + "min";
        return n >= 1000 ? (n / 1000).toFixed(1) + "s" : Math.round(n) + "ms";
    }

    function fmtTps(value) {
        if (value === null || value === undefined || Number.isNaN(Number(value))) return null;
        return Number(value).toFixed(1);
    }

    function render(stats, esc) {
        const speed = stats && stats.speed;
        if (!speed || typeof speed !== "object") return "";
        const safe = typeof esc === "function" ? esc : (value) => String(value == null ? "" : value);
        const tps = fmtTps(speed.output_tps);
        const ttft = speed.ttft_ms;
        const hasTtft = Boolean(speed.ttft_available)
            && ttft !== null && ttft !== undefined && Number(ttft) > 0;
        const samples = Number(speed.sample_requests || 0);
        const totalRequests = Number((stats.totals && stats.totals.requests) || 0);
        const outputTokens = Number(speed.output_tokens || 0);
        const durationMs = Number(speed.duration_ms || 0);
        const tpsValue = tps !== null
            ? `${tps}<span class="speed-unit"> tok/s</span>` : "—";
        const tpsSub = tps !== null
            ? `输出 ${fmtNumber(outputTokens)} tokens · 累计 ${fmtDuration(durationMs)}`
            : "没有成功且有输出的请求";
        const ttftValue = hasTtft ? fmtDuration(ttft) : "—";
        const ttftSub = hasTtft
            ? `平均 · ${fmtNumber(speed.ttft_samples)} 条样本`
            : "网关未记录首 token 时间";
        const ttftNote = hasTtft
            ? "TTFT = 首 token 到达平均耗时；纯解码 TPS 可用 output_tokens / (耗时 − TTFT) 另算。"
            : `TTFT 暂无数据：${safe(speed.ttft_reason
                || "OV 网关请求日志未记录首 token 时间，当前无法计算 TTFT（不用总耗时冒充）")}。`;
        const models = Array.isArray(speed.by_model) ? speed.by_model : [];
        const rows = models.map((item) => `<tr>
                <td><span class="speed-model"><span class="speed-dot"></span>${safe(item.model || "（未命名模型）")}</span></td>
                <td>${fmtNumber(item.requests)}</td>
                <td>${fmtNumber(item.output_tokens)}</td>
                <td>${fmtDuration(item.duration_ms)}</td>
                <td class="speed-tps-cell">${fmtTps(item.output_tps) === null ? "—" : fmtTps(item.output_tps)}</td>
            </tr>`).join("");
        const tableHtml = models.length ? `<div class="speed-model-head">
                <span>按模型</span>
                <span class="speed-model-hint">端到端 TPS · 成功且有输出的请求</span>
            </div>
            <div class="speed-table-wrap"><table class="speed-table">
                <thead><tr><th>模型</th><th>请求</th><th>输出 tokens</th><th>耗时</th><th>TPS</th></tr></thead>
                <tbody>${rows}</tbody>
            </table></div>` : "";
        return `<div class="usage-block speed-block">
            <div class="usage-block-head">
                <span class="usage-block-title">响应速度</span>
                <span class="usage-block-hint">端到端 TPS = 输出 tokens / 总耗时（含首 token 等待与工具轮次）</span>
            </div>
            <div class="speed-tiles">
                <div class="speed-tile speed-tile--tps">
                    <span class="speed-label">输出速度 TPS</span>
                    <span class="speed-value">${tpsValue}</span>
                    <span class="speed-sub">${safe(tpsSub)}</span>
                </div>
                <div class="speed-tile speed-tile--ttft">
                    <span class="speed-label">首 token 耗时 TTFT</span>
                    <span class="speed-value${hasTtft ? "" : " is-muted"}">${safe(ttftValue)}</span>
                    <span class="speed-sub">${safe(ttftSub)}</span>
                </div>
                <div class="speed-tile speed-tile--sample">
                    <span class="speed-label">有效请求</span>
                    <span class="speed-value">${fmtNumber(samples)}<span class="speed-value-unit"> / ${fmtNumber(totalRequests)}</span></span>
                    <span class="speed-sub">成功且有输出 · 不含辅助/错误</span>
                </div>
            </div>
            ${tableHtml}
            <div class="speed-note">口径：输出速度 = 成功且有输出请求的 Σoutput_tokens / Σduration_ms；端到端（含首 token 等待与工具轮次），排除错误、空输出与辅助请求。</div>
            <div class="speed-note${hasTtft ? "" : " speed-note--warn"}">${safe(ttftNote)}</div>
        </div>`;
    }

    window.OVSpeedMetrics = { render };
})();
