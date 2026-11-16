"""团队空间：模拟 MemoryHub 的 team，用 OpenViking 原生的 group + 目录 ACL 实现真隔离。

设计要点（均已实测验证）：
- 团队 = 外挂 teams 表（名字/owner/成员角色）+ OpenViking group（授权主体）+ 目录（命名空间）
- 目录 ACL 采用「两层，各管各的」模型：
    团队目录   restricted: group:<gid>=read,  admin=manage   ← 只读，组员删不掉整个团队
    成员目录   restricted: user:<uid>=write, group:<gid>=read, admin=manage
- group write 太粗（POC 实测：同组成员能删掉别人的文件），故只给 group read
- 成员变动实时生效，无需 reindex（POC 实测）
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Sequence

from src.core.ovclient import ANONYMOUS_STATUS, OVClient, OVError, utc_now

GROUP_PREFIX = "tm-"
# 团队标识 = OpenViking 用户 id，实测只接受 ASCII（中文返回 400），长度控制在 40 内
TEAM_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}$")
_SAFE = re.compile(r"[^\w\u4e00-\u9fff.\-]+")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
  team_id       TEXT PRIMARY KEY,
  name          TEXT NOT NULL UNIQUE,
  slug          TEXT NOT NULL UNIQUE,
  owner_user_id TEXT NOT NULL,
  group_id      TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  memory_user   TEXT,
  gateway_key_id TEXT,
  gateway_key   TEXT,
  provisioned   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS team_members (
  team_id  TEXT NOT NULL,
  user_id  TEXT NOT NULL,
  role     TEXT NOT NULL DEFAULT 'member',
  added_at TEXT NOT NULL,
  PRIMARY KEY (team_id, user_id)
);
"""


def slugify(name: str) -> str:
    """把团队名转成路径安全的名字。

    目录名可以含中文（实测支持），但 group_id 必须是 ASCII
    （urllib 的 putrequest 只接受 ASCII URL），所以另给 ascii_slug 用。
    """
    text = _SAFE.sub("-", str(name).strip()).strip("-.")
    if not text:
        text = "team-" + hashlib.sha256(str(name).encode()).hexdigest()[:8]
    return text[:60]


def readable_slug(name: str) -> str:
    """生成 ASCII 且稳定的目录名。

    urllib 的 putrequest 只接受 ASCII URL，所以路径层不能含中文。
    纯 ASCII 团队名直接保留；含中文时退化为 team-<hash6>，
    可读性由 teams.name（原中文名）保证。
    """
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", str(name)).strip("-")
    digest = hashlib.sha256(str(name).encode("utf-8")).hexdigest()[:6]
    if text:
        return f"{text[:24]}-{digest}"[:40]
    return f"team-{digest}"


@dataclass(frozen=True)
class Team:
    team_id: str
    name: str
    slug: str
    owner_user_id: str
    group_id: str
    created_at: str
    memory_user: str = ""
    gateway_key_id: str = ""
    gateway_key: str = ""
    provisioned: int = 0

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Team":
        return cls(**{key: row[key] for key in row.keys()})


