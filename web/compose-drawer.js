/* 案例分享 · 抽屉
 *
 * 两种抽屉：
 *   · 提炼结果（标题/正文/分享目标/分享动作）
 *   · 已分享文档详情（分享位置 / 逐条撤回 / 正文）
 * 从 compose.js 拆出来：那边已经到 700 行硬约束边缘了。
 */

/* ---------- 抽屉：生成结果预览 ---------- */

function isOnComposePage() {
    return typeof state !== "undefined" && state.tab === "compose";
}

function closeComposePreviewDrawer() {
    const node = el("composePreviewDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", composePreviewEsc);
}

function composePreviewEsc(event) {
    if (event.key === "Escape" && el("composePreviewDrawer")) closeComposePreviewDrawer();
}

/** 生成结果一律用抽屉弹出，不再堆在页面底部 */
function openComposePreviewDrawer() {
    const preview = composeState.preview;
    if (!preview) {
        setStatus("这份文档已经分享过了，可在右侧「已分享」里查看", "warn");
        return;
    }
    closeComposePreviewDrawer();
    const cases = (preview.materials || {}).cases || [];
    const experiences = (preview.materials || {}).experiences || [];
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "composePreviewDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="cmpPreviewMask"></div>
        <aside class="cmp-drawer-panel is-preview" role="dialog" aria-modal="true" aria-label="案例包预览">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">提炼结果 · 未分享</div>
                    <div class="cmp-drawer-title">${esc(preview.title || "（未命名）")}</div>
                    <div class="cmp-drawer-sub">${preview.chars} 字符 · 案例 ${cases.length}
                        · 经验 ${experiences.length} · 草稿保留 10 分钟</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="cmpPreviewClose">关闭</button>
            </div>
            <div class="cmp-drawer-body" id="cmpPreviewBody">
                ${composePreviewHtml()}
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", composePreviewEsc);
    el("cmpPreviewClose").onclick = closeComposePreviewDrawer;
    el("cmpPreviewMask").onclick = closeComposePreviewDrawer;
    bindPreviewActions();
}

/** 预览抽屉里的按钮（重新提炼 / 分享 / 放弃） */
function bindPreviewActions() {
    const regen = el("composeRegen");
    if (regen) regen.onclick = () => { closeComposePreviewDrawer(); startCompose(); };
    const discard = el("composeDiscard");
    if (discard) discard.onclick = () => {
        composeState.preview = null;
        closeComposePreviewDrawer();
        if (isOnComposePage()) PAGES.compose();
    };
    const publish = el("composePublish");
    if (publish) publish.onclick = publishCompose;
}

/* ---------- 抽屉：已分享文档的详情 ---------- */

function composeDrawerEsc(event) {
    if (event.key === "Escape" && el("composeDrawer")) closeComposeDrawer();
}

function closeComposeDrawer() {
    const node = el("composeDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", composeDrawerEsc);
}

