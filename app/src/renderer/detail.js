/* 供应商详情页（模型选择 / MCP 引导）
 *
 * 两种形态：
 *   模型型（Claude Code / Codex / DSH）——挑这个客户端能用哪些模型
 *   引导型（WorkBuddy）——它走 MCP，不选模型，展示接入指引 + 首次信任截图
 *
 * 模型列表参考 magpie 的 Model settings：每行一张卡片、上方有搜索、
 * 选中靠底色而不是裸复选框，几百个模型也找得到。
 */

(function () {
    const $ = (id) => document.getElementById(id);

    const RESTART_TEXT = {
        none: "不需要重启",
        "new-session": "开新会话生效",
        required: "必须重启客户端",
    };

    const CLIENT_STATE = {
        configured: { text: "已接管", cls: "ok" },
        drift: { text: "待更新", cls: "warn" },
        unconfigured: { text: "未接管", cls: "" },
        error: { text: "出错", cls: "err" },
    };

    /** 复用 shell.js 里那一份（window.OVLogos），两处不各写一套 */
    function logoOf(id) {
        const map = window.OVLogos || {};
        return map[id] || "";
    }

    let deps = null;
    let keyword = "";

    function esc(value) {
        return deps && deps.esc ? deps.esc(value) : String(value == null ? "" : value);
    }

    /* ---------- 顶部元信息 ---------- */

    /** "未接管"已经由接入状态那行表达了，不用再重复一行提示。 */
    function showDetailNotice(client) {
        if (!client.detail) return false;
        if (client.state === "unconfigured") return false;
        return true;
    }

    function headHtml(client) {
        const meta = CLIENT_STATE[client.state] || CLIENT_STATE.unconfigured;
        const src = logoOf(client.id);
        const logo = src ? `<img class="detail-logo" src="${src}" alt="">` : "";
        const rows = [
            ["接管开关", `<span class="badge ${client.enabled ? "ok" : meta.cls}">${client.enabled ? "代理中" : "未接管"}</span>`],
            ["接入状态", `<span class="badge ${meta.cls}">${meta.text}</span>`],
            ["配置位置", `<b class="mono">${esc(client.file || "—")}</b>`],
            ["生效方式", esc(RESTART_TEXT[client.restart] || "—")],
        ];
        return `
            <div class="detail-head">${logo}<div class="detail-head-rows">
                ${rows.map(([key, value]) => `<div class="kv"><span>${key}</span><b>${value}</b></div>`).join("")}
            </div></div>
            ${showDetailNotice(client) ? `<div class="notice">${esc(client.detail)}</div>` : ""}`;
    }

    /* ---------- 模型列表 ---------- */

    function modelRows(models, picked) {
        const wanted = keyword.trim().toLowerCase();
        const shown = models.filter((model) => {
            if (!wanted) return true;
            const hay = `${model.id} ${model.name || ""}`.toLowerCase();
            return wanted.split(/\s+/).every((word) => hay.includes(word));
        });
        if (!models.length) {
            return `<div class="model-empty">还没有拉到模型目录，点上方「刷新目录」试一次。</div>`;
        }
        if (!shown.length) {
            return `<div class="model-empty">没有匹配「${esc(keyword)}」的模型</div>`;
        }
        return shown.map((model) => {
            const on = picked.has(model.id);
            const name = model.name && model.name !== model.id ? model.name : "";
            // 副标题优先显示名称，没有就用厂商（owned_by）
            const meta = name || (model.owned_by ? `来自 ${model.owned_by}` : "");
            return `<div class="model-row${on ? " on" : ""}" data-model="${esc(model.id)}" role="checkbox"
                         aria-checked="${on ? "true" : "false"}" tabindex="0" title="${esc(model.id)}">
                <span class="model-tick"></span>
                <span class="model-body">
                    <span class="model-id">${esc(model.id)}</span>
                    ${meta ? `<span class="model-meta">${esc(meta)}</span>` : ""}
                </span>
                ${on ? '<span class="model-tag">已选</span>' : ""}
            </div>`;
        }).join("");
    }

    function bindModelRows(onChange) {
        const body = $("detailBody");
        body.querySelectorAll(".model-row").forEach((row) => {
            const toggle = () => {
                const on = row.classList.toggle("on");
                row.setAttribute("aria-checked", on ? "true" : "false");
                const tag = row.querySelector(".model-tag");
                if (on && !tag) {
                    const span = document.createElement("span");
                    span.className = "model-tag";
                    span.textContent = "已选";
                    row.appendChild(span);
                } else if (!on && tag) {
                    tag.remove();
                }
                if (onChange) onChange();
            };
            row.addEventListener("click", toggle);
            row.addEventListener("keydown", (event) => {
                if (event.key === " " || event.key === "Enter") {
                    event.preventDefault();
                    toggle();
                }
            });
        });
    }

    /** 模型清单区（搜索 + 计数 + 卡片列表）。 */
    function modelSection(models, picked) {
        return `
            <div class="detail-section">
                <div class="detail-section-title">
                    <span>可用模型（来自 OpenViking 网关，共 ${models.length} 个）</span>
                </div>
                <div class="model-toolbar">
                    <span class="model-search">
                        <input type="search" id="modelSearch" placeholder="搜索模型 id 或名称" spellcheck="false">
                    </span>
                    <span class="model-count" id="modelCount">${picked.size} / ${models.length}</span>
                    <span class="model-links">
                        <a href="#" id="modelRefresh">刷新目录</a>
                        <a href="#" id="pickAll">全选</a>
                        <a href="#" id="pickNone">清空</a>
                    </span>
                </div>
                <div class="model-list" id="modelList">${modelRows(models, picked)}</div>
            </div>`;
    }

    function bindModelSection(models, onChange) {
        const search = $("modelSearch");
        if (search) {
            search.addEventListener("input", () => {
                keyword = search.value;
                const picked = collectPicked();
                $("modelList").innerHTML = modelRows(models, picked);
                bindModelRows(onChange);
                onChange();
            });
        }
        const setAll = (on) => {
            $("modelList").querySelectorAll(".model-row").forEach((row) => {
                if (row.classList.contains("on") !== on) row.click();
            });
        };
        if ($("modelRefresh")) {
            $("modelRefresh").addEventListener("click", async (event) => {
                event.preventDefault();
                const link = $("modelRefresh");
                if (!link || link.dataset.busy === "1") return;
                link.dataset.busy = "1";
                link.textContent = "刷新中…";
                // 刷新会重渲染整页，先把用户当前的勾选记下来，刷新后恢复
                const before = [...collectPicked()];
                try {
                    await deps.refreshModels({ keepPicked: before });
                } finally {
                    const again = $("modelRefresh");
                    if (again) {
                        again.dataset.busy = "";
                        again.textContent = "刷新目录";
                    }
                }
            });
        }
        if ($("pickAll")) $("pickAll").addEventListener("click", (event) => { event.preventDefault(); setAll(true); });
        if ($("pickNone")) $("pickNone").addEventListener("click", (event) => { event.preventDefault(); setAll(false); });
        bindModelRows(onChange);
    }

    /* ---------- 各客户端的表单 ---------- */

    function slotSelect(label, slot, models, selected) {
        const options = [`<option value="">（不设置）</option>`]
            .concat(models.map((model) => {
                const hit = model.id === selected ? " selected" : "";
                return `<option value="${esc(model.id)}"${hit}>${esc(model.id)}</option>`;
            }));
        // 已选但目录里没有（刚被网关下线）也要显示，避免静默丢失
        if (selected && !models.some((model) => model.id === selected)) {
            options.push(`<option value="${esc(selected)}" selected>${esc(selected)}（网关没有）</option>`);
        }
        return `<label class="field">
            <span>${esc(label)}</span>
            <select data-slot="${esc(slot)}">${options.join("")}</select>
        </label>`;
    }

    function formFor(client, models, mapping) {
        if (client.id === "claude-code") {
            const slots = [["默认模型", "default"], ["sonnet 档", "sonnet"], ["opus 档", "opus"], ["haiku 档", "haiku"]];
            return `<div class="detail-section">
                <div class="detail-section-title"><span>档位映射</span></div>
                <div class="slot-grid">
                    ${slots.map(([label, slot]) => slotSelect(label, slot, models, String(mapping[slot] || ""))).join("")}
                </div>
            </div>`;
        }
        const picked = new Set(Array.isArray(mapping.models) ? mapping.models : []);
        const section = modelSection(models, picked);
        if (client.id === "codex") {
            return section + `<div class="detail-section">
                <div class="detail-section-title"><span>默认档位</span></div>
                ${slotSelect("默认用哪个", "default", models, String(mapping.default || ""))}
            </div>`;
        }
        return section;
    }

    function collectPicked() {
        const picked = new Set();
        document.querySelectorAll("#modelList .model-row.on").forEach((row) => {
            picked.add(row.dataset.model);
        });
        return picked;
    }

    /** 从表单读出选择，组装成控制台要的形状。 */
    function readSelection() {
        const id = deps.detailId();
        if (id === "dsh" || id === "codex") {
            const models = [...collectPicked()];
            const payload = { models };
            const def = document.querySelector('[data-slot="default"]');
            if (def && def.value.trim()) payload.default = def.value.trim();
            return payload;
        }
        const mapping = {};
        document.querySelectorAll("[data-slot]").forEach((select) => {
            const value = select.value.trim();
            if (value) mapping[select.dataset.slot] = value;
        });
        return mapping;
    }

    /* ---------- 引导页（MCP 类客户端：WorkBuddy / Trae）---------- */

    /** Trae CN 专属：教用户找到 MCP 设置并检查 OpenViking 开关是否生效。 */
    function traeGuideHtml() {
        return `
            <div class="trae-guide">
                <div class="trae-guide-step">
                    <div class="trae-guide-title">① 找到 Trae CN 的 MCP 设置入口</div>
                    <img class="guide-shot" src="assets/guide/trae-find-mcp-settings.png"
                         alt="如何找到 Trae CN 的 MCP 设置">
                </div>
                <div class="trae-guide-step">
                    <div class="trae-guide-title">② 确认 OpenViking 的 MCP 开关已打开</div>
                    <img class="guide-shot" src="assets/guide/trae-enable-mcp.png"
                         alt="Trae CN 开启 MCP 的页面">
                    <p class="trae-guide-note">
                        开关打开后，把鼠标移到 OpenViking 条目上应能看到工具列表；
                        如果显示连接失败，先重启 Trae CN 再试。
                    </p>
                </div>
            </div>`;
    }

    function guideHtml(client) {
        const enabled = Boolean(client.enabled);
        const mcp = (client.mcp && typeof client.mcp === "object") ? client.mcp : {};
        const appName = esc(client.name || "客户端");
        const steps = enabled
            ? `<ol class="guide-steps">
                   <li>打开 ${appName}，进入 <b>设置 → MCP</b></li>
                   <li>找到 <b>OpenViking</b>，点一下开关把它<b>信任</b>（只需一次）</li>
                   <li>重开 ${appName}，记忆就能用了</li>
               </ol>`
            : `<ol class="guide-steps">
                   <li>点下面的 <b>开启 MCP 接入</b>，App 会写好配置（没有配置文件就自动创建）</li>
                   <li>打开 ${appName}，进入 <b>设置 → MCP</b></li>
                   <li>找到 <b>OpenViking</b>，点一下开关把它<b>信任</b>（只需一次）</li>
                   <li>重开 ${appName}，记忆就能用了</li>
               </ol>`;

        return `
            <div class="detail-section">
                <div class="detail-section-title">
                    <span>接入方式</span>
                </div>
                <div class="kv"><span>方式</span><b>MCP（记忆接入）</b></div>
                <div class="kv"><span>MCP 地址</span><b class="mono">${esc(mcp.url || "—")}</b></div>
                <div class="kv"><span>条目名</span><b class="mono">${esc(mcp.server || "OpenViking")}</b></div>
                <div class="kv"><span>配置文件</span><b class="mono">${esc(client.file || "（开启时自动创建）")}</b></div>
            </div>

            <div class="guide">
                <div class="guide-head">
                    <span class="guide-step-dot">1</span>
                    <span>首次还要在 ${appName} 里点一下信任</span>
                </div>
                <div class="guide-body">
                    ${steps}
                    ${client.id === "trae" ? traeGuideHtml() : ""}
                    ${appName === "WorkBuddy" ? `<img class="guide-shot" src="assets/workbuddy-trust.png" alt="WorkBuddy 首次信任 OpenViking MCP 的指引">` : ""}
                    <div class="guide-tip">
                        ${client.id === "workbuddy"
                            ? `WorkBuddy 只在你看过一次之后才连这个 MCP，审批记在它自己的
                               mcp-approvals.json 里，按 MCP 地址判定。所以地址换了要重新点一次信任。
                               这一步 App 代不了。`
                            : client.id === "trae"
                                ? `App 只负责把 OpenViking 写进 Trae 的 mcp.json；Trae 界面里的 MCP 开关
                                   是它自己的状态，App 代不了。请按上面两张图确认开关已打开。`
                                : `${appName} 首次连接 MCP 时可能需要在它的设置里确认一次，
                               具体以客户端提示为准。这一步 App 代不了。`}
                    </div>
                </div>
            </div>

            <div class="detail-section">
                <div class="notice">
                    这个客户端的模型由它自己管理，App 不干涉；
                    App 只负责把 OpenViking 的 MCP 配置写进去，让它能读写团队记忆。
                </div>
            </div>`;
    }

    /* ---------- 渲染入口 ---------- */

    /**
     * deps:
     *   esc, detailId(), currentClient(), currentMapping(), models(),
     *   saveAndToggle(wantEnabled), closeDetail()
     */
    function init(dependencies) {
        deps = dependencies;
    }

    function render() {
        const client = deps.currentClient();
        if (!client) return deps.closeDetail();
        const models = deps.models() || [];
        const mapping = deps.currentMapping() || {};
        $("detailTitle").textContent = client.name;

        const head = headHtml(client);

        // 引导型：WorkBuddy 走 MCP，不选模型
        if (client.kind === "mcp") {
            $("detailBody").innerHTML = `${head}${guideHtml(client)}
                <div class="row">
                    <button class="btn btn-primary" id="saveAndOnBtn">${client.enabled ? "保存并保持开启" : "开启 MCP 接入"}</button>
                    <button class="btn" id="mcpOffBtn" ${client.enabled ? "" : "disabled"}>关闭并移除</button>
                    <button class="btn" id="cancelBtn">取消</button>
                </div>
                <div class="hint" id="detailHint"></div>`;
            $("saveAndOnBtn").addEventListener("click", () => deps.saveAndToggle(true));
            $("mcpOffBtn").addEventListener("click", () => deps.saveAndToggle(false));
            $("cancelBtn").addEventListener("click", () => deps.closeDetail());
            return;
        }

        if (!models.length) {
            // 首次进入常见：模型目录还没拉取。直接在详情页刷新，不用返回首页。
            $("detailBody").innerHTML = `${head}
                <div class="notice err">还没有模型目录。点下面的按钮从网关拉取，不用返回首页。</div>
                <div class="row">
                    <button class="btn btn-primary" id="emptyRefreshBtn">刷新模型目录</button>
                    <button class="btn" id="cancelBtn">返回</button>
                </div>`;
            $("emptyRefreshBtn").addEventListener("click", async (event) => {
                event.preventDefault();
                const btn = $("emptyRefreshBtn");
                if (!btn || btn.dataset.busy === "1") return;
                btn.dataset.busy = "1";
                btn.textContent = "刷新中…";
                try {
                    // deps.refreshModels 成功后会自动重渲染当前详情页（state.detailId 仍在）
                    await deps.refreshModels({ keepPicked: [] });
                } finally {
                    const again = $("emptyRefreshBtn");
                    if (again) { again.dataset.busy = ""; again.textContent = "刷新模型目录"; }
                }
            });
            $("cancelBtn").addEventListener("click", () => deps.closeDetail());
            return;
        }

        const form = formFor(client, models, mapping);
        $("detailBody").innerHTML = `${head}
            ${form}
            <div class="row">
                <button class="btn btn-primary" id="saveAndOnBtn">保存配置并开启</button>
                <button class="btn" id="saveOnlyBtn">保存配置</button>
                <button class="btn" id="cancelBtn">取消</button>
            </div>
            <div class="hint" id="detailHint"></div>`;

        const updateCount = () => {
            const count = $("modelCount");
            if (count) count.textContent = `${collectPicked().size} / ${models.length}`;
        };
        bindModelSection(models, updateCount);
        $("saveAndOnBtn").addEventListener("click", () => deps.saveAndToggle(true));
        $("saveOnlyBtn").addEventListener("click", () => deps.saveAndToggle(false));
        $("cancelBtn").addEventListener("click", () => deps.closeDetail());
    }

    window.OVDetail = { init, render, readSelection };
})();