class TeamStore:
    def __init__(self, db_path: Path) -> None:
        self.path = db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(teams)")}
            for column in ("memory_user", "gateway_key_id", "gateway_key", "provisioned"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE teams ADD COLUMN {column} TEXT")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def insert(self, team: Team) -> Team:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO teams (team_id, name, slug, owner_user_id, group_id, created_at, "
                "memory_user, gateway_key_id, gateway_key, provisioned) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (team.team_id, team.name, team.slug, team.owner_user_id, team.group_id, team.created_at,
                 team.memory_user, team.gateway_key_id, team.gateway_key, team.provisioned),
            )
        return team

    def get(self, team_id: str) -> Team | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM teams WHERE team_id = ?", (team_id,)).fetchone()
        return Team.from_row(row) if row else None

    def get_by_name(self, name: str) -> Team | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM teams WHERE name = ?", (name,)).fetchone()
        return Team.from_row(row) if row else None

    def list(self) -> list[Team]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM teams ORDER BY created_at").fetchall()
        return [Team.from_row(row) for row in rows]

    def delete(self, team_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM team_members WHERE team_id = ?", (team_id,))
            conn.execute("DELETE FROM teams WHERE team_id = ?", (team_id,))

    def add_member(self, team_id: str, user_id: str, role: str = "member") -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO team_members (team_id, user_id, role, added_at) VALUES (?,?,?,?)",
                (team_id, user_id, role, utc_now()),
            )

    def remove_member(self, team_id: str, user_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM team_members WHERE team_id = ? AND user_id = ?", (team_id, user_id))

    def members(self, team_id: str) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT user_id, role, added_at FROM team_members WHERE team_id = ? ORDER BY added_at", (team_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def find_by_memory_user(self, user_id: str) -> Team | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM teams WHERE memory_user = ?", (user_id,)).fetchone()
        return Team.from_row(row) if row else None

    def find_by_key_id(self, key_id: str) -> Team | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM teams WHERE gateway_key_id = ?", (key_id,)).fetchone()
        return Team.from_row(row) if row else None

    def bind_gateway(self, team_id: str, memory_user: str, key_id: str,
                     gateway_key: str = "") -> None:
        with self._connect() as conn:
            if gateway_key:
                conn.execute(
                    "UPDATE teams SET memory_user = ?, gateway_key_id = ?, gateway_key = ? "
                    "WHERE team_id = ?", (memory_user, key_id, gateway_key, team_id))
            else:
                conn.execute(
                    "UPDATE teams SET memory_user = ?, gateway_key_id = ? WHERE team_id = ?",
                    (memory_user, key_id, team_id))

    def teams_of_user(self, user_id: str) -> list[Team]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT t.* FROM teams t JOIN team_members m ON m.team_id = t.team_id "
                "WHERE m.user_id = ? ORDER BY t.created_at",
                (user_id,),
            ).fetchall()
        return [Team.from_row(row) for row in rows]