async function openComposeBundle(bundle) {
    closeComposeDrawer();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "composeDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="cmpDrawerMask"></div>
        <aside class="cmp-drawer-panel" role="dialog" aria-modal="true" aria-label="文档详情">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">已分享的文档</div>
                    <div class="cmp-drawer-title">${esc(bundle.title || "（未命名）")}</div>
                    <div class="cmp-drawer-sub">${esc(fmtTime(bundle.created_at))}</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="cmpDrawerClose">关闭</button>
            </div>
            <div class="cmp-drawer-body" id="cmpDrawerBody">
                <div class="empty">正在读取正文…</div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", composeDrawerEsc);
    el("cmpDrawerClose").onclick = closeComposeDrawer;
    el("cmpDrawerMask").onclick = closeComposeDrawer;

    try {
        const detail = await api(`/api/compose/bundle?user=${encodeURIComponent(composeUser())}`
            + `&bundle_id=${encodeURIComponent(bundle.bundle_id)}`);
        const body = el("cmpDrawerBody");
        if (!body) return;
        body.innerHTML = composeBundleDetailHtml(detail);
        bindComposeDrawerActions(detail);
    } catch (error) {
        const body = el("cmpDrawerBody");
        if (body) body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}

function composeBundleDetailHtml(detail) {
    const targets = detail.targets || [];
    const active = targets.filter((t) => t.status !== "revoked");
    return `
        <div class="cmp-section">
            <div class="cmp-section-title">分享位置（${targets.length} 处）</div>
            <ul class="cmp-targets">
                ${targets.map((t) => `
                    <li>
                        <span class="compose-chip">${t.scope === "global"
                            ? "全员共享区" : "团队 " + esc(teamName(t.team_id))}</span>
                        ${t.status === "revoked"
                            ? '<span class="cmp-state is-off">已撤销</span>'
                            : `<span class="cmp-state is-on">生效中</span>
                               <button class="btn btn-sm" data-revoke="${esc(t.share_id)}">撤回</button>`}
                    </li>`).join("")}
            </ul>
            ${active.length > 1 ? `
                <button class="btn btn-sm" data-revoke-bundle="${esc(detail.bundle_id)}">
                    全部撤回（${active.length} 处）
                </button>` : ""}
        </div>
        <div class="cmp-section">
            <div class="cmp-section-title">正文
                <span class="hint">${detail.chars} 字符</span>
            </div>
            ${detail.read_error
                ? `<div class="notice warn">正文读取失败：${esc(detail.read_error)}</div>`
                : `<div class="md-body cmp-content">${renderMarkdown(detail.content || "")}</div>`}
        </div>`;
}

function bindComposeDrawerActions(detail) {
    document.querySelectorAll("#composeDrawer [data-revoke]").forEach((btn) => {
        btn.onclick = async () => {
            if (!confirm("确认撤回这一处的共享？")) return;
            await revokeCompose({ share_id: btn.dataset.revoke });
            closeComposeDrawer();
        };
    });
    document.querySelectorAll("#composeDrawer [data-revoke-bundle]").forEach((btn) => {
        btn.onclick = async () => {
            const count = (detail.targets || []).filter((t) => t.status !== "revoked").length;
            if (!confirm(`确认撤回这份文档在 ${count} 处的分享？`)) return;
            await revokeCompose({ bundle_id: btn.dataset.revokeBundle });
            closeComposeDrawer();
        };
    });
}

/* ---------- 抽屉：单个案例的详情 ---------- */

function composeCaseEsc(event) {
    if (event.key === "Escape" && el("composeCaseDrawer")) closeComposeCase();
}

function closeComposeCase() {
    const node = el("composeCaseDrawer");
    if (node) node.remove();
    document.body.style.overflow = "";
    document.removeEventListener("keydown", composeCaseEsc);
}

/** 点案例 → 右侧抽屉看详情；可直接用这个案例生成 */
async function openComposeCase(uri) {
    if (!uri) return;
    closeComposeCase();
    const node = document.createElement("div");
    node.className = "cmp-drawer";
    node.id = "composeCaseDrawer";
    node.innerHTML = `
        <div class="cmp-drawer-mask" id="cmpCaseMask"></div>
        <aside class="cmp-drawer-panel is-preview" role="dialog" aria-modal="true" aria-label="案例详情">
            <div class="cmp-drawer-head">
                <div class="cmp-drawer-heading">
                    <div class="cmp-drawer-kicker">案例详情</div>
                    <div class="cmp-drawer-title">${esc(uri.split("/").pop().replace(/\.md$/, ""))}</div>
                </div>
                <span class="grow"></span>
                <button class="btn btn-sm" id="cmpCaseClose">关闭</button>
            </div>
            <div class="cmp-drawer-body" id="cmpCaseBody">
                <div class="empty">正在读取案例…</div>
            </div>
            <div class="cmp-drawer-foot cmp-drawer-foot-col">
                <label class="cmp-foot-label" for="cmpCaseInstruction">额外要求（可选）</label>
                <textarea id="cmpCaseInstruction" class="cmp-foot-textarea"
                          placeholder="例如：重点写 ACL 权限模型的选择依据">${esc(composeState.instruction || "")}</textarea>
                <div class="cmp-foot-actions">
                    <span class="hint" id="cmpCaseHint"></span>
                    <span class="grow"></span>
                    <button class="btn btn-sm" id="cmpCaseCancel">取消</button>
                    <button class="btn btn-primary" id="cmpCaseUse">用这个案例生成</button>
                </div>
            </div>
        </aside>`;
    document.body.appendChild(node);
    document.body.style.overflow = "hidden";
    document.addEventListener("keydown", composeCaseEsc);
    el("cmpCaseClose").onclick = closeComposeCase;
    el("cmpCaseCancel").onclick = closeComposeCase;
    el("cmpCaseMask").onclick = closeComposeCase;

    try {
        const detail = await api(`/api/compose/case?user=${encodeURIComponent(composeUser())}`
            + `&uri=${encodeURIComponent(uri)}`);
        const body = el("cmpCaseBody");
        if (!body) return;
        const linked = detail.linked || [];
        body.innerHTML = `
            ${detail.signature ? `<div class="cmp-section">
                <div class="cmp-section-title">Task Signature</div>
                <div class="cmp-signature">${esc(detail.signature)}</div>
            </div>` : ""}
            <div class="cmp-section">
                <div class="cmp-section-title">关联经验
                    <span class="hint">${linked.length ? `${linked.length} 条，生成时会一起读入` : "无"}</span>
                </div>
                ${linked.length
                    ? `<div class="cmp-chips">${linked.map((name) =>
                        `<span class="compose-chip">${esc(name)}</span>`).join("")}</div>`
                    : '<div class="hint">这个案例没有关联经验。</div>'}
            </div>
            <div class="cmp-section">
                <div class="cmp-section-title">正文 <span class="hint">${detail.chars} 字符</span></div>
                <div class="md-body cmp-content">${renderMarkdown(detail.content || "")}</div>
            </div>`;
        const hint = el("cmpCaseHint");
        if (hint) {
            hint.textContent = composeState.picked === uri ? "当前已选中这个案例" : "";
        }
        const use = el("cmpCaseUse");
        if (use) use.onclick = () => {
            const instruction = el("cmpCaseInstruction");
            composeState.picked = uri;
            composeState.instruction = instruction ? instruction.value : "";
            const pageInput = el("composeInstruction");
            if (pageInput) pageInput.value = composeState.instruction;
            paintComposePicked();
            closeComposeCase();
            startCompose();
        };
    } catch (error) {
        const body = el("cmpCaseBody");
        if (body) body.innerHTML = `<div class="notice err">读取失败：${esc(error.message)}</div>`;
    }
}
