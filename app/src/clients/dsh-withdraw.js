/* DSH 精确撤销：关闭开关时只摘掉我们加的那部分
 *
 * 为什么不能"整文件回到快照"：cordis.patch.yml 里同时放着用户的插件清单
 * （ui-theme、web、permission…几十条），整文件还原会把接管期间新装的插件一起抹掉。
 *
 * 这里只做两件精准的事：
 *   1. patch 里摘掉 providers.openviking 那一块（原本就有的则还原成接管前的几行）
 *   2. 凭据库里把 OPENVIKING_GATEWAY_KEY 还原成原值（原本没有的则整行删掉）
 * 其它内容一个字都不动。
 *
 * 依赖由调用方注入（见 dsh.js 的 bindWithdraw），避免这个模块反过来 require dsh.js 造成循环。
 */

/** patch 里摘掉/还原 providers.openviking 那一块。 */
function withdrawPatch(deps, baseDir) {
    const { patchPath, readFileSafe, parseProviderBlock, childRange, readState, writeFileSafe } = deps;
    const file = patchPath();
    const loaded = readFileSafe(file);
    if (!loaded.exists) return { changed: false, file, reason: "文件不存在" };

    const before = loaded.text;
    const lines = before.split(/\r?\n/);
    const parsed = parseProviderBlock(lines);
    if (!parsed.entry || parsed.providerLine < 0) {
        return { changed: false, file, reason: "没有我们的供应商块" };
    }

    const state = readState(baseDir);
    if (!state.appliedAt) {
        // 我们没接管过，这个块是用户自己的，一个字都不能动
        return { changed: false, file, reason: "没有接管记录" };
    }
    const blockEnd = childRange(lines, parsed.providerLine, parsed.entry.end).end;

    let next;
    if (state.providerCreated === false && state.providerOriginal) {
        // 这条块原本就有、是我们改的：还原成接管前那几行，别整条删掉
        next = [...lines.slice(0, parsed.providerLine),
                ...state.providerOriginal.split("\n"),
                ...lines.slice(blockEnd)].join("\n");
    } else {
        // 我们新建的：整条摘掉（连同它上面的注解注释）
        let startLine = parsed.providerLine;
        while (startLine - 1 > parsed.providersLine
               && lines[startLine - 1].trim().startsWith("#")) {
            startLine -= 1;
        }
        next = [...lines.slice(0, startLine), ...lines.slice(blockEnd)].join("\n");
    }
    if (next === before) return { changed: false, file, reason: "没有变化" };

    writeFileSafe(file, next, false);
    return { changed: true, file };
}

/** 凭据库里把我们的那把钥匙还原成原值，或（原本没有时）整行删掉。 */
function withdrawCredentials(deps, baseDir) {
    const { credPath, credSnapshot, readFileSafe, readState, indentOf, credRef, writeFileSafe } = deps;
    const CRED_REF = credRef;
    const file = credPath();
    const loaded = readFileSafe(file);
    if (!loaded.exists) return { changed: false, file, reason: "文件不存在" };

    const before = loaded.text;
    const lines = before.split(/\r?\n/);
    const refsLine = lines.findIndex((l) => /^refs:\s*$/.test(l.trim()));
    if (refsLine < 0) return { changed: false, file, reason: "没有 refs 段" };

    const refsIndent = indentOf(lines[refsLine]);
    let removed = -1;
    for (let i = refsLine + 1; i < lines.length; i += 1) {
        if (!lines[i].trim()) continue;
        if (indentOf(lines[i]) <= refsIndent) break;      // refs 段结束
        const m = /^([\w.\-/]+)\s*:/.exec(lines[i].trim());
        if (m && m[1] === CRED_REF) { removed = i; break; }
    }
    if (removed < 0) return { changed: false, file, reason: "没有这把钥匙" };

    const state = readState(baseDir);

    // 记录丢了（老版本写入没留 state）时，从"接管前快照"里取原值，取不到才不动
    if (!state.appliedAt) {
        const snap = credSnapshot(baseDir);
        if (!deps.exists(snap)) return { changed: false, file, reason: "没有接管记录" };
        const snapMatch = /OPENVIKING_GATEWAY_KEY:\s*(\S+)/.exec(readFileSafe(snap).text || "");
        if (!snapMatch) return { changed: false, file, reason: "快照里没有这把钥匙" };
        lines[removed] = `${" ".repeat(indentOf(lines[removed]))}${CRED_REF}: ${snapMatch[1]}`;
        const restored = lines.join("\n");
        if (restored === before) return { changed: false, file, reason: "已经是原值" };
        writeFileSafe(file, restored, true);
        return { changed: true, file, fromSnapshot: true };
    }

    // 原本就有、是我们改的 → 还原成原值；我们新建的 → 整行删掉
    if (state.credRefExisted !== false) {
        const original = String(state.previousCred || "").trim();
        if (!original) return { changed: false, file, reason: "没有原值可还原" };
        lines[removed] = `${" ".repeat(indentOf(lines[removed]))}${CRED_REF}: ${original}`;
    } else {
        lines.splice(removed, 1);
    }
    const next = lines.join("\n");
    if (next === before) return { changed: false, file, reason: "没有变化" };
    writeFileSafe(file, next, true);
    return { changed: true, file };
}

/**
 * 关闭开关：把我们给 DSH 加的东西精确摘掉。
 *
 * 与"整文件回到快照"的根本区别：只删我们加的供应商块和那把钥匙，
 * 用户后来新装的插件、别的凭据、注释全都原样留着。
 */
function withdraw(deps, baseDir) {
    const patch = withdrawPatch(deps, baseDir);
    const cred = withdrawCredentials(deps, baseDir);
    const changed = patch.changed || cred.changed;
    deps.writeState(baseDir, {});
    if (!changed) {
        return { restored: true, mode: "withdraw", changed: false,
                 reason: patch.reason || cred.reason || "没有可摘除的内容" };
    }
    return { restored: true, mode: "withdraw", changed: true,
             files: [patch.changed ? "cordis.patch.yml" : "",
                     cred.changed ? ".credentials.yaml" : ""].filter(Boolean) };
}

module.exports = { withdraw, withdrawPatch, withdrawCredentials };
