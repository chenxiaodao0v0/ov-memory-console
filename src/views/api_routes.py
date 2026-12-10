"""控制台的 API 路由层：每个 route_* 都是 (client, query, body) → dict 的纯函数。

常量、版本读取与 ROUTES 表也放这里；HTTP 服务与进程装配留在 app.py。
"""

from __future__ import annotations

import hmac
import json
import os
import logging
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.core import db
from src.core.ovclient import OVClient, OVError, audit, load_config, tail_audit
from src.core.linkfix import scan as scan_links
from src.views.agentviews import (route_agent_bind, route_agent_bundle, route_agent_enabled,
    route_agent_ovkey,
    route_agent_teamkeys,
                                  route_agent_events, route_agent_identity,
                                  route_agent_installer,
                                  route_agent_members, route_agent_models,
                                  route_agent_profile, route_agent_report,
                                  route_agent_share_cases, route_agent_share_content,
                                  route_agent_share_distill,
                                  route_agent_share_original, route_agent_token)
from src.views.memviews import (route_link_repair, route_link_scan,
                      route_memories)
from src.views.aclviews import clear_boards_cache, route_acl_boards
from src.views.tenantviews import (init_tenant_scheduler, route_tenant_batches,
                                   route_tenant_collect, route_tenant_content,
                                   route_tenant_detail, route_tenant_list,
                                   route_tenant_reindex, route_tenant_rollback,
                                   route_tenant_distill, route_tenant_projects,
                                   route_tenant_schedule, route_tenant_whitelist,
                                   route_tenant_schedule_run)
from src.views.projectviews import (route_project_stakeholders,route_jev_health, route_project_delete,
                                    route_project_detail, route_project_inbox,
                                    route_inbox_discard, route_inbox_move,
                                    route_project_judge, route_project_memory,
                                    route_project_milestones,
                                    route_projects, route_project_stakeholder_backfill,
                                    route_projects_apply_pending,
                                    route_projects_discard_pending,
                                    route_projects_judge_all, route_projects_pending)
from src.domain.arbitration import (route_arbitration_decide, route_arbitration_detail,
                          route_arbitration_list, route_arbitration_stats)
from src.domain.divergence import route_divergence, route_divergence_known
from src.views.jobviews import (route_job_active, route_job_get, route_job_recent,
                      route_job_start)
from src.views.shareviews import (route_conflict_check, route_conflict_list,
                        route_conflict_record, route_share_dedupe,
                        route_share_duplicates, route_share_missing,
                        route_share_missing_clean, route_share_owners,
                        route_shares)
from src.views.composeviews import (route_compose_bundle, route_compose_case,
                        route_compose_cases,
                        route_compose_preview, route_compose_publish,
                        route_compose_published, route_compose_start, route_compose_revoke)
from src.domain.distill import (reconcile_pending, route_distill, route_distill_history, route_distill_outputs,
                     route_distill_publish,
                     route_distill_preview, route_distill_status)
from src.domain.distill_store import DistillStore
from src.domain.share import ShareService, ShareStore
from src.domain.teams import TeamService, TeamStore
from src.domain.teamsync import TeamSyncService, TeamSyncStore, start_scheduler

