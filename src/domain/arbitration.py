"""记忆冲突裁决：管理员处理「用户提交裁决」的冲突。

背景：普通成员遇到与他人内容的冲突时，若自己没有写权限就无法自行解决，
只能选「提交管理员裁决」。原来这条路径只落一条 JSON，没有任何界面——
用户不知道后续如何，管理员也不知道有这么一件事。

这里把裁决做成闭环：
    待裁决列表 → 看双方内容 → 批准（代用户分享）或驳回（说明原因）
决策写回原记录文件，保留时间、裁决人、结论，便于追溯。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.domain.conflicts import CONFLICT_DIR, target_kind, target_uri
from src.core.ovclient import OVClient, OVError, audit

# 需要裁决的记录：提交裁决时 relation 写的就是 needs_review
PENDING_RELATION = "needs_review"
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"


def _folder(client: OVClient) -> Path:
    return Path(client.config.audit_log).parent / CONFLICT_DIR


def _param(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name) or []
    return values[0].strip() if values else ""


def _record_id(client: OVClient, name: str) -> str:
    """前端用文件名（不带 .json）作为记录标识，避免暴露绝对路径。"""
    return name


def _read_all(client: OVClient, limit: int = 200) -> list[dict[str, Any]]:
    """读全部记录并补上文件名与状态。"""
    folder = _folder(client)
    if not folder.exists():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.json"), reverse=True)[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        data["id"] = path.stem
        data["status"] = str(data.get("status") or STATUS_PENDING)
        # 对手方的类型分布，列表页据此显示「重复 N / 矛盾 M」
        kinds = [target_kind(t) for t in (data.get("targets") or [])]
        data["duplicate_count"] = sum(1 for k in kinds if k in (None, "duplicate"))
        data["divergence_count"] = sum(1 for k in kinds if k == "divergence")
        items.append(data)
    return items


def route_arbitration_list(client: OVClient, query: dict[str, list[str]],
                           body: dict[str, Any] | None) -> dict[str, Any]:
    """列出裁决记录。`status=pending|approved|rejected|all`，默认 pending。"""
    status = _param(query, "status") or "pending"
    items = _read_all(client)
    # 只有「提交裁决」产生的记录需要管理员处理；标注并存的只作为留痕
    if status == "pending":
        items = [x for x in items
                 if x.get("relation") == PENDING_RELATION
                 and x.get("status") == STATUS_PENDING]
    elif status != "all":
        items = [x for x in items if x.get("status") == status]

    pending_total = sum(
        1 for x in _read_all(client)
        if x.get("relation") == PENDING_RELATION and x.get("status") == STATUS_PENDING)
    return {"items": items, "count": len(items), "pending": pending_total}


def _resolve(client: OVClient, record_id: str) -> tuple[Path, dict[str, Any]]:
    folder = _folder(client)
    path = folder / f"{record_id}.json"
    if not path.exists():
        raise OVError(404, f"裁决记录不存在: {record_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OVError(500, f"裁决记录损坏: {exc}") from exc
    data["id"] = path.stem
    data["status"] = str(data.get("status") or STATUS_PENDING)
    return path, data


def route_arbitration_detail(client: OVClient, query: dict[str, list[str]],
                             body: dict[str, Any] | None) -> dict[str, Any]:
    """取一条裁决记录的双方内容，供管理员对比。"""
    record_id = _param(query, "id")
    if not record_id:
        raise OVError(400, "缺少参数 id")
    _path, data = _resolve(client, record_id)
    user = str(data.get("user") or "")
    uri = str(data.get("uri") or "")
    key = client.user_key(user) if user else None

    def read(one: str, kind: str | None = None) -> dict[str, Any]:
        try:
            text = client.read_uri(key, one) if key else None
        except OVError as exc:
            return {"uri": one, "name": one.split("/")[-1], "kind": kind,
                    "error": exc.message}
        return {"uri": one, "name": one.split("/")[-1], "kind": kind,
                "content": text or ""}

    return {
        "record": data,
        "source": read(uri) if uri else None,
        "targets": [read(target_uri(t), target_kind(t))
                    for t in (data.get("targets") or [])],
    }


def route_arbitration_decide(client: OVClient, query: dict[str, list[str]],
                             body: dict[str, Any] | None) -> dict[str, Any]:
    """批准或驳回一条裁决。

    body: { id, action: approve|reject, note?, actor? }
    批准时由管理员代该用户执行分享（用户自己没权限，管理员有）。
    """
    payload = body or {}
    record_id = str(payload.get("id") or "").strip()
    action = str(payload.get("action") or "").strip()
    note = str(payload.get("note") or "").strip()
    actor = str(payload.get("actor") or "admin")
    if not record_id:
        raise OVError(400, "缺少参数 id")
    if action not in ("approve", "reject"):
        raise OVError(400, "action 只能是 approve 或 reject")

    path, data = _resolve(client, record_id)
    if data.get("status") != STATUS_PENDING:
        raise OVError(409, f"该记录已处理（{data.get('status')}），不能重复裁决")

    user = str(data.get("user") or "")
    uri = str(data.get("uri") or "")
    if not user or not uri:
        raise OVError(400, "记录缺少 user 或 uri，无法处理")

    result: dict[str, Any] = {}
    if action == "approve":
        # 管理员代用户分享。用户自己的 key 才有读权限，所以按本人身份执行
        try:
            share = client.share_service.share(user, [uri], "follow", False, None)
        except OVError as exc:
            raise OVError(500, f"代分享失败：{exc.message}") from exc
        result = {"share": share}

    data["status"] = STATUS_APPROVED if action == "approve" else STATUS_REJECTED
    data["decided_at"] = datetime.now().isoformat(timespec="seconds")
    data["decided_by"] = actor
    data["decision_note"] = note
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    audit(client.config.audit_log, {
        "action": "arbitration_decide", "id": record_id, "user": user,
        "uri": uri, "decision": action, "actor": actor, "note": note,
    })
    return {"ok": True, "id": record_id, "status": data["status"], **result}


def route_arbitration_stats(client: OVClient, query: dict[str, list[str]],
                            body: dict[str, Any] | None) -> dict[str, Any]:
    """导航栏红点用：待裁决数量。"""
    pending = sum(
        1 for x in _read_all(client)
        if x.get("relation") == PENDING_RELATION and x.get("status") == STATUS_PENDING)
    return {"pending": pending}
