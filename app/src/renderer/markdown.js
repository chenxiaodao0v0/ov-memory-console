/* 极简 Markdown 渲染（技能页 SKILL.md 用）
 *
 * 只覆盖技能文档里真正会出现的语法：标题、列表、代码块、行内代码、粗斜体、链接、
 * 引用、分隔线、简单表格。不引入第三方库——渲染进程是 sandbox + CSP，加依赖不划算。
 *
 * 安全约定：**先转义再套标签**。所有来自文件的文本都先 esc()，标签只由这里生成，
 * 所以文档里写 <script> 也只会显示成文本。
 */

(function () {
    function esc(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    /** 行内格式（输入必须是已转义文本）。 */
    function inline(text) {
        return text
            .replace(/`([^`]+)`/g, "<code>$1</code>")
            .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
            .replace(/(^|[^*\w])\*([^*]+)\*/g, "$1<em>$2</em>")
            .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
                '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>');
    }

    /** 去掉开头 YAML frontmatter（那几行是元数据，列表里已经展示过摘要）。 */
    function stripFrontmatter(text) {
        const lines = text.split("\n");
        if (lines[0] === undefined || lines[0].trim() !== "---") return text;
        for (let i = 1; i < lines.length; i += 1) {
            if (lines[i].trim() === "---") return lines.slice(i + 1).join("\n");
        }
        return text;
    }

    function isTableRow(line) {
        return /^\s*\|.*\|\s*$/.test(line);
    }

    function splitRow(line) {
        return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
    }

    function render(source) {
        const text = stripFrontmatter(String(source || "").replace(/\r\n?/g, "\n"));
        const lines = text.split("\n");
        const out = [];
        let i = 0;

        while (i < lines.length) {
            const line = lines[i];

            // 代码块
            const fence = line.match(/^\s*```(.*)$/);
            if (fence) {
                const lang = fence[1].trim();
                i += 1;
                const body = [];
                while (i < lines.length && !/^\s*```/.test(lines[i])) {
                    body.push(lines[i]);
                    i += 1;
                }
                i += 1; // 跳过结束围栏
                out.push(`<pre class="md-pre"><code${lang ? ` data-lang="${esc(lang)}"` : ""}>`
                    + esc(body.join("\n")) + "</code></pre>");
                continue;
            }

            // 空行
            if (!line.trim()) { i += 1; continue; }

            // 分隔线
            if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { out.push("<hr>"); i += 1; continue; }

            // 标题
            const heading = line.match(/^(#{1,6})\s+(.*)$/);
            if (heading) {
                const level = Math.min(heading[1].length + 1, 6); // # 用 h2 起，避免和页面 h1 打架
                out.push(`<h${level} class="md-h">${inline(esc(heading[2].trim()))}</h${level}>`);
                i += 1;
                continue;
            }

            // 引用
            if (/^\s*>\s?/.test(line)) {
                const body = [];
                while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
                    body.push(lines[i].replace(/^\s*>\s?/, ""));
                    i += 1;
                }
                out.push(`<blockquote class="md-quote">${inline(esc(body.join(" ")))}</blockquote>`);
                continue;
            }

            // 表格（连续 | 行，第二行是分隔）
            if (isTableRow(line) && isTableRow(lines[i + 1] || "") && /-/.test(lines[i + 1])) {
                const head = splitRow(line);
                i += 2;
                const rows = [];
                while (i < lines.length && isTableRow(lines[i])) {
                    rows.push(splitRow(lines[i]));
                    i += 1;
                }
                const thead = head.map((c) => `<th>${inline(esc(c))}</th>`).join("");
                const tbody = rows.map((cells) =>
                    `<tr>${head.map((_, idx) => `<td>${inline(esc(cells[idx] || ""))}</td>`).join("")}</tr>`)
                    .join("");
                out.push(`<div class="md-table-wrap"><table class="md-table">`
                    + `<thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody></table></div>`);
                continue;
            }

            // 列表（连续同类项合成一个 ul/ol）
            const listItem = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
            if (listItem) {
                const ordered = /\d/.test(listItem[1]);
                const items = [];
                while (i < lines.length) {
                    const hit = lines[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
                    if (!hit || /\d/.test(hit[1]) !== ordered) break;
                    items.push(`<li>${inline(esc(hit[2].trim()))}</li>`);
                    i += 1;
                }
                const tag = ordered ? "ol" : "ul";
                out.push(`<${tag} class="md-list">${items.join("")}</${tag}>`);
                continue;
            }

            // 普通段落：连续非空行合并
            const para = [];
            while (i < lines.length && lines[i].trim()
                && !/^\s*(#{1,6}\s|>|```)/.test(lines[i])
                && !/^\s*([-*+]|\d+[.)])\s+/.test(lines[i])
                && !isTableRow(lines[i])) {
                para.push(lines[i].trim());
                i += 1;
            }
            if (para.length) out.push(`<p class="md-p">${inline(esc(para.join(" ")))}</p>`);
        }

        return out.join("\n");
    }

    window.OVMarkdown = { render };
})();
