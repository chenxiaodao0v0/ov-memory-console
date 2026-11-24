/* 记忆归属的单选列表与切换（身份页用）
 *
 * 借鉴 dsh-gateway-switch 的"密钥环"：一条个人 + 若干团队，单选决定当前生效的那把。
 * 个人钥匙在成员本机，团队钥匙由 App 从控制台拉下来本地代管，所以这里要标出钥匙在谁手里。
 *
 * 由 shell.js 调用；依赖通过 deps 注入，模块本身不碰全局 state。
 */

(function () {
    const $ = (id) => document.getElementById(id);

    /**
     * deps:
     *   esc           转义
     *   getBundle     () => bundle
     *   getTeamKeys   () => {team_id: 掩码}
     *   refresh       () => Promise   切完刷新
     *   setIdentity   (identity) => Promise  IPC
     *   getClients    () => 客户端列表
     */
    function make(deps) {
        const { esc, getBundle, getTeamKeys, refresh, setIdentity, getClients } = deps;

        function renderOptions() {
            const box = $("identityOptions");
            if (!box) return;
            const bundle = getBundle();
            const options = (bundle && bundle.identity_options) || [];
            if (!options.length) {
                box.innerHTML = '<p class="note">连上控制台后，这里显示可以切换的记忆归属。</p>';
                return;
            }
            const active = (bundle && bundle.identity) || "personal";
            const teamKeys = getTeamKeys() || {};
            $("identityVersion").textContent = `v${esc(bundle.config_version ?? "—")}`;

            box.innerHTML = options.map((item) => {
                const on = item.identity === active;
                const isTeam = Boolean(item.team_id);
                const noKey = isTeam && !item.key_available;
                const local = teamKeys[item.team_id || ""];
                const keyText = isTeam
                    ? (local ? `钥匙已由 App 代管（${local}）`
                             : (item.key_available ? "钥匙由控制台代管，尚未取到本机" : "团队还没配钥匙"))
                    : "钥匙在你本机";
                return `<button class="choice${on ? " on" : ""}" data-identity="${esc(item.identity)}"
                                ${noKey && !on ? "disabled" : ""}>
                    <span class="choice-radio"></span>
                    <span class="choice-main">
                        <span class="choice-title">${esc(item.label)}</span>
                        <span class="choice-sub">${esc(item.detail || "")} · ${esc(keyText)}</span>
                    </span>
                    ${on ? '<span class="choice-now">当前</span>' : ""}
                </button>`;
            }).join("");

            box.querySelectorAll("[data-identity]").forEach((btn) => {
                btn.addEventListener("click", () => switchTo(btn.dataset.identity));
            });
        }

        /** 切换归属：改控制台期望态 → 用新身份重写已开启的客户端。 */
        async function switchTo(identity) {
            const bundle = getBundle();
            if (!bundle || identity === bundle.identity) return;
            const option = (bundle.identity_options || []).find((item) => item.identity === identity);
            const label = option ? option.label : identity;
            if (!confirm(`把记忆归属切到「${label}」？\n\n已开启的客户端会被改写成对应身份的钥匙。`)) return;

            const hint = $("identityHint");
            const choices = () => document.querySelectorAll("#identityOptions .choice");
            hint.textContent = "切换中…";
            choices().forEach((btn) => { btn.disabled = true; });
            try {
                const result = await setIdentity(identity);
                if (!result.ok) {
                    hint.textContent = `切换失败：${result.error}`;
                    hint.classList.add("err-text");
                    choices().forEach((btn) => { btn.disabled = false; });
                    return;
                }
                hint.classList.remove("err-text");
                await refresh();

                const applied = result.applied || [];
                const clients = getClients() || [];
                const nameOf = (id) => (clients.find((c) => c.id === id) || {}).name || id;
                const done = applied.filter((item) => item.ok && !item.skipped && !item.credentialsOnly);
                const skipped = applied.filter((item) => item.skipped);
                const credOnly = applied.filter((item) => item.credentialsOnly);
                const failed = applied.filter((item) => !item.ok);
                const needRestart = done.map((item) => item.id)
                    .map((id) => clients.find((c) => c.id === id))
                    .filter((c) => c && c.restart === "required")
                    .map((c) => c.name);

                const parts = [`已切到「${label}」`];
                if (done.length) parts.push(`已重写：${done.map((item) => nameOf(item.id)).join("、")}`);
                if (skipped.length) parts.push(`${skipped.map((item) => nameOf(item.id)).join("、")} 由它自己的插件切钥匙，未改动`);
                if (credOnly.length) parts.push(`${credOnly.map((item) => nameOf(item.id)).join("、")} 只换了钥匙，配置文件未动，立即生效`);
                if (!done.length && !skipped.length && !credOnly.length) parts.push("当前没有开启的客户端需要重写");
                hint.textContent = parts.join("；") + "。"
                    + (needRestart.length ? ` ${needRestart.join("、")} 需要重启才生效。` : "");
                if (failed.length) {
                    hint.textContent += ` 失败：${failed.map((item) => `${item.id}（${item.error}）`).join("、")}`;
                }
                if (needRestart.length) alert(`这些客户端需要重启才会用新身份：${needRestart.join("、")}`);
            } catch (error) {
                hint.textContent = `切换失败：${error.message}`;
            }
        }

        return { renderOptions, switchTo };
    }

    window.OVIdentity = { make };
})();
