"""团队记忆共享的登记与编排层。

设计对齐 docs/DESIGN-shared-slots.md（v2.3）：
- 落点：`viking://resources/share/<user>/<category>/<slug>.md`
  （实测 agent 命名空间不进默认语义召回，故不能用 agent/share）
- 订阅：owner 用自己的 key 写镜像，外挂只做登记与编排
- 撤销：删镜像即可，`rm` 自带向量清理，无需 reindex / admin
- 对账：只比正文 hash（MEMORY_FIELDS 元数据会因 backlink 抖动）
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from src.core.sqliteutil import connect as sqlite_connect
from src.core.ovclient import (
    OVClient,    OVError,
    category_of,
    linked_targets,
    memory_version,
    raw_uri,
    slug_of,
    split_memory_body,
    utc_now,
)

STATUS_ACTIVE = "active"
STATUS_STALE = "stale"
STATUS_REVOKED = "revoked"
POLICY_FOLLOW = "follow"
POLICY_FREEZE = "freeze"
POLICIES = (POLICY_FOLLOW, POLICY_FREEZE)

SHARE_PREFIX = "viking://user/{user_id}/"


def _front_field(raw: str, name: str) -> str | None:
    """从副本的 YAML front-matter 里取一个字段（用于登记表丢失后的还原）。"""
    text = raw or ""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    for line in text[3:end].split("\n"):
        key, _, value = line.partition(":")
        if key.strip() == name:
            return value.strip() or None
    return None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS shared_assets (
  share_id       TEXT PRIMARY KEY,
  owner_user_id  TEXT NOT NULL,
  category       TEXT NOT NULL,
  src_uri        TEXT NOT NULL,
  src_hash       TEXT NOT NULL,
  src_version    INTEGER NOT NULL DEFAULT 1,
  share_uri      TEXT NOT NULL,
  sync_policy    TEXT NOT NULL DEFAULT 'follow',
  status         TEXT NOT NULL DEFAULT 'active',
  shared_at      TEXT NOT NULL,
  synced_at      TEXT NOT NULL,
  revoked_at     TEXT,
  last_checked_at TEXT,
  team_id        TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_share_active
  ON shared_assets(owner_user_id, src_uri, team_id) WHERE status <> 'revoked';
CREATE INDEX IF NOT EXISTS ix_share_status ON shared_assets(status);

CREATE TABLE IF NOT EXISTS share_audit (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  ts      TEXT NOT NULL,
  actor   TEXT NOT NULL,
  action  TEXT NOT NULL,
  share_id TEXT,
  ok      INTEGER NOT NULL,
  detail  TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class ShareRecord:
    share_id: str
    owner_user_id: str
    category: str
    src_uri: str
    src_hash: str
    src_version: int
    share_uri: str
    sync_policy: str
    status: str
    shared_at: str
    synced_at: str
    revoked_at: str | None
    last_checked_at: str | None
    team_id: str | None = None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "ShareRecord":
        return cls(**{key: row[key] for key in row.keys()})

    def to_dict(self) -> dict[str, Any]:
        return {
            "share_id": self.share_id,
            "owner_user_id": self.owner_user_id,
            "category": self.category,
            "src_uri": self.src_uri,
            "share_uri": self.share_uri,
            "src_hash": self.src_hash,
            "src_version": self.src_version,
            "sync_policy": self.sync_policy,
            "status": self.status,
            "shared_at": self.shared_at,
            "synced_at": self.synced_at,
            "revoked_at": self.revoked_at,
            "last_checked_at": self.last_checked_at,
            "team_id": self.team_id,
        }


class ShareStore:
    """共享登记表（SQLite）。只存句柄，不存正文。"""

    def __init__(self, db_path: Path) -> None:
        self.path = db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """旧库补列与索引修正。"""
        columns = {row[1] for row in conn.execute("PRAGMA table_info(shared_assets)").fetchall()}
        if "team_id" not in columns:
            conn.execute("ALTER TABLE shared_assets ADD COLUMN team_id TEXT")

        # 唯一约束必须带上 team_id：同一条记忆应能分别共享到全员区与团队。
        # 旧索引是 (owner_user_id, src_uri)，会把「已在全员区共享」的记忆挡在团队之外。
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='ux_share_active'"
        ).fetchone()
        if row and row[0] and "team_id" not in row[0]:
            conn.execute("DROP INDEX IF EXISTS ux_share_active")
            conn.execute(
                "CREATE UNIQUE INDEX ux_share_active ON shared_assets(owner_user_id, src_uri, team_id) "
                "WHERE status <> 'revoked'"
            )

    def _connect(self):
        """短连接：WAL + busy_timeout，用完自动关闭。"""
        return sqlite_connect(self.path, row_factory=sqlite3.Row)

    def upsert(self, record: ShareRecord) -> ShareRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO shared_assets (
                    share_id, owner_user_id, category, src_uri, src_hash, src_version,
                    share_uri, sync_policy, status, shared_at, synced_at, revoked_at, last_checked_at, team_id
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(share_id) DO UPDATE SET
                    category=excluded.category,
                    src_hash=excluded.src_hash, src_version=excluded.src_version,
                    share_uri=excluded.share_uri, sync_policy=excluded.sync_policy,
                    status=excluded.status, shared_at=excluded.shared_at,
                    synced_at=excluded.synced_at, revoked_at=excluded.revoked_at,
                    last_checked_at=excluded.last_checked_at, team_id=excluded.team_id
                """,
                (
                    record.share_id, record.owner_user_id, record.category, record.src_uri,
                    record.src_hash, record.src_version, record.share_uri, record.sync_policy,
                    record.status, record.shared_at, record.synced_at, record.revoked_at,
                    record.last_checked_at, record.team_id,
                ),
            )
        return record

    def get(self, share_id: str) -> ShareRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shared_assets WHERE share_id = ?", (share_id,)).fetchone()
        return ShareRecord.from_row(row) if row else None

    def find_active(self, owner_user_id: str, src_uri: str,
                    team_id: str | None = None) -> ShareRecord | None:
        """按「所有者 + 源记忆 + 空间」查活跃记录。

        team_id 必须参与匹配：否则「共享到团队」会命中已有的全员记录，
        复用它（同一个 share_id）并把 team_id 改掉 —— 表现为一条记忆只能
        待在一个空间，多选共享时前一个空间被悄悄移走。
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM shared_assets WHERE owner_user_id = ? AND src_uri = ?"
                " AND status <> 'revoked'"
                " AND ((team_id IS NULL AND ? IS NULL) OR team_id = ?)",
                (owner_user_id, raw_uri(src_uri), team_id, team_id),
            ).fetchone()
        return ShareRecord.from_row(row) if row else None

    def all_active(self, owner_user_id: str) -> dict[str, list[ShareRecord]]:
        """某用户在所有空间（全员区 + 各团队）的未撤销共享，按源记忆分组。

        与 active_map 的区别：不按空间过滤。列表页要显示一条记忆「共享到了哪」，
        必须看全量——否则在团队空间里看不到它同时共享到了全员区。
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM shared_assets WHERE owner_user_id = ? AND status <> 'revoked'"
                " ORDER BY shared_at ASC",
                (owner_user_id,),
            ).fetchall()
        grouped: dict[str, list[ShareRecord]] = {}
        for row in rows:
            record = ShareRecord.from_row(row)
            grouped.setdefault(record.src_uri, []).append(record)
        return grouped

    def active_map(self, owner_user_id: str, team_id: str | None = None) -> dict[str, ShareRecord]:
        """一次取出某用户在「指定空间」的全部生效共享，供列表页标注状态。

        team_id 为 None 表示全员共享区（shared_assets.team_id IS NULL），
        传了 team_id 就只看该团队的共享。不区分空间会导致「在全员区共享过，
        进团队也显示已共享」。同一条记忆在多个空间可能各有记录，按当前空间取。
        """
        sql = "SELECT * FROM shared_assets WHERE owner_user_id = ? AND status <> 'revoked'"
        args: list[Any] = [owner_user_id]
        if team_id:
            sql += " AND team_id = ?"
            args.append(team_id)
        else:
            sql += " AND team_id IS NULL"
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return {row["src_uri"]: ShareRecord.from_row(row) for row in rows}

    def list(self, statuses: Sequence[str] | None = None, owner: str | None = None,
             category: str | None = None, team_id: str | None = None) -> list[ShareRecord]:
        sql = "SELECT * FROM shared_assets WHERE 1=1"
        args: list[Any] = []
        if statuses:
            sql += f" AND status IN ({','.join('?' * len(statuses))})"
            args.extend(statuses)
        if owner:
            sql += " AND owner_user_id = ?"
            args.append(owner)
        if category:
            sql += " AND category = ?"
            args.append(category)
        if team_id:
            sql += " AND team_id = ?"
            args.append(team_id)
        sql += " ORDER BY shared_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [ShareRecord.from_row(row) for row in rows]

    def audit(self, actor: str, action: str, share_id: str | None, ok: bool, detail: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO share_audit (ts, actor, action, share_id, ok, detail) VALUES (?,?,?,?,?,?)",
                (utc_now(), actor, action, share_id, 1 if ok else 0, json.dumps(detail, ensure_ascii=False)),
            )

    def tail_audit(self, limit: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM share_audit ORDER BY id DESC LIMIT ?", (max(1, limit),)
            ).fetchall()
        return [{**dict(row), "ok": bool(row["ok"]), "detail": json.loads(row["detail"])} for row in rows]


