"""记忆提炼路由（从 app.py 拆出，保证单文件 ≤ 700 行）。

复用 OpenViking 原生 `compile --skill memory`：它用自身的 ExtractLoop + MemoryUpdater
在目标记忆目录内整合经验，产出 add/update/delete。

限制（实测）：`to` 必须落在 `viking://user/<id>/memories/**`，resources 会被拒绝；
文件过多（实测 282 篇）时模型迭代耗尽，返回 parse_error。
"""

from __future__ import annotations

from typing import Any

from ovclient import OVClient, OVError, audit

HTTP_BAD_REQUEST = 400

DISTILL_CATEGORIES = ("experiences", "cases", "events", "entities", "preferences")
DISTILL_SAFE_FILE_LIMIT = 120


def _require(value: str, field_name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {field_name}")
    return value


def count_by_category(client: OVClient, user: str) -> dict[str, Any]:
    """统计某人各记忆分类的文件数。"""
    admin_key, _ = client.admin_key()
    counts: dict[str, int] = {}
    total = 0
    for category in DISTILL_CATEGORIES:
        uri = f"viking://user/{user}/memories/{category}"
        try:
            nodes = client.list_tree(admin_key, uri)
        except OVError:
            counts[category] = 0
            continue
        n = sum(1 for node in nodes if not node.get("isDir"))
        counts[category] = n
        total += n
    return {"user": user, "counts": counts, "total": total,
            "safe_limit": DISTILL_SAFE_FILE_LIMIT}


def route_distill_preview(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """供界面判断可提炼范围：各分类文件数与建议选项。"""
    user = _require((query.get("user") or [""])[0], "user")
    data = count_by_category(client, user)
    counts = data["counts"]
    if data["total"] and data["total"] <= DISTILL_SAFE_FILE_LIMIT:
        recommended = "all"
    elif data["total"]:
        recommended = max(counts, key=counts.get)
    else:
        recommended = "all"
    return {**data, "recommended": recommended}


def route_distill(client: OVClient, query: dict[str, list[str]],
                  body: dict[str, Any] | None) -> dict[str, Any]:
    """触发提炼。会改写该用户私有记忆，必须由使用者显式确认后调用。"""
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    category = str(payload.get("category") or "all")
    if category != "all" and category not in DISTILL_CATEGORIES:
        raise OVError(HTTP_BAD_REQUEST, f"category 只能是 all 或 {DISTILL_CATEGORIES}")
    target = f"viking://user/{user}/memories"
    if category != "all":
        target = f"{target}/{category}"
    instruction = str(payload.get("instruction") or "").strip() or None

    if category == "all":
        total = count_by_category(client, user)["total"]
        if total > DISTILL_SAFE_FILE_LIMIT:
            raise OVError(
                HTTP_BAD_REQUEST,
                f"{user} 共有 {total} 篇记忆，超出整根提炼的安全上限"
                f"（{DISTILL_SAFE_FILE_LIMIT} 篇）。请改选单个分类分别提炼。",
            )

    accepted = client.compile_memory(client.user_key(user), target, instruction)
    audit(client.config.audit_log, {"action": "distill", "user": user,
                                    "target": target, "task_id": accepted.get("task_id")})
    return {"target": target, "category": category, **accepted}


def route_distill_status(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """查提炼任务进度。需带 user，用他自己的 key 读任务。"""
    user = _require((query.get("user") or [""])[0], "user")
    task_id = _require((query.get("task_id") or [""])[0], "task_id")
    task = client.get_task(client.user_key(user), task_id)
    return {
        "task_id": task_id,
        "status": task.get("status"),
        "stage": task.get("stage"),
        "processing_seconds": task.get("processing_seconds"),
        "error": task.get("error"),
        "result": task.get("result") or {},
    }
