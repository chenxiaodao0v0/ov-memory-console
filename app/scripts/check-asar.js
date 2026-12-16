/* 检查打包产物 app.asar 里的本地模块是否齐全。
 *
 * 为什么需要：mac 0.5.0 打开就报
 *   Error: Cannot find module './agentjobs'
 *   Require stack: .../app.asar/src/main.js
 * 也就是 asar 里有 src/main.js，却缺它 require 的模块。源码树是全的，
 * 所以开发机永远复现不了 —— 只能在**产物**上查。
 *
 * 用法：
 *   node scripts/check-asar.js "dist/mac/OpenViking记忆代理.app/Contents/Resources/app.asar"
 *   node scripts/check-asar.js --source            # 不打包，查源码树
 *
 * 退出码 0 = 齐全，1 = 缺文件（CI 里直接红灯）。
 */

"use strict";

const fs = require("node:fs");
const path = require("node:path");

const APP_DIR = path.join(__dirname, "..");
const SRC_DIR = path.join(APP_DIR, "src");
const ENTRY_FILES = ["main.js", "preload.js"];
const REQUIRE_RE = /require\(\s*["']\.\/([A-Za-z0-9_\-/.]+)["']\s*\)/g;

/** require('./x') 相对**当前文件所在目录**解析：.js / .json / index.js */
function candidatesOf(current, module) {
    const base = path.posix.normalize(path.posix.join(path.posix.dirname(`src/${current}`), module));
    return [`${base}.js`, `${base}.json`, `${base}/index.js`];
}

function requiresOf(text) {
    const out = new Set();
    let match = REQUIRE_RE.exec(text);
    while (match) {
        out.add(match[1]);
        match = REQUIRE_RE.exec(text);
    }
    REQUIRE_RE.lastIndex = 0;
    return [...out];
}

/* ---------- 源码树模式 ---------- */
function checkSource() {
    const problems = [];
    let checked = 0;
    for (const entry of ENTRY_FILES) {
        if (!fs.existsSync(path.join(SRC_DIR, entry))) {
            problems.push(`缺少入口文件 src/${entry}`);
            continue;
        }
        const queue = [entry];
        const seen = new Set(queue);
        while (queue.length) {
            const current = queue.shift();
            const file = path.join(SRC_DIR, current);
            if (!fs.existsSync(file)) {
                problems.push(`src/${current} 不存在（被其它模块 require）`);
                continue;
            }
            for (const module of requiresOf(fs.readFileSync(file, "utf8"))) {
                checked += 1;
                const hit = candidatesOf(current, module)
                    .find((candidate) => fs.existsSync(path.join(APP_DIR, candidate)));
                if (!hit) {
                    problems.push(`src/${current} require('./${module}') 找不到对应文件`);
                    continue;
                }
                const rel = hit.replace(/^src\//, "");
                if (hit.endsWith(".js") && !seen.has(rel)) {
                    seen.add(rel);
                    queue.push(rel);
                }
            }
        }
    }
    report(problems, `源码树（${checked} 处 require）`);
    return problems.length === 0;
}

/* ---------- asar 模式 ---------- */
function readAsar(asarPath) {
    const raw = fs.readFileSync(asarPath);
    if (raw.length < 16) throw new Error(`不是有效的 asar：${asarPath}`);
    const headerSize = raw.readUInt32LE(12);
    const header = JSON.parse(raw.subarray(16, 16 + headerSize).toString("utf8"));
    // 头部按 4 字节对齐
    const padded = headerSize + ((4 - (headerSize % 4)) % 4);
    return { header, data: raw.subarray(16 + padded) };
}

function listAsarFiles(header) {
    const out = new Set();
    const walk = (node, prefix) => {
        for (const [name, item] of Object.entries(node.files || {})) {
            const full = `${prefix}${name}`;
            if (item.files) walk(item, `${full}/`);
            else out.add(full);
        }
    };
    walk(header, "");
    return out;
}

function readAsarFile(header, data, relPath) {
    let node = header;
    for (const part of relPath.split("/")) {
        node = (node.files || {})[part] || {};
    }
    // asar 头里的 offset 可能是字符串（不同 electron-builder 版本不一致），统一转数字
    const offset = Number(node.offset);
    if (!Number.isFinite(offset)) throw new Error(`asar 里读不到 ${relPath}`);
    return data.subarray(offset, offset + (Number(node.size) || 0)).toString("utf8");
}

function checkAsar(asarPath) {
    const { header, data } = readAsar(asarPath);
    const files = listAsarFiles(header);
    const problems = [];
    let checked = 0;
    for (const entry of ENTRY_FILES) {
        if (!files.has(`src/${entry}`)) {
            problems.push(`asar 里缺 src/${entry}`);
            continue;
        }
        const queue = [entry];
        const seen = new Set(queue);
        while (queue.length) {
            const current = queue.shift();
            let text;
            try {
                text = readAsarFile(header, data, `src/${current}`);
            } catch (error) {
                problems.push(error.message);
                continue;
            }
            for (const module of requiresOf(text)) {
                checked += 1;
                const hit = candidatesOf(current, module).find((candidate) => files.has(candidate));
                if (!hit) {
                    problems.push(`src/${current} require('./${module}') 在 asar 里没有对应文件`);
                    continue;
                }
                const rel = hit.replace(/^src\//, "");
                if (hit.endsWith(".js") && !seen.has(rel)) {
                    seen.add(rel);
                    queue.push(rel);
                }
            }
        }
    }
    report(problems, `${path.basename(asarPath)}（${checked} 处 require，asar 内 ${files.size} 个文件）`);
    return problems.length === 0;
}

function report(problems, scope) {
    if (!problems.length) {
        console.log(`  ✓ ${scope}：本地模块齐全`);
        return;
    }
    console.log(`  ✗ ${scope}：发现 ${problems.length} 处问题`);
    problems.forEach((item) => console.log(`    - ${item}`));
}

const arg = process.argv[2];
if (!arg) {
    console.error("用法：node scripts/check-asar.js <app.asar> | --source");
    process.exit(2);
}
const ok = arg === "--source" ? checkSource() : checkAsar(arg);
process.exit(ok ? 0 : 1);
