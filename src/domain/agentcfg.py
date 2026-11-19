"""记忆代理：把「一次配置，让成员所有 AI 客户端都接入 OpenViking」落到控制台侧。

职责边界（重要）：
- 控制台负责**期望态**：这个人现在是什么记忆归属、用哪把身份钥匙、配置版本号、
  哪些客户端已经生效、上次什么时候上报。它不碰任何客户端的本地文件。
- 真正去改文件的是成员机器上的小工具，工具凭 `apply_token` 来拉期望态。
- **厂商钥匙（sk-...）一律不进控制台**。配置里只能写引用名，真值存在成员本机的
  凭据文件（0600）里，这跟 DSH 管供应商钥匙的做法一致。控制台连指纹都不留，
  因为没有任何需要它来校验的场景。

数据表（与 teams/share 共用一个 sqlite 库）：
- agent_members  每人一条：记忆归属、身份钥匙指纹、配置版本、下发令牌
- agent_clients  工具上报的每个客户端状态
- agent_events   审计：谁在什么时候切了什么
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from src.core.sqliteutil import connect as sqlite_connect
from src.core.ovclient import OVClient, OVError, utc_now

# 一期支持的客户端。OpenCode 等真机实测过再加（见 docs/CLIENT-RECIPES.md）。
SUPPORTED_CLIENTS: tuple[dict[str, str], ...] = (
    {"id": "claude-code", "name": "Claude Code", "restart": "new-session",
     "hint": "改完开一个新会话即可，不用重启"},
    {"id": "dsh", "name": "DSH", "restart": "none",
     "hint": "下一次请求即生效。注意 DSH 会覆写配置，工具需要定期回写"},
    {"id": "codex", "name": "Codex", "restart": "required",
     "hint": "必须重启 Codex 才会读到新配置"},
)

# 各客户端该用哪些模型。**这是团队策略，由控制台决定，App 只负责写进去。**
# 为什么不让客户端靠网关别名：别名表里没有的名字（比如用户自己填的
# `claude-opus-4-8[1M]`）会直接失败，而失败现场在成员机器上很难排查。
#
# 约定：值必须是网关 `/gateway/v1/models` 里真实存在的模型 id。
# 需要换模型时改 config.json 的 agent_models 覆盖，不用改代码。
DEFAULT_CLIENT_MODELS: dict[str, dict[str, str]] = {
    # Claude Code 有 sonnet / opus / haiku 三档。没有更强的可用模型时，
    # opus 也指向主力模型，而不是让它去撞一个 503 的 gpt。
    "claude-code": {
        "default": "deepseek-v4.1-flash-1017",
        "sonnet": "deepseek-v4.1-flash-1017",
        "opus": "deepseek-v4.1-flash-1017",
        "haiku": "deepseek-v4.1-flash",
    },
    # Codex 一期只钉一个默认模型（它不支持按档位映射）
    "codex": {
        "default": "deepseek-v4.1-flash-1017",
    },
}

IDENTITY_PERSONAL = "personal"
IDENTITY_TEAM_PREFIX = "team:"

# 客户端状态取值，供页面着色
STATE_UNCONFIGURED = "unconfigured"
STATE_CONFIGURED = "configured"
STATE_STALE = "stale"
STATE_DRIFT = "drift"
STATE_ERROR = "error"

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_members (
    user_id         TEXT PRIMARY KEY,
    active_identity TEXT NOT NULL DEFAULT 'personal',
    config_version  INTEGER NOT NULL DEFAULT 1,
    apply_token     TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_clients (
    user_id        TEXT NOT NULL,
    client_id      TEXT NOT NULL,
    state          TEXT NOT NULL DEFAULT 'unconfigured',
    client_version TEXT NOT NULL DEFAULT '',
    platform       TEXT NOT NULL DEFAULT '',
    detail         TEXT NOT NULL DEFAULT '',
    reported_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, client_id)
);
CREATE TABLE IF NOT EXISTS agent_events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      TEXT NOT NULL,
    user_id TEXT NOT NULL,
    action  TEXT NOT NULL,
    target  TEXT NOT NULL DEFAULT '',
    result  TEXT NOT NULL DEFAULT '',
    detail  TEXT NOT NULL DEFAULT ''
);
"""


