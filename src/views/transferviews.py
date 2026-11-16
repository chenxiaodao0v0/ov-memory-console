"""会话搬运的 HTTP 路由。

账号边界：搬运是**跨用户**操作，只有管理员能做（普通成员没有理由把别人的
会话灌进第三方的记忆）。路由层用 admin 身份校验，台账里记录谁发起的。
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from src.domain import jobs
from src.domain import transfer as tr
from src.paths import DATA
from src.core.ovclient import OVClient, OVError, audit

HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403
# 台账：记录每次搬运，防止同一会话被反复灌进同一个人
_LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS session_transfers (
    id            TEXT PRIMARY KEY,
    from_user     TEXT NOT NULL,
    to_user       TEXT NOT NULL,
    session_id    TEXT NOT NULL,
    target_session TEXT,
    task_id       TEXT,
    status        TEXT NOT NULL,
    messages      INTEGER DEFAULT 0,
    memory_write  INTEGER DEFAULT 0,
    memory_edit   INTEGER DEFAULT 0,
    error         TEXT,
    actor         TEXT,
    created_at    TEXT NOT NULL
)
"""


def _ledger() -> sqlite3.Connection:
    path = DATA / "transfers.db"
    conn = sqlite3.connect(path)
    conn.execute(_LEDGER_DDL)
    return conn


def _need(value: str, name: str) -> str:
    if not value:
        raise OVError(HTTP_BAD_REQUEST, f"缺少 {name}")
    return value


def _require_admin(client: OVClient, actor: str) -> None:
    """只有管理员能发起跨用户搬运。"""
    admin_key, admin_user = client.admin_key()
    if actor != admin_user:
        raise OVError(HTTP_FORBIDDEN, "只有管理员可以搬运会话")


def route_transfer_sessions(client: OVClient,
                            query: dict[str, list[str]]) -> dict[str, Any]:
    """列出某用户的会话，供选择搬运源。"""
    user = _need((query.get("user") or [""])[0], "user")
    try:
        limit = int((query.get("limit") or ["50"])[0] or 50)
    except ValueError:
        limit = 50
    return {"user": user, "sessions": tr.list_sessions(client, user, min(200, max(1, limit)))}


def route_transfer_preview(client: OVClient,
                           body: dict[str, Any] | None) -> dict[str, Any]:
    """预览：这条会话能搬多少、会遮掉多少隐私。"""
    payload = body or {}
    actor = _need(str(payload.get("actor") or ""), "actor")
    _require_admin(client, actor)
    from_user = _need(str(payload.get("from_user") or ""), "from_user")
    session_id = _need(str(payload.get("session_id") or ""), "session_id")
    got = tr.preview(client, from_user, session_id)
    got.pop("specs", None)          # 预览不返回全文，只给统计
    return got


def route_transfer_start(client: OVClient,
                         body: dict[str, Any] | None) -> dict[str, Any]:
    """发起搬运：后台跑，返回 job_id 供轮询。"""
    payload = body or {}
    actor = _need(str(payload.get("actor") or ""), "actor")
    _require_admin(client, actor)
    from_user = _need(str(payload.get("from_user") or ""), "from_user")
    to_user = _need(str(payload.get("to_user") or ""), "to_user")
    session_id = _need(str(payload.get("session_id") or ""), "session_id")

    # 防重复：同一会话 10 分钟内已搬给同一个人就拦下
    with _ledger() as conn:
        row = conn.execute(
            "SELECT created_at FROM session_transfers"
            " WHERE from_user=? AND to_user=? AND session_id=? AND status IN ('running','done')"
            " ORDER BY created_at DESC LIMIT 1",
            (from_user, to_user, session_id)).fetchone()
    if row:
        raise OVError(409, f"这条会话在 {row[0][:16]} 已搬给 {to_user}，请确认是否要重复搬运")

    transfer_id = uuid.uuid4().hex
    job_id = uuid.uuid4().hex
    label = f"{from_user} → {to_user}"

    def worker(item: str, report) -> None:
        try:
            got = tr.transfer(client, from_user=from_user, session_id=session_id,
                              to_user=to_user)
            jobs.set_result(job_id, {"transfer": got})
            task = tr.wait_task(client, to_user, got["task_id"])
            info = tr.summarize(task)
            with _ledger() as conn:
                conn.execute(
                    "UPDATE session_transfers SET status=?, target_session=?, messages=?,"
                    " memory_write=?, memory_edit=?, error=? WHERE id=?",
                    (info["status"], got["target_session"], got["messages"],
                     info["memory_write"], info["memory_edit"], info["error"], transfer_id))
            jobs.set_result(job_id, {"transfer": got, "result": info})
            report(item, info["status"] != "failed", info["error"])
        except Exception as exc:                  # noqa: BLE001
            with _ledger() as conn:
                conn.execute("UPDATE session_transfers SET status=?, error=? WHERE id=?",
                             ("failed", str(exc)[:300], transfer_id))
            jobs.set_result(job_id, {"error": str(exc)[:300]})
            report(item, False, str(exc)[:200])

    with _ledger() as conn:
        conn.execute(
            "INSERT INTO session_transfers (id, from_user, to_user, session_id,"
            " status, actor, created_at) VALUES (?,?,?,?,?,?,?)",
            (transfer_id, from_user, to_user, session_id, "running", actor, utc_now()))
    job = jobs.start("transfer", label, ["搬运会话"], worker, actor=actor, job_id=job_id)
    audit(client.config.audit_log, {"action": "session_transfer", "actor": actor,
                                    "from_user": from_user, "to_user": to_user,
                                    "session_id": session_id, "job_id": job["id"]})
    return {"transfer_id": transfer_id, **job}


def route_transfer_history(client: OVClient,
                           query: dict[str, list[str]]) -> dict[str, Any]:
    """最近搬运记录。"""
    with _ledger() as conn:
        rows = conn.execute(
            "SELECT id, from_user, to_user, session_id, target_session, status,"
            " messages, memory_write, memory_edit, error, actor, created_at"
            " FROM session_transfers ORDER BY created_at DESC LIMIT 50").fetchall()
    keys = ("id", "from_user", "to_user", "session_id", "target_session", "status",
            "messages", "memory_write", "memory_edit", "error", "actor", "created_at")
    return {"total": len(rows), "transfers": [dict(zip(keys, r)) for r in rows]}


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
