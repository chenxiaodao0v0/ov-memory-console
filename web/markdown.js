/* 极简 Markdown 渲染器
 *
 * 记忆正文只有固定几种结构（多级标题、无序列表、代码块、表格、链接），
 * 引第三方库不划算，这里手写一份，输出受控的 HTML。
 *
 * 安全：先整体转义，再做行内标记替换，所以正文里的 <script> 不会生效。
 */

const MD_ESCAPE = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function mdEscape(text) {
    return String(text).replace(/[&<>"']/g, (ch) => MD_ESCAPE[ch]);
}

/** 行内标记：代码 → 粗体 → 斜体 → 链接 */
function mdInline(text) {
    let out = mdEscape(text);
    const codes = [];
    out = out.replace(/`([^`]+)`/g, (_, code) => {
        codes.push(code);
        return `\u0000${codes.length - 1}\u0000`;
    });
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, href) => {
        if (/\.md(\?|#|$)/.test(href)) {
            return `<a class="md-link" data-md-link="${href}">${label}</a>`;
        }
        return `<a class="md-link" href="${href}" target="_blank" rel="noreferrer">${label}</a>`;
    });
    out = out.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code class="md-code">${codes[Number(i)]}</code>`);
    return out;
}

/** 列表项缩进层级（每 2 空格一层，最多 3 层） */
function mdIndent(line) {
    const match = line.match(/^(\s*)/);
    return Math.min(3, Math.floor((match ? match[1].length : 0) / 2));
}

function renderMarkdown(source) {
    const lines = String(source || "").replace(/\r\n/g, "\n").split("\n");
    const html = [];
    let i = 0;
    let listStack = [];      // 当前打开的列表层级

    const closeLists = (toDepth = 0) => {
        while (listStack.length > toDepth) {
            html.push("</li></ul>");
            listStack.pop();
        }
    };
    const closeListTop = () => {
        // 关闭最内层列表项（保留列表本体，便于同级续写）
        if (listStack.length) html.push("</li>");
    };

    while (i < lines.length) {
        const line = lines[i];

        // 围栏代码块
        const fence = line.match(/^\s*```(\w*)\s*$/);
        if (fence) {
            closeLists();
            const buf = [];
            i += 1;
            while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
                buf.push(lines[i]);
                i += 1;
            }
            i += 1;
            const lang = fence[1] ? ` data-lang="${mdEscape(fence[1])}"` : "";
            html.push(`<pre class="md-pre"${lang}><code>${mdEscape(buf.join("\n"))}</code></pre>`);
            continue;
        }

        if (!line.trim()) {
            closeLists();
            i += 1;
            continue;
        }

        // 标题
        const heading = line.match(/^(#{1,6})\s+(.*)$/);
        if (heading) {
            closeLists();
            const level = heading[1].length;
            html.push(`<h${level} class="md-h md-h${level}">${mdInline(heading[2])}</h${level}>`);
            i += 1;
            continue;
        }

        // 分隔线
        if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
            closeLists();
            html.push('<hr class="md-hr">');
            i += 1;
            continue;
        }

        // 表格：本行含 |，下一行是分隔行
        if (line.includes("|") && /^\s*\|?[\s:-]+\|[\s:|-]*$/.test(lines[i + 1] || "")) {
            closeLists();
            const cells = (row) => row.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map((c) => c.trim());
            const head = cells(line);
            i += 2;
            const body = [];
            while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
                body.push(cells(lines[i]));
                i += 1;
            }
            html.push('<table class="md-table"><thead><tr>'
                + head.map((c) => `<th>${mdInline(c)}</th>`).join("")
                + "</tr></thead><tbody>"
                + body.map((row) => "<tr>" + row.map((c) => `<td>${mdInline(c)}</td>`).join("") + "</tr>").join("")
                + "</tbody></table>");
            continue;
        }

        // 引用
        if (/^\s*>\s?/.test(line)) {
            closeLists();
            const buf = [];
            while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
                buf.push(lines[i].replace(/^\s*>\s?/, ""));
                i += 1;
            }
            html.push(`<blockquote class="md-quote">${mdInline(buf.join(" "))}</blockquote>`);
            continue;
        }

        // 列表
        const bullet = line.match(/^(\s*)[-*+]\s+(.*)$/);
        const ordered = line.match(/^(\s*)\d+[.)]\s+(.*)$/);
        if (bullet || ordered) {
            const depth = mdIndent(line) + 1;
            const content = (bullet || ordered)[2];
            if (depth > listStack.length) {
                while (listStack.length < depth) {
                    html.push("<ul class=\"md-list\">");
                    listStack.push(true);
                }
                html.push(`<li>${mdInline(content)}`);
            } else {
                if (listStack.length) html.push("</li>");
                closeLists(depth);
                while (listStack.length < depth) {
                    html.push('<ul class="md-list">');
                    listStack.push(true);
                }
                html.push(`<li>${mdInline(content)}`);
            }
            i += 1;
            continue;
        }

        closeLists();

        // 整行 JSON（case 的 Input / Rubric 常见）→ 代码块更易读
        if (/^\s*[{[]/.test(line) && /[}\]]\s*$/.test(line)) {
            html.push(`<pre class="md-pre is-json"><code>${mdEscape(line.trim())}</code></pre>`);
            i += 1;
            continue;
        }

        // 普通段落（连续行合并）
        const buf = [line];
        i += 1;
        while (i < lines.length && lines[i].trim()
            && !/^(#{1,6}\s|\s*[-*+]\s|\s*\d+[.)]\s|\s*```|\s*>)/.test(lines[i])) {
            buf.push(lines[i]);
            i += 1;
        }
        html.push(`<p class="md-p">${mdInline(buf.join(" "))}</p>`);
    }
    if (listStack.length) closeLists();
    if (listStack.length) html.push("</li></ul>");
    return html.join("\n");
}

/** 把文档里的相对链接解析成记忆 URI；解析不了返回 null */
function resolveMemoryLink(currentUri, href) {
    if (!currentUri) return null;
    const clean = href.split("#")[0];
    if (!clean || /^[a-z]+:\/\//i.test(clean)) return null;
    const base = currentUri.split("/").slice(0, -1);   // 去掉文件名
    for (const part of clean.split("/")) {
        if (part === "." || part === "") continue;
        if (part === "..") base.pop();
        else base.push(part);
    }
    const uri = base.join("/");
    return uri.endsWith(".md") ? uri : null;
}

/** 把渲染好的容器里的记忆链接接上点击行为 */
function bindMarkdownLinks(container, currentUri) {
    container.querySelectorAll("[data-md-link]").forEach((link) => {
        const target = resolveMemoryLink(currentUri, link.dataset.mdLink);
        if (!target) {
            link.classList.add("is-dead");
            return;
        }
        link.onclick = (event) => {
            event.preventDefault();
            if (typeof previewMemory === "function") previewMemory(target, null);
        };
    });
}
