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

    // 本机凭据（只回掩码）
    getCredentials: () => ipcRenderer.invoke("ov:cred:get"),
    saveCredentials: (payload) => ipcRenderer.invoke("ov:cred:set", payload),

    // Claude Code：预览 / 应用 / 还原
    claudePreview: () => ipcRenderer.invoke("ov:claude:preview"),
    claudeApply: () => ipcRenderer.invoke("ov:claude:apply"),
    claudeRollback: () => ipcRenderer.invoke("ov:claude:rollback"),
    claudeBackups: () => ipcRenderer.invoke("ov:claude:backups"),
});