class ShareService:
    """分享 / 撤销 / 对账。身份一律用 owner 自己的 key。"""

    def __init__(self, client: OVClient, store: ShareStore, teams: Any = None) -> None:
        self.client = client
        self.store = store
        self.teams = teams
        # 已就绪的 owner 目录，避免批量共享时每条都重复 mkdir + 等索引
        self._ready_owner_dirs: set[str] = set()

    # ---- 分享 ----

    def share(
        self,
        owner_user_id: str,
        uris: Sequence[str],
        policy: str = POLICY_FOLLOW,
        with_linked: bool = True,
        team_id: str | None = None,
    ) -> dict[str, Any]:
        """共享记忆。case 默认连带其 linked experiences（with_linked 可关）。

        实测：159/162 的 case 关联着 experience（平均 1.71 条），
        只共享 case 不带经验，团队拿到的是"没有做法的空壳"。

        team_id 为空 = 全员共享区；否则落到 team-memory/<team>/<owner>/...（需 ACL 隔离）。
        """
        if policy not in POLICIES:
            raise OVError(400, f"policy 只能是 {POLICIES}")
        if team_id:
            # 校验团队存在且 owner 是成员（否则写不进去，也避免脏登记）
            detail = self.teams.detail(team_id)
            member_ids = {m["user_id"] for m in detail["members"]}
            if owner_user_id not in member_ids:
                raise OVError(403, f"{owner_user_id} 不是团队成员，无法共享到该团队")
        key = self.client.user_key(owner_user_id)

        # 展开：case → 自身 + 关联 experiences
        expanded: list[str] = []
        auto_added: list[str] = []
        for uri in uris:
            src = raw_uri(uri)
            if src not in expanded:
                expanded.append(src)
            if not with_linked or category_of(src) != "cases":
                continue
            try:
                # 必须 raw=True：默认返回会剥掉 MEMORY_FIELDS，拿不到 links
                raw = self.client.read_uri(key, src, raw=True)
            except OVError:
                continue
            for linked in linked_targets(raw, "experiences"):
                if linked not in expanded and linked not in uris:
                    expanded.append(linked)
                    auto_added.append(linked)

        results = []
        for uri in expanded:
            try:
                results.append(self._share_one(owner_user_id, uri, policy, team_id))
            except OVError as exc:
                results.append({"src_uri": raw_uri(uri), "ok": False, "status": exc.status, "error": exc.message})
        ok_count = sum(1 for item in results if item.get("ok"))
        self.store.audit(
            owner_user_id,
            "share",
            None,
            ok_count > 0,
            {"requested": len(uris), "expanded": len(expanded), "auto_linked": len(auto_added),
             "ok": ok_count, "team_id": team_id},
        )
        return {
            "owner_user_id": owner_user_id,
            "requested": len(uris),
            "expanded": len(expanded),
            "auto_linked": auto_added,
            "ok": ok_count,
            "failed": len(results) - ok_count,
            "results": results,
        }

    def _share_one(self, owner_user_id: str, uri: str, policy: str, team_id: str | None = None) -> dict[str, Any]:
        src_uri = raw_uri(uri)
        if not src_uri.startswith(SHARE_PREFIX.format(user_id=owner_user_id)):
            raise OVError(403, f"只能共享自己的记忆：{src_uri}")
        key = self.client.user_key(owner_user_id)
        # raw=True 才能读到 MEMORY_FIELDS（version / links）；正文由 split_memory_body 剥离
        raw = self.client.read_uri(key, src_uri, raw=True)
        body = split_memory_body(raw)
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        version = memory_version(raw)
        category = category_of(src_uri)
        if team_id:
            share_uri = self.teams.target_uri_for(team_id, owner_user_id, category, slug_of(src_uri))
        else:
            share_uri = f"{self.client.config.share_root}/{owner_user_id}/{category}/{slug_of(src_uri)}.md"
        now = utc_now()

        if not team_id:
            # 全员共享区：成员要能写自己的目录，但删不掉别人的
            self._ensure_owner_dir(owner_user_id)

        existing = self.store.find_active(owner_user_id, src_uri, team_id)
        share_id = existing.share_id if existing else uuid.uuid4().hex
        shared_at = existing.shared_at if existing else now

        self.client.write_text(key, share_uri, self._render(
                share_id, owner_user_id, src_uri, digest, version, body, shared_at,
                category=category, team_id=team_id,
            ))
        record = ShareRecord(
            share_id=share_id, owner_user_id=owner_user_id, category=category, src_uri=src_uri,
            src_hash=digest, src_version=version, share_uri=share_uri, sync_policy=policy,
            status=STATUS_ACTIVE, shared_at=shared_at, synced_at=now, revoked_at=None, last_checked_at=now,
            team_id=team_id,
        )
        self.store.upsert(record)
        return {**record.to_dict(), "ok": True}

    def _ensure_owner_dir(self, owner_user_id: str) -> None:
        """准备 share/<owner>/ 目录并授予「本人可写、他人可读」。

        share 根被设成全员只读后，子目录若不给本人写权限，共享会直接 403。
        进程内缓存已就绪的目录：批量共享同一个人时只准备一次，
        否则每条都要等一次目录索引，10 条能拖到 4 分钟。
        """
        if owner_user_id in self._ready_owner_dirs:
            return
        admin_key, admin_user = self.client.admin_key()
        owner_dir = f"{self.client.config.share_root.rstrip('/')}/{owner_user_id}"
        self.client.mkdir(admin_key, owner_dir)
        self.client.ensure_acl_target(admin_key, owner_dir)
        self.client.set_acl(admin_key, owner_dir, [
            {"principal": f"user:{owner_user_id}", "level": "write"},
            {"principal": "user:*", "level": "read"},
            {"principal": f"user:{admin_user}", "level": "manage"},
        ])
        self._ready_owner_dirs.add(owner_user_id)

    @staticmethod
    def _render(
        share_id: str, owner: str, src_uri: str, digest: str, version: int, body: str, shared_at: str,
        category: str | None = None, team_id: str | None = None,
    ) -> str:
        # category / team_id 落盘，保证登记表丢失后仍能从副本还原元数据
        extra = ""
        if category:
            extra += f"category: {category}\n"
        if team_id:
            extra += f"team_id: {team_id}\n"
        header = (
            "---\n"
            f"share_id: {share_id}\n"
            f"owner: {owner}\n"
            f"src_uri: {src_uri}\n"
            f"src_hash: {digest}\n"
            f"src_version: {version}\n"
            f"shared_at: {shared_at}\n"
            f"synced_at: {utc_now()}\n"
            "synced_by: ov-memory-console\n"
            f"{extra}"
            "---\n\n"
        )
        return header + body.lstrip()

    # ---- 撤销 ----

    def revoke(self, share_id: str, actor: str) -> dict[str, Any]:
        record = self.store.get(share_id)
        if record is None:
            raise OVError(404, f"共享不存在: {share_id}")
        if record.status == STATUS_REVOKED:
            return {**record.to_dict(), "ok": True, "note": "已经是撤销状态"}
        if actor != record.owner_user_id:
            raise OVError(403, "只有所有者本人可以撤销")
        key = self.client.user_key(record.owner_user_id)
        try:
            self.client.delete_path(key, record.share_uri)
        except OVError as exc:
            # 共享副本所在目录通常只给所有者 write、admin manage，删文件需要 manage；
            # 所有者不是管理员时会 403。这类由控制台代删的动作改走 admin key，
            # 账本仍然记在本人名下，不影响「谁撤销的」这条审计。
            if exc.status != 403:
                raise
            admin_key, _ = self.client.admin_key()
            self.client.delete_path(admin_key, record.share_uri)
        record = ShareRecord(**{**record.__dict__, "status": STATUS_REVOKED, "revoked_at": utc_now()})
        self.store.upsert(record)
        self.store.audit(actor, "revoke", share_id, True, {"share_uri": record.share_uri})
        return {**record.to_dict(), "ok": True}

    # ---- 对账 ----

    def resync(self, share_id: str | None = None, dry_run: bool = True) -> dict[str, Any]:
        targets = [self.store.get(share_id)] if share_id else self.store.list([STATUS_ACTIVE, STATUS_STALE])
        targets = [item for item in targets if item is not None]
        checked, changed, refreshed, stale = 0, 0, 0, 0
        details = []
        for record in targets:
            checked += 1
            try:
                key = self.client.user_key(record.owner_user_id)
                raw = self.client.read_uri(key, record.src_uri, raw=True)
            except OVError as exc:
                details.append({"share_id": record.share_id, "src_uri": record.src_uri, "error": exc.message})
                continue
            body = split_memory_body(raw)
            digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
            version = memory_version(raw)
            if digest == record.src_hash:
                self._touch(record)
                continue
            changed += 1
            if dry_run:
                details.append(
                    {"share_id": record.share_id, "src_uri": record.src_uri, "action": "would_" + record.sync_policy,
                     "old_version": record.src_version, "new_version": version}
                )
                continue
            if record.sync_policy == POLICY_FOLLOW:
                self.client.write_text(
                    key, record.share_uri,
                    self._render(
                            record.share_id, record.owner_user_id, record.src_uri, digest,
                            version, body, record.shared_at,
                            category=record.category, team_id=record.team_id,
                        ),
                )
                updated = ShareRecord(**{**record.__dict__, "src_hash": digest, "src_version": version,
                                         "synced_at": utc_now(), "status": STATUS_ACTIVE, "last_checked_at": utc_now()})
                self.store.upsert(updated)
                refreshed += 1
                details.append({"share_id": record.share_id, "src_uri": record.src_uri, "action": "refreshed",
                                "old_version": record.src_version, "new_version": version})
            else:
                updated = ShareRecord(**{**record.__dict__, "status": STATUS_STALE, "last_checked_at": utc_now(),
                                         "src_version": version})
                self.store.upsert(updated)
                stale += 1
                details.append({"share_id": record.share_id, "src_uri": record.src_uri, "action": "marked_stale",
                                "old_version": record.src_version, "new_version": version})
        self.store.audit("system", "resync", share_id, True,
                         {"checked": checked, "changed": changed, "refreshed": refreshed, "stale": stale,
                          "dry_run": dry_run})
        return {"checked": checked, "changed": changed, "refreshed": refreshed, "stale": stale,
                "dry_run": dry_run, "details": details}

    def _touch(self, record: ShareRecord) -> None:
        self.store.upsert(ShareRecord(**{**record.__dict__, "last_checked_at": utc_now()}))

    # ---- 查询 ----

    def list_shares(self, owner: str | None = None, include_revoked: bool = False,
                    category: str | None = None, team_id: str | None = None) -> list[dict[str, Any]]:
        statuses = [STATUS_ACTIVE, STATUS_STALE] + ([STATUS_REVOKED] if include_revoked else [])
        return [record.to_dict() for record in self.store.list(statuses, owner, category, team_id)]

    def category_counts(self, owner: str | None = None, include_revoked: bool = False,
                        team_id: str | None = None) -> dict[str, int]:
        """按分类统计条数，供清单页的分组标签使用（一次查询，避免前端多次请求）。"""
        statuses = [STATUS_ACTIVE, STATUS_STALE] + ([STATUS_REVOKED] if include_revoked else [])
        counts: dict[str, int] = {}
        for record in self.store.list(statuses, owner, None, team_id):
            counts[record.category] = counts.get(record.category, 0) + 1
        return counts

    # ---- 磁盘与登记表对账 ----

    def scan_orphans(self) -> dict[str, Any]:
        """扫描共享区磁盘，找出「有文件但登记表里没有」的副本。

        场景：外挂的 shares.db 丢失或重建后，磁盘上仍留着旧副本，
        列表会显示 0 条但与实际不符，必须显式暴露。
        """
        admin_key, _ = self.client.admin_key()
        roots = [self.client.config.share_root.rstrip("/")]
        if self.teams is not None:
            root = self.client.config.share_root.rstrip("/").rsplit("/", 1)[0]
            roots.append(f"{root}/team-memory")
        registered = {
            record.share_uri
            for record in self.store.list([STATUS_ACTIVE, STATUS_STALE, STATUS_REVOKED])
        }
        orphans: list[dict[str, Any]] = []
        for root in roots:
            for uri in self._list_markdown(admin_key, root):
                if uri in registered:
                    continue
                parts = uri.split("/")
                orphans.append({
                    "uri": uri,
                    "owner": parts[-3] if len(parts) >= 3 else "",
                    "category": parts[-2] if len(parts) >= 2 else "",
                })
        return {"orphans": orphans, "count": len(orphans)}

    def _list_markdown(self, key: str, root: str) -> list[str]:
        """递归列出某个 resources 目录下的 .md 文件。"""
        try:
            payload = self.client.list_tree(key, root)
        except OVError:
            return []
        result = []
        for node in payload:
            if not isinstance(node, dict) or node.get("isDir"):
                continue
            uri = str(node.get("uri") or "")
            name = uri.rsplit("/", 1)[-1]
            if uri.endswith(".md") and not name.startswith("."):
                result.append(uri)
        return result

    def adopt_orphans(self, dry_run: bool = False) -> dict[str, Any]:
        """批量把孤儿副本补登记回清单（一次扫描，逐个补）。

        用于登记表被重建过、磁盘上残留旧副本的场景。
        单个失败不影响其余，逐条返回结果。
        """
        scan = self.scan_orphans()
        orphans = scan["orphans"]
        results = []
        for item in orphans:
            uri = item["uri"]
            if dry_run:
                results.append({"uri": uri, "ok": True, "dry_run": True})
                continue
            try:
                record = self.adopt_orphan(uri)
                results.append({"uri": uri, "ok": True, "share_id": record.get("share_id")})
            except OVError as exc:
                results.append({"uri": uri, "ok": False, "error": exc.message})
        ok_count = sum(1 for r in results if r.get("ok"))
        return {
            "total": len(results),
            "ok": ok_count,
            "failed": len(results) - ok_count,
            "dry_run": dry_run,
            "results": results,
        }

    def adopt_orphan(self, uri: str) -> dict[str, Any]:
        """把一个孤儿副本补登记回清单（从 front-matter 还原元数据）。

        team_id 以路径为准：旧版本写过的副本可能没有该字段，或值是历史截断值。
        路径里的 team-memory/<slug>/ 是唯一可靠的来源，用它反查真实 team_id。
        """
        admin_key, _ = self.client.admin_key()
        raw = self.client.read_uri(admin_key, uri, raw=True)
        share_id = _front_field(raw, "share_id")
        owner = _front_field(raw, "owner")
        src_uri = _front_field(raw, "src_uri")
        if not (share_id and owner and src_uri):
            raise OVError(400, f"副本缺少溯源信息，无法补登记：{uri}")
        category = _front_field(raw, "category") or category_of(src_uri) or "cases"
        team_id = self._team_id_from_uri(uri) or _front_field(raw, "team_id") or None
        # share_id 是主键：若同一来源在另一个空间已占用该 id（旧版本写副本没区分空间，
        # 两处副本带了同一个 share_id），必须给孤儿换新 id，否则两条记录互相覆盖。
        existing = self.store.get(share_id)
        if existing is not None and existing.share_uri != uri:
            share_id = uuid.uuid4().hex
        now = utc_now()
        record = ShareRecord(
            share_id=share_id, owner_user_id=owner, category=category, src_uri=src_uri,
            src_hash=_front_field(raw, "src_hash") or "",
            src_version=int(_front_field(raw, "src_version") or 1),
            share_uri=uri, sync_policy=_front_field(raw, "sync_policy") or POLICY_FOLLOW,
            status=STATUS_ACTIVE, shared_at=_front_field(raw, "shared_at") or now,
            synced_at=_front_field(raw, "synced_at") or now, revoked_at=None,
            last_checked_at=now, team_id=team_id,
        )
        self.store.upsert(record)
        self.store.audit(owner, "adopt_orphan", uri, True, {"share_id": share_id, "team_id": team_id})
        return record.to_dict()

    def _team_id_from_uri(self, uri: str) -> str | None:
        """从 team-memory/<slug>/ 反查真实 team_id；不在团队目录则返回 None。"""
        if self.teams is None:
            return None
        text = str(uri or "")
        marker = "/team-memory/"
        at = text.find(marker)
        if at < 0:
            return None
        slug = text[at + len(marker):].split("/")[0]
        if not slug:
            return None
        for team in self.teams.store.list():
            if team.slug == slug:
                return team.team_id
        return None
