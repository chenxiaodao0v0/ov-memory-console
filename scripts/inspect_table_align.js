/* 用 CDP 打开本地控制台，实测项目记忆表的列对齐情况并截图。
 *
 *   node scripts/inspect_table_align.js
 *
 * 输出：表头/首行的每列左边界坐标（看是否对齐）+ 截图路径。
 */
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");

const PORT = 9333;
const URL = "http://127.0.0.1:8765/";
const OUT = path.join(__dirname, "..", "data", "table-align.png");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function httpJson(pathname) {
    const res = await fetch(`http://127.0.0.1:${PORT}${pathname}`);
    return res.json();
}

async function main() {
    const token = JSON.parse(
        fs.readFileSync(path.join(__dirname, "..", "config.json"), "utf8")).console_token || "";
    const profile = fs.mkdtempSync(path.join(os.tmpdir(), "cdp-align-"));
    const child = spawn(CHROME, [
        "--headless=new", `--remote-debugging-port=${PORT}`,
        `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check",
        "--disable-gpu", "--window-size=1600,1400", "about:blank",
    ], { stdio: "ignore" });

    try {
        // 等 CDP 端口起来
        let targets = null;
        for (let i = 0; i < 40; i += 1) {
            await sleep(250);
            try { targets = await httpJson("/json/list"); break; } catch (e) { /* 还没起 */ }
        }
        if (!targets) throw new Error("CDP 没起来");
        const page = targets.find((t) => t.type === "page");
        if (!page) throw new Error("没有 page target");

        const ws = new WebSocket(page.webSocketDebuggerUrl);
        let id = 0;
        const pending = new Map();
        ws.onmessage = (event) => {
            const msg = JSON.parse(event.data);
            if (msg.id && pending.has(msg.id)) {
                pending.get(msg.id)(msg);
                pending.delete(msg.id);
            }
        };
        await new Promise((resolve) => { ws.onopen = resolve; });
        const send = (method, params = {}) => new Promise((resolve) => {
            id += 1;
            pending.set(id, resolve);
            ws.send(JSON.stringify({ id, method, params }));
        });

        await send("Page.enable");
        await send("Runtime.enable");
        // 在页面脚本执行前把 console token 塞进 localStorage，免掉 prompt 弹窗
        await send("Page.addScriptToEvaluateOnNewDocument", {
            source: `localStorage.setItem("ovConsoleToken", ${JSON.stringify(token)});`,
        });
        await send("Page.navigate", { url: URL });
        await sleep(2500);

        // 切到项目记忆页 → 打开第一个项目
        const open = await send("Runtime.evaluate", {
            expression: `(async () => {
                if (typeof switchTab === "function") await switchTab("projects");
                await new Promise((r) => setTimeout(r, 1200));
                const tiles = [...document.querySelectorAll(".proj-tile")];
                if (!tiles.length) return { error: "没有项目卡片", root: document.body.innerHTML.slice(0, 200) };
                const name = tiles[0].querySelector(".tile-name, .proj-name, strong, div")?.textContent || "";
                tiles[0].click();
                await new Promise((r) => setTimeout(r, 2000));
                const table = document.querySelector(".mem-table");
                if (!table) return { error: "没有记忆表", body: document.querySelector(".proj-detail-body")?.innerHTML.slice(0, 300) };
                const ths = [...table.querySelectorAll("thead th")];
                const firstRow = table.querySelector("tbody tr.mem-row")
                    || table.querySelector("tbody tr");
                const tds = firstRow ? [...firstRow.children] : [];
                return {
                    th: ths.map((e) => ({ text: e.textContent.trim(), left: Math.round(e.getBoundingClientRect().left), width: Math.round(e.getBoundingClientRect().width) })),
                    td: tds.map((e) => ({ text: (e.textContent || "").trim().slice(0, 12), left: Math.round(e.getBoundingClientRect().left), width: Math.round(e.getBoundingClientRect().width) })),
                    rowCount: table.querySelectorAll("tbody tr").length,
                    tableWidth: Math.round(table.getBoundingClientRect().width),
                    card: name.trim().slice(0, 30),
                };
            })()`,
            awaitPromise: true, returnByValue: true,
        });
        console.log(JSON.stringify(open.result && open.result.result ? open.result.result.value : open, null, 2));

        const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
        if (shot.result && shot.result.data) {
            fs.writeFileSync(OUT, Buffer.from(shot.result.data, "base64"));
            console.log("截图:", OUT);
        } else {
            console.log("截图失败:", JSON.stringify(shot).slice(0, 200));
        }
    } finally {
        child.kill();
    }
}

main().catch((err) => { console.error("失败:", err.message); process.exit(1); });