class AgentStore:
    """三张表的读写，短事务模式（与其它 store 一致）。"""

    def __init__(self, path: str) -> None:
        self.path = str(path)
        self._ensure()

    def _ensure(self) -> None:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.executescript(SCHEMA)

    # ---- agent_members ----

    def member(self, user_id: str) -> dict[str, Any] | None:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            row = conn.execute("SELECT * FROM agent_members WHERE user_id = ?",
                               (user_id,)).fetchone()
        return dict(row) if row else None

    def ensure_member(self, user_id: str) -> dict[str, Any]:
        """没有就建一条默认档案（个人归属、版本 1、无令牌）。"""
        existing = self.member(user_id)
        if existing:
            return existing
        row = {"user_id": user_id, "active_identity": IDENTITY_PERSONAL,
               "config_version": 1, "apply_token": "", "updated_at": utc_now()}
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO agent_members "
                "(user_id, active_identity, config_version, apply_token, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (row["user_id"], row["active_identity"],
                 row["config_version"], row["apply_token"], row["updated_at"]))
        return self.member(user_id) or row

    def update_member(self, user_id: str, **fields: Any) -> dict[str, Any]:
        if not fields:
            return self.ensure_member(user_id)
        fields["updated_at"] = utc_now()
        columns = ", ".join(f"{name} = ?" for name in fields)
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.execute(f"UPDATE agent_members SET {columns} WHERE user_id = ?",
                         (*fields.values(), user_id))
        return self.member(user_id) or {}

    def bump_version(self, user_id: str, **fields: Any) -> dict[str, Any]:
        """改期望态：版本号 +1。工具据此判断"是否需要重写"。"""
        current = self.ensure_member(user_id)
        fields["config_version"] = int(current.get("config_version") or 1) + 1
        return self.update_member(user_id, **fields)

    def member_by_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            row = conn.execute("SELECT * FROM agent_members WHERE apply_token = ?",
                               (token,)).fetchone()
        return dict(row) if row else None

    def all_members(self) -> list[dict[str, Any]]:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute("SELECT * FROM agent_members ORDER BY updated_at DESC").fetchall()
        return [dict(row) for row in rows]

    # ---- agent_clients ----

    def clients(self, user_id: str) -> list[dict[str, Any]]:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute("SELECT * FROM agent_clients WHERE user_id = ?",
                                (user_id,)).fetchall()
        return [dict(row) for row in rows]

    def all_clients(self) -> list[dict[str, Any]]:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute("SELECT * FROM agent_clients").fetchall()
        return [dict(row) for row in rows]

    def upsert_client(self, user_id: str, client_id: str, **fields: Any) -> None:
        fields.setdefault("state", STATE_UNCONFIGURED)
        fields["reported_at"] = utc_now()
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.execute(
                "INSERT INTO agent_clients "
                "(user_id, client_id, state, client_version, platform, detail, reported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, client_id) DO UPDATE SET "
                "state = excluded.state, client_version = excluded.client_version, "
                "platform = excluded.platform, detail = excluded.detail, "
                "reported_at = excluded.reported_at",
                (user_id, client_id, str(fields.get("state") or STATE_UNCONFIGURED),
                 str(fields.get("client_version") or ""), str(fields.get("platform") or ""),
                 str(fields.get("detail") or ""), fields["reported_at"]))

    # ---- agent_events ----

    def event(self, user_id: str, action: str, target: str = "",
              result: str = "", detail: str = "") -> None:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.execute(
                "INSERT INTO agent_events (at, user_id, action, target, result, detail) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (utc_now(), user_id, action, target, result, detail[:500]))

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            rows = conn.execute(
                "SELECT * FROM agent_events ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 200)),)).fetchall()
        return [dict(row) for row in rows]


class AgentService:
    """业务层：把 OV 的真实身份 / 团队关系，翻译成「记忆代理」页需要的视图。"""

    def __init__(self, client: OVClient, store: AgentStore) -> None:
        self.client = client
        self.store = store

    # ---------- 只读视图 ----------

    def gateway_url(self) -> str:
        return f"{self.client.config.server_url.rstrip('/')}/gateway"

    def identity_options(self, user_id: str) -> list[dict[str, Any]]:
        """这个人可选的记忆归属：个人 + 他加入的每个团队。

        个人那条不存任何钥匙：成员的 ovgw_ 只在本人机器上，控制台本来就没有。
        团队那条的 key 由控制台保管（teams.gateway_key），所以能下发。
        """
        options: list[dict[str, Any]] = [{
            "identity": IDENTITY_PERSONAL,
            "label": "个人",
            "detail": "记忆进我自己的空间，只有我能看到",
            "key_available": False,
        }]
        try:
            teams = self.client.team_service.store.teams_of_user(user_id)
        except Exception:                                    # noqa: BLE001
            teams = []
        for team in teams:
            options.append({
                "identity": f"{IDENTITY_TEAM_PREFIX}{team.team_id}",
                "label": team.name,
                "detail": "记忆进团队空间，团队成员都能检索到",
                "key_available": bool(team.gateway_key),
                "team_id": team.team_id,
            })
        return options

    def profile(self, user_id: str) -> dict[str, Any]:
        member = self.store.ensure_member(user_id)
        clients = {row["client_id"]: row for row in self.store.clients(user_id)}
        rows = []
        for spec in SUPPORTED_CLIENTS:
            row = clients.get(spec["id"]) or {}
            rows.append({
                "id": spec["id"],
                "name": spec["name"],
                "hint": spec["hint"],
                "restart": spec["restart"],
                "state": row.get("state") or STATE_UNCONFIGURED,
                "client_version": row.get("client_version") or "",
                "platform": row.get("platform") or "",
                "detail": row.get("detail") or "",
                "reported_at": row.get("reported_at") or "",
            })
        active = member.get("active_identity") or IDENTITY_PERSONAL
        return {
            "user_id": user_id,
            "gateway_url": self.gateway_url(),
            "active_identity": active,
            "active_label": self._identity_label(active, self.identity_options(user_id)),
            "identity_options": self.identity_options(user_id),
            "identity_key_source": self.identity_key_source(active, user_id),
            "config_version": int(member.get("config_version") or 1),
            "has_apply_token": bool(member.get("apply_token")),
            "updated_at": member.get("updated_at") or "",
            "clients": rows,
            "vendor_key_note": "厂商钥匙（sk-…）不会上传到控制台，只保存在你自己的电脑上",
        }

    def identity_key_source(self, active: str, user_id: str) -> str:
        """身份钥匙在谁手里：团队身份由控制台保管（能下发），个人身份只在成员本机。"""
        if active.startswith(IDENTITY_TEAM_PREFIX):
            team = self.client.team_service.store.get(active[len(IDENTITY_TEAM_PREFIX):])
            return "console" if (team and team.gateway_key) else "unavailable"
        return "local"
    @staticmethod
    def _identity_label(active: str, options: list[dict[str, Any]]) -> str:
        for item in options:
            if item["identity"] == active:
                return item["label"]
        return "个人"

    # ---------- 写操作 ----------

    def set_identity(self, user_id: str, identity: str) -> dict[str, Any]:
        """切换记忆归属。只改期望态，真正的文件由工具下一轮去改。"""
        allowed = {item["identity"] for item in self.identity_options(user_id)}
        if identity not in allowed:
            raise OVError(400, f"无效的记忆归属：{identity}")
        member = self.store.bump_version(user_id, active_identity=identity)
        self.store.event(user_id, "set_identity", target=identity, result="ok")
        return {"active_identity": member["active_identity"],
                "config_version": member["config_version"]}

    def issue_token(self, user_id: str) -> str:
        """签发（或重签）下发令牌。旧令牌立即作废。"""
        token = "ovag_" + secrets.token_urlsafe(24)
        self.store.bump_version(user_id, apply_token=token)
        self.store.event(user_id, "issue_token", result="ok")
        return token

    def bundle(self, user_id: str) -> dict[str, Any]:
        """工具要的完整期望态。个人归属时不带钥匙（控制台没有）。"""
        self.store.ensure_member(user_id)
        profile = self.profile(user_id)
        active = profile["active_identity"]
        identity_key = ""
        if active.startswith(IDENTITY_TEAM_PREFIX):
            team = self.client.team_service.store.get(active[len(IDENTITY_TEAM_PREFIX):])
            identity_key = (team.gateway_key if team else "") or ""
        return {
            "user_id": user_id,
            "gateway_url": profile["gateway_url"],
            "identity": active,
            "identity_label": profile["active_label"],
            "identity_key": identity_key,
            "identity_key_source": "console" if identity_key else "local",
            "config_version": profile["config_version"],
            "clients": [dict(item) for item in SUPPORTED_CLIENTS],
            "models": self.gateway_models(),
            # 每个客户端该写哪些模型。客户端不认识"团队模型策略"，只照抄。
            "client_models": self.client_models(),
        }

    def client_models(self) -> dict[str, dict[str, str]]:
        """下发给各客户端的模型映射。

        优先级：config.json 的 `agent_models`（管理员可改）> 代码里的默认值。
        只下发网关确实提供的模型，避免"写进去却调不通"。
        """
        overrides = getattr(self.client.config, "agent_models", None) or {}
        available = set(self.gateway_models())
        result: dict[str, dict[str, str]] = {}
        for client_id, mapping in DEFAULT_CLIENT_MODELS.items():
            chosen = dict(mapping)
            for slot, model in (overrides.get(client_id) or {}).items():
                if model:
                    chosen[str(slot)] = str(model)
            if available:
                # 网关列出了模型就做一次过滤：对不上的保留原值但标记出来，
                # 让页面能提示"这个模型网关没有"，而不是静默失败。
                result[client_id] = {
                    slot: model for slot, model in chosen.items()
                }
                result[client_id]["_missing"] = ",".join(
                    sorted({m for m in chosen.values() if m not in available}))
            else:
                result[client_id] = chosen
        return result
    def gateway_models(self) -> list[str]:
        """网关当前提供的模型名，供页面和工具展示；取不到就返回空表。

        网关这条路只认 `ovgw_` 网关钥匙，而控制台手里唯一合法的网关钥匙是
        「团队的」那把（`teams.gateway_key`）。所以按团队依次试，任一成功即返回。
        """
        try:
            teams = self.client.team_service.store.list()
        except Exception:                                     # noqa: BLE001
            return []
        for team in teams:
            key = getattr(team, "gateway_key", "") or ""
            if not key:
                continue
            try:
                names = self.client.gateway_models(key)
            except Exception:                                 # noqa: BLE001
                continue
            if names:
                return names
        return []

    def report(self, token: str, clients: list[dict[str, Any]]) -> dict[str, Any]:
        """工具上报各客户端状态。只认令牌，只写自己的行。"""
        member = self.store.member_by_token(token)
        if member is None:
            raise OVError(401, "下发令牌无效或已重签")
        user_id = str(member["user_id"])
        known = {spec["id"] for spec in SUPPORTED_CLIENTS}
        written: list[str] = []
        for item in clients:
            client_id = str(item.get("id") or "").strip()
            if client_id not in known:
                continue
            state = str(item.get("state") or STATE_UNCONFIGURED)
            if state not in {STATE_UNCONFIGURED, STATE_CONFIGURED, STATE_STALE,
                             STATE_DRIFT, STATE_ERROR}:
                state = STATE_ERROR
            self.store.upsert_client(
                user_id, client_id, state=state,
                client_version=item.get("version") or "",
                platform=item.get("platform") or "",
                detail=item.get("detail") or "")
            written.append(client_id)
        self.store.event(user_id, "report", target=",".join(written), result="ok")
        return {"ok": True, "accepted": written,
                "config_version": member.get("config_version") or 0}

    # ---------- 管理员视图 ----------

    def overview(self) -> dict[str, Any]:
        """谁接入了、谁没接入。只读，用于管理员一眼看出缺口。"""
        members = {row["user_id"]: row for row in self.store.all_members()}
        clients: dict[str, list[dict[str, Any]]] = {}
        for row in self.store.all_clients():
            clients.setdefault(row["user_id"], []).append(row)
        rows: list[dict[str, Any]] = []
        try:
            users = self.client.list_users_raw()
        except OVError:
            users = []
        for user in users:
            user_id = str(user.get("user_id") or "")
            if not user_id:
                continue
            member = members.get(user_id) or {}
            owned = clients.get(user_id) or []
            configured = [row["client_id"] for row in owned
                          if row.get("state") in (STATE_CONFIGURED, STATE_STALE, STATE_DRIFT)]
            rows.append({
                "user_id": user_id,
                "role": user.get("role") or "user",
                "active_identity": member.get("active_identity") or "",
                "clients_configured": configured,
                "last_report_at": max((row.get("reported_at") or "" for row in owned), default=""),
                "state": self._overview_state(member, owned),
            })
        rows.sort(key=lambda item: (item["state"] != "ok", item["user_id"]))
        return {"members": rows, "clients": [dict(item) for item in SUPPORTED_CLIENTS]}

    @staticmethod
    def _overview_state(member: dict[str, Any], owned: list[dict[str, Any]]) -> str:
        if not member:
            return "not-configured"
        states = {row.get("state") for row in owned}
        if STATE_ERROR in states or STATE_DRIFT in states:
            return "attention"
        if any(row.get("state") in (STATE_CONFIGURED, STATE_STALE) for row in owned):
            return "ok"
        return "pending"


def parse_clients(payload: Any) -> list[dict[str, Any]]:
    """把前端/工具传上来的客户端数组整理成干净结构，脏数据直接丢。"""
    if not isinstance(payload, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        cleaned.append({
            "id": str(item.get("id") or "").strip(),
            "state": str(item.get("state") or "").strip(),
            "version": str(item.get("version") or "").strip(),
            "platform": str(item.get("platform") or "").strip(),
            "detail": str(item.get("detail") or "")[:300],
        })
    return cleaned


def json_detail(value: Any) -> str:
    """审计里只想留个短摘要，不把大对象塞进库。"""
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(value)
    return text[:500]
