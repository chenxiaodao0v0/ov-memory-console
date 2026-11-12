/* 分享前的冲突提示
 *
 * 记忆会反复「读→提炼→分享」，同一条经验被多人转述后重新分享，
 * 团队目录里就长出多份措辞不同的副本，数量被误当成「多方验证」。
 * 这层提示在写入前拦住，给出三个选项：
 *
 *   取消         —— 不分享（默认，最安全）
 *   仍然分享     —— 照常写入，并记一条标注，后续可查
 *   提交裁决     —— 留给管理员决定（本期先记记录，界面后续接）
 *
 * 权限现实：别人的目录只有 group read，无法覆盖。所以冲突对象不是自己的时候，
 * 界面不提供「覆盖」这个选项，而是说明原因。
 */

let conflictDialogNode = null;

function closeConflictDialog() {
    if (conflictDialogNode) {
        conflictDialogNode.remove();
        conflictDialogNode = null;
    }
}

/** 冲突源描述：all / team */
function conflictScopeParam() {
    const team = (typeof teamState !== "undefined") ? teamState.current : null;
    return team ? { team_id: team.team_id, label: team.name } : { team_id: null, label: "全员共享区" };
}

/**
 * 分享前查重。有冲突时弹窗让用户决定，返回 {proceed, recordOnly}。
 * 没有冲突直接返回 {proceed: true}。
 */
async function checkConflictsBeforeShare(user, uris) {
    if (!uris || !uris.length) return { proceed: true };
    const scope = conflictScopeParam();
    let data;
    try {
        data = await api("/api/conflict/check", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user, uris, team_id: scope.team_id }),
        });
    } catch (error) {
        // 查重失败不该挡住正常分享，只提示一下
        setStatus(`查重跳过：${error.message}`, "err");
        return { proceed: true };
    }
    if (!data.total) return { proceed: true };
    return await new Promise((resolve) => openConflictDialog(data, scope, resolve));
}

/** 渲染并等待用户选择 */
function openConflictDialog(data, scope, resolve) {
    closeConflictDialog();

    const rows = (data.reports || []).map((rep) => {
        const items = (rep.conflicts || []).map((cf) => {
            // 两类问题的处理方式不同：重复是「内容冗余」，矛盾是「结论冲突」
            const kind = cf.kind === "divergence"
                ? '<span class="conflict-kind is-divergence">结论相反</span>'
                : '<span class="conflict-kind is-duplicate">内容重复</span>';
            return `
            <div class="conflict-item">
                <div class="conflict-head">
                    ${kind}
                    <span class="conflict-score">${Math.round((cf.score || 0) * 100)}%</span>
                    <span class="conflict-name">${esc(cf.name)}</span>
                    <span class="conflict-owner ${cf.mine ? "is-mine" : ""}">
                        ${cf.mine ? "你自己的" : `属于 ${esc(cf.owner || "他人")}`}
                    </span>
                </div>
                ${cf.abstract ? `<div class="conflict-abstract">${esc(cf.abstract)}</div>` : ""}
                ${cf.kind === "divergence"
                    ? '<div class="conflict-advice">这条与你的结论方向相反，请确认是「观点不同」还是「有一方过时」</div>'
                    : ""}
            </div>`;
        }).join("");
        return `<div class="conflict-group">
            <div class="conflict-source">待分享：${esc(rep.uri.split("/").pop())}</div>
            ${items}
        </div>`;
    }).join("");

    const anyForeign = (data.reports || []).some((rep) =>
        (rep.conflicts || []).some((cf) => !cf.mine));

    const box = document.createElement("div");
    box.className = "conflict-dialog";
    box.innerHTML = `
        <div class="conflict-mask"></div>
        <div class="conflict-panel">
            <div class="conflict-title">检测到与 ${esc(scope.label)} 的重复或矛盾</div>
            <div class="conflict-sub">
                相似度示意：同一内容的改写通常 ≥85%。重复分享会让同一条经验在团队里
                出现多份副本，容易被误当成「多方验证」。
            </div>
            <div class="conflict-body">${rows}</div>
            ${anyForeign ? `<div class="conflict-note">
                其中包含他人的内容：你只有读取权限，无法覆盖，只能标注或交给管理员裁决。
            </div>` : ""}
            <div class="conflict-actions">
                <button class="btn" data-choice="cancel">取消分享</button>
                <button class="btn" data-choice="annotate">仍然分享并标注</button>
                <button class="btn btn-primary" data-choice="request">提交管理员裁决</button>
            </div>
        </div>`;
    document.body.appendChild(box);
    conflictDialogNode = box;

    const finish = (choice, recordOnly) => {
        closeConflictDialog();
        resolve({ proceed: choice === "annotate", recordOnly });
    };

    box.querySelector(".conflict-mask").onclick = () => finish("cancel", false);
    box.querySelectorAll("[data-choice]").forEach((btn) => {
        btn.onclick = async () => {
            const choice = btn.dataset.choice;
            if (choice === "cancel") {
                finish("cancel", false);
                return;
            }
            // 标注 / 裁决：都要落一条记录，区别是前者继续分享
            // 带上 kind，裁决页才能区分「重复」和「矛盾」
            const targets = (data.reports || [])
                .flatMap((rep) => (rep.conflicts || [])
                    .map((cf) => ({ uri: cf.uri, kind: cf.kind || "duplicate" })));
            const sourceUri = (data.reports || [])[0]?.uri;
            if (sourceUri) {
                try {
                    await api("/api/conflict/record", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            user: data.user, uri: sourceUri, targets,
                            relation: choice === "request" ? "needs_review" : "duplicate",
                            note: choice === "request" ? "提交管理员裁决" : "用户选择标注并存",
                        }),
                    });
                } catch (error) {
                    /* 记录失败不打断流程 */
                }
            }
            finish(choice, choice === "request");
        };
    });
}
