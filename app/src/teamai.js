/* teamai 技能管理
 *
 * 为什么这里读文件、写操作却调 CLI：
 *   读——直接扫目录和解析配置，毫秒级；调 CLI 要起 node 进程，一次几百毫秒，
 *       列表页每次刷新都等不起。
 *   写——必须调 CLI。teamai 的配置是 YAML，自己拼字符串容易写坏格式，
 *       而且 CLI 还负责刷新它自己的状态记录。宁可慢一点也不能写坏别人的配置。
 *
 * 路径不硬编码：team repo 位置从 ~/.teamai/config.yaml 读，
 * 各客户端的 skills 目录从 team-repo/teamai.yaml 的 toolPaths 读。
 * 这样用户在 teamai 那边改了配置，App 跟着走，不需要改代码。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFile } = require("node:child_process");

const TEAMAI_HOME = process.env.OV_TEAMAI_HOME || path.join(os.homedir(), ".teamai");
const CONFIG_FILE = path.join(TEAMAI_HOME, "config.yaml");
const CLI_CMD = path.join(TEAMAI_HOME, "bin", "teamai.cmd");

/** 读文本，失败返回空串（配置缺失是正常情况，不该抛） */
function readSafe(file) {
    try {
        return fs.readFileSync(file, "utf8");
    } catch (error) {
        return "";
    }
}

