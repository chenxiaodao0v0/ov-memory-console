/* 分歧可见化
 *
 * 提炼时对立结论会被保留并在正文末尾写入 `## 冲突记录`，但那段文字埋在正文里，
 * 列表页看不出来。这里把结果抽出来：命中过的行加徽章，面板列出全部有分歧的条目。
 *
 * 与 conflict.js 的区别：
 *   conflict.js  = 分享前查重（内容重复）
 *   divergence.js = 结论矛盾（观点对立）
 */

let divergenceState = null;   // { items: [...], scanned, count }

/** 命中过的 URI 集合，供列表渲染时打徽章 */
function divergenceSet() {
    return new Set((divergenceState?.items || []).map((x) => x.uri));
}

/** 工具栏按钮：主动扫描（扫描要读全文，不做首屏加载） */
async function checkDivergence(button) {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "检查中…";
    try {
        const category = el("categorySel") ? el("categorySel").value : "cases";
        // 快路径：提炼时已登记的分歧，查台账即可（毫秒级，不读正文）
        const known = await api(`/api/divergence/known?user=${encodeURIComponent(state.user)}`);
        if (known.count) {
            const pageUris = new Set((state.memories || []).map((m) => m.uri));
            const hit = (known.uris || []).filter((u) => pageUris.has(u));
            if (hit.length) {
                divergenceState = { items: hit.map((u) => ({ uri: u, name: u.split("/").pop() })), scanned: pageUris.size, count: hit.length };
                setStatus(`本页有 ${hit.length} 条已登记的分歧（来自提炼记录）`, "warn");
                renderMemories();
                renderDivergencePanel();
                return;
            }
        }
        // 慢路径：台账没有，逐篇读正文（受单篇 ~200ms 限制，只扫当前页）
        const uris = (state.memories || []).map((m) => m.uri);
        if (!uris.length) {
            setStatus("当前没有可检查的条目", "warn");
            return;
        }
        const data = await api(`/api/divergence?user=${encodeURIComponent(state.user)}`
            + `&category=${encodeURIComponent(category)}&refresh=1`
            + `&uris=${encodeURIComponent(uris.join(","))}`);
        divergenceState = data;
        if (!data.count) {
            setStatus(`本页 ${data.scanned} 条里没有发现分歧标注`, "ok");
        } else {
            setStatus(`本页发现 ${data.count} 条带分歧标注的记忆（共扫描 ${data.scanned} 条）`, "warn");
        }
        renderMemories();
        renderDivergencePanel();
    } catch (error) {
        setStatus(`检查分歧失败：${error.message}`, "err");
    } finally {
        button.disabled = false;
        button.textContent = label;
    }
}

/** 面板：列出有分歧的条目，点名字可预览 */
function renderDivergencePanel() {
    const host = el("divergenceSlot");
    if (!host) return;
    const items = divergenceState?.items || [];
    if (!items.length) {
        host.innerHTML = "";
        return;
    }
    const rows = items.map((it) => `
        <div class="divergence-row">
            <button class="divergence-name" data-diverge="${esc(it.uri)}">${esc(it.name)}</button>
            <div class="divergence-detail">
                ${it.partner ? `<div class="divergence-vs">对立条目：${esc(it.partner)}</div>` : ""}
                ${it.mine ? `<div class="divergence-cond">本条前提：${esc(it.mine)}</div>` : ""}
                ${it.theirs ? `<div class="divergence-cond">对方前提：${esc(it.theirs)}</div>` : ""}
            </div>
        </div>`).join("");
    host.innerHTML = `<div class="divergence-box">
        <div class="divergence-head">
            <span class="divergence-title">⚡ 存在分歧的记忆 ${items.length} 条</span>
            <span class="hint">这些条目与其他条目结论相反，已各自保留</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="divergenceClose">收起</button>
        </div>
        <div class="divergence-list">${rows}</div>
    </div>`;
    el("divergenceClose").onclick = () => {
        divergenceState = null;
        renderMemories();
        renderDivergencePanel();
    };
    host.querySelectorAll("[data-diverge]").forEach((btn) => {
        btn.onclick = () => previewMemory(btn.dataset.diverge, null);
    });
}
