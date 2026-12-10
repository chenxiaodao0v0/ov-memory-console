"""权限页的「板块」汇总：把所有需要关注的目录及其 ACL 汇总成可点选的板块。

从 app.py 拆出（原文件已近 700 行上限）。

性能要点：每个板块都要单独查一次 ACL（单次约 0.25-0.3 秒），原来 13 个板块
串行调用要 5-8 秒。这里改为**并发查询**：先算出板块清单，再一次性并发取 ACL，
耗时从「数量 × 单次」降到「单次 + 少量排队」。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.core.cache import TTLCache
from src.core.ovclient import OVClient, OVError

# 并发查询 ACL 的线程数。板块数量通常十几个，8 个线程足够
ACL_WORKERS = 8
# 请求失败的判定：目录还没建时 ACL 读不到，属于「待创建」而非错误
MISSING_HINT = "not found"
# 板块快照的缓存时长：ACL 变更不频繁，重复进权限页不必每次重查十几遍
CACHE_TTL_SECONDS = 45
_CACHE = TTLCache(CACHE_TTL_SECONDS, maxsize=256, name="acl.boards")


def _board_specs(client: OVClient, team_id: str | None = None,
                 public_only: bool = False
                 ) -> tuple[list[dict[str, Any]], str, str]:
    """算出需要展示的板块清单（不查 ACL，只拼元数据）。

    team_id 为空 = 全员共享区：只出公共空间那两个板块；
    有值 = 该团队空间：只出团队根 + 该团队及其成员。
    按空间过滤后，一次只需查 2-8 个 ACL，而不是全部 13 个。
    """
    share_root = client.config.share_root.rstrip("/")
    team_root = share_root.rsplit("/", 1)[0] + "/team-memory"
    specs: list[dict[str, Any]] = []
    if not team_id:
        specs.append({"uri": share_root, "label": "全员共享区",
                      "section": "公共空间", "kind": "share"})
    specs.append({"uri": team_root, "label": "团队空间根",
                  "section": "公共空间", "kind": "team_root"})
    if public_only:
        return specs, share_root, team_root
    teams = [t for t in client.team_service.list_teams(None)
             if not team_id or t["team_id"] == team_id]
    # detail() 每个约 0.6 秒（要查成员并读 ACL 快照），串行会白等 1 秒以上
    with ThreadPoolExecutor(max_workers=ACL_WORKERS) as pool:
        details = list(pool.map(
            lambda t: client.team_service.detail(t["team_id"]), teams))
    for team, detail in zip(teams, details):
        members = detail.get("members") or []
        specs.append({
            "uri": team["team_uri"], "label": team["name"],
            "section": f"团队 {team['name']}", "kind": "team",
            "team_id": team["team_id"], "group_id": team["group_id"],
            "member_count": len(members),
        })
        for member in members:
            specs.append({
                "uri": client.team_service.member_uri(team["slug"], member["user_id"]),
                "label": member["user_id"],
                "section": f"团队 {team['name']}", "kind": "member",
                "team_id": team["team_id"], "group_id": team["group_id"],
                "member_id": member["user_id"], "role": member["role"],
                "member_count": len(members),
            })
    return specs, share_root, team_root


def _fetch_acl(client: OVClient, admin_key: str, spec: dict[str, Any]) -> dict[str, Any]:
    """取一个板块的 ACL；目录不存在时标记为待创建。"""
    try:
        report = client.get_acl(admin_key, spec["uri"])
    except OVError as exc:
        missing = MISSING_HINT in (exc.message or "").lower()
        return {
            **spec,
            "missing": missing,
            "error": None if missing else exc.message,
            "acl_mode": None,
            "direct": [], "inherited": [], "effective": [],
        }
    return {
        **spec,
        "acl_mode": report.get("acl_mode"),
        "direct": report.get("direct_entries") or [],
        "inherited": report.get("inherited_entries") or [],
        "effective": report.get("effective_entries") or [],
    }


def route_acl_boards(client: OVClient, query: dict[str, list[str]],
                     body: dict[str, Any] | None) -> dict[str, Any]:
    """列出所有可直接点选的 ACL 板块（含各自权限快照）。

    带短期缓存：13 个板块每个都要查 detail + ACL，冷启动约 2.5-4 秒；
    ACL 不会秒级变化，重复进出权限页时直接复用上一次结果。
    `refresh=1` 可强制跳过缓存。
    """
    import time as _time

    admin_key, admin_user = client.admin_key()
    # 空间用 scope 显式表达，避免「空串 = 全员共享区」和「不传 = 全部」混淆：
    #   scope=all → 全部空间总览；scope=share → 全员共享区；scope=<team_id> → 该团队
    #   不传 scope 时退回旧的 team_id 语义（兼容）
    scope = (query.get("scope") or [""])[0].strip()
    if scope:
        scope_all = scope == "all"
        team_id = None if scope in ("all", "share") else scope
    else:
        scope_all = False
        team_id = (query.get("team_id") or [None])[0] or None
    cache_key = f"{admin_user}|{scope or (team_id or 'share')}"
    use_cache = (query.get("refresh") or [""])[0] not in ("1", "true", "yes")
    hit = _CACHE.get(cache_key)
    if use_cache and hit is not None:
        payload = dict(hit)
        payload["cached"] = True
        payload["cache_age"] = _CACHE.peek_age(cache_key) or 0
        return payload

    specs, share_root, team_root = _board_specs(
        client, team_id, public_only=(scope == "share"))
    with ThreadPoolExecutor(max_workers=ACL_WORKERS) as pool:
        boards = list(pool.map(lambda s: _fetch_acl(client, admin_key, s), specs))
    payload = {"boards": boards, "share_root": share_root, "team_root": team_root,
               "admin_user": admin_user, "cached": False,
               "scope": scope or ("share" if not team_id else team_id)}
    _CACHE.set(cache_key, payload)
    return payload


def clear_boards_cache() -> None:
    """ACL 被修改后调用，避免看到旧快照。"""
    _CACHE.clear()
