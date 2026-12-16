/* 悬浮球窗口的桥：只暴露球需要的几个方法
 *
 * 和主窗口的 preload 分开，球拿不到配置、钥匙、客户端这些能力，
 * 只能问"现在是谁、能切到哪"，以及发起一次切换。
 */

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("ovBall", {
    getData: () => ipcRenderer.invoke("ov:ball:data"),
    // 读取已完成任务的结果（提炼草稿），点任务气泡时展示
    getJobResult: (id) => ipcRenderer.invoke("ov:ball:jobResult", { id }),
    openDraft: (id) => ipcRenderer.invoke("ov:ball:openDraft", { id }),
    // 桌宠眼神方向（主进程读全局光标）
    getLook: () => ipcRenderer.invoke("ov:ball:look"),
    onData: (handler) => {
        const listener = (_event, data) => handler(data);
        ipcRenderer.on("ov:ball:data", listener);
        return () => ipcRenderer.removeListener("ov:ball:data", listener);
    },

    // 拖动：主进程自己读光标位置推窗口（渲染进程的 mousemove 在窗口移动时会断）
    dragStart: () => ipcRenderer.send("ov:ball:dragStart"),
    // 按下球时先收起面板（异步 send：sendSync 在 mousedown 里会卡住）
    press: () => ipcRenderer.send("ov:ball:press"),
    dragEnd: () => ipcRenderer.sendSync("ov:ball:dragEnd"),

    togglePanel: () => ipcRenderer.send("ov:ball:togglePanel"),
    closePanel: () => ipcRenderer.send("ov:ball:closePanel"),
    contextMenu: () => ipcRenderer.send("ov:ball:contextMenu"),
    openMain: () => ipcRenderer.send("ov:ball:openMain"),

    // 悬浮球的特权：ensureAll=true 时把三个客户端一起接管并切到新身份
    switchIdentity: (identity, options) =>
        ipcRenderer.invoke("ov:ball:switch", { identity, ...(options || {}) }),
});
