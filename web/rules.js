/* 规则卡片页
 *
 * 一条规则 = 一个项目空间 = 一套 ACL。
 * 卡片要回答三个问题：
 *   配了什么（匹配条件 + 成员）、命中了什么、现在谁能看（真实 ACL）。
 *
 * 数据全部现场取：列表来自 config.json，命中记忆来自 OV 目录，ACL 实时查。
 * 不缓存——界面上看到的必须是现在的事实。
 */

let RULE_RULES = [];
let RULE_EDITING = null;      // 正在编辑的规则 id；null = 新建

async function renderRulesPage() {
    renderPage("rules", '<div id="rulesRoot"><div class="empty">加载中…</div></div>');
    await refreshRules();
}

async function refreshRules() {
    try {
        const data = await api("/api/tenant/rules");
        RULE_RULES = data.rules || [];
        paintRules();
    } catch (error) {
        el("rulesRoot").innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

function paintRules() {
    const cards = RULE_RULES.map(ruleCardHtml).join("");
    el("rulesRoot").innerHTML = `
        <div class="panel">
            <div class="panel-head">
                <span class="panel-title">项目空间规则</span>
                <span class="badge">${RULE_RULES.length}</span>
                <span class="grow"></span>
                <button class="btn btn-sm" id="reloadRules">刷新</button>
                <button class="btn btn-sm btn-primary" id="newRule">新建规则</button>
            </div>
            <div class="panel-note">
                一条规则独占一个项目目录和一套权限。执行时<strong>先建目录并收紧 ACL、再写入记忆</strong>，
                所以从第一条记忆落盘起就只有成员能看。
            </div>
        </div>
        <div id="ruleCards">${cards || '<div class="empty">还没有规则。点「新建规则」创建第一个项目空间。</div>'}</div>
        <div id="ruleFormHost"></div>`;
    el("newRule").onclick = () => openRuleForm(null);
    el("reloadRules").onclick = () => refreshRules();

    document.querySelectorAll(".rule-card").forEach((card) => {
        const id = card.dataset.rule;
        card.querySelector(".rule-toggle").onclick = () => toggleRuleCard(id);
        card.querySelector(".rule-preview").onclick = () => runRule(id, true);
        card.querySelector(".rule-apply").onclick = () => runRule(id, false);
        card.querySelector(".rule-edit").onclick = () => openRuleForm(id);
    });
}

function ruleCardHtml(rule) {
    const errors = rule.errors || [];
    const status = errors.length
        ? '<span class="badge err">配置有误</span>'
        : (rule.enabled ? '<span class="badge ok">启用中</span>' : '<span class="badge">已停用</span>');
    const members = (rule.members || [])
        .map((m) => `<span class="rule-member">${esc(m.user)}<i>${esc(m.level)}</i></span>`)
        .join("") || '<span class="hint">未配成员</span>';
    const tenants = (rule.tenants || []).map((t) => `<span class="rule-tenant">${esc(t)}</span>`).join("");
    const matchLines = matchSummary(rule.match || {});
    const hits = rule.hits === undefined ? "—" : `${rule.hits}`;
    const lastRun = rule.last_run ? fmtTime(rule.last_run) : "从未执行";

    return `<details class="rule-card" data-rule="${esc(rule.id)}">
        <summary>
            <span class="rule-name">${esc(rule.name || rule.id)}</span>
            ${status}
            <span class="badge">命中 ${hits}</span>
            <span class="rule-meta">${esc(rule.output || "—")}</span>
            <span class="grow"></span>
            <span class="rule-meta">${esc(lastRun)}</span>
        </summary>
        <div class="rule-body">
            ${errors.length ? `<div class="notice err">${errors.map(esc).join("；")}</div>` : ""}
            <div class="rule-grid">
                <div class="rule-field">
                    <div class="rule-label">匹配条件</div>
                    <div class="rule-value">${matchLines || '<span class="hint">未配置</span>'}</div>
                </div>
                <div class="rule-field">
                    <div class="rule-label">归属租户</div>
                    <div class="rule-value">${tenants || '<span class="hint">未配置</span>'}</div>
                </div>
                <div class="rule-field">
                    <div class="rule-label">成员（管理员 ${esc(rule.admin || "—")}）</div>
                    <div class="rule-value">${members}</div>
                </div>
            </div>
            <div class="rule-actions">
                <button class="btn btn-sm rule-toggle">查看卡片</button>
                <button class="btn btn-sm rule-preview">预览（不写）</button>
                <button class="btn btn-sm btn-primary rule-apply">执行</button>
                <button class="btn btn-sm rule-edit">编辑</button>
            </div>
            <div class="rule-detail" hidden></div>
        </div>
    </details>`;
}

function matchSummary(match) {
    const parts = [];
    const words = (list) => (list || []).join(" / ");
    if (match.any_of) {
        match.any_of.forEach((cond) => {
            if (cond.title_contains) parts.push(`标题含 <b>${esc(words(cond.title_contains))}</b>`);
            if (cond.text_contains) parts.push(`正文含 <b>${esc(words(cond.text_contains))}</b>`);
        });
    }
    if (match.title_contains) parts.push(`标题含 <b>${esc(words(match.title_contains))}</b>`);
    if (match.text_contains) parts.push(`正文含 <b>${esc(words(match.text_contains))}</b>`);
    if (match.none_of && match.none_of.title_contains) {
        parts.push(`排除 <b>${esc(words(match.none_of.title_contains))}</b>`);
    }
    return parts.join("，");
}

/* ---------- 卡片详情：命中了什么 + 谁能看 ---------- */

async function toggleRuleCard(id) {
    const card = document.querySelector(`.rule-card[data-rule="${CSS.escape(id)}"]`);
    if (!card) return;
    const detail = card.querySelector(".rule-detail");
    if (!detail.hidden) {
        detail.hidden = true;
        card.querySelector(".rule-toggle").textContent = "查看卡片";
        return;
    }
    detail.hidden = false;
    detail.innerHTML = '<div class="empty">加载中…</div>';
    card.querySelector(".rule-toggle").textContent = "收起";
    try {
        const data = await api(`/api/tenant/rule/card?id=${encodeURIComponent(id)}`);
        detail.innerHTML = ruleCardDetailHtml(data);
    } catch (error) {
        detail.innerHTML = `<div class="notice err">加载失败：${esc(error.message)}</div>`;
    }
}

function ruleCardDetailHtml(data) {
    const aclRows = ((data.acl || {}).rows || []).map((row) => {
        if (row.error) {
            return `<div class="acl-row"><div class="acl-uri">${esc(row.uri)}</div>
                <span class="badge err">${esc(row.error)}</span></div>`;
        }
        const mode = row.acl_mode === "restricted"
            ? '<span class="badge ok">restricted</span>'
            : `<span class="badge err">${esc(row.acl_mode || "inherit")}（未收紧）</span>`;
        const entries = (row.effective || [])
            .map((e) => `<span class="rule-member">${esc(String(e.principal).replace("user:", ""))}<i>${esc(e.level)}</i></span>`)
            .join("") || '<span class="hint">无直接授权</span>';
        return `<div class="acl-row">
            <div class="acl-uri" title="${esc(row.uri)}">${esc(row.uri.split("/").slice(-2).join("/"))}</div>
            ${mode}<div class="acl-entries">${entries}</div></div>`;
    }).join("");

    const memories = data.memories || [];
    const rows = memories.slice(0, 100).map((item) => `<tr>
        <td class="rule-cell-title">${esc(item.title)}</td>
        <td>${esc(item.user_id || "—")}</td>
        <td>${esc(item.tenant || "—")}</td>
        <td>${esc(fmtTime(item.recorded_at))}</td>
    </tr>`).join("");

    return `
        <div class="rule-section">
            <div class="rule-label">这个空间现在谁能看（服务端实时 ACL）</div>
            <div class="acl-list">${aclRows || '<div class="empty">还没有创建目录</div>'}</div>
        </div>
        <div class="rule-section">
            <div class="rule-label">已归集的记忆（${memories.length}）</div>
            ${memories.length ? `<table class="rule-table">
                <thead><tr><th>标题</th><th>贡献者</th><th>租户</th><th>归集时间</th></tr></thead>
                <tbody>${rows}</tbody></table>`
                : '<div class="empty">还没有归集过记忆。点「执行」把命中的记忆写进这个空间。</div>'}
            ${memories.length > 100 ? '<div class="hint">只显示前 100 条</div>' : ""}
        </div>`;
}

/* ---------- 执行 ---------- */

async function runRule(id, dryRun) {
    setStatus(dryRun ? "预览中（只匹配不写入）…" : "执行中：先建目录并收紧 ACL，再写入记忆…");
    try {
        const data = await api("/api/tenant/rule/run", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id, dry_run: dryRun }),
        });
        const stats = data.stats || {};
        const acl = data.acl || {};
        const aclFailed = (acl.failed || []).length;
        if (aclFailed) {
            setStatus(`ACL 设置有 ${aclFailed} 个空间失败，已跳过写入（避免留下全员可见的副本）`, "err");
        } else if (dryRun) {
            setStatus(`预览：扫描 ${stats.scanned} 条，命中 ${stats.matched} 条（未写入）`, "ok");
        } else {
            setStatus(`已写入 ${stats.copied} 条、跳过 ${stats.skipped} 条，ACL 已收紧`, "ok");
        }
        showRunSamples(id, data);
        await refreshRules();
    } catch (error) {
        setStatus(`执行失败：${error.message}`, "err");
    }
}

