"""OpenViking 共享记忆控制台 —— 本地 HTTP 服务。

只监听本机，root key 与各用户 key 始终留在服务端进程内，浏览器拿不到任何密钥。
"""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ovclient import OVClient, OVError, audit, load_config, tail_audit
from distill import (route_distill, route_distill_history, route_distill_outputs,
                     route_distill_preview, route_distill_status)
from distill_store import DistillStore
from share import ShareService, ShareStore
from teams import TeamService, TeamStore

BASE_DIR = Path(__file__).resolve().parent
VERSION_FILE = BASE_DIR / "VERSION"


def read_version() -> dict[str, str]:
    """读取控制台版本：VERSION 文件 + git 短哈希 + 启动时间。

    版本号是唯一的发布标识；commit 用于把界面上的版本对应到具体代码。
    """
    try:
        version = VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        version = "0.0.0"
    commit = ""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=BASE_DIR, capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0:
            commit = out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ""
    return {"version": version, "commit": commit, "started_at": STARTED_AT}


STARTED_AT = datetime.now().astimezone().isoformat(timespec="seconds")
WEB_DIR = BASE_DIR / "web"
AUDIT_TAIL_DEFAULT = 50
AUDIT_TAIL_MAX = 500
HTTP_OK = 200
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_SERVER_ERROR = 500
HTTP_BAD_GATEWAY = 502
# 默认只列 case：case 是父，experience 通过 links 挂在它下面
DEFAULT_LIST_CATEGORY = "cases"
ALL_CATEGORIES = "all"
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {name}")
    return value


