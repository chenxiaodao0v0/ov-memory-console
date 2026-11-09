/* 记忆库页：三栏工作台
 * 成员选择与核心 API 由 app.js 提供，本模块负责页面初始化与轻量刷新。
 */

async function renderMemoryPage() {
    if (!state.user) {
        setPreviewText("先在左侧选择一位成员");
        el("memories").innerHTML = '<div class="empty">先在左侧选择一位成员</div>';
        return;
    }
    await loadUsers();
    await selectUser(state.user);
}

PAGES.memory = renderMemoryPage;