function showRunSamples(id, data) {
    const card = document.querySelector(`.rule-card[data-rule="${CSS.escape(id)}"]`);
    if (!card) return;
    const detail = card.querySelector(".rule-detail");
    const samples = (data.stats && data.stats.samples) || [];
    detail.hidden = false;
    card.querySelector(".rule-toggle").textContent = "收起";
    const rows = samples.map((s) => `<tr>
        <td class="rule-cell-title">${esc(s.title)}</td>
        <td>${esc(s.user_id || "—")}</td>
        <td>${esc(s.tenant || "—")}</td>
        <td>${s.action === "copied" ? '<span class="badge ok">写入</span>'
            : s.action === "skipped" ? '<span class="badge">未变</span>'
            : `<span class="badge err">${esc(s.action || "失败")}</span>`}</td>
    </tr>`).join("");
    detail.innerHTML = `<div class="rule-section">
        <div class="rule-label">本次结果（${samples.length}）</div>
        ${samples.length ? `<table class="rule-table">
            <thead><tr><th>标题</th><th>贡献者</th><th>租户</th><th>动作</th></tr></thead>
            <tbody>${rows}</tbody></table>`
            : '<div class="empty">没有命中任何记忆。检查匹配条件或日期范围。</div>'}
    </div>`;
}

