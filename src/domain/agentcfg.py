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
    # WorkBuddy 走 MCP（写 mcp.json），不写模型配置：它的自定义模型不支持
    # 自定义请求头，而网关 passthrough 必须带上游钥匙，所以只能用 MCP 接记忆。
    {"id": "workbuddy", "name": "WorkBuddy", "restart": "required",
     "hint": "改完需要重开 WorkBuddy；首次还要在它的 MCP 设置里点一下信任"},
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
    # DSH 的模型是"列表"（选择器里能选哪些），默认留空表示"不动用户现有的列表"。
    # 空字典很重要：写了 models 就会整块替换，可能把同事自己挑的 68 个模型冲掉。
    "dsh": {},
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
    -- 这个人给各客户端挑的模型（JSON）。空串=用默认值。
    -- 例：{"claude-code": {"default": "x", "sonnet": "y"}, "dsh": {"models": ["a","b"]}}
    client_models   TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_clients (
    user_id        TEXT NOT NULL,
    client_id      TEXT NOT NULL,
    -- 接管开关：1=正在代理（配置已写入），0=未接管
    enabled        INTEGER NOT NULL DEFAULT 0,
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
            # 老库升级：CREATE TABLE IF NOT EXISTS 不会给已有表加列，这里补
            columns = {row[1] for row in conn.execute("PRAGMA table_info(agent_members)")}
            if "client_models" not in columns:
                conn.execute("ALTER TABLE agent_members ADD COLUMN client_models TEXT NOT NULL DEFAULT ''")
            client_columns = {row[1] for row in conn.execute("PRAGMA table_info(agent_clients)")}
            if "enabled" not in client_columns:
                conn.execute("ALTER TABLE agent_clients ADD COLUMN enabled INTEGER NOT NULL DEFAULT 0")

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

    def read_client_models(self, user_id: str) -> dict[str, Any]:
        """这个人给各客户端挑过的模型；没挑过返回空字典。"""
        row = self.member(user_id) or {}
        raw = str(row.get("client_models") or "").strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def write_client_models(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.ensure_member(user_id)
        return self.update_member(user_id, client_models=json.dumps(payload, ensure_ascii=False))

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

    def set_client_enabled(self, user_id: str, client_id: str, enabled: bool) -> None:
        """记下某个客户端是否正在被接管（开关状态）。"""
        self.ensure_member(user_id)
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            conn.execute(
                "INSERT INTO agent_clients (user_id, client_id, enabled, state, reported_at) "
                "VALUES (?, ?, ?, 'unconfigured', ?) "
                "ON CONFLICT(user_id, client_id) DO UPDATE SET enabled = excluded.enabled",
                (user_id, client_id, 1 if enabled else 0, utc_now()))

    def client_enabled(self, user_id: str, client_id: str) -> bool:
        row = next((item for item in self.clients(user_id) if item["client_id"] == client_id), None)
        return bool(row and row.get("enabled"))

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

    def team_keys(self, user_id: str) -> list[dict[str, Any]]:
        """这个人所在团队的网关钥匙（控制台代管，可下发给 App 本地管理）。

        只给"他确实是成员"的团队，且只在团队真的配了钥匙时给值——
        App 拿到后存在本机凭据里，切换归属时自己换用哪一把。
        """
        rows: list[dict[str, Any]] = []
        for item in self.identity_options(user_id):
            team_id = item.get("team_id")
            if not team_id:
                continue
            team = self.client.team_service.store.get(team_id)
            key = str(getattr(team, "gateway_key", "") or "") if team else ""
            rows.append({
                "team_id": team_id,
                "identity": item["identity"],
                "label": item["label"],
                "key": key,
                "key_available": bool(key),
            })
        return rows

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
                "enabled": bool(row.get("enabled")),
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

    def bind(self, gateway_key: str) -> dict[str, Any]:
        """用网关钥匙认人：这把钥匙是谁的，就返回谁的身份与团队。

        钥匙本身不落库——认完人就丢掉，控制台只留它对应的 user_id。
        这是 App 首次启动唯一的入口，不依赖控制台登录态。
        """
        key = str(gateway_key or "").strip()
        if not key.startswith("ovgw_"):
            raise OVError(400, "这不像一把网关钥匙（应以 ovgw_ 开头）")
        user_id = self.user_of_gateway_key(key)
        if not user_id:
            raise OVError(401, "这把钥匙没有对应的成员")
        try:
            self.client.gateway_models(key)          # 真能用才算数
        except Exception as exc:                     # noqa: BLE001
            raise OVError(401, "这把钥匙连不上网关，请确认它没有失效") from exc

        member = self.store.ensure_member(user_id)
        token = str(member.get("apply_token") or "") or self.issue_token(user_id)
        profile = self.profile(user_id)
        self.store.event(user_id, "bind", result="ok")
        return {
            "user_id": user_id,
            "apply_token": token,
            "gateway_url": profile["gateway_url"],
            "active_identity": profile["active_identity"],
            "active_label": profile["active_label"],
            "identity_options": profile["identity_options"],
            "config_version": profile["config_version"],
            "teams": [item for item in profile["identity_options"] if item.get("team_id")],
        }

    def ov_user_key(self, user_id: str) -> dict[str, Any]:
        """这个人的 OpenViking 用户钥匙（给 WorkBuddy 的 MCP 用）。

        注意 MCP 端点和网关端点是两套凭证：
          - 网关 /gateway/v1/*  认 `ovgw_` 网关钥匙
          - MCP   /mcp          认 OpenViking 用户钥匙（形如 ZGVtbw.YWxpY2U...，点分 base64）

        关键：**要按当前记忆归属返回**。
        切到团队时，MCP 记忆必须落进团队空间，所以要给团队的记忆用户（TeamRD）的钥匙；
        给本人的那把会让记忆继续写进个人空间——实测过，这是真会发生的错。

        令牌只对应一个人，所以只会给出他自己的（或他所在团队的）钥匙。
        """
        member = self.store.ensure_member(user_id)
        active = str(member.get("active_identity") or IDENTITY_PERSONAL)
        target = user_id                      # 默认个人：用自己的
        label = "个人"
        if active.startswith(IDENTITY_TEAM_PREFIX):
            team_id = active[len(IDENTITY_TEAM_PREFIX):]
            team = self.client.team_service.store.get(team_id)
            memory_user = str(getattr(team, "memory_user", "") or "")
            if memory_user:
                target = memory_user
                label = team.name if team else memory_user
        try:
            key = self.client.user_key(target)
        except Exception as exc:                              # noqa: BLE001
            raise OVError(404, f"拿不到 {target} 的 OpenViking 用户钥匙：{exc}") from exc
        if not key:
            raise OVError(404, f"{target} 没有可用的 OpenViking 用户钥匙")
        return {
            "user_id": user_id,
            "memory_user": target,
            "identity": active,
            "identity_label": label,
            "key": key,
            "key_masked": key[:10] + "…" + key[-4:],
        }

    def user_of_gateway_key(self, key: str) -> str:
        """网关钥匙 → user_id：用管理员钥匙查网关 key 目录，按前缀匹配。

        网关侧存的前缀是 12 位（如 ovgw_z1sO7kU），用 startswith 匹配，
        这样以后前缀长度变了也不会失配。
        """
        text = str(key or "").strip()
        if len(text) < 12:
            return ""
        admin_key, _ = self.client.admin_key()
        for entry in self.client.gateway_keys(admin_key):
            prefix = str(entry.get("prefix") or "")
            if prefix and text.startswith(prefix):
                return str(entry.get("user_id") or "")
        return ""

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
            # App 用它显示"所属团队"和可切换的记忆归属
            "identity_options": profile["identity_options"],
            "identity_key": identity_key,
            "identity_key_source": "console" if identity_key else "local",
            "config_version": profile["config_version"],
            "clients": [
                dict(item) | {"enabled": bool(
                    next((row for row in profile["clients"] if row["id"] == item["id"]), {}).get("enabled"))}
                for item in SUPPORTED_CLIENTS
            ],
            "models": self.gateway_models(),
            # 每个客户端该写哪些模型：默认值 + 这个人自己挑的。
            "client_models": self.client_models(user_id),
        }

    def client_models(self, user_id: str = "") -> dict[str, Any]:
        """下发给各客户端的模型映射。

        优先级（后者覆盖前者）：
          1. 代码里的 DEFAULT_CLIENT_MODELS
          2. config.json 的 `agent_models`（管理员统一改）
          3. 这个人自己在「供应商详情」里挑的（存在 agent_members.client_models）

        值的形状按客户端自己的配置来：Claude Code / Codex 是具名槽位（字符串），
        DSH 是 models 列表（数组）。`_missing` 标出网关没有的模型。
        """
        overrides = getattr(self.client.config, "agent_models", None) or {}
        personal = self.store.read_client_models(user_id) if user_id else {}
        available = set(self.gateway_models())
        result: dict[str, Any] = {}

        for client_id, mapping in DEFAULT_CLIENT_MODELS.items():
            chosen: dict[str, Any] = dict(mapping)
            for layer in (overrides.get(client_id) or {}, personal.get(client_id) or {}):
                if not isinstance(layer, dict):
                    continue
                for slot, model in layer.items():
                    if isinstance(model, list):
                        cleaned = [str(m).strip() for m in model if str(m).strip()]
                        if cleaned:
                            chosen[str(slot)] = cleaned
                    elif str(model or "").strip():
                        chosen[str(slot)] = str(model).strip()
            if available:
                flat: list[str] = []
                for value in chosen.values():
                    flat.extend(value if isinstance(value, list) else [value])
                chosen["_missing"] = ",".join(sorted({m for m in flat if m not in available}))
            result[client_id] = chosen
        return result

    @staticmethod
    def _supported_ids() -> set[str]:
        """受支持的客户端 id。

        注意不能用 DEFAULT_CLIENT_MODELS 判断：WorkBuddy 走 MCP、没有模型配置，
        但它照样是受支持的客户端，开关必须能切。
        """
        return {spec["id"] for spec in SUPPORTED_CLIENTS}

    def set_client_enabled(self, user_id: str, client_id: str, enabled: bool) -> dict[str, Any]:
        """切换某个客户端的接管开关。

        控制台只记状态；真正的配置写入/还原由成员机器上的 App 执行。
        开=App 下一轮会把配置写进去；关=App 会还原成接管前的样子。
        """
        if client_id not in self._supported_ids():
            raise OVError(400, f"不支持的客户端：{client_id}")
        self.store.set_client_enabled(user_id, client_id, enabled)
        self.store.bump_version(user_id)
        self.store.event(user_id, "set_client_enabled", target=client_id,
                         result="on" if enabled else "off")
        return {"client_id": client_id, "enabled": bool(enabled),
                "config_version": (self.store.member(user_id) or {}).get("config_version", 0)}

    def set_client_models(self, user_id: str, client_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """保存某人为某个客户端挑的模型。只接受网关确实提供的模型名。"""
        if client_id not in self._supported_ids():
            raise OVError(400, f"不支持的客户端：{client_id}")
        if not isinstance(payload, dict):
            raise OVError(400, "模型配置必须是对象")

        available = set(self.gateway_models())
        cleaned: dict[str, Any] = {}
        for slot, value in payload.items():
            if isinstance(value, list):
                names = [str(item).strip() for item in value if str(item).strip()]
            else:
                names = [str(value).strip()] if str(value or "").strip() else []
            for name in names:
                if available and name not in available:
                    raise OVError(400, f"网关没有这个模型：{name}")
            cleaned[str(slot)] = names if isinstance(value, list) else (names[0] if names else "")

        current = self.store.read_client_models(user_id)
        current[client_id] = cleaned
        self.store.write_client_models(user_id, current)
        self.store.bump_version(user_id)
        self.store.event(user_id, "set_client_models", target=client_id, result="ok")
        return {"client_id": client_id, "models": cleaned,
                "config_version": (self.store.member(user_id) or {}).get("config_version", 0)}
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
