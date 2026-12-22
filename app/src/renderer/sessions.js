/* 「会话」页：对齐 magpie 的会话列表
 *
 * 数据来自本机各 Agent 的会话文件（main 进程 scanLocalCatalog），
 * 只在本机展示：客户端 tabs / 搜索 / 目录树分组 / 会话行（时间·模型·token·id）/
 * 选择 / 回收站（App 内软隐藏，不删除 Agent 原文件）/ 本机对话正文。
 */

(function () {
    "use strict";

    const CLIENT_META = [
        { id: "dsh", label: "DeepSeek Harness" },
        { id: "codex", label: "Codex" },
        { id: "workbuddy", label: "WorkBuddy" },
        { id: "claude", label: "Claude Code" },
    ];
    const TRASH_KEY = "ovagent.localSessions.trash.v1";

    const state = {
        all: [],
        loaded: false,
        loading: false,
        error: "",
        client: "dsh",
        query: "",
        trashMode: false,
        selectMode: false,
        selected: new Set(),
        expanded: new Set(),
        autoClient: "",
        open: new Set(),
        transcripts: new Map(),
        trash: readTrash(),
    };

    let root = null;

    function readTrash() {
        try {
            const raw = JSON.parse(localStorage.getItem(TRASH_KEY) || "[]");
            return new Set(Array.isArray(raw) ? raw.filter((value) => typeof value === "string") : []);
        } catch (error) {
            return new Set();
        }
    }

    function saveTrash() {
        try {
            localStorage.setItem(TRASH_KEY, JSON.stringify([...state.trash]));
        } catch (error) { /* ignore */ }
    }

    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function keyOf(session) {
        return `${session.client}:${session.session_id}`;
    }

    function fmtTokens(value) {
        const n = Number(value) || 0;
        if (n < 1000) return String(n);
        if (n < 1000000) return `${(n / 1000).toFixed(1)}K`;
        if (n < 1000000000) return `${(n / 1000000).toFixed(2)}M`;
        return `${(n / 1000000000).toFixed(2)}B`;
    }

    function fmtCost(cost) {
        if (cost === null || cost === undefined) return "—";
        const n = Number(cost);
        if (!Number.isFinite(n)) return "—";
        if (n === 0) return "$0";
        if (n < 0.001) return `$${n.toFixed(5)}`;
        if (n < 1) return `$${n.toFixed(3)}`;
        if (n < 100) return `$${n.toFixed(3)}`;
        return `$${n.toFixed(2)}`;
    }

    function relTime(ms) {
        if (!ms) return "";
        const diff = Date.now() - ms;
        if (diff < 60 * 1000) return "刚刚";
        if (diff < 3600 * 1000) return `${Math.floor(diff / 60000)}分钟前`;
        if (diff < 86400 * 1000) return `${Math.floor(diff / 3600000)}小时前`;
        if (diff < 2 * 86400 * 1000) return "昨天";
        if (diff < 3 * 86400 * 1000) return "前天";
        if (diff < 7 * 86400 * 1000) return `${Math.floor(diff / 86400000)}天前`;
        if (diff < 30 * 86400 * 1000) {
            const weeks = Math.floor(diff / (7 * 86400000));
            return weeks <= 1 ? "上周" : `${weeks}周前`;
        }
        if (diff < 365 * 86400 * 1000) {
            const months = Math.floor(diff / (30 * 86400000));
            return months <= 1 ? "上个月" : `${months}个月前`;
        }
        return `${Math.floor(diff / (365 * 86400000))}年前`;
    }

    /* ---------- 路径分组 ---------- */

    function splitCwd(cwd) {
        const raw = String(cwd || "").trim().replace(/[\\/]+$/, "");
        if (!raw) return null;
        const sep = raw.includes("\\") ? "\\" : "/";
        const parts = raw.split(/[\\/]+/).filter(Boolean);
        if (!parts.length) return null;
        const key = parts.join("/");
        const parentKey = parts.length > 1 ? parts.slice(0, -1).join("/") : "";
        return {
            key,
            sep,
            parts,
            name: parts[parts.length - 1],
            displayPath: raw,
            parentPath: parts.length > 1 ? parts.slice(0, -1).join(sep) : "",
            parentKey,
        };
    }

    function parentKeyOf(key) {
        const raw = String(key || "");
        const slash = raw.lastIndexOf("/");
        return slash > 0 ? raw.slice(0, slash) : "";
    }

    function buildGroups(list) {
        const byKey = new Map();
        const nodes = [];
        for (const session of list) {
            const info = splitCwd(session.cwd);
            const key = info ? info.key : "__unknown__";
            let node = byKey.get(key);
            if (!node) {
                node = {
                    key,
                    name: info ? info.name : "未知目录",
                    displayPath: info ? info.displayPath : "未记录 cwd",
                    parentPath: info ? info.parentPath : "",
                    parentKey: info ? info.parentKey : "",
                    sessions: [],
                    children: [],
                    parent: null,
                    count: 0,
                    latest: 0,
                    latestTitle: "",
                };
                byKey.set(key, node);
                nodes.push(node);
            }
            node.sessions.push(session);
        }
        for (const node of nodes) {
            let p = node.parentKey;
            while (p && !byKey.has(p)) p = parentKeyOf(p);
            node.parent = p && byKey.has(p) ? byKey.get(p) : null;
        }
        for (const node of nodes) {
            node.sessions.sort((a, b) => (b.last_at_ms || 0) - (a.last_at_ms || 0));
            if (node.parent) node.parent.children.push(node);
        }
        const roots = nodes.filter((node) => !node.parent);
        const finalize = (node) => {
            let count = node.sessions.length;
            let latest = node.sessions[0] ? node.sessions[0].last_at_ms || 0 : 0;
            let latestTitle = node.sessions[0] ? node.sessions[0].title || "" : "";
            for (const child of node.children) {
                finalize(child);
                count += child.count;
                if (child.latest > latest) {
                    latest = child.latest;
                    latestTitle = child.latestTitle;
                }
            }
            node.count = count;
            node.latest = latest;
            node.latestTitle = latestTitle;
            node.children.sort((a, b) => b.latest - a.latest);
        };
        roots.forEach(finalize);
        roots.sort((a, b) => b.latest - a.latest);
        return roots;
    }

    function autoExpand(roots) {
        if (state.autoClient === state.client) return;
        state.expanded = new Set();
        let node = roots[0] || null;
        while (node) {
            state.expanded.add(node.key);
            node = node.children[0] || null;
        }
        state.autoClient = state.client;
    }

    /* ---------- 数据加载 ---------- */

    async function load(force) {
        if (state.loading) return;
        if (state.loaded && !force) {
            renderAll();
            return;
        }
        state.loading = true;
        state.error = "";
        renderAll();
        try {
            const result = await window.ovAgent.listLocalSessions();
            if (result && result.error) {
                state.error = String(result.error);
            } else {
                state.all = (result && Array.isArray(result.sessions)) ? result.sessions : [];
                state.loaded = true;
                state.autoClient = "";
                clampClient();
            }
        } catch (error) {
            state.error = String((error && error.message) || error);
        }
        state.loading = false;
        renderAll();
    }

    function clampClient() {
        const counts = clientCounts();
        if (!counts[state.client] && state.loaded) {
            const first = CLIENT_META.find((meta) => counts[meta.id] > 0);
            if (first) state.client = first.id;
        }
    }

    function clientCounts() {
        const counts = {};
        for (const meta of CLIENT_META) counts[meta.id] = 0;
        for (const session of state.all) {
            if (state.trash.has(keyOf(session))) continue;
            counts[session.client] = (counts[session.client] || 0) + 1;
        }
        return counts;
    }

    /* ---------- 渲染：外壳 ---------- */

    function renderTabs(counts) {
        return CLIENT_META.map((meta) => {
            const count = counts[meta.id] || 0;
            const on = !state.trashMode && state.client === meta.id && !state.error;
            return `<button class="ls-tab${on ? " is-on" : ""}" data-ls-action="tab" data-client="${meta.id}">
                <i class="ls-dot" data-client="${meta.id}"></i>
                <span>${esc(meta.label)}</span>
                <span class="ls-tab-count">${count}</span>
            </button>`;
        }).join("");
    }

    function shellHtml(tabsHtml) {
        const trashCount = state.trash.size;
        const searchValue = esc(state.query);
        return `
            <div class="ls-head">
                <div class="ls-tabs">${tabsHtml}</div>
                <div class="ls-tools">
                    <div class="ls-search"><input id="lsSearch" type="search" placeholder="搜索会话" value="${searchValue}" autocomplete="off" spellcheck="false"></div>
                    <button class="ls-btn" data-ls-action="refresh" title="重新读取本机会话文件">⟳ 刷新</button>
                    <button class="ls-btn${state.selectMode ? " is-on" : ""}" data-ls-action="select">${state.selectMode ? "完成" : "选择"}</button>
                    <button class="ls-btn${state.trashMode ? " is-on" : ""}" data-ls-action="trash">回收站${trashCount ? ` (${trashCount})` : ""}</button>
                </div>
            </div>
            <div class="ls-note">数据直接读自本机会话文件（DSH / Codex / Claude Code / WorkBuddy），只在本机处理；子代理/子会话不单独占一行。<br>
                输入 = 未缓存输入 · 输出 = 模型生成 · 缓存 = 缓存读/写 · 成本按 magpie 同源价目表（models.dev，USD）；合计 = 输入 + 输出（不含缓存读）。</div>
            <div id="lsBatch"></div>
            <div class="ls-list" id="lsList"></div>`;
    }

    function renderBatch() {
        const box = root && root.querySelector("#lsBatch");
        if (!box) return;
        if (!state.selectMode || state.trashMode) {
            box.innerHTML = "";
            return;
        }
        const selected = state.selected.size;
        box.innerHTML = `<div class="ls-batch">
            <span>已选 <b>${selected}</b> 个会话</span>
            <button class="ls-btn" data-ls-action="select-all">全选当前列表</button>
            <span class="ls-batch-spacer"></span>
            <button class="ls-btn is-danger" data-ls-action="move-trash"${selected ? "" : " disabled"}>移入回收站</button>
            <button class="ls-btn" data-ls-action="cancel-select">取消</button>
        </div>`;
    }

    function visibleList() {
        if (state.trashMode) {
            return state.all.filter((session) => state.trash.has(keyOf(session)));
        }
        const query = state.query.trim().toLowerCase();
        return state.all.filter((session) => {
            if (state.trash.has(keyOf(session))) return false;
            if (session.client !== state.client) return false;
            if (!query) return true;
            return `${session.title || ""}\n${session.cwd || ""}\n${session.session_id || ""}\n${session.model || ""}`
                .toLowerCase().includes(query);
        });
    }

    /* ---------- 渲染：会话行 / 分组 ---------- */

    function transcriptHtml(key) {
        const entry = state.transcripts.get(key);
        if (!entry || entry.loading) {
            return `<div class="ls-transcript"><div class="ls-transcript-note">正在读本机对话…</div></div>`;
        }
        if (entry.error) {
            return `<div class="ls-transcript"><div class="ls-transcript-note">读取失败：${esc(entry.error)}</div></div>`;
        }
        const data = entry.data || {};
        if (!data.found) {
            return `<div class="ls-transcript"><div class="ls-transcript-note">本机找不到这份会话的对话文件，或该客户端暂不支持查看正文。</div></div>`;
        }
        const parts = data.parts || [];
        const head = `<div class="ls-transcript-head"><span>本机对话正文 · ${esc(data.file || "")}${data.cut ? "（只显示最近部分）" : ""}</span><button class="ls-icon-btn" data-ls-action="close-transcript" title="收起">✕</button></div>`;
        if (!parts.length) return `<div class="ls-transcript">${head}<div class="ls-transcript-note">没有可显示的对话内容。</div></div>`;
        const body = parts.map((part) => {
            const role = part.role || "text";
            const label = role === "user" ? "用户" : role === "assistant" ? "助手" : role === "tool" ? `工具 · ${part.name || ""}` : role;
            return `<div class="ls-transcript-part" data-role="${esc(role)}"><span class="ls-transcript-role">${esc(label)}</span><pre class="ls-transcript-text">${esc(part.text || "")}</pre></div>`;
        }).join("");
        return `<div class="ls-transcript">${head}${body}</div>`;
    }

    function tokenStat(cls, label, value, title) {
        return `<span class="ls-stat ${cls}" title="${esc(title)}"><span class="ls-stat-label">${esc(label)}</span><b>${esc(value)}</b></span>`;
    }

    function sessionRow(session) {
        const key = keyOf(session);
        const tokens = session.tokens || {};
        const open = state.open.has(key);
        const selected = state.selected.has(key);
        const title = session.title || "（无标题会话）";
        const model = session.model || "未知模型";
        const total = tokens.total_tokens || 0;
        const sid = session.session_id || "";
        const sidShort = sid.length > 12 ? `${sid.slice(0, 8)}…${sid.slice(-4)}` : sid;
        const cost = fmtCost(session.cost_usd);
        const costTitle = session.cost_usd === null || session.cost_usd === undefined
            ? "未在 magpie 同源价目表（models.dev）中找到该模型，不猜价"
            : "按 magpie 同源价目表（models.dev，USD / 百万 token）估算";
        const stats = `<div class="ls-stats">
            ${tokenStat("is-in", "输入", fmtTokens(tokens.input_tokens || 0), "未缓存输入 token（不含缓存读）")}
            ${tokenStat("is-out", "输出", fmtTokens(tokens.output_tokens || 0), "模型生成 token")}
            ${tokenStat("is-cache", "缓存", fmtTokens(tokens.cache_tokens || 0), "缓存读 + 缓存写 token")}
            <span class="ls-stat is-cost" title="${esc(costTitle)}"><span class="ls-stat-label">成本</span><b>${esc(cost)}</b></span>
        </div>`;
        return `<div class="ls-session${open ? " is-open" : ""}" data-session-key="${esc(key)}">
            <div class="ls-session-top">
                ${state.selectMode ? `<input class="ls-check" type="checkbox" data-ls-action="check" data-key="${esc(key)}"${selected ? " checked" : ""}>` : ""}
                <div class="ls-session-main">
                    <div class="ls-session-title" title="${esc(title)}"><span class="ls-row-toggle">▸</span><span>${esc(title)}</span></div>
                    <div class="ls-session-meta">
                        <span class="ls-model" title="${esc(model)}">${esc(model)}</span>
                        <span class="ls-mono" title="${esc(sid)}">${esc(sidShort)}</span>
                    </div>
                </div>
                <div class="ls-session-side">
                    <div class="ls-side-line">
                        <span class="ls-time">${esc(relTime(session.last_at_ms))}</span>
                        <span class="ls-total" title="输入 + 输出（不含缓存读）"><b>${esc(fmtTokens(total))}</b> tokens</span>
                        ${state.trashMode
                            ? `<button class="ls-btn ls-restore-btn" data-ls-action="restore" data-key="${esc(key)}">恢复</button>`
                            : (state.selectMode ? "" : `<button class="ls-icon-btn is-danger" data-ls-action="delete" data-key="${esc(key)}" title="移到回收站">
                            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/></svg>
                        </button>`)}
                    </div>
                </div>
            </div>
            ${stats}
            ${open ? transcriptHtml(key) : ""}
        </div>`;
    }

    function groupHtml(node, searching) {
        const expanded = searching || state.expanded.has(node.key);
        const title = node.latestTitle || "（无标题会话）";
        const sessionRows = node.sessions.map(sessionRow).join("");
        const childHtml = node.children.map((child) => groupHtml(child, searching)).join("");
        return `<div class="ls-group${expanded ? " is-open" : ""}">
            <div class="ls-group-row" data-ls-action="toggle-group" data-key="${esc(node.key)}">
                <span class="ls-caret">▸</span>
                <div class="ls-group-main">
                    <div class="ls-group-line1">
                        <span class="ls-group-name" title="${esc(node.displayPath)}">${esc(node.name)}</span>
                        <span class="ls-group-path" title="${esc(node.displayPath)}">${esc(node.parentPath)}</span>
                    </div>
                    <div class="ls-group-title" title="${esc(title)}">${esc(title)}</div>
                </div>
                <div class="ls-group-side">
                    <span class="ls-time">${esc(relTime(node.latest))}</span>
                    <span class="ls-count">${node.count} 个会话</span>
                </div>
            </div>
            ${expanded ? `${sessionRows ? `<div class="ls-sessions">${sessionRows}</div>` : ""}${childHtml}` : ""}
        </div>`;
    }

    function renderList() {
        const list = root && root.querySelector("#lsList");
        if (!list) return;
        if (state.loading && !state.loaded) {
            list.innerHTML = `<div class="ls-skeleton">${"<div class=\"ls-skeleton-row\"></div>".repeat(6)}</div>
                <div class="ls-empty">正在扫描本机会话文件…首次会解码 DSH/Codex 大文件（约 25 秒），之后走缓存秒开。</div>`;
            return;
        }
        if (state.error) {
            list.innerHTML = `<div class="ls-empty is-error">读取本机会话失败：${esc(state.error)}<br><br><button class="ls-btn" data-ls-action="refresh">重试</button></div>`;
            return;
        }
        const visible = visibleList();
        if (state.trashMode) {
            const rows = visible.map(sessionRow).join("");
            list.innerHTML = `<div class="ls-trash-head"><span>回收站里 <b>${visible.length}</b> 个会话（App 内隐藏，原文件未删除）</span><span class="ls-batch-spacer"></span><button class="ls-btn" data-ls-action="restore-all"${visible.length ? "" : " disabled"}>全部恢复</button></div>
                ${rows || `<div class="ls-empty">回收站是空的</div>`}`;
            return;
        }
        if (!visible.length) {
            const query = state.query.trim();
            list.innerHTML = `<div class="ls-empty">${query ? `没有匹配「${esc(query)}」的会话` : "这个客户端还没有本机会话"}</div>`;
            return;
        }
        const roots = buildGroups(visible);
        autoExpand(roots);
        const searching = Boolean(state.query.trim());
        list.innerHTML = roots.map((node) => groupHtml(node, searching)).join("");
    }

    function renderAll() {
        if (!root) return;
        clampClient();
        const counts = clientCounts();
        root.innerHTML = shellHtml(renderTabs(counts));
        renderBatch();
        renderList();
    }

    /* ---------- 交互 ---------- */

    async function openTranscript(key) {
        if (state.transcripts.has(key)) return;
        const session = state.all.find((item) => keyOf(item) === key);
        if (!session) return;
        state.transcripts.set(key, { loading: true });
        renderList();
        try {
            const data = await window.ovAgent.readTranscript({ client: session.client, sessionId: session.session_id });
            state.transcripts.set(key, { data });
        } catch (error) {
            state.transcripts.set(key, { error: String((error && error.message) || error) });
        }
        if (state.open.has(key)) renderList();
    }

    function toggleOpen(key) {
        if (state.open.has(key)) {
            state.open.delete(key);
            renderList();
            return;
        }
        state.open.add(key);
        renderList();
        openTranscript(key);
    }

    function deleteKeys(keys) {
        for (const key of keys) {
            state.trash.add(key);
            state.selected.delete(key);
            state.open.delete(key);
        }
        saveTrash();
        renderAll();
    }

    function bind() {
        root.onclick = (event) => {
            const actionEl = event.target.closest("[data-ls-action]");
            if (actionEl) {
                const action = actionEl.dataset.lsAction;
                if (action === "tab") {
                    state.client = actionEl.dataset.client || "dsh";
                    state.trashMode = false;
                    state.selectMode = false;
                    state.selected.clear();
                    state.open.clear();
                    state.autoClient = "";
                    state.expanded = new Set();
                    state.query = "";
                    renderAll();
                } else if (action === "refresh") {
                    state.loaded = false;
                    load(true);
                } else if (action === "select") {
                    state.trashMode = false;
                    state.selectMode = !state.selectMode;
                    state.selected.clear();
                    renderAll();
                } else if (action === "trash") {
                    state.trashMode = !state.trashMode;
                    state.selectMode = false;
                    state.selected.clear();
                    state.open.clear();
                    renderAll();
                } else if (action === "toggle-group") {
                    event.preventDefault();
                    event.stopPropagation();
                    const key = actionEl.dataset.key || "";
                    if (state.expanded.has(key)) state.expanded.delete(key);
                    else state.expanded.add(key);
                    renderList();
                } else if (action === "delete") {
                    event.stopPropagation();
                    deleteKeys([actionEl.dataset.key || ""]);
                } else if (action === "check") {
                    event.stopPropagation();
                    const key = actionEl.dataset.key || "";
                    if (actionEl.checked) state.selected.add(key);
                    else state.selected.delete(key);
                    renderBatch();
                } else if (action === "select-all") {
                    event.stopPropagation();
                    for (const session of visibleList()) state.selected.add(keyOf(session));
                    renderList();
                    renderBatch();
                } else if (action === "cancel-select") {
                    state.selectMode = false;
                    state.selected.clear();
                    renderAll();
                } else if (action === "move-trash") {
                    deleteKeys([...state.selected]);
                } else if (action === "close-transcript") {
                    event.stopPropagation();
                    state.open.clear();
                    renderList();
                } else if (action === "restore") {
                    state.trash.delete(actionEl.dataset.key || "");
                    saveTrash();
                    renderAll();
                } else if (action === "restore-all") {
                    state.trash.clear();
                    saveTrash();
                    renderAll();
                }
                return;
            }
            if (event.target.closest(".ls-transcript")) return;
            const sessionEl = event.target.closest("[data-session-key]");
            if (sessionEl) {
                const key = sessionEl.dataset.sessionKey || "";
                if (state.selectMode) {
                    if (state.selected.has(key)) state.selected.delete(key);
                    else state.selected.add(key);
                    renderList();
                    renderBatch();
                } else {
                    toggleOpen(key);
                }
            }
        };
        root.oninput = (event) => {
            if (event.target && event.target.id === "lsSearch") {
                state.query = event.target.value || "";
                renderList();
            }
        };
    }

    function render() {
        root = document.getElementById("lsRoot");
        if (!root) return;
        if (!root.dataset.bound) {
            root.dataset.bound = "1";
            bind();
        }
        if (!state.loaded && !state.loading) {
            load(false);
            return;
        }
        renderAll();
    }

    window.OVLocalSessions = { render };
})();
