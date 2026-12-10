"""共享清单视图：分页 + 分类计数 + 可选的孤儿自愈。

从 app.py 拆出（原文件接近 700 行上限）。

设计要点：
- 分页在服务端做，但**只在切页处切片**，不裁剪字段——前端还要按团队分组
- 孤儿自愈默认关闭：它要遍历共享区全部文件，实测把 0.1 秒的清单拖到 2.5 秒，
  而绝大多数情况下没有需要补登记的副本，不该压在首屏路径上
"""

from __future__ import annotations

from typing import Any

from src.domain import conflicts as conflict_ops
from src.core.ovclient import OVClient, OVError, audit

HTTP_BAD_REQUEST = 400
ALL_CATEGORIES = "all"
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200
MIN_PAGE_SIZE = 5


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {name}")
    return value


def _truthy(query: dict[str, list[str]], name: str) -> bool:
    return _param(query, name).lower() in ("1", "true", "yes")


def _page_args(query: dict[str, list[str]]) -> tuple[int, int]:
    try:
        page = max(1, int(_param(query, "page") or 1))
    except ValueError:
        page = 1
    try:
        size = int(_param(query, "size") or DEFAULT_PAGE_SIZE)
    except ValueError:
        size = DEFAULT_PAGE_SIZE
    return page, max(MIN_PAGE_SIZE, min(size, MAX_PAGE_SIZE))


def route_share_owners(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    """共享清单左栏：按分享者聚合。"""
    include_revoked = str((query.get("include_revoked") or [""])[0]).lower() in (
        "1", "true", "yes")
    owners = client.share_service.owner_summary(include_revoked)
    return {"owners": owners,
            "total_active": sum(item["active"] for item in owners),
            "total": len(owners)}


def route_share_missing(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """共享清单：列出「账本生效但文件已不存在」的失效记录。"""
    missing = client.share_service.find_missing()
    return {"missing": missing, "count": len(missing)}


def route_share_missing_clean(client: OVClient, query: dict[str, list[str]],
                              body: dict[str, Any] | None) -> dict[str, Any]:
    """把失效记录标记为已撤销（只改登记表，不删 OV 文件）。"""
    result = client.share_service.revoke_missing()
    audit(client.config.audit_log, {"action": "share_revoke_missing",
                                    "revoked": result["revoked"]})
    return {**result, "ok": True}


def route_share_duplicates(client: OVClient, query: dict[str, list[str]],
                            body: dict[str, Any] | None) -> dict[str, Any]:
    """共享清单：诊断重复内容（团队历史记录 + 重复登记）。"""
    report = client.share_service.duplicate_report()
    return {"teams": report["teams"], "groups": report["groups"],
            "team_count": len(report["teams"]), "group_count": len(report["groups"])}


def route_share_dedupe(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None) -> dict[str, Any]:
    """共享清单：一键清理重复（只改登记表状态，不删文件）。"""
    fixed = client.share_service.dedupe()
    audit(client.config.audit_log, {"action": "share_dedupe", **fixed})
    return {**fixed, "ok": True}


def route_shares(client: OVClient, query: dict[str, list[str]],
                 body: dict[str, Any] | None) -> dict[str, Any]:
    owner = _param(query, "owner") or None
    include_revoked = _truthy(query, "include_revoked")
    category = _param(query, "category") or None
    team_id = _param(query, "team_id") or None
    if category == ALL_CATEGORIES:
        category = None

    autofix: dict[str, Any] = {"ran": False}
    if _truthy(query, "autofix"):
        try:
            scan = client.share_service.scan_orphans()
            if scan["count"]:
                fixed = client.share_service.adopt_orphans(False)
                autofix = {"ran": True, "found": scan["count"],
                           "adopted": fixed["ok"], "failed": fixed["failed"]}
                audit(client.config.audit_log,
                      {"action": "autofix_orphans",
                       **{k: autofix[k] for k in ("found", "adopted", "failed")}})
        except Exception as exc:            # 自愈失败不能影响清单
            autofix = {"ran": False, "error": str(exc)}

    shares = client.share_service.list_shares(owner, include_revoked, category, team_id)
    # 关键词：按共享副本文件名 / 源路径 / 分类做包含匹配（百级数据，内存过滤足够）
    keyword = (_param(query, "q") or "").strip().lower()
    if keyword:
        shares = [s for s in shares
                  if keyword in str(s.get("share_uri") or "").lower()
                  or keyword in str(s.get("src_uri") or "").lower()
                  or keyword in str(s.get("category") or "").lower()]

    page, size = _page_args(query)
    total = len(shares)
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    start = (page - 1) * size

    return {
        "shares": shares[start:start + size],
        "total": total,
        "page": page,
        "size": size,
        "pages": pages,
        "category": category or ALL_CATEGORIES,
        "team_id": team_id,
        "counts": client.share_service.category_counts(owner, include_revoked, team_id),
        "autofix": autofix,
    }


def route_conflict_check(client: OVClient, query: dict[str, list[str]],
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """分享前查重：返回每条待分享内容在目标空间里的高相似项。"""
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    uris = [str(u) for u in (payload.get("uris") or []) if str(u).strip()]
    if not uris:
        return {"reports": [], "total": 0}
    team_id = str(payload.get("team_id") or "") or None
    threshold = float(payload.get("threshold") or conflict_ops.DEFAULT_THRESHOLD)
    return conflict_ops.check(client, user, uris, team_id, threshold)


def route_conflict_record(client: OVClient, query: dict[str, list[str]],
                          body: dict[str, Any] | None) -> dict[str, Any]:
    """记录「仍然分享，并标注与哪些内容重复」。"""
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    uri = _require(str(payload.get("uri") or ""), "uri")
    targets = [str(t) for t in (payload.get("targets") or []) if str(t).strip()]
    relation = str(payload.get("relation") or "overlaps")
    note = str(payload.get("note") or "")
    return conflict_ops.record(client, user, uri, targets, relation, note)


def route_conflict_list(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None) -> dict[str, Any]:
    """查看已有的冲突标注记录。"""
    return {"records": conflict_ops.load_records(client)}