class TeamService:
    """建团队 = 建组 + 建目录 + 配 ACL。全部需要 admin key（数据面）或 root key（管理面）。"""

    def __init__(self, client: OVClient, store: TeamStore, share_store: Any = None) -> None:
        self.client = client
        self.store = store
        self.share_store = share_store

    # ---- 路径 ----

    def team_uri(self, slug: str) -> str:
        """团队目录。落点与个人共享区同级：<resources>/team-memory/<slug>。"""
        if not slug:
            return self._team_root()
        return f"{self._team_root()}/{slug}"

    def _team_root(self) -> str:
        root = self.client.config.share_root.rstrip("/")          # 例：viking://resources/share
        base = root.rsplit("/", 1)[0]                              # 例：viking://resources
        return f"{base}/team-memory"

    def _ensure_workspace(self, admin_key: str) -> None:
        """准备控制台所需目录（幂等）。

        新环境（如公司实例）首次使用时 team-memory / share 都不存在，
        这里统一建好并给团队根设默认只读 ACL，避免后续每步都判断存在性。
        """
        self._ensure_team_root(admin_key, self._team_root())
        share_root = self.client.config.share_root.rstrip("/")
        self.client.mkdir(admin_key, share_root)
        # 新环境首次建目录时索引较慢，ensure_acl_target 内部会写探针并重试
        self.client.ensure_acl_target(admin_key, share_root)
        self.client.set_acl(admin_key, share_root, [
            {"principal": "user:*", "level": "read"},
            {"principal": f"user:{self._admin_user()}", "level": "manage"},
        ])

    def _ensure_team_root(self, admin_key: str, root: str) -> None:
        """把团队根目录收紧为「全员只读 + admin 可管」，防止被普通成员整体删除。"""
        self.client.mkdir(admin_key, root)
        self.client.ensure_acl_target(admin_key, root)
        self.client.set_acl(admin_key, root, [
            {"principal": "user:*", "level": "read"},
            {"principal": f"user:{self._admin_user()}", "level": "manage"},
        ])

    DISTILLED_DIR = "_distilled"

    def distilled_uri(self, slug: str) -> str:
        """团队共用提炼产出目录：<team>/_distilled。

        刻意不按人分：提炼产物是团队共识，放在各成员子目录里反而找不到。
        """
        return f"{self.team_uri(slug)}/{self.DISTILLED_DIR}"

    def ensure_distilled_dir(self, team_id: str) -> str:
        """建好 _distilled 并设权限：组员只读、admin 可管（写入由控制台代劳）。"""
        team = self._require(team_id)
        admin_key, admin_user = self.client.admin_key()
        uri = self.distilled_uri(team.slug)
        self.client.mkdir(admin_key, uri)
        self.client.ensure_acl_target(admin_key, uri)
        self.client.set_acl(admin_key, uri, [
            {"principal": f"group:{team.group_id}", "level": "read"},
            {"principal": f"user:{admin_user}", "level": "manage"},
        ])
        return uri

    def member_uri(self, slug: str, user_id: str) -> str:
        return f"{self.team_uri(slug)}/{slugify(user_id)}"

    # ---- 建团队 ----

    def gateway_identity(self, key: str) -> dict[str, str] | None:
        """把一把网关 key 解析成 {user_id, name, key_id}，只读，不落盘。"""
        admin_key, _ = self.client.admin_key()
        digest = hashlib.sha256(key.strip().encode("utf-8")).hexdigest()
        for entry in self.client.gateway_keys(admin_key):
            if entry.get("id") == digest:
                return {
                    "user_id": str(entry.get("user_id") or ""),
                    "name": str(entry.get("name") or ""),
                    "key_id": digest[:16],
                }
        return None

    def _provision(self, code: str, name: str) -> dict[str, str]:
        """新建团队 = 建团队标识用户 + 签团队 key。两步都不能留半成品。"""
        if not TEAM_CODE.match(code):
            raise OVError(400, "团队标识只能用英文、数字、下划线、点或短横线（2-40 位），中文名请另填标识")
        if any(str(u.get("user_id")) == code for u in self.client.list_users_raw()):
            raise OVError(409, f"团队标识 {code} 已经被一个 OpenViking 用户占用，换一个")
        if self.store.find_by_memory_user(code) is not None:
            raise OVError(409, f"团队标识 {code} 已被其他团队使用，换一个")
        self.client.create_user(code)
        try:
            info = self.client.gateway_create_key(code, f"{name} · 团队记忆")
        except OVError:
            self._drop_user(code)
            raise
        if not info.get("key"):
            self._drop_user(code)
            raise OVError(ANONYMOUS_STATUS, "网关没有返回明文 key，团队未创建")
        return info

    def _drop_user(self, code: str) -> None:
        try:
            self.client.delete_user(code)
        except OVError:
            pass

    def create(self, name: str, owner_user_id: str, members: Sequence[str],
               gateway_key: str = "", team_code: str = "") -> dict[str, Any]:
        """新建团队。

        两种入口：
        - 不传 gateway_key：控制台自动开通「团队标识用户 + 团队 key」，随团队一起管理；
        - 传 gateway_key：兼容老流程（key 在网关侧手工签好再贴进来）。
        """
        if self.store.get_by_name(name) is not None:
            raise OVError(409, f"团队名已存在: {name}")
        admin_key, _ = self.client.admin_key()
        # 团队隔离依赖账号 ACL：未启用时明确拒绝，不静默改账号配置（控制台 ACL 页可开启）
        if not self.client.acl_enabled():
            raise OVError(
                412,
                "账号 ACL 未启用，团队隔离无法生效。请先在控制台「权限」页开启账号 ACL。",
            )

        # 公司等新环境首次使用：团队根与共享区目录可能还不存在，先建好再配 ACL
        self._ensure_workspace(admin_key)

        slug = readable_slug(name)
        auto = not str(gateway_key).strip()
        code = str(team_code or name).strip()
        provisioned = 0
        if auto:
            info = self._provision(code, name)
            gateway_key = info["key"]
            provisioned = 1

        # group_id 与目录名都用 ASCII：urllib 的 putrequest 只接受 ASCII URL，
        # 中文团队名留在 teams.name 里展示，路径层一律 ASCII。
        group_id = f"{GROUP_PREFIX}{slug}"[:64]
        identity = self.gateway_identity(gateway_key) if gateway_key else None
        if identity is None:
            raise OVError(400, "这把 key 不在当前网关里，团队未创建")
        team = Team(
            team_id=uuid.uuid4().hex, name=name, slug=slug,
            owner_user_id=owner_user_id, group_id=group_id, created_at=utc_now(),
            memory_user=str(identity.get("user_id") or ""),
            gateway_key_id=str(identity.get("key_id") or ""),
            gateway_key=str(gateway_key).strip(),
            provisioned=provisioned,
        )

        everyone = [owner_user_id, *[m for m in members if m != owner_user_id]]
        try:
            self._setup_workspace(team, admin_key, everyone)
        except Exception:
            if provisioned:
                try:
                    self.client.gateway_delete_key(team.gateway_key_id)
                except OVError:
                    pass
                self._drop_user(team.memory_user)
            raise

        self.store.insert(team)
        for user_id in everyone:
            self.store.add_member(team.team_id, user_id, "owner" if user_id == owner_user_id else "member")
        return {
            "team": self._team_dict(team) | {"gateway_key": team.gateway_key},
            "acl_enabled": True,
            "members": self.store.members(team.team_id),
            "team_uri": self.team_uri(slug),
        }

    def _set_acl(self, admin_key: str, uri: str, entries: list[dict[str, str]]) -> None:
        """set_acl 兜底：新建目录偶发 "no context record"，重试前先补索引。"""
        for attempt in range(3):
            try:
                self.client.set_acl(admin_key, uri, entries)
                return
            except OVError as exc:
                if "no context record" not in (exc.message or "") or attempt == 2:
                    raise
                time.sleep(1.5)
                self.client.ensure_acl_target(admin_key, uri)

    def _setup_workspace(self, team: Team, admin_key: str, everyone: Sequence[str]) -> None:
        """建组、建目录、配 ACL。失败时由调用方回滚开通的用户与 key。"""
        group_id = team.group_id
        slug = team.slug
        # 1) 建组 + 加成员（管理面，root key）
        self.client.create_group(group_id)
        for user_id in everyone:
            self.client.add_group_member(group_id, user_id)

        # 2) 团队根目录：全员只读、admin 可管
        #    否则任何成员都能 DELETE team-memory 一次性删掉所有团队
        self._ensure_team_root(admin_key, self._team_root())

        # 2) 建团队目录 + 只读 ACL（组员只读，删不掉整个团队）
        team_uri = self.team_uri(slug)
        self.client.mkdir(admin_key, team_uri)
        self.client.ensure_acl_target(admin_key, team_uri)
        self._set_acl(admin_key, team_uri, [
            {"principal": f"group:{group_id}", "level": "read"},
            {"principal": f"user:{self._admin_user()}", "level": "manage"},
        ])

        # 3) 每个成员一个子目录 + 只有本人可写
        for user_id in everyone:
            self.client.mkdir(admin_key, self.member_uri(slug, user_id))
            self.client.ensure_acl_target(admin_key, self.member_uri(slug, user_id))
            self._set_acl(admin_key, self.member_uri(slug, user_id),
                          self._member_acl_entries(user_id, group_id))

    # ---- 成员管理 ----

    def add_member(self, team_id: str, user_id: str) -> dict[str, Any]:
        team = self._require(team_id)
        if any(m["user_id"] == user_id for m in self.store.members(team_id)):
            return {"added": False, "note": "已在团队中"}
        admin_key, _ = self.client.admin_key()
        self.client.add_group_member(team.group_id, user_id)
        self.client.mkdir(admin_key, self.member_uri(team.slug, user_id))
        self.client.ensure_acl_target(admin_key, self.member_uri(team.slug, user_id))
        self.client.set_acl(admin_key, self.member_uri(team.slug, user_id),
                            self._member_acl_entries(user_id, team.group_id))
        self.store.add_member(team_id, user_id)
        return {"added": True, "user_id": user_id}

    def register_join(self, personal_key: str, team_keys: Sequence[str]) -> dict[str, Any]:
        """成员在客户端粘贴 key 时的自助登记：个人 key 定身份，团队 key 定归属。

        只做三件事：解析两把 key 在网关里的身份 → 绑定团队与记忆归属 → 把这个人加进团队。
        不读不写任何记忆内容，也不保存 key 本身（只存 key 的 sha256 前 16 位做指纹）。
        """
        keys = [str(key).strip() for key in (personal_key, *team_keys) if str(key).strip()]
        if len(str(personal_key or "").strip()) < 8:
            raise OVError(400, "缺少个人 gateway key")
        admin_key, _ = self.client.admin_key()
        catalog = {entry.get("id"): entry for entry in self.client.gateway_keys(admin_key)}

        def lookup(key: str) -> dict[str, Any] | None:
            return catalog.get(hashlib.sha256(key.encode("utf-8")).hexdigest())

        personal = lookup(str(personal_key).strip())
        if personal is None or not personal.get("user_id"):
            raise OVError(400, "这把个人 key 不在当前账号里，检查是否粘错或已被删除")
        personal_user = str(personal["user_id"])

        joined: list[dict[str, Any]] = []
        missing: list[str] = []
        for team_key in [str(key).strip() for key in team_keys if str(key).strip()]:
            entry = lookup(team_key)
            if entry is None or not entry.get("user_id"):
                missing.append("这把团队 key 不在当前账号里")
                continue
            memory_user = str(entry["user_id"])
            key_id = str(entry.get("id") or "")[:16]
            team = self.store.find_by_memory_user(memory_user) or self.store.find_by_key_id(key_id)
            if team is None:
                missing.append(str(entry.get("name") or memory_user))
                continue
            if team.memory_user != memory_user or team.gateway_key_id != key_id:
                self.store.bind_gateway(team.team_id, memory_user, key_id)
                team = self.store.get(team.team_id) or team
            result = self.add_member(team.team_id, personal_user)
            joined.append({"team_id": team.team_id, "name": team.name, "key_id": key_id,
                           "added": bool(result.get("added"))})
        return {
            "personal_user": personal_user,
            "personal_label": str(personal.get("name") or ""),
            "teams": joined,
            "missing": missing,
        }

    def remove_member(self, team_id: str, user_id: str) -> dict[str, Any]:
        team = self._require(team_id)
        if user_id == team.owner_user_id:
            raise OVError(400, "不能移除团队 owner")
        self.client.remove_group_member(team.group_id, user_id)
        self.store.remove_member(team_id, user_id)
        return {"removed": True, "user_id": user_id}

    def delete_team(self, team_id: str) -> dict[str, Any]:
        """删除团队：清磁盘目录 + 删组 + 清账本。

        顺序很重要：先删目录（需要 admin 的 manage），再删组，最后清账本。
        任何一步失败都不清账本，避免出现「账本没了但目录还在」的孤儿。
        """
        team = self._require(team_id)
        admin_key, _ = self.client.admin_key()
        # 团队内共享从 ShareStore 直接查（detail() 不带 shares，那层在路由里补）
        shares = self.shares_of_team(team_id) if self.share_store is not None else []
        removed_shares = 0
        for share in shares:
            try:
                self._revoke_share(share)
                removed_shares += 1
            except OVError:
                pass
        self.client.delete_path(admin_key, self.team_uri(team.slug))
        self.client.delete_group(team.group_id)
        if team.provisioned:
            # 只有控制台开通的用户才回收，手工绑人类账号的团队不能动用户
            try:
                self.client.gateway_delete_key(team.gateway_key_id)
            except OVError:
                pass
            self._drop_user(team.memory_user)
        self.store.delete(team_id)
        return {
            "deleted": True,
            "team": {"team_id": team.team_id, "name": team.name, "slug": team.slug},
            "removed_shares": removed_shares,
            "share_count": len(shares),
        }

    def shares_of_team(self, team_id: str) -> list[dict[str, Any]]:
        if self.share_store is None:
            return []
        return [record.to_dict() for record in self.share_store.list(["active", "stale"], None, None, team_id)]

    def _revoke_share(self, share: dict[str, Any]) -> None:
        """删掉共享副本并把账本标记为已撤销（供删团队时统一清理）。"""
        try:
            key = self.client.user_key(share["owner_user_id"])
            self.client.delete_path(key, share["share_uri"])
        except OVError:
            pass
        if self.share_store is not None:
            record = self.share_store.get(share["share_id"])
            if record is not None:
                self.share_store.upsert(replace(
                    record, status="revoked", revoked_at=record.revoked_at or utc_now()
                ))

    # ---- 查询 ----

    def list_teams(self, user_id: str | None = None) -> list[dict[str, Any]]:
        teams = self.store.teams_of_user(user_id) if user_id else self.store.list()
        result = []
        for team in teams:
            item = self._team_dict(team)
            item["member_count"] = len(self.store.members(team.team_id))
            item["team_uri"] = self.team_uri(team.slug)
            result.append(item)
        return result

    def detail(self, team_id: str) -> dict[str, Any]:
        team = self._require(team_id)
        team_uri = self.team_uri(team.slug)
        item = self._team_dict(team)
        # 完整 key 只在这里给：管理员要复制下发，列表页不返回
        item["gateway_key"] = team.gateway_key or ""
        # 团队代号是「团队记忆空间的主人」，不能混进人类成员列表
        people = [m for m in self.store.members(team_id) if m["user_id"] != team.memory_user]
        return {
            "team": item,
            "members": people,
            "team_uri": team_uri,
            "acl": self.acl_snapshot(team),
        }

    def acl_snapshot(self, team: Team) -> dict[str, Any]:
        """团队空间的真实 ACL 快照，供面板直接展示（不必手动输入 URI）。"""
        admin_key, _ = self.client.admin_key()
        rows = []
        targets = [(self._team_root(), "团队根目录"), (self.team_uri(team.slug), "本团队目录")]
        targets += [(self.member_uri(team.slug, m["user_id"]), f"{m['user_id']} 的目录")
                    for m in self.store.members(team.team_id)]
        for uri, label in targets:
            try:
                report = self.client.get_acl(admin_key, uri)
            except OVError as exc:
                rows.append({"uri": uri, "label": label, "error": exc.message})
                continue
            rows.append({
                "uri": uri,
                "label": label,
                "acl_mode": report.get("acl_mode"),
                "effective": report.get("effective_entries") or [],
                "direct": report.get("direct_entries") or [],
                "inherited": report.get("inherited_entries") or [],
            })
        return {"rows": rows}

    def rotate_gateway_key(self, team_id: str) -> dict[str, Any]:
        """重签团队 key：新 key 生效后吊销旧的（旧 key 泄露时就靠这个）。"""
        team = self._require(team_id)
        if not team.memory_user:
            raise OVError(400, "这个团队还没绑定团队标识，先设置团队 key")
        old_id = team.gateway_key_id
        new = self.client.gateway_create_key(team.memory_user, f"{team.name} · 团队记忆")
        if not new.get("key"):
            raise OVError(ANONYMOUS_STATUS, "网关没有返回明文 key，重签失败")
        self.store.bind_gateway(team.team_id, team.memory_user, new["key_id"], new["key"])
        if old_id and old_id != new["key_id"]:
            try:
                self.client.gateway_delete_key(old_id)
            except OVError:
                pass   # 旧 key 删不掉不影响新 key，审计日志里会留痕
        key = new["key"]
        return {"ok": True, "team_code": team.memory_user,
                "gateway_key": key,
                "gateway_key_masked": f"{key[:9]}…{key[-6:]}" if len(key) > 18 else ""}

    def set_gateway_key(self, team_id: str, key: str) -> dict[str, Any]:
        """登记团队 key：网关侧生成，控制台只负责保存与下发。

        key 决定「团队代号」（它在 OpenViking 里是哪个用户）以及团队记忆空间，
        换了 key 等于换团队空间，成员必须拿新 key 重新加入。
        """
        team = self._require(team_id)
        key = str(key or "").strip()
        if not key:
            raise OVError(400, "团队 key 不能为空")
        identity = self.gateway_identity(key)
        if identity is None:
            raise OVError(400, "这把 key 不在当前网关里，确认是从网关管理页复制的")
        memory_user = str(identity.get("user_id") or "")
        key_id = str(identity.get("key_id") or "")
        if memory_user != team.memory_user and any(t.memory_user == memory_user
                                                  for t in self.store.list() if t.team_id != team_id):
            raise OVError(409, f"这把 key 已经属于另一个团队（团队代号 {memory_user}）")
        self.store.bind_gateway(team.team_id, memory_user, key_id, key)
        return {"ok": True, "team_code": memory_user, "gateway_key_masked":
                f"{key[:9]}…{key[-6:]}" if len(key) > 18 else ""}

    def target_uri_for(self, team_id: str, owner_user_id: str, category: str, slug: str) -> str:
        """共享到团队时的落点：team-memory/<team>/<owner>/<category>/<name>.md

        必须校验成员资格：若把某个成员的记忆共享到他不在的团队，
        等于绕开本人同意把内容开放给该团队，属于越权。
        """
        team = self._require(team_id)
        # 成员资格由 ShareService.share() 统一校验（入口处一次，避免重复读库）
        return f"{self.member_uri(team.slug, owner_user_id)}/{category}/{slug}.md"

    def _require(self, team_id: str) -> Team:
        team = self.store.get(team_id)
        if team is None:
            raise OVError(404, f"团队不存在: {team_id}")
        return team

    def _admin_user(self) -> str:
        _, user = self.client.admin_key()
        return user

    def _member_acl_entries(self, user_id: str, group_id: str) -> list[dict[str, str]]:
        """成员子目录的 ACL 条目（已去重）。

        坑：admin 本人也是团队成员时，若同时写 user:alice=write 和 user:alice=manage，
        同一个 principal 会出现两条，实际生效取最高（manage），界面上就既不是
        「本人可添加」也不是「本人可看」，显示成「自定义」。这里保证每人一条：
        - 本人就是 admin：一条 manage（manage ⊃ write ⊃ read）
        - 其他成员：本人 write + admin manage 兜底
        """
        admin_user = self._admin_user()
        group_rule = {"principal": f"group:{group_id}", "level": "read"}
        if user_id == admin_user:
            return [group_rule, {"principal": f"user:{user_id}", "level": "manage"}]
        return [
            {"principal": f"user:{user_id}", "level": "write"},
            group_rule,
            {"principal": f"user:{admin_user}", "level": "manage"},
        ]

    @staticmethod
    def _team_dict(team: Team) -> dict[str, Any]:
        key = team.gateway_key or ""
        return {
            "team_id": team.team_id, "name": team.name, "slug": team.slug,
            "owner_user_id": team.owner_user_id, "group_id": team.group_id,
            "created_at": team.created_at,
            # team_code 是 OpenViking 里的团队用户（旧字段名 memory_user），
            # 面板上叫「团队代号」，它是记忆空间的主人，不是成员也不是负责人
            "team_code": team.memory_user or "",
            "gateway_key_masked": (f"{key[:9]}…{key[-6:]}" if len(key) > 18 else ""),
            "has_gateway_key": bool(key),
            # 1 = 控制台开通（用户+key 都是控制台建的，删团队会一起回收）
            "provisioned": bool(team.provisioned),
        }