/* ---------- 表单 ---------- */

function openRuleForm(id) {
    RULE_EDITING = id;
    const source = id ? (RULE_RULES.find((r) => r.id === id) || {}) : {};
    const raw = source.raw || {};
    const match = raw.match || {};
    const members = raw.members || {};
    const memberText = Object.entries(members).map(([u, lv]) => `${u}:${lv}`).join(", ");
    const titleWords = collectWords(match, "title_contains");
    const textWords = collectWords(match, "text_contains");
    const noneWords = ((match.none_of || {}).title_contains || []).join(", ");

    el("ruleFormHost").innerHTML = `<div class="panel rule-form">
        <div class="panel-head">
            <span class="panel-title">${id ? "编辑规则" : "新建规则"}</span>
            <span class="grow"></span>
            <button class="btn btn-sm" id="cancelRule">取消</button>
        </div>
        <div class="panel-note">保存即整体生效。权限在规则创建时就写进目录 ACL，不需要再去「权限」页单独配。</div>
        <div class="rule-form-grid">
            <label>规则名<input id="fName" value="${esc(raw.name || "")}" placeholder="AI陪练"></label>
            <label>规则 ID<input id="fId" value="${esc(raw.id || "")}" placeholder="ai-peilian" ${id ? "readonly" : ""}></label>
            <label>项目目录<input id="fOutput" value="${esc(raw.output || "")}" placeholder="projects/AI陪练"></label>
            <label>租户（逗号分隔）<input id="fTenants" value="${esc((raw.tenants || []).join(", "))}" placeholder="安踏, 福耀"></label>
            <label>成员（user:级别，逗号分隔）<input id="fMembers" value="${esc(memberText)}" placeholder="alice:write, bob:read"></label>
            <label>管理员<input id="fAdmin" value="${esc(raw.admin || "")}" placeholder="alice"></label>
            <label class="rule-form-wide">标题关键词（逗号分隔）<input id="fTitle" value="${esc(titleWords)}" placeholder="AI陪练, ai-coach"></label>
            <label class="rule-form-wide">正文/摘要关键词（逗号分隔）<input id="fText" value="${esc(textWords)}" placeholder="陪练"></label>
            <label class="rule-form-wide">排除关键词（逗号分隔）<input id="fNone" value="${esc(noneWords)}" placeholder="内部工具"></label>
        </div>
        <div class="rule-form-actions">
            <button class="btn btn-primary" id="saveRule">保存规则</button>
            <span class="hint" id="ruleFormHint">关键词之间是「或」；标题和正文两组之间也是「或」。</span>
        </div>
    </div>`;
    el("ruleFormHost").scrollIntoView({ behavior: "smooth", block: "nearest" });
    el("saveRule").onclick = saveRuleForm;
    el("cancelRule").onclick = () => { el("ruleFormHost").innerHTML = ""; };
}