def route_health(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    _, admin_user = client.admin_key()
    version_info = read_version()
    return {
        "ok": True,
        "version": version_info["version"],
        "commit": version_info["commit"],
        "server": client.config.server_url,
        "account": client.resolve_account(),
        "admin_user": admin_user,
        "publish_root": client.config.publish_root,
        "share_root": client.config.share_root,
        "categories": list(client.config.categories),
        "acl_enabled": client.acl_enabled(),
        "share_readonly": client.config.share_readonly,
    }


def route_users(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    return {"users": client.users()}


def route_groups(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """供 ACL 面板选择 group principal。"""
    return {"groups": client.list_groups()}


def route_memories(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    user = _require(_param(query, "user"), "user")
    # 默认只列 case：case 是父、experience 挂在它下面，平铺混列会淹没有效信息
    category = _param(query, "category") or DEFAULT_LIST_CATEGORY
    if category == ALL_CATEGORIES:
        category = None
    # 当前空间：不传 team_id 表示全员共享区，传了就是团队空间
    team_id = _param(query, "team_id") or None
    memories = client.list_memories(user, category)
    # 共享状态必须按「当前空间」判定，否则在团队里也显示全员共享的状态
    shared = client.share_service.store.active_map(user, team_id)
    for item in memories:
        record = shared.get(item["uri"])
        item["shared"] = record is not None
        item["share_id"] = record.share_id if record else None
        item["share_status"] = record.status if record else None
        item["share_scope"] = "team" if (record and record.team_id) else ("all" if record else None)
    audit(client.config.audit_log, {"action": "list_memories", "user": user, "category": category,
                                    "team_id": team_id, "count": len(memories)})
    return {
        "user": user,
        "category": category or ALL_CATEGORIES,
        "team_id": team_id,
        "memories": memories,
        "shared_count": sum(1 for item in memories if item["shared"]),
    }


def route_content(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    user = _require(_param(query, "user"), "user")
    uri = _require(_param(query, "uri"), "uri")
    content = client.read_content(user, uri)
    audit(client.config.audit_log, {"action": "read_content", "user": user, "uri": uri})
    return {"user": user, "uri": uri, "content": content}


def route_publish(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    uris = [str(item) for item in (payload.get("uris") or []) if str(item).strip()]
    if not uris:
        raise OVError(HTTP_BAD_REQUEST, "缺少 uris")
    target = str(payload.get("target") or "").strip() or None
    outcome = client.publish(user, uris, target)
    audit(
        client.config.audit_log,
        {
            "action": "publish",
            "user": user,
            "target_root": outcome["target_root"],
            "requested": len(uris),
            "succeeded": sum(1 for item in outcome["results"] if item.get("ok")),
        },
    )
    return outcome


def route_share_acl(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    target = str((body or {}).get("target") or "").strip() or None
    outcome = client.tighten_share_acl(target)
    audit(client.config.audit_log, {"action": "tighten_share_acl", "target_root": outcome["target_root"], "ok": not outcome["acl_warning"]})
    return outcome


def route_share(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    payload = body or {}
    user = _require(str(payload.get("user") or ""), "user")
    uris = [str(item) for item in (payload.get("uris") or []) if str(item).strip()]
    if not uris:
        raise OVError(HTTP_BAD_REQUEST, "缺少 uris")
    policy = str(payload.get("policy") or "follow")
    with_linked = payload.get("with_linked")
    with_linked = True if with_linked is None else bool(with_linked)
    team_id = str(payload.get("team_id") or "").strip() or None
    return client.share_service.share(user, uris, policy, with_linked, team_id)


def route_share_revoke(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    share_id = _require(str((body or {}).get("share_id") or _param(query, "share_id")), "share_id")
    record = client.share_service.store.get(share_id)
    if record is None:
        raise OVError(HTTP_NOT_FOUND, f"共享不存在: {share_id}")
    # 控制台是管理员工具：以 owner 本人身份撤销（用自己的 key），并额外留痕是谁操作的
    result = client.share_service.revoke(share_id, record.owner_user_id)
    client.share_service.store.audit("console", "revoke_on_behalf", share_id, True, {"owner": record.owner_user_id})
    return result


def route_share_content(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """读取某条共享的副本正文（供清单里「查看」用）。"""
    share_id = _require(_param(query, "share_id"), "share_id")
    record = client.share_service.store.get(share_id)
    if record is None:
        raise OVError(HTTP_NOT_FOUND, f"共享不存在: {share_id}")
    if record.status == "revoked":
        return {**record.to_dict(), "content": None, "note": "已撤销，副本已删除"}
    key = client.user_key(record.owner_user_id)
    content = client.read_uri(key, record.share_uri)
    return {**record.to_dict(), "content": content}


def route_shares(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    owner = _param(query, "owner") or None
    include_revoked = _param(query, "include_revoked") in ("1", "true", "yes")
    category = _param(query, "category") or None
    team_id = _param(query, "team_id") or None
    if category == ALL_CATEGORIES:
        category = None

    # 自动自愈：打开清单时若发现磁盘上有未登记的副本，直接补登记，
    # 不必让用户手动点「全部登记」。失败不阻断列表，只回报状态。
    autofix: dict[str, Any] = {"ran": False}
    if _param(query, "autofix") not in ("0", "false", "no"):
        try:
            scan = client.share_service.scan_orphans()
            if scan["count"]:
                fixed = client.share_service.adopt_orphans(False)
                autofix = {"ran": True, "found": scan["count"],
                           "adopted": fixed["ok"], "failed": fixed["failed"]}
                audit(client.config.audit_log,
                      {"action": "autofix_orphans", **{k: autofix[k] for k in ("found", "adopted", "failed")}})
        except Exception as exc:  # 自愈失败绝不能影响清单本身
            autofix = {"ran": False, "error": str(exc)}

    shares = client.share_service.list_shares(owner, include_revoked, category, team_id)
    return {
        "shares": shares,
        "category": category or ALL_CATEGORIES,
        "team_id": team_id,
        "counts": client.share_service.category_counts(owner, include_revoked, team_id),
        "autofix": autofix,
    }


def route_resync(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    payload = body or {}
    share_id = str(payload.get("share_id") or "").strip() or None
    dry_run = payload.get("dry_run")
    dry_run = True if dry_run is None else bool(dry_run)
    return client.share_service.resync(share_id, dry_run)


def route_teams(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 列团队；POST 建团队。"""
    if body is None:
        user_id = _param(query, "user") or None
        return {"teams": client.team_service.list_teams(user_id)}
    name = _require(str(body.get("name") or ""), "name")
    owner = _require(str(body.get("owner") or body.get("owner_user_id") or ""), "owner")
    members = [str(m) for m in (body.get("members") or []) if str(m).strip()]
    return client.team_service.create(name, owner, members)


def route_team_detail(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    team_id = _require(_param(query, "team_id") or str((body or {}).get("team_id") or ""), "team_id")
    detail = client.team_service.detail(team_id)
    shares = client.share_service.list_shares(None, False, None)
    detail["shares"] = [s for s in shares if s.get("team_id") == team_id]
    return detail


def route_team_members(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """POST 加成员；body.action=remove 移成员。"""
    payload = body or {}
    team_id = _require(str(payload.get("team_id") or ""), "team_id")
    user_id = _require(str(payload.get("user_id") or ""), "user_id")
    action = str(payload.get("action") or "add")
    if action == "remove":
        return client.team_service.remove_member(team_id, user_id)
    return client.team_service.add_member(team_id, user_id)


def route_team_delete(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """删除团队：清目录 + 删组 + 清账本。"""
    payload = body or {}
    team_id = _require(str(payload.get("team_id") or ""), "team_id")
    result = client.team_service.delete_team(team_id)
    audit(client.config.audit_log, {"action": "delete_team", **result.get("team", {})})
    return result


def route_acl_account(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 查账号 ACL 开关；POST body {enabled: bool} 开关它。"""
    if body is None:
        return {"account": client.resolve_account(), "enabled": client.acl_enabled()}
    if "enabled" not in body:
        raise OVError(HTTP_BAD_REQUEST, "缺少 enabled")
    enabled = client.set_account_acl(bool(body.get("enabled")))
    audit(client.config.audit_log, {"action": "set_account_acl", "enabled": enabled})
    return {"account": client.resolve_account(), "enabled": enabled}


def route_acl_get(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """读某个 URI 的 ACL 报告。"""
    uri = _require(_param(query, "uri"), "uri")
    admin_key, admin_user = client.admin_key()
    report = client.get_acl(admin_key, uri)
    return {"uri": uri, "via": admin_user, "report": report}


def route_acl_set(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """设置某个 URI 的 ACL。body {uri, acl_mode?, entries?, reindex?}。

    ACL 改完后自动异步重建索引：否则「直读已拒绝」但「搜索仍能命中」。
    """
    payload = body or {}
    uri = _require(str(payload.get("uri") or ""), "uri")
    entries = payload.get("entries")
    acl_mode = str(payload.get("acl_mode") or ("restricted" if entries is not None else "inherit"))
    admin_key, admin_user = client.admin_key()
    result = client.set_acl(admin_key, uri, entries or [], acl_mode)

    reindex_info: dict[str, Any] = {"triggered": False}
    if payload.get("reindex", True) is not False and not _is_acl_root(uri):
        try:
            accepted = client.reindex(admin_key, uri, mode="semantic_and_vectors", wait=False)
            reindex_info = {
                "triggered": True,
                "status": accepted.get("status"),
                "task_id": accepted.get("task_id"),
                "note": "索引在后台重建，约 1 分钟内生效",
            }
        except OVError as exc:
            reindex_info = {"triggered": False, "error": exc.message}

    audit(
        client.config.audit_log,
        {"action": "set_acl", "uri": uri, "acl_mode": acl_mode, "via": admin_user,
         "entries": len(entries or []), "reindex": reindex_info.get("triggered")},
    )
    return {"uri": uri, "report": result, "reindex": reindex_info}


def _is_acl_root(uri: str) -> bool:
    return str(uri or "").rstrip("/") == "viking://resources"


def route_share_orphans(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 列出磁盘上有、登记表里没有的副本。

    POST body {uri} 补登记单个；body {all: true} 批量补登记全部。
    """
    if body is None:
        return client.share_service.scan_orphans()
    if body.get("all"):
        result = client.share_service.adopt_orphans(bool(body.get("dry_run")))
        audit(client.config.audit_log,
              {"action": "adopt_orphans", "total": result["total"], "ok": result["ok"]})
        return result
    uri = _require(str(body.get("uri") or ""), "uri")
    return {"adopted": client.share_service.adopt_orphan(uri)}


def route_acl_boards(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """把所有需要关注的目录及其 ACL 汇总成「板块」，供前端按文件夹名展示。

    板块来源：全员共享区、团队空间根、每个团队、每个团队成员目录。
    这样用户不用手输 URI，新增团队会自动多出一个板块。
    """
    admin_key, _ = client.admin_key()
    share_root = client.config.share_root.rstrip("/")
    team_root = share_root.rsplit("/", 1)[0] + "/team-memory"

    boards: list[dict[str, Any]] = []

    def add(uri: str, label: str, section: str, kind: str, **extra: Any) -> None:
        try:
            report = client.get_acl(admin_key, uri)
        except OVError as exc:
            # 目录还没建时 ACL 自然读不到。这不是错误，标记为待创建，
            # 让用户能在这里一键建目录并设权限（新环境首次使用即此情形）。
            missing = "not found" in (exc.message or "").lower()
            boards.append({
                "uri": uri, "label": label, "section": section, "kind": kind,
                "missing": missing,
                "error": None if missing else exc.message,
                "acl_mode": None,
                "direct": [], "inherited": [], "effective": [],
                **extra,
            })
            return
        boards.append({
            "uri": uri,
            "label": label,
            "section": section,
            "kind": kind,
            "acl_mode": report.get("acl_mode"),
            "direct": report.get("direct_entries") or [],
            "inherited": report.get("inherited_entries") or [],
            "effective": report.get("effective_entries") or [],
            **extra,
        })

    add(share_root, "全员共享区", "公共空间", "share")
    add(team_root, "团队空间根", "公共空间", "team_root")
    for team in client.team_service.list_teams(None):
        detail = client.team_service.detail(team["team_id"])
        add(team["team_uri"], team["name"], f"团队 {team['name']}", "team",
            team_id=team["team_id"], group_id=team["group_id"],
            member_count=len(detail.get("members") or []))
        for member in detail.get("members") or []:
            add(client.team_service.member_uri(team["slug"], member["user_id"]),
                member["user_id"], f"团队 {team['name']}", "member",
                team_id=team["team_id"], group_id=team["group_id"],
                member_id=member["user_id"], role=member["role"],
                member_count=len(detail.get("members") or []))

    return {"boards": boards, "share_root": share_root, "team_root": team_root,
            "admin_user": client.admin_key()[1]}


def route_acl_prepare(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """准备控制台所需的公共目录（幂等）：建 team-memory 与 share 并设全员只读。

    新环境（公司实例）首次使用时这两个目录都不存在，权限页会显示为待创建；
    点一下按钮即可建好，之后建团队就不会因为缺目录而失败。
    """
    admin_key, admin_user = client.admin_key()
    client.team_service._ensure_workspace(admin_key)
    audit(client.config.audit_log, {"action": "prepare_workspace", "via": admin_user})
    share_root = client.config.share_root.rstrip("/")
    team_root = share_root.rsplit("/", 1)[0] + "/team-memory"
    return {"ok": True, "created": [team_root, share_root]}


def route_preflight(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """环境自检：换到新环境（如公司实例）后先跑一次，确认控制台需要的条件都满足。

    只读检查，不创建任何目录。
    """
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "", fatal: bool = False) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "fatal": fatal})

    try:
        account = client.resolve_account()
        add("账号可解析", True, account, fatal=True)
    except Exception as exc:
        add("账号可解析", False, str(exc), fatal=True)
        return {"ok": False, "checks": checks}

    try:
        users = client.users()
        admins = [u["user_id"] for u in users if u.get("role") == "admin"]
        add("能列出用户", bool(users), f"{len(users)} 人，管理员 {len(admins)} 个", fatal=True)
        add("存在管理员账号", bool(admins), ", ".join(admins[:3]), fatal=True)
    except Exception as exc:
        add("能列出用户", False, str(exc), fatal=True)
        return {"ok": False, "checks": checks}

    try:
        enabled = client.acl_enabled()
        add("账号 ACL 已启用", enabled,
            "已启用，团队隔离可用" if enabled else "未启用，建团队会被拒绝；到「权限」页开启", fatal=True)
    except Exception as exc:
        add("账号 ACL 已启用", False, str(exc), fatal=True)

    admin_key, _ = client.admin_key()
    for label, uri in (("团队根目录", client.team_service._team_root()),
                       ("共享区目录", client.config.share_root.rstrip("/"))):
        try:
            nodes = client.list_tree(admin_key, uri)
            add(f"{label}可访问", True, f"{len(nodes)} 个节点")
        except Exception as exc:
            msg = getattr(exc, "message", str(exc))
            exists = "not found" not in msg.lower()
            add(f"{label}可访问", exists,
                "目录尚不存在，首次创建团队时会自动建立" if not exists else msg)

    try:
        groups = client.list_groups()
        add("能读取组列表", True, f"{len(groups)} 个组")
    except Exception as exc:
        add("能读取组列表", False, str(exc))

    fatals = [c for c in checks if c["fatal"] and not c["ok"]]
    return {"ok": not fatals, "account": client.config.account_id,
            "server": client.config.server_url, "checks": checks}


def route_audit(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    raw = _param(query, "limit")
    try:
        limit = int(raw) if raw else AUDIT_TAIL_DEFAULT
    except ValueError as exc:
        raise OVError(HTTP_BAD_REQUEST, f"limit 不是整数: {raw}") from exc
    limit = max(1, min(limit, AUDIT_TAIL_MAX))
    return {"entries": tail_audit(client.config.audit_log, limit)}


ROUTES: dict[tuple[str, str], Callable[[OVClient, dict[str, list[str]], dict[str, Any] | None], dict[str, Any]]] = {
    ("GET", "/api/health"): route_health,
    ("GET", "/api/users"): route_users,
    ("GET", "/api/groups"): route_groups,
    ("GET", "/api/memories"): route_memories,
    ("GET", "/api/content"): route_content,
    ("POST", "/api/publish"): route_publish,
    ("POST", "/api/share"): route_share,
    ("POST", "/api/share/revoke"): route_share_revoke,
    ("GET", "/api/shares"): route_shares,
    ("GET", "/api/share/content"): route_share_content,
    ("GET", "/api/share/orphans"): route_share_orphans,
    ("POST", "/api/share/orphans"): route_share_orphans,
    ("GET", "/api/teams"): route_teams,
    ("POST", "/api/teams"): route_teams,
    ("GET", "/api/team"): route_team_detail,
    ("POST", "/api/team/members"): route_team_members,
    ("POST", "/api/team/delete"): route_team_delete,
    ("GET", "/api/acl/account"): route_acl_account,
    ("POST", "/api/acl/account"): route_acl_account,
    ("GET", "/api/acl"): route_acl_get,
    ("POST", "/api/acl"): route_acl_set,
    ("GET", "/api/acl/boards"): route_acl_boards,
    ("POST", "/api/acl/prepare"): route_acl_prepare,
    ("GET", "/api/preflight"): route_preflight,
    ("GET", "/api/distill/preview"): route_distill_preview,
    ("POST", "/api/distill"): route_distill,
    ("GET", "/api/distill/status"): route_distill_status,
    ("GET", "/api/distill/history"): route_distill_history,
    ("GET", "/api/distill/outputs"): route_distill_outputs,
    ("POST", "/api/resync"): route_resync,
    ("POST", "/api/share/acl"): route_share_acl,
    ("GET", "/api/audit"): route_audit,
}


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], client: OVClient) -> None:
        super().__init__(address, ConsoleHandler)
        self.client = client


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "OVMemoryConsole/1.0"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if method == "GET" and parsed.path in ("/", "/index.html"):
            self._send_index()
            return
        if method == "GET" and self._send_static(parsed.path):
            return
        route = ROUTES.get((method, parsed.path))
        if route is None:
            self._send_json(HTTP_NOT_FOUND, {"error": f"未知路由 {method} {parsed.path}"})
            return
        try:
            body = self._read_json() if method == "POST" else None
            self._send_json(HTTP_OK, route(self.server.client, query, body))
        except OVError as exc:
            self._send_json(exc.status or HTTP_BAD_GATEWAY, {"error": exc.message})
        except Exception as exc:  # 兜底：任何异常都要回到浏览器，而不是静默断开
            self._send_json(HTTP_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"})

    def _send_static(self, path: str) -> bool:
        """提供 web/ 下的静态资源（css/js）。只允许白名单后缀，杜绝路径穿越。"""
        suffix = Path(path).suffix.lower()
        content_type = STATIC_TYPES.get(suffix)
        if content_type is None:
            return False
        target = (WEB_DIR / Path(path).name).resolve()
        if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
            self._send_json(HTTP_NOT_FOUND, {"error": f"静态资源不存在 {path}"})
            return True
        self._send_file(target, content_type)
        return True

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OVError(HTTP_BAD_REQUEST, "请求体不是合法 JSON") from exc
        if not isinstance(payload, dict):
            raise OVError(HTTP_BAD_REQUEST, "请求体必须是 JSON 对象")
        return payload

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_index(self) -> None:
        """返回 index.html，并把资源版本占位符换成真实版本。

        资源 URL 带 ?v=<版本>：发版后浏览器必然重新拉取，
        不用再让人 Ctrl+F5。
        """
        index = WEB_DIR / "index.html"
        if not index.exists():
            self._send_json(HTTP_NOT_FOUND, {"error": "缺少前端首页 index.html"})
            return
        version = read_version()["version"]
        html = index.read_text(encoding="utf-8").replace("__ASSET_V__", version)
        data = html.encode("utf-8")
        self.send_response(HTTP_OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self._send_json(HTTP_NOT_FOUND, {"error": f"缺少前端文件 {path.name}"})
            return
        data = path.read_bytes()
        self.send_response(HTTP_OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        # 无构建步骤，前端改动必须立即生效；否则浏览器会拿旧 JS，
        # 出现「改了没反应、要 Ctrl+F5」的假故障。
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    config = load_config()
    client = OVClient(config)
    client.distill_store = DistillStore(BASE_DIR / config.share_db)
    store = ShareStore(BASE_DIR / config.share_db)
    team_store = TeamStore(BASE_DIR / config.share_db)
    team_service = TeamService(client, team_store, store)
    client.team_service = team_service
    client.share_service = ShareService(client, store, team_service)
    account = client.resolve_account()
    _, admin_user = client.admin_key()
    server = ConsoleServer((config.http_host, config.http_port), client)
    url = f"http://{config.http_host}:{config.http_port}/"
    print(f"OpenViking 共享记忆控制台已启动: {url}")
    print(f"服务端={config.server_url} 账号={account} 写入身份={admin_user} 共享区={config.publish_root}")
    print("按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