/** team repo 的本地路径：优先配置里的 repo.localPath */
function repoPath() {
    const text = readSafe(CONFIG_FILE);
    const hit = /localPath:\s*(.+)/.exec(text);
    if (hit) {
        const value = hit[1].trim().replace(/^["']|["']$/g, "");
        if (value) return value;
    }
    return path.join(TEAMAI_HOME, "team-repo");
}

/**
 * 各客户端的 skills 目录。
 *
 * 从 teamai.yaml 的 toolPaths 读，只认 `name: { skills: 相对路径 }` 这种写法
 * （记忆代理使用的就是这种单行格式）。读不到就退回内置默认表，
 * 免得配置语法一变整个技能页就空掉。
 */
/**
 * App 只适配 5 个客户端（与 suppliers 页一致），技能页的"已装 N/5"也按这 5 个算。
 * 键是 teamai 的 agent 名，值是 skills 相对路径。
 */
const SKILL_TOOLS = {
    claude: ".claude/skills",
    codex: ".codex/skills",
    dsh: ".dsh/skills",
    workbuddy: ".workbuddy/skills",
    "trae-cn": ".trae-cn/skills",
};

function skillTargets() {
    const yaml = readSafe(path.join(repoPath(), "teamai.yaml"));
    const targets = [];
    const block = /^toolPaths:\s*\n([\s\S]*?)(?=^\S)/m.exec(yaml);
    if (block) {
        const line = /^[ \t]+([\w-]+):\s*\{\s*skills:\s*([^\s},]+)/gm;
        let hit = line.exec(block[1]);
        while (hit) {
            // 只保留 App 适配的 5 个客户端，不跟随 teamai.yaml 里其它 agent
            if (Object.prototype.hasOwnProperty.call(SKILL_TOOLS, hit[1])) {
                targets.push({ tool: hit[1], dir: path.join(os.homedir(), hit[2].trim()) });
            }
            hit = line.exec(block[1]);
        }
    }
    if (targets.length) return targets.map(probeDir);

    // 兜底：5 个客户端的 skills 路径
    return Object.entries(SKILL_TOOLS)
        .map(([tool, rel]) => probeDir({ tool, dir: path.join(os.homedir(), rel) }));
}

/**
 * 目录探测：teamai 对某些工具会在用户级路径前再套一层工具根
 * （例如 copilot 实际落在 ~/.copilot/.github/skills，而不是 ~/.github/skills）。
 * 配置里只能写一份，所以这里按已存在的目录纠正一次。
 */
const DIR_ALTERNATIVES = {
    "trae-cn": [".trae-cn/skills", ".trae/skills"],
};

function probeDir(target) {
    const alternatives = DIR_ALTERNATIVES[target.tool];
    if (!alternatives) return target;
    if (fs.existsSync(target.dir)) return target;
    for (const rel of alternatives) {
        const candidate = path.join(os.homedir(), rel);
        if (fs.existsSync(candidate)) return { tool: target.tool, dir: candidate };
    }
    return target;
}

/** 当前被排除的 skill 名（teamai 的 excludedSkills） */
function excludedNames() {
    const text = readSafe(CONFIG_FILE);
    const names = new Set();

    // 块状：excludedSkills:\n  - a\n  - b
    const block = /^excludedSkills:\s*\n((?:[ \t]+-[^\n]*\n?)*)/m.exec(text);
    if (block) {
        const item = /^[ \t]+-\s*(.+)$/gm;
        let hit = item.exec(block[1]);
        while (hit) {
            names.add(hit[1].trim().replace(/^["']|["']$/g, ""));
            hit = item.exec(block[1]);
        }
    }
    // 行内：excludedSkills: [a, b]
    const inline = /^excludedSkills:\s*\[([^\]]*)\]/m.exec(text);
    if (inline) {
        inline[1].split(",").map((s) => s.trim().replace(/^["']|["']$/g, ""))
            .filter(Boolean).forEach((name) => names.add(name));
    }
    return names;
}

/** 扫一个 skill 目录：看有没有 SKILL.md、有多少文件 */
function inspectSkillDir(dir) {
    try {
        const stat = fs.statSync(dir);
        if (!stat.isDirectory()) return null;
        const names = fs.readdirSync(dir);
        return { hasSkillMd: names.includes("SKILL.md"), entries: names.length };
    } catch (error) {
        return null;
    }
}

/** 从 SKILL.md 抽 name / description（只认 frontmatter 里的简单形式） */
function parseFrontmatter(text) {
    const out = {};
    const hit = /^---\s*\n([\s\S]*?)\n---/.exec(text);
    if (!hit) return out;
    for (const line of hit[1].split("\n")) {
        const kv = /^([\w-]+):\s*(.*)$/.exec(line.trim());
        if (!kv) continue;
        out[kv[1]] = kv[2].trim().replace(/^["']|["']$/g, "");
    }
    return out;
}

/** 技能全貌：团队有哪些、各自装到哪些客户端、哪些被排除 */
function listSkills() {
    const repo = repoPath();
    const skillsDir = path.join(repo, "skills");
    const excluded = excludedNames();
    const targets = skillTargets();

    let names = [];
    try {
        names = fs.readdirSync(skillsDir, { withFileTypes: true })
            .filter((item) => item.isDirectory())
            .map((item) => item.name)
            .sort();
    } catch (error) {
        return { ok: false, error: `读不到团队技能目录：${skillsDir}`, skills: [], targets: [] };
    }

    const skills = names.map((name) => {
        const dir = path.join(skillsDir, name);
        const meta = parseFrontmatter(readSafe(path.join(dir, "SKILL.md")));
        const installed = {};
        for (const target of targets) {
            const info = inspectSkillDir(path.join(target.dir, name));
            if (info && info.hasSkillMd) installed[target.tool] = true;
        }
        return {
            name,
            title: meta.name || name,
            description: meta.description || "",
            excluded: excluded.has(name),
            installed,
            installedCount: Object.keys(installed).length,
        };
    });

    return {
        ok: true,
        repo,
        targets: targets.map((item) => ({ tool: item.tool, dir: item.dir })),
        total: skills.length,
        excludedCount: excluded.size,
        skills,
    };
}

/** 读某个 skill 的 SKILL.md 正文与文件清单 */
function readSkill(name) {
    const clean = String(name || "").replace(/[^\w.-]/g, "");
    if (!clean) return { ok: false, error: "缺少技能名" };
    const dir = path.join(repoPath(), "skills", clean);
    const content = readSafe(path.join(dir, "SKILL.md"));
    if (!content) return { ok: false, error: `找不到 ${clean} 的 SKILL.md` };

    let files = [];
    try {
        files = fs.readdirSync(dir, { withFileTypes: true })
            .map((item) => (item.isDirectory() ? `${item.name}/` : item.name))
            .sort();
    } catch (error) {
        files = ["SKILL.md"];
    }
    return { ok: true, name: clean, content, files };
}

/**
 * 从 teamai 自己生成的 teamai.cmd 里解析出 node 与入口脚本。
 *
 * 那是个自动生成的包装器，内容形如：
 *   "C:\Program Files\nodejs\node.exe" "...\dist\index.js" %*
 * 直接调 node 能省掉 cmd.exe 一跳（约 150~200ms），也避开
 * execFile(shell: true) 的 DEP0190 参数未转义警告。
 * 解析失败就返回 null，调用方退回走 .cmd。
 */
function cliInvocation() {
    const text = readSafe(CLI_CMD);
    const hit = /^\s*"([^"]+)"\s+"([^"]+)"\s*%\*/m.exec(text);
    if (!hit) return null;
    const [, nodeExe, script] = hit;
    if (!fs.existsSync(nodeExe) || !fs.existsSync(script)) return null;
    return { nodeExe, script };
}

/**
 * 调 teamai CLI。写操作必须走它，避免自己拼 YAML 写坏配置。
 *
 * cwd 必须显式给用户主目录：teamai 的 exclude 命令会从 cwd 往上找项目配置
 * （detectProjectConfig 里跑一串 git 命令）。
 *   - 慢：App 从仓库目录启动时，每次开关都要多花 1~3 秒做 git 探测
 *   - 错：所在目录一旦有 .teamai 项目配置，排除列表会写到项目作用域，
 *         而不是用户全局，切换就静默失效
 * 固定到主目录，团队仓库一般在别处，探测直接短路，作用域永远是全局。
 */
function runCli(args, timeoutMs = 120000) {
    return new Promise((resolve) => {
        // 一键安装走 npm 全局（%APPDATA%\npm\teamai.cmd），不是 ~/.teamai/bin，
        // 所以先找全局命令，找不到再退回本地 wrapper。
        const cli = findGlobalCli() || CLI_CMD;
        if (!cli || !fs.existsSync(cli)) {
            resolve({ ok: false, error: `找不到 teamai 命令：${cli || CLI_CMD}` });
            return;
        }

        const resolved = resolveCommand(cli, args);
        const command = resolved.command;
        const argv = resolved.args;
        const options = {
            // resolveCommand 已把 .cmd 转成 cmd.exe /c 或 node script，
            // 都是可执行文件，不需要 shell（shell:true 反而会二次解析参数）。
            cwd: os.homedir(),
            timeout: timeoutMs,
            windowsHide: true,
        };

        execFile(command, argv, options, (error, stdout, stderr) => {
            const output = `${stdout || ""}${stderr || ""}`.trim();
            if (error) {
                resolve({ ok: false, error: output || error.message });
                return;
            }
            resolve({ ok: true, output });
        });
    });
}

/**
 * 把单个 skill 在各客户端目录里装上或删掉。
 *
 * 为什么不调 teamai pull：
 *   pull 会同步 302 docs + 132 learnings + 全部 skill，为动一个目录跑全量太重。
 *   实测直接改目录，teamai 不校验、下次 pull 会自愈，所以只动目标目录就够。
 *
 * 为什么并行：
 *   skill 动辄一百多个文件（anatomy 就是 173 个），串行拷 8 份要 5 秒左右，
 *   用户会以为点了没反应。并行写 8 个互不相干的目录是安全的，能压到 1 秒级。
 *
 * 跳过符号链接：有些客户端把 skills 目录做成链接，删穿过去会伤到链接目标。
 */
async function syncSkillFiles(name, enabled) {
    const source = path.join(repoPath(), "skills", name);

    if (enabled && !fs.existsSync(source)) {
        return { done: [], skipped: [], error: `团队仓库里没有 ${name}` };
    }

    // DSH 的 skill-filesystem provider 除 ~/.dsh/skills 外还扫 ~/.agents/skills
    // （agentsHome 默认根）。teamai 早期用它投递过技能，App 若不同步删，
    // 关掉的技能会被 DSH 从这个根重新加载——新会话也照样能看到。
    // 它不算第 6 个客户端，只是 DSH 的第二个目录，所以并入增删但不计入 N/5。
    const targets = [...skillTargets(), { tool: "agents", dir: path.join(os.homedir(), ".agents", "skills") }];
    const results = await Promise.all(targets.map(async (target) => {
        const dest = path.join(target.dir, name);
        try {
            if (enabled) {
                if (fs.existsSync(dest)) return { tool: target.tool, done: false };
                await fs.promises.mkdir(target.dir, { recursive: true });
                await fs.promises.cp(source, dest, { recursive: true });
                return { tool: target.tool, done: true };
            }
            if (!fs.existsSync(dest)) return { tool: target.tool, done: false };
            if (fs.lstatSync(dest).isSymbolicLink()) return { tool: target.tool, done: false };
            await fs.promises.rm(dest, { recursive: true, force: true });
            return { tool: target.tool, done: true };
        } catch (error) {
            return { tool: target.tool, done: false };
        }
    }));

    return {
        done: results.filter((item) => item.done).map((item) => item.tool),
        skipped: results.filter((item) => !item.done).map((item) => item.tool),
    };
}

/**
 * 载入 / 取消载入。
 *
 * 两件事一起做：
 *   1. 改 teamai 的排除列表 —— 不加这一步，下次 pull 会把删掉的装回来
 *   2. 立即动各客户端目录 —— 让操作当当场生效，不用跑全量 pull
 */
async function setSkillEnabled(name, enabled) {
    const clean = String(name || "").replace(/[^\w.-]/g, "");
    if (!clean) return { ok: false, error: "缺少技能名" };

    const args = enabled
        ? ["skill", "exclude", "remove", clean]
        : ["skill", "exclude", "add", clean];
    const result = await runCli(args, 60000);
    // 配置没改成就不动文件：两份状态必须一致，否则下次 pull 会把删掉的装回来
    if (!result.ok) return result;

    const sync = await syncSkillFiles(clean, enabled);
    return { ...result, synced: sync.done, skipped: sync.skipped, syncError: sync.error };
}

/** 让排除列表真正生效（teamai pull 会按它重新分发） */
async function applyToClients() {
    return runCli(["pull"], 600000);
}

/**
 * 注册 IPC。放在这里而不是 main.js：main.js 已经接近行数上限，
 * 而且这些 handler 只跟 teamai 有关，内聚在本模块更合理。
 */
/* ---------- 安装状态检测与引导安装 ---------- */

const GITLAB_URL = "https://git.exexm.com";
const TEAM_REPO = "https://git.exexm.com/org-develop/team-ai";

/** 全局 teamai 命令是否存在（Windows 上可能在 PATH 而不是 ~/.teamai/bin） */
function findGlobalCli() {
    const candidates = [
        path.join(os.homedir(), "AppData", "Roaming", "npm", "teamai.cmd"),
        path.join(TEAMAI_HOME, "bin", "teamai.cmd"),
        path.join(os.homedir(), ".teamai", "bin", "teamai.cmd"),
    ];
    for (const p of candidates) if (fs.existsSync(p)) return p;
    try {
        const { execFileSync } = require("node:child_process");
        const found = execFileSync(process.platform === "win32" ? "where" : "which", ["teamai"],
            { encoding: "utf8", timeout: 5000, windowsHide: true }).trim().split(/\r?\n/)[0];
        return found || "";
    } catch (error) {
        return "";
    }
}

/**
 * 安装状态：
 *   not-installed  = 没有 teamai 命令
 *   not-initialized = 有命令但没有团队仓库（没跑过 init）
 *   ready          = 都齐了，技能页可以正常显示
 */
function installState() {
    const hasCli = Boolean(findGlobalCli()) || fs.existsSync(CLI_CMD);
    const repo = repoPath();
    const skillsDir = path.join(repo, "skills");
    const hasConfig = fs.existsSync(CONFIG_FILE);
    const hasSkills = fs.existsSync(skillsDir);
    let state = "ready";
    if (!hasCli) state = "not-installed";
    else if (!hasConfig || !hasSkills) state = "not-initialized";
    return {
        ok: true,
        state,
        // 一键安装支持 Windows（.cmd）与 macOS（.sh）；其它平台明确告知。
        supported: process.platform === "win32" || process.platform === "darwin",
        teamaiHome: TEAMAI_HOME,
        cliPath: CLI_CMD,
        repoPath: repo,
        steps: installSteps(),
    };
}

/**
 * init 时启用的 agent = App 适配的 5 个客户端。
 * 只写 `--agent dsh --agent axon` 会让 enabledAgents 只有这两个，
 * 后续 pull 只往它们投递技能，技能页因此显示 0/5。
 */
const INIT_AGENTS = Object.keys(SKILL_TOOLS);

/** 按平台给出可直接复制的安装命令（bash 的 export 在 Windows 上要转 $env:） */
function installSteps() {
    const envLine = process.platform === "win32"
        ? `$env:GITLAB_URL = "${GITLAB_URL}"`
        : `export GITLAB_URL=${GITLAB_URL}`;
    const initCmd = `teamai init ${TEAM_REPO} --provider git --scope user --agent ${INIT_AGENTS.join(" --agent ")}`;
    return [
        { title: "1. 安装 CLI", cmd: "npm install -g teamai-cli@latest" },
        { title: "2. 指向公司 GitLab", cmd: envLine },
        { title: "3. 初始化（本机全部客户端）", cmd: initCmd },
        { title: "4. 同步技能到客户端", cmd: "teamai pull" },
    ];
}

/**
 * 把一个 shell 命令解析成 execFile 可直接执行的 (command, args)。
 *
 * Windows 上 npm/teamai 都是 .cmd 批处理，execFile 用 shell:false 直接 spawn
 * .cmd 会报 `spawn EINVAL`——必须绕开：
 *   1) npm：找到 node.exe + npm-cli.js，直接 `node npm-cli.js ...`
 *   2) teamai：解析 .cmd 里的 node + script 路径（teamai 自己的 wrapper 就是这种格式）
 *   3) 兜底：cmd.exe /c，但参数都是本文件里的常量，没有用户拼接，无注入风险。
 */
function resolveCommand(command, args) {
    if (process.platform !== "win32") return { command, args };
    const lower = String(command || "").toLowerCase();
    if (lower === "npm.cmd" || lower === "npm") {
        const nodeDir = path.dirname(process.execPath);
        const npmCli = path.join(nodeDir, "node_modules", "npm", "bin", "npm-cli.js");
        if (fs.existsSync(npmCli)) return { command: process.execPath, args: [npmCli, ...args] };
    }
    if (lower.endsWith(".cmd")) {
        const text = readSafe(command);
        const hit = /"([^"]+)node\.exe"\s+"([^"]+\.js)"\s*%\*/mi.exec(text)
            || /^\s*"([^"]+)"\s+"([^"]+)"\s*%\*/m.exec(text);
        if (hit && fs.existsSync(hit[1]) && fs.existsSync(hit[2])) {
            return { command: hit[1], args: [hit[2], ...args] };
        }
        // cmd.exe /c 兜底：不要给路径再加引号——execFile 会自己处理，
        // 多包一层后 cmd 收到 '"C:\...teamai.cmd"' 反而找不到文件。
        return { command: process.env.ComSpec || "cmd.exe", args: ["/c", command, ...args] };
    }
    return { command, args };
}

/**
 * 一键安装：分步跑三条命令。
 *
 * 不能用 runCli：它的参数过滤会把 URL 里的 : / 抹掉，而且安装时 teamai 还不存在。
 * 这里直接 execFile + 参数数组，命令经 resolveCommand 处理（见上）。
 */
/**
 * 生成一键安装脚本。
 *
 * 之前是三个独立 execFile：Windows 下 npm 输出 GBK 中文，Node 用 utf8 解码成乱码；
 * 而且 .cmd 批处理用 shell:false 直接 spawn 会 EINVAL。
 * 改成写一个 .cmd 脚本，cmd.exe /c 一次执行：脚本内部 chcp 65001 统一 UTF-8，
 * 每一步用 `__OV_STEP_OK__` / `__OV_STEP_FAIL__` 标记结果，Node 只解析结构化输出。
 */
function buildInstallScript() {
    if (process.platform === "darwin") {
        // macOS：bash 脚本，标记协议与 Windows 版一致，runInstall 复用同一套解析。
        // set -u 避免变量未定义；不用 set -e（要自己按步骤发 OK/FAIL 标记）。
        return [
            "#!/bin/bash",
            `export GITLAB_URL="${GITLAB_URL}"`,
            "echo __OV_STEP_1__",
            "npm install -g teamai-cli@latest",
            "if [ $? -eq 0 ]; then echo __OV_OK_1__; else echo __OV_FAIL_1__; exit 1; fi",
            "echo __OV_STEP_2__",
            "echo GITLAB_URL exported for init step",
            "echo __OV_OK_2__",
            "echo __OV_STEP_3__",
            `teamai init ${TEAM_REPO} --provider git --scope user --agent ${INIT_AGENTS.join(" --agent ")}`,
            "if [ $? -eq 0 ]; then echo __OV_OK_3__; else echo __OV_FAIL_3__; exit 1; fi",
            "echo __OV_STEP_4__",
            "teamai pull",
            "if [ $? -eq 0 ]; then echo __OV_OK_4__; else echo __OV_FAIL_4__; exit 1; fi",
            "echo __OV_DONE__",
            "exit 0",
        ].join("\n") + "\n";
    }
    const lines = [
        "@echo off",
        "chcp 65001 >nul 2>&1",
        `set "GITLAB_URL=${GITLAB_URL}"`,
        "echo __OV_STEP_1__",
        "call npm install -g teamai-cli@latest",
        "if errorlevel 1 (echo __OV_FAIL_1__ & goto :fail) else (echo __OV_OK_1__)",
        "echo __OV_STEP_2__",
        "echo GITLAB_URL already set for init step",
        "echo __OV_OK_2__",
        "echo __OV_STEP_3__",
        `call teamai init ${TEAM_REPO} --provider git --scope user --agent ${INIT_AGENTS.join(" --agent ")}`,
        "if errorlevel 1 (echo __OV_FAIL_3__ & goto :fail) else (echo __OV_OK_3__)",
        "echo __OV_STEP_4__",
        "call teamai pull",
        "if errorlevel 1 (echo __OV_FAIL_4__ & goto :fail) else (echo __OV_OK_4__)",
        "echo __OV_DONE__",
        "exit /b 0",
        ":fail",
        "echo __OV_DONE__",
        "exit /b 1",
    ];
    return lines.join("\r\n") + "\r\n";
}

/**
 * 一键安装。onProgress(step, status, titles) 可选：流式回报每一步的进度。
 *
 * 用 spawn 而非 execFile：execFile 要等进程结束才一次性给输出，界面只能干等；
 * spawn 能边跑边读 stdout，把 __OV_STEP/OK/FAIL 标记实时推给渲染层。
 */
function runInstall(onProgress) {
    return new Promise((resolve) => {
        const isMac = process.platform === "darwin";
        if (process.platform !== "win32" && !isMac) {
            resolve({
                ok: false,
                results: [],
                error: "TeamAI 一键安装目前仅支持 Windows 与 macOS。",
                state: installState().state,
            });
            return;
        }
        const { spawn } = require("node:child_process");
        const script = buildInstallScript();
        const scriptPath = path.join(os.tmpdir(),
            `ov-teamai-install-${process.pid}.${isMac ? "sh" : "cmd"}`);
        fs.writeFileSync(scriptPath, script, { encoding: "utf8", mode: isMac ? 0o700 : undefined });

        const env = { ...process.env, GITLAB_URL };
        const options = { cwd: os.homedir(), env, windowsHide: true };
        const command = isMac ? "/bin/bash" : (process.env.ComSpec || "cmd.exe");
        // execFile 会自己处理引号，这里不要再包一层；spawn 同理。
        const child = spawn(command, [scriptPath], options);

        let raw = "";
        let lineBuf = "";
        const titles = installSteps().map((s) => s.title);
        const report = (step, status) => {
            if (typeof onProgress === "function") onProgress(step, status, titles);
        };
        const consumeLine = (line) => {
            raw += line + "\n";
            let m = /__OV_STEP_(\d+)__/.exec(line);
            if (m) { report(parseInt(m[1], 10) - 1, "running"); return; }
            m = /__OV_OK_(\d+)__/.exec(line);
            if (m) { report(parseInt(m[1], 10) - 1, "ok"); return; }
            m = /__OV_FAIL_(\d+)__/.exec(line);
            if (m) { report(parseInt(m[1], 10) - 1, "fail"); return; }
        };
        const consume = (chunk) => {
            lineBuf += String(chunk || "");
            const parts = lineBuf.split(/\r?\n/);
            lineBuf = parts.pop();
            parts.forEach(consumeLine);
        };
        child.stdout.on("data", consume);
        child.stderr.on("data", consume);

        let done = false;
        const finish = (errorText) => {
            if (done) return;
            done = true;
            clearTimeout(timer);
            if (lineBuf.trim()) consumeLine(lineBuf.trim());
            try { fs.unlinkSync(scriptPath); } catch (e) { /* 临时文件删不掉无妨 */ }

            const lines = raw.split(/\r?\n/);
            const contents = installSteps().map((s) => s.cmd);
            const results = [];
            let current = -1;
            let buffer = [];
            const flush = () => {
                if (current < 0) return;
                const body = buffer.join("\n").trim()
                    .replace(/__OV_(OK|FAIL)_\d+__/g, "").trim().slice(-1200);
                results.push({
                    title: titles[current] || `步骤 ${current + 1}`,
                    cmd: contents[current] || "",
                    ok: true,
                    output: body,
                });
                buffer = [];
            };
            for (const line of lines) {
                const m = /__OV_STEP_(\d+)__/.exec(line);
                if (m) { flush(); current = parseInt(m[1], 10) - 1; continue; }
                if (current >= 0) buffer.push(line);
            }
            flush();

            const fail = /__OV_FAIL_\d+__/.test(raw);
            const ok = !errorText && !fail && /__OV_DONE__/.test(raw);
            let failedStep = -1;
            const fm = /__OV_FAIL_(\d+)__/.exec(raw);
            if (fm) failedStep = parseInt(fm[1], 10) - 1;
            results.forEach((r, i) => { r.ok = failedStep < 0 || i < failedStep; });

            resolve({
                ok,
                results,
                state: installState().state,
                error: ok ? "" : (failedStep >= 0
                    ? `${titles[failedStep] || "某个步骤"} 失败`
                    : (errorText || "安装脚本未完成")),
                raw: raw.slice(-2000),
            });
        };
        const timer = setTimeout(() => {
            try { child.kill(); } catch (e) { /* 已退出 */ }
            finish("安装超时（10 分钟）");
        }, 600000);
        child.on("error", (e) => finish(e.message));
        child.on("close", () => finish(""));
    });
}
function registerIpc(ipcMain) {
    ipcMain.handle("ov:skills:list", () => listSkills());
    ipcMain.handle("ov:skills:read", (_event, payload) =>
        readSkill(String((payload && payload.name) || "")));
    ipcMain.handle("ov:skills:setEnabled", async (_event, payload) => {
        const name = String((payload && payload.name) || "");
        const enabled = Boolean(payload && payload.enabled);
        return setSkillEnabled(name, enabled);
    });
    ipcMain.handle("ov:skills:apply", () => applyToClients());
    ipcMain.handle("ov:skills:installState", () => installState());
    ipcMain.handle("ov:skills:install", (event) => runInstall((step, status, titles) => {
        event.sender.send("ov:skills:installProgress", { step, status, titles });
    }));
}

module.exports = {
    listSkills, readSkill, setSkillEnabled, applyToClients, runCli, registerIpc,
    installState, runInstall, resolveCommand, buildInstallScript,
};
