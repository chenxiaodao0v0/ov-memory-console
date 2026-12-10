"""记忆列表视图：把「当前成员 + 类型 + 共享状态」聚合成列表页需要的数据。

从 app.py 拆出（原文件一度 709 行，超过单文件 700 行硬约束）。

关键设计：共享状态按「全空间」判断。一条记忆可以同时共享到全员共享区和多个团队，
所以状态是集合而非单选——列表页要能一眼看出它到底共享到了哪。
"""

from __future__ import annotations

from typing import Any

from src.core.linkfix import build_mapping as build_link_mapping
from src.core.linkfix import repair as repair_links
from src.core.linkfix import scan as scan_links
from src.core.ovclient import OVClient, OVError, audit

HTTP_BAD_REQUEST = 400
DEFAULT_LIST_CATEGORY = "cases"
ALL_CATEGORIES = "all"

SHARE_FILTERS = ("private", "global", "team", "shared")
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {name}")
    return value


def match_share_filter(scopes: list[dict[str, Any]], wanted: str) -> bool:
    """筛选：private 未共享 / global 在全员区 / team 在某个团队 / shared 任意共享。"""
    if wanted == "private":
        return not scopes
    if wanted == "shared":
        return bool(scopes)
    if wanted == "global":
        return any(s["kind"] == "all" for s in scopes)
    if wanted == "team":
        return any(s["kind"] == "team" for s in scopes)
    return True


def build_scopes(records: list[Any], team_names: dict[str, str]) -> list[dict[str, Any]]:
    """把某条记忆的共享记录转成前端可渲染的空间标签。"""
    scopes: list[dict[str, Any]] = []
    for record in records:
        if record.team_id:
            scopes.append({
                "kind": "team",
                "team_id": record.team_id,
                "team_name": team_names.get(record.team_id, record.team_id[:8]),
                "share_id": record.share_id,
            })
        else:
            scopes.append({"kind": "all", "share_id": record.share_id})
    # 全员区排最前，其余按团队名
    scopes.sort(key=lambda s: (s["kind"] != "all", s.get("team_name", "")))
    return scopes


def route_memories(client: OVClient, query: dict[str, list[str]],
                   body: dict[str, Any] | None) -> dict[str, Any]:
    user = _require(_param(query, "user"), "user")
    category = _param(query, "category") or DEFAULT_LIST_CATEGORY
    if category == ALL_CATEGORIES:
        category = None
    team_id = _param(query, "team_id") or None
    share_filter = _param(query, "share") or None
    memories = client.list_memories(user, category)

    grouped = client.share_service.store.all_active(user)
    all_teams = client.team_service.list_teams(None)
    team_names = {t["team_id"]: t["name"] for t in all_teams}
    # 只能把某人的记忆共享到「他本人所在」的团队，菜单据此过滤
    member_teams = client.team_service.list_teams(user)

    for item in memories:
        scopes = build_scopes(grouped.get(item["uri"]) or [], team_names)
        item["scopes"] = scopes
        item["shared"] = bool(scopes)
        # 兼容旧字段：取当前空间那条（若有）
        current = next(
            (s for s in scopes
             if (s["kind"] == "team" and s.get("team_id") == team_id)
             or (s["kind"] == "all" and not team_id)),
            None,
        )
        item["share_id"] = current["share_id"] if current else None
        item["share_scope"] = ("team" if current and current["kind"] == "team"
                              else "all" if current else None)
        item["share_status"] = "active" if current else None

    if share_filter:
        memories = [m for m in memories if match_share_filter(m["scopes"], share_filter)]

    total = len(memories)
    try:
        page = max(1, int(_param(query, "page") or 1))
    except ValueError:
        page = 1
    try:
        size = int(_param(query, "size") or DEFAULT_PAGE_SIZE)
    except ValueError:
        size = DEFAULT_PAGE_SIZE
    size = max(10, min(size, MAX_PAGE_SIZE))
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    start = (page - 1) * size
    page_items = memories[start:start + size]

    audit(client.config.audit_log, {"action": "list_memories", "user": user,
                                    "category": category, "team_id": team_id,
                                    "share": share_filter, "count": total})
    return {
        "user": user,
        "category": category or ALL_CATEGORIES,
        "team_id": team_id,
        "share": share_filter,
        "memories": page_items,
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
        "shared_count": sum(1 for item in memories if item["shared"]),
        "team_options": [
            {"team_id": t["team_id"], "name": t["name"], "member_count": t["member_count"]}
            for t in member_teams
        ],
    }


def route_link_scan(client: OVClient, query: dict[str, list[str]],
                    body: dict[str, Any] | None) -> dict[str, Any]:
    """链接体检。默认只读，回写需要 confirm=true。"""
    payload = body or {}
    user = _require(str(payload.get("user") or _param(query, "user") or ""), "user")
    apply = bool(payload.get("apply")) and bool(payload.get("confirm"))
    strip_dead = payload.get("strip_dead")
    strip_dead = True if strip_dead is None else bool(strip_dead)
    return scan_links(client, user, apply, strip_dead, int(payload.get("limit") or 0))


def route_link_repair(client: OVClient, query: dict[str, list[str]],
                      body: dict[str, Any] | None) -> dict[str, Any]:
    """按「旧名→新名」映射修链接；不传映射时用最近一次提炼的删/增推断。"""
    payload = body or {}
    user = _require(str(payload.get("user") or _param(query, "user") or ""), "user")
    dry_run = payload.get("dry_run")
    dry_run = True if dry_run is None else bool(dry_run)
    mapping = payload.get("mapping") or {}
    if not mapping:
        store = getattr(client, "distill_store", None)
        source = store.link_mapping_source(user) if store is not None else None
        if source:
            mapping = build_link_mapping(source["deleted_uris"], source["added_uris"])
    if not mapping:
        return {"user": user, "dry_run": dry_run, "mapping": {}, "doc_count": 0,
                "docs": [], "note": "没有可用的旧名→新名映射（需要一次发生过删除的提炼）"}
    return repair_links(client, user, mapping, dry_run=dry_run)
