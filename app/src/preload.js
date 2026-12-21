/* 预加载脚本：界面（网页那半）与后台（Node 那半）之间唯一的桥。
 *
 * 安全约定：界面拿不到 Node、拿不到 fs、拿不到任意网络请求能力，
 * 只能调用这里显式列出来的方法。这样即使界面里有什么不安全的代码，
 * 也越不过这一层。
 *
 * 注意：所有"钥匙"相关方法都只回掩码，界面永远拿不到明文。
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("ovAgent", {
    // 控制台连接
    getConfig: () => ipcRenderer.invoke("ov:config:get"),
    // 绑定身份（用网关钥匙认人）与换绑
    bindAgent: (payload) => ipcRenderer.invoke("ov:agent:bind", payload),
    unbindAgent: () => ipcRenderer.invoke("ov:agent:unbind"),
    // 切换记忆归属（个人 ↔ 团队），会自动重写已开启的客户端
    setIdentity: (payload) => ipcRenderer.invoke("ov:agent:identity", payload),
    // 团队钥匙：由 App 本地代管，可从控制台同步
    getTeamKeys: () => ipcRenderer.invoke("ov:agent:teamkeys"),
    saveConfig: (payload) => ipcRenderer.invoke("ov:config:save", payload),
    checkNow: () => ipcRenderer.invoke("ov:check"),
    getState: () => ipcRenderer.invoke("ov:state:get"),
    onState: (handler) => {
        const listener = (_event, state) => handler(state);
        ipcRenderer.on("ov:state", listener);
        return () => ipcRenderer.removeListener("ov:state", listener);
    },

    // 本机应用信息
    getInfo: () => ipcRenderer.invoke("ov:app:info"),
    getUsage: (payload) => ipcRenderer.invoke("ov:usage:get", payload),
    agentGet: (payload) => ipcRenderer.invoke("ov:agent:get", payload),
    scanDshSessions: () => ipcRenderer.invoke("ov:sessions:dsh"),
    syncSessionIndex: () => ipcRenderer.invoke("ov:sessions:sync"),
    listLocalSessions: () => ipcRenderer.invoke("ov:sessions:catalog"),
    readTranscript: (payload) => ipcRenderer.invoke("ov:sessions:transcript", payload),
    lookupKey: (payload) => ipcRenderer.invoke("ov:key:lookup", payload),
    // 布局变化时同步最小窗口尺寸
    setLayoutMode: (payload) => ipcRenderer.invoke("ov:window:layout", payload),
    // 桌面悬浮球
    getFloat: () => ipcRenderer.invoke("ov:float:get"),
    setFloatVisible: (payload) => ipcRenderer.invoke("ov:float:setVisible", payload),

    // 本机凭据（只回掩码）
    getCredentials: () => ipcRenderer.invoke("ov:cred:get"),
    saveCredentials: (payload) => ipcRenderer.invoke("ov:cred:set", payload),

    // 上游模型探测：问网关支持哪些模型，并核对各客户端配的模型是否可用
    probeModels: () => ipcRenderer.invoke("ov:probe:models"),
    saveModels: (payload) => ipcRenderer.invoke("ov:models:save", payload),
    setClientEnabled: (payload) => ipcRenderer.invoke("ov:client:setEnabled", payload),

    // 把所有已开启的客户端按当前期望态重写一遍（App 更新后用）
    reapplyClients: () => ipcRenderer.invoke("ov:clients:reapply"),
    // 手动检查更新（自动更新走后台，这里给用户一个入口）
    checkUpdate: () => ipcRenderer.invoke("ov:update:check"),
    getUpdateState: () => ipcRenderer.invoke("ov:update:state"),
    // 各客户端：预览 / 应用 / 还原（传 client id，如 "claude-code" / "codex"）
    clientPreview: (id) => ipcRenderer.invoke("ov:client:preview", id),
    clientApply: (id) => ipcRenderer.invoke("ov:client:apply", id),
    clientRollback: (id) => ipcRenderer.invoke("ov:client:rollback", id),
    clientBackups: (id) => ipcRenderer.invoke("ov:client:backups", id),

    // 技能页：teamai 的 skill 列表 / 内容 / 载入开关 / 完整同步
    listSkills: () => ipcRenderer.invoke("ov:skills:list"),
    readSkill: (name) => ipcRenderer.invoke("ov:skills:read", { name }),
    setSkillEnabled: (payload) => ipcRenderer.invoke("ov:skills:setEnabled", payload),
    applySkills: () => ipcRenderer.invoke("ov:skills:apply"),
    // TeamAI 安装状态检测与引导安装
    teamaiInstallState: () => ipcRenderer.invoke("ov:skills:installState"),
    teamaiInstall: () => ipcRenderer.invoke("ov:skills:install"),
    onTeamaiInstallProgress: (handler) => {
        const listener = (_event, progress) => handler(progress);
        ipcRenderer.on("ov:skills:installProgress", listener);
        return () => ipcRenderer.removeListener("ov:skills:installProgress", listener);
    },
    // 案例分享（只看/只分享本人个人记忆）
    shareCases: (payload) => ipcRenderer.invoke("ov:share:cases", payload),
    shareContent: (payload) => ipcRenderer.invoke("ov:share:content", payload),
    shareOriginal: (payload) => ipcRenderer.invoke("ov:share:original", payload),
    shareDistill: (payload) => ipcRenderer.invoke("ov:share:distill", payload),
    sharePublish: (payload) => ipcRenderer.invoke("ov:share:publish", payload),
    shareCheckDuplicate: (payload) => ipcRenderer.invoke("ov:share:checkDuplicate", payload),
    // 悬浮球点「查看草稿」时，主进程推来的草稿内容
    onDraft: (handler) => {
        const listener = (_event, payload) => handler(payload);
        ipcRenderer.on("ov:showDraft", listener);
        return () => ipcRenderer.removeListener("ov:showDraft", listener);
    },
});