from src.paths import ROOT as BASE_DIR, VERSION_FILE, WEB as WEB_DIR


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
AUDIT_TAIL_DEFAULT = 50
AUDIT_TAIL_MAX = 500
HTTP_OK = 200
HTTP_UNAUTHORIZED = 401
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_SERVER_ERROR = 500
HTTP_SERVICE_UNAVAILABLE = 503
HTTP_BAD_GATEWAY = 502
# 默认只列 case：case 是父，experience 通过 links 挂在它下面
DEFAULT_LIST_CATEGORY = "cases"
ALL_CATEGORIES = "all"
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    # 记忆代理页的 App 截图（web/agent-shot-*.png）
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
}


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _require(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少参数 {name}")
    return value


def route_health(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    # 降级模式：启动时连不上 OV。这里返回 503 并带上原因，
    # 让「就绪探针失败」变成一条可读的诊断结论，而不是平台上的「部署超时」。
    startup_error = getattr(client, "startup_error", "")
    if startup_error:
        raise OVError(HTTP_SERVICE_UNAVAILABLE, f"控制台以降级模式运行：{startup_error}")
    _, admin_user = client.admin_key()
    version_info = read_version()
    return {
        "ok": True,
        "version": version_info["version"],
        "commit": version_info["commit"],
        "db_backend": "postgres",
        "db_schema_version": db.schema_version(),
        # 免 token 就能看：缺表时这里直接列出来，不用等页面报错
        "db_schema": _schema_diag(),
        "server": client.config.server_url,
        "account": client.resolve_account(),
        "admin_user": admin_user,
        "publish_root": client.config.publish_root,
        "share_root": client.config.share_root,
        "categories": list(client.config.categories),
        "acl_enabled": client.acl_enabled(),
        "share_readonly": client.config.share_readonly,
        # 模型通道（项目判定 / 提炼里程碑 / 提炼并分享共用）：
        # 只报「配没配 + 用哪个模型 + 端点是哪台主机」，不回显任何密钥。
        # 容器里缺 OV_VLM_* 时这里一眼能看出来，不必等用户点按钮才报错。
        "vlm": _vlm_status(),
    }


def _schema_diag() -> dict[str, Any]:
    """schema 快照：版本、应有表数、缺哪些表。查询失败返回空诊断，不影响 health。"""
    try:
        from src.core import schema

        return schema.status()
    except Exception:                                        # noqa: BLE001
        return {}


def _vlm_status() -> dict[str, Any]:
    try:
        from src.domain.compose import VLM_CA_ENV, _vlm_tls_verify, vlm_settings

        settings = vlm_settings()
    except Exception as exc:                                 # noqa: BLE001
        return {"configured": False, "error": type(exc).__name__}
    base = str(settings.get("api_base") or "")
    host = base.split("://", 1)[-1].split("/", 1)[0] if base else ""
    missing = [name for name, key in (("OV_VLM_API_BASE", "api_base"),
                                      ("OV_VLM_API_KEY", "api_key"),
                                      ("OV_VLM_MODEL", "model"))
               if not settings.get(key)]
    return {"configured": not missing, "model": str(settings.get("model") or ""),
            "api_host": host, "missing": missing,
            # 内网自签证书要关校验或用企业 CA，这里能看出当前生效的是哪种
            "tls_verify": _vlm_tls_verify(),
            "ca_file": bool(str(os.environ.get(VLM_CA_ENV) or "").strip())}


def route_users(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    return {"users": client.users()}


def route_groups(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """供 ACL 面板选择 group principal。"""
    return {"groups": client.list_groups()}


def _match_share_filter(scopes: list[dict[str, Any]], wanted: str) -> bool:
    """共享状态筛选：private / global / team / shared。"""
    if wanted == "private":
        return not scopes
    if wanted == "shared":
        return bool(scopes)
    if wanted == "global":
        return any(s["kind"] == "all" for s in scopes)
    if wanted == "team":
        return any(s["kind"] == "team" for s in scopes)
    return True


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
    if str(payload.get("team_id") or "").strip():
        raise OVError(HTTP_BAD_REQUEST,
                      "已不再支持共享到团队空间，统一分享到全员共享区")
    return client.share_service.share(user, uris, policy, with_linked)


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


def route_teams(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 列团队；POST 建团队。"""
    if body is None:
        user_id = _param(query, "user") or None
        return {"teams": client.team_service.list_teams(user_id)}
    name = _require(str(body.get("name") or ""), "name")
    owner = _require(str(body.get("owner") or body.get("owner_user_id") or ""), "owner")
    members = [str(m) for m in (body.get("members") or []) if str(m).strip()]
    team_code = str(body.get("team_code") or "").strip()
    clear_boards_cache()   # ACL/团队变了，板块快照作废
    return client.team_service.create(name, owner, members, team_code)


def route_team_detail(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    team_id = _require(_param(query, "team_id") or str((body or {}).get("team_id") or ""), "team_id")
    detail = client.team_service.detail(team_id)
    shares = client.share_service.list_shares(None, False, None)
    detail["shares"] = [s for s in shares if s.get("team_id") == team_id]
    return detail


def _team_memory_user(client: OVClient, team_id: str) -> tuple[str, str]:
    """团队记忆空间的 owner（memory_user）与团队名。"""
    detail = client.team_service.detail(team_id)
    team = detail.get("team") or {}
    # memory_user 是团队空间的主人；老数据这里为空，回退到团队代号（team_code）
    user = str(team.get("memory_user") or team.get("team_code") or "").strip()
    if not user:
        raise OVError(404, f"团队还没有记忆空间：{team_id}")
    return user, str(team.get("name") or team_id)


def route_team_memories(client: OVClient, query: dict[str, list[str]],
                        body: dict[str, Any] | None = None) -> dict[str, Any]:
    """团队记忆（团队 key 对应的空间）里的记忆清单。"""
    team_id = _require(_param(query, "team_id"), "team_id")
    user, name = _team_memory_user(client, team_id)
    rows: list[dict[str, Any]] = []
    try:
        entries = client.list_memories(user)
    except OVError as exc:
        raise OVError(exc.status, f"读取团队记忆失败：{exc.message}") from exc
    for item in entries:
        uri = str(item.get("uri") or "")
        if not uri.endswith(".md"):
            continue
        rows.append({
            "uri": uri,
            "category": str(item.get("category") or ""),
            "title": uri.rsplit("/", 1)[-1][:-3],
            "size": int(item.get("size") or 0),
            "mod_time": str(item.get("mod_time") or ""),
        })
    rows.sort(key=lambda row: row["mod_time"], reverse=True)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["category"]] = counts.get(row["category"], 0) + 1
    return {
        "team_id": team_id,
        "team_name": name,
        "memory_user": user,
        "total": len(rows),
        "categories": [{"name": key, "count": value}
                       for key, value in sorted(counts.items(), key=lambda kv: -kv[1])],
        "memories": rows[:500],
    }


def route_team_content(client: OVClient, query: dict[str, list[str]],
                       body: dict[str, Any] | None = None) -> dict[str, Any]:
    """读团队空间里某条记忆的正文。"""
    team_id = _require(_param(query, "team_id"), "team_id")
    uri = _require(_param(query, "uri"), "uri")
    user, _name = _team_memory_user(client, team_id)
    prefix = f"viking://user/{user}/"
    if not uri.startswith(prefix):
        raise OVError(400, f"只能读取 {prefix} 下的记忆")
    return {"uri": uri, "content": client.read_uri(client.user_key(user), uri)}


def route_team_members(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """POST 加成员；body.action=remove 移成员。"""
    payload = body or {}
    team_id = _require(str(payload.get("team_id") or ""), "team_id")
    user_id = _require(str(payload.get("user_id") or ""), "user_id")
    action = str(payload.get("action") or "add")
    if action == "remove":
        return client.team_service.remove_member(team_id, user_id)
    clear_boards_cache()   # ACL/团队变了，板块快照作废
    return client.team_service.add_member(team_id, user_id)


def route_team_join(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """客户端自助登记：body {personal_key, team_keys[]} → 个人身份 + 团队归属一起落库。"""
    payload = body or {}
    personal_key = str(payload.get("personal_key") or "").strip()
    if not personal_key:
        raise OVError(HTTP_BAD_REQUEST, "缺少 personal_key")
    raw = payload.get("team_keys")
    team_keys = [str(key) for key in (raw if isinstance(raw, list) else []) if str(key).strip()]
    result = client.team_service.register_join(personal_key, team_keys)
    audit(client.config.audit_log, {"action": "team_join", "personal_user": result["personal_user"],
                                    "teams": [item["name"] for item in result["teams"]],
                                    "missing": result["missing"]})
    clear_boards_cache()   # 成员变了，板块快照作废
    # 新成员不该等到下一个 30 分钟窗口才看到团队记忆：加入后立刻触发该团队一轮（含回填）
    service = getattr(client, "team_sync_service", None)
    triggered = []
    if service is not None and getattr(service, "enabled", True):
        for item in result["teams"]:
            if service.run_async(item["team_id"]).get("started"):
                triggered.append(item["team_id"])
    if triggered:
        result["sync_triggered"] = triggered
    return result


def route_team_leave(client: OVClient, query: dict[str, list[str]],
                      body: dict[str, Any] | None) -> dict[str, Any]:
    """客户端自助退团：body {personal_key, team_keys[]} → 移出团队并清理他的团队副本。"""
    payload = body or {}
    personal_key = str(payload.get("personal_key") or "").strip()
    if not personal_key:
        raise OVError(HTTP_BAD_REQUEST, "缺少 personal_key")
    raw = payload.get("team_keys")
    team_keys = [str(key) for key in (raw if isinstance(raw, list) else []) if str(key).strip()]
    result = client.team_service.leave(personal_key, team_keys)
    audit(client.config.audit_log, {"action": "team_leave", "personal_user": result["personal_user"],
                                    "teams": [item["name"] for item in result["teams"]],
                                    "removed_copies": sum(item["removed_copies"] for item in result["teams"]),
                                    "missing": result["missing"]})
    clear_boards_cache()
    return result


def route_identity_resolve(client: OVClient, query: dict[str, list[str]],
                            body: dict[str, Any] | None) -> dict[str, Any]:
    """把若干把网关 key 解析成名字/身份，供插件取名，永不回明文 key。

    body: {"keys": ["ovgw_...", ...]} → {"items": [{fingerprint, name, user_id}]}
    """
    payload = body or {}
    raw = payload.get("keys")
    keys = [str(item).strip() for item in (raw if isinstance(raw, list) else []) if str(item).strip()]
    if not keys:
        raise OVError(HTTP_BAD_REQUEST, "缺少 keys")
    if len(keys) > 20:
        raise OVError(HTTP_BAD_REQUEST, "一次最多解析 20 把 key")
    items = []
    for key in keys:
        fingerprint = client.key_fingerprint(key)
        try:
            identity = client.team_service.gateway_identity(key)
        except OVError:
            identity = None
        items.append({
            "fingerprint": fingerprint,
            "name": (identity or {}).get("name") or "",
            "user_id": (identity or {}).get("user_id") or "",
        })
    return {"items": items}


def route_team_sync(client: OVClient, query: dict[str, list[str]],
                    body: dict[str, Any] | None) -> dict[str, Any]:
    """GET 看回流状态；POST 触发/暂停/重置。

    body: {action: run|pause|resume|reset, team_id?}
    """
    service = client.team_sync_service
    if body is None:
        return service.summary()
    action = str(body.get("action") or "run").strip().lower()
    team_id = str(body.get("team_id") or "").strip()
    if action == "pause":
        service.enabled = False
        return {"enabled": False}
    if action == "resume":
        service.enabled = True
        return {"enabled": True}
    if action == "reset":
        count = service.store.reset_failed(team_id or None)
        audit(client.config.audit_log, {"action": "team_sync_reset", "team_id": team_id,
                                        "rows": count})
        return {"reset": count}
    if action != "run":
        raise OVError(HTTP_BAD_REQUEST, f"不认识的动作：{action}")
    started = service.run_async(team_id)
    audit(client.config.audit_log, {"action": "team_sync_run", "team_id": team_id,
                                    "started": started.get("started")})
    return started


def route_team_delete(client: OVClient, query: dict[str, list[str]], body: dict[str, Any] | None) -> dict[str, Any]:
    """删除团队：清目录 + 删组 + 清账本。"""
    payload = body or {}
    team_id = _require(str(payload.get("team_id") or ""), "team_id")
    team = client.team_service.store.get(team_id)   # TeamStore 才有 get；TeamService 只暴露业务方法
    memcopy = getattr(getattr(client, "team_sync_service", None), "memcopy", None)
    purged = memcopy.purge_team(team) if (memcopy is not None and team is not None) else None
    result = client.team_service.delete_team(team_id)
    if purged is not None:
        result.update(purged)
    audit(client.config.audit_log, {"action": "delete_team", **result.get("team", {})})
    clear_boards_cache()   # ACL/团队变了，板块快照作废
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
    clear_boards_cache()   # ACL/团队变了，板块快照作废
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
    clear_boards_cache()   # ACL/团队变了，板块快照作废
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


def _compose_get(fn):
    """把只关心 query 的处理函数适配成统一的三参数签名。"""
    return lambda client, query, body: fn(client, query)


def _compose_post(fn):
    """把只关心 body 的处理函数适配成统一的三参数签名。"""
    return lambda client, query, body: fn(client, body)


ROUTES: dict[tuple[str, str], Callable[[OVClient, dict[str, list[str]], dict[str, Any] | None], dict[str, Any]]] = {
    ("GET", "/api/health"): route_health,
    ("GET", "/api/users"): route_users,
    ("GET", "/api/groups"): route_groups,
    ("GET", "/api/memories"): route_memories,
    ("GET", "/api/tenant/list"): route_tenant_list,
    ("GET", "/api/tenant/detail"): route_tenant_detail,
    ("GET", "/api/tenant/content"): route_tenant_content,
    ("POST", "/api/tenant/collect"): route_tenant_collect,
    ("GET", "/api/tenant/batches"): route_tenant_batches,
    ("POST", "/api/tenant/rollback"): route_tenant_rollback,
    ("GET", "/api/tenant/schedule"): route_tenant_schedule,
    ("POST", "/api/tenant/schedule"): route_tenant_schedule,
    ("POST", "/api/tenant/schedule/run"): route_tenant_schedule_run,
    ("POST", "/api/tenant/reindex"): route_tenant_reindex,
    ("GET", "/api/tenant/whitelist"): route_tenant_whitelist,
    ("POST", "/api/tenant/whitelist"): route_tenant_whitelist,
    ("GET", "/api/tenant/projects"): route_tenant_projects,
    ("POST", "/api/tenant/distill"): route_tenant_distill,
    # 项目（v2 模型）：项目 = 一次有始有终的交付，客户/产品只是标签
    ("GET", "/api/projects"): route_projects,
    ("POST", "/api/projects"): route_projects,
    ("GET", "/api/projects/detail"): route_project_detail,
    ("GET", "/api/projects/stakeholders"): route_project_stakeholders,
    ("POST", "/api/projects/delete"): route_project_delete,
    ("GET", "/api/projects/inbox"): route_project_inbox,
    # 语义判定：用 Jev 判「哪些记忆属于这个项目」，可选直接归入
    ("POST", "/api/projects/judge"): route_project_judge,
    # 批量判定：一次检索预筛 → 每条记忆对全部项目卡片判一次（定时调度用这个）
    ("POST", "/api/projects/judge-all"): route_projects_judge_all,
    ("GET", "/api/projects/pending"): route_projects_pending,
    ("POST", "/api/projects/apply-pending"): route_projects_apply_pending,
    ("POST", "/api/projects/discard-pending"): route_projects_discard_pending,
    # 收件箱处理：归入项目 / 丢弃
    ("POST", "/api/projects/inbox/move"): route_inbox_move,
    ("POST", "/api/projects/inbox/discard"): route_inbox_discard,
    # 提炼项目关键里程碑（写回 _project.md，整段覆盖）
    ("POST", "/api/projects/milestones"): route_project_milestones,
    # 读一条项目记忆副本的正文（点记忆展开详情）
    ("GET", "/api/projects/memory"): route_project_memory,
    # 按客户名回填存量记忆的干系人（字面匹配，不调模型）
    ("POST", "/api/projects/stakeholder-backfill"): route_project_stakeholder_backfill,
    ("GET", "/api/jev/health"): route_jev_health,
    ("GET", "/api/content"): route_content,
    ("POST", "/api/publish"): route_publish,
    ("POST", "/api/share"): route_share,
    ("POST", "/api/conflict/check"): route_conflict_check,
    ("POST", "/api/conflict/record"): route_conflict_record,
    ("GET", "/api/conflict/records"): route_conflict_list,
    ("POST", "/api/share/revoke"): route_share_revoke,
    ("GET", "/api/shares"): route_shares,
    ("GET", "/api/shares/owners"): route_share_owners,
    ("GET", "/api/shares/duplicates"): route_share_duplicates,
    ("GET", "/api/shares/missing"): route_share_missing,
    ("POST", "/api/shares/missing/clean"): route_share_missing_clean,
    ("POST", "/api/shares/dedupe"): route_share_dedupe,
    ("GET", "/api/share/content"): route_share_content,
    ("GET", "/api/share/orphans"): route_share_orphans,
    ("POST", "/api/share/orphans"): route_share_orphans,
    ("GET", "/api/teams"): route_teams,
    ("POST", "/api/teams"): route_teams,
    ("GET", "/api/team"): route_team_detail,
    ("GET", "/api/team/memories"): route_team_memories,
    ("GET", "/api/team/content"): route_team_content,
    ("POST", "/api/team/members"): route_team_members,
    ("POST", "/api/team/join"): route_team_join,
    ("POST", "/api/team/leave"): route_team_leave,
    ("POST", "/api/identity/resolve"): route_identity_resolve,
    ("GET", "/api/team/sync"): route_team_sync,
    ("POST", "/api/team/sync"): route_team_sync,
    ("POST", "/api/team/delete"): route_team_delete,
    ("GET", "/api/acl/account"): route_acl_account,
    ("POST", "/api/acl/account"): route_acl_account,
    ("GET", "/api/acl"): route_acl_get,
    ("POST", "/api/acl"): route_acl_set,
    ("GET", "/api/acl/boards"): route_acl_boards,
    ("POST", "/api/acl/prepare"): route_acl_prepare,
    ("POST", "/api/links/scan"): route_link_scan,
    ("POST", "/api/links/repair"): route_link_repair,
    ("GET", "/api/preflight"): route_preflight,
    ("GET", "/api/arbitration"): route_arbitration_list,
    ("GET", "/api/arbitration/detail"): route_arbitration_detail,
    ("POST", "/api/arbitration/decide"): route_arbitration_decide,
    ("GET", "/api/arbitration/stats"): route_arbitration_stats,
    ("POST", "/api/jobs"): route_job_start,
    ("GET", "/api/jobs/get"): route_job_get,
    ("GET", "/api/jobs/active"): route_job_active,
    ("GET", "/api/jobs/recent"): route_job_recent,
    ("GET", "/api/divergence"): route_divergence,
    ("GET", "/api/divergence/known"): route_divergence_known,
    ("GET", "/api/distill/preview"): route_distill_preview,
    ("POST", "/api/distill"): route_distill,
    ("GET", "/api/distill/status"): route_distill_status,
    ("GET", "/api/distill/history"): route_distill_history,
    ("GET", "/api/distill/outputs"): route_distill_outputs,
    ("POST", "/api/distill/publish"): route_distill_publish,
    # 案例分享：只操作当前账号自己的案例
    ("GET", "/api/compose/cases"): _compose_get(route_compose_cases),
    ("GET", "/api/compose/published"): _compose_get(route_compose_published),
    ("GET", "/api/compose/bundle"): _compose_get(route_compose_bundle),
    ("GET", "/api/compose/case"): _compose_get(route_compose_case),
    ("POST", "/api/compose/preview"): _compose_post(route_compose_preview),
    ("POST", "/api/compose/start"): _compose_post(route_compose_start),
    ("POST", "/api/compose/publish"): _compose_post(route_compose_publish),
    ("POST", "/api/compose/revoke"): _compose_post(route_compose_revoke),
    ("POST", "/api/share/acl"): route_share_acl,
    ("GET", "/api/audit"): route_audit,
    # 记忆代理：控制台只下发「期望态」，客户端的文件由成员机器上的小工具去写。
    # 控制台不接触厂商钥匙（sk-…），只存身份钥匙的指纹与配置版本。
    ("GET", "/api/agent/profile"): route_agent_profile,
    ("POST", "/api/agent/identity"): route_agent_identity,
    ("POST", "/api/agent/teamkeys"): route_agent_teamkeys,
    ("POST", "/api/agent/ovkey"): route_agent_ovkey,
    ("POST", "/api/agent/token"): route_agent_token,
    ("POST", "/api/agent/models"): route_agent_models,
    ("POST", "/api/agent/enabled"): route_agent_enabled,
    ("POST", "/api/agent/bind"): route_agent_bind,
    ("GET", "/api/agent/bundle"): route_agent_bundle,
    ("POST", "/api/agent/report"): route_agent_report,
    # 案例分享：App 用下发令牌调用，user 由服务端从令牌反查（只能操作本人个人记忆）
    ("GET", "/api/agent/share/cases"): route_agent_share_cases,
    ("POST", "/api/agent/share/content"): route_agent_share_content,
    ("POST", "/api/agent/share/original"): route_agent_share_original,
    ("POST", "/api/agent/share/distill"): route_agent_share_distill,
    ("GET", "/api/agent/members"): route_agent_members,
    ("GET", "/api/agent/installer"): route_agent_installer,
    ("GET", "/api/agent/events"): route_agent_events,
}