function collectWords(match, key) {
    const out = [];
    if (match[key]) out.push(...match[key]);
    (match.any_of || []).forEach((cond) => { if (cond[key]) out.push(...cond[key]); });
    return [...new Set(out)].join(", ");
}

function splitWords(value) {
    return String(value || "").split(/[,，]/).map((s) => s.trim()).filter(Boolean);
}

function collectRuleForm() {
    const members = {};
    splitWords(el("fMembers").value).forEach((pair) => {
        const [user, level] = pair.split(":").map((s) => s.trim());
        if (user) members[user] = (level || "read").toLowerCase();
    });
    const anyOf = [];
    const titles = splitWords(el("fTitle").value);
    const texts = splitWords(el("fText").value);
    if (titles.length) anyOf.push({ title_contains: titles });
    if (texts.length) anyOf.push({ text_contains: texts });

    const match = {};
    if (anyOf.length) match.any_of = anyOf;
    const none = splitWords(el("fNone").value);
    if (none.length) match.none_of = { title_contains: none };

    return {
        id: el("fId").value.trim(),
        name: el("fName").value.trim(),
        enabled: true,
        tenants: splitWords(el("fTenants").value),
        members,
        admin: el("fAdmin").value.trim(),
        summary_only: true,
        output: el("fOutput").value.trim(),
        match,
    };
}

async function saveRuleForm() {
    const rule = collectRuleForm();
    // 整体提交：后端要求每次提交完整规则集
    const next = RULE_RULES
        .filter((r) => r.id !== RULE_EDITING && r.id !== rule.id)
        .map((r) => r.raw);
    next.push(rule);
    el("ruleFormHint").textContent = "保存中…";
    try {
        await api("/api/tenant/rules", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rules: next }),
        });
        el("ruleFormHost").innerHTML = "";
        setStatus(`规则「${rule.name || rule.id}」已保存`, "ok");
        await refreshRules();
    } catch (error) {
        el("ruleFormHint").textContent = `保存失败：${error.message}`;
        setStatus(`保存失败：${error.message}`, "err");
    }
}

PAGES.rules = renderRulesPage;
