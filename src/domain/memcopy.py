"""团队记忆成品复制：把团队身份 commit 之后的产物直接写进成员个人记忆。

为什么不用「重放原材料」：
- 原材料重放要给每个成员各跑一次 OV 提炼，实测单次 12–96 s，成本随成员数线性放大；
- 而 commit 已经产出了提炼好的 markdown（会话归档里的 `memory_diff.json`），
  复制只是写文件 + 建索引，秒级、零 LLM 调用。

产物来源：`viking://user/<memory_user>/sessions/<sid>/history/archive_NNN/memory_diff.json`
  {"extracted_at": "...",
   "operations": {"adds": [{"uri","memory_type","after"}],
                  "updates": [{"uri","memory_type","before","after"}],
                  "deletes": [{"uri","memory_type","before"}]}}

一轮分三段（见 docs/团队记忆治理实施方案.md）：
  1. 并行读：所有会话的 memory_diff.json
  2. 合并：按 uri 只保留 extracted_at 最新的一条操作（先 add 后 delete 则最终是删除）
  3. 并行写：一个 uri 只写一次，写给团队全部成员；删除类操作同步删成员副本
最后按成员做一次上限淘汰（留墓碑，避免“删掉又被下一轮写回来”的振荡）。

落地位置：`viking://user/<member>/memories/<category>/<team_code>-<文件名>`
  - 只落 gateway 召回认可的标准类别目录；
  - 正文加来源头，避免个人 AI 把团队结论误当自己的经历；
  - 台账按 (team_id, source_uri, member) 记内容指纹 + 源时间戳，同版本不重复写。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from src.core.sqliteutil import connect as sqlite_connect
from src.core.ovclient import OVClient, OVError, utc_now

# 默认只复制「结论型」记忆，过程类（trajectories / events）噪音大，默认不搬
DEFAULT_COPY_TYPES = ("cases", "experiences", "entities")
MEM_DIR = "memories"
# gateway 召回只认标准类别目录（allowed: events/entities/preferences/experiences/resources/skills），
# 自定义目录（如 memories/团队/...）文件在、搜索能查到，但永不注入对话。
# 注意：cases 保留原类别——官方设定里 cases 是「具体问题情境 + 解决方式」的案例库，
# 不占配额桶（检索范围是 memory root，报表归 catch-all "memories"），
# 用途是「遇到类似问题时参考」，靠按需 search 命中，而不是自动注入。
CATEGORY_DIR = {"cases": "cases", "experiences": "experiences", "entities": "entities"}
DEST_ROOT = "viking://user/{member}/memories/{category}"
ARCHIVE_DIR = "viking://user/{user}/sessions/{sid}/history"
PRIVACY_TOKEN = re.compile(r"\{\{ov_privacy:[^}]*\}\}")
PROVENANCE = "> 来源：团队「{team}」· {source_uri}\n> 由控制台复制于 {at}\n\n"

# 副本上限默认不设（0 = 不限制）：存储按无界设计，团队记忆只增不删，除非源文件消失（reconcile）。
# 保留可选上限，供磁盘或检索质量出现问题时临时收紧；cases 按需检索、量小，永不参与淘汰。
PRUNE_EXEMPT_TYPES = ("cases",)
DEFAULT_PER_MEMBER_LIMIT = 0
DEFAULT_PRUNE_BATCH = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_copy (
    team_id   TEXT NOT NULL,
    source_uri TEXT NOT NULL,
    member    TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    copied_at TEXT NOT NULL,
    source_ts TEXT NOT NULL DEFAULT '',
    state     TEXT NOT NULL DEFAULT 'active',
    PRIMARY KEY (team_id, source_uri, member)
);
"""

# 高频查询走 (team_id, member)：主键前缀是 team_id，member 在后面用不上，补一个覆盖索引
INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_copy_member ON memory_copy(team_id, member, state)",
)

# 老库补列（可重复执行）
MIGRATIONS = (
    ("source_ts", "ALTER TABLE memory_copy ADD COLUMN source_ts TEXT NOT NULL DEFAULT ''"),
    ("state", "ALTER TABLE memory_copy ADD COLUMN state TEXT NOT NULL DEFAULT 'active'"),
)


def _norm_ts(value: Any) -> str:
    """把 2026-11-17T10:11:59.000Z / +00:00 之类统一成可比较的 YYYY-MM-DDTHH:MM:SS。"""
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("Z", "").replace("+00:00", "")
    return text[:19]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _relative(uri: str, memory_user: str) -> str:
    """viking://user/X/memories/cases/a.md → cases/a.md"""
    prefix = f"viking://user/{memory_user}/memories/"
    return uri[len(prefix):] if uri.startswith(prefix) else uri.rsplit("/memories/", 1)[-1]


def _clean(text: str) -> str:
    """抹掉指向团队隐私字段的占位符：成员空间解析不了，还会泄露结构。"""
    return PRIVACY_TOKEN.sub("[私有内容已隐去]", text or "")


def _clean_name(name: str) -> str:
    """落盘文件名规范化。

    OV 在写文件时会把空格转成下划线（实测：源 `broken pipe排查.md` 落盘为
    `broken_pipe排查.md`）。这里先做同样的转换，否则「按 URI 推算的目标名」和
    「目录里真实的名字」对不上，会引发「回填 → 当孤儿删掉 → 再回填」的振荡。
    """
    name = PRIVACY_TOKEN.sub("_", name)
    return re.sub(r"\s+", "_", name.strip())


def merge_ops(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 uri 只保留最新一条操作（纯函数，便于单测）。

    排序键：(ts, rank)。ts 取 memory_diff.json 的 extracted_at，
    rank 取归档序号，用于同一秒内多次提取时的兜底排序。
    这样「会话 A 早先 add、会话 B 后来 delete」合并后就是 delete。
    """
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in entries:
        key = (str(entry.get("team_id") or ""), str(entry.get("uri") or ""))
        current = best.get(key)
        if current is None or (entry.get("ts") or "", entry.get("rank") or 0) > \
                (current.get("ts") or "", current.get("rank") or 0):
            best[key] = entry
    return list(best.values())


class MemoryCopyStore:
    """成品复制台账：记录每个 (团队, 源记忆, 成员) 的版本、状态与源时间戳。"""

    def __init__(self, db_path: str | Path) -> None:
        self.path = str(db_path)
        with self._connect() as conn:
            conn.execute(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(memory_copy)")}
            for column, statement in MIGRATIONS:
                if column not in columns:
                    conn.execute(statement)
            for statement in INDEXES:
                conn.execute(statement)

    @contextmanager
    def _connect(self):
        """短连接：WAL + busy_timeout，用完自动关闭。"""
        with sqlite_connect(self.path, row_factory=sqlite3.Row) as conn:
            yield conn

    def hash_of(self, team_id: str, source_uri: str, member: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT content_hash FROM memory_copy WHERE team_id=? AND source_uri=? AND member=?",
                (team_id, source_uri, member)).fetchone()
        return str(row["content_hash"]) if row else ""

    def states(self, team_id: str, member: str) -> dict[str, dict[str, str]]:
        """一次取出某成员在该团队的全部台账行：uri → {hash, state, source_ts}。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_uri, content_hash, state, source_ts FROM memory_copy"
                " WHERE team_id=? AND member=?", (team_id, member)).fetchall()
        return {str(row["source_uri"]): {"hash": str(row["content_hash"]),
                                         "state": str(row["state"]),
                                         "source_ts": str(row["source_ts"])} for row in rows}

    def hashes(self, team_id: str, member: str) -> dict[str, str]:
        return {uri: row["hash"] for uri, row in self.states(team_id, member).items()}

    def record_many(self, entries: list[tuple[str, str, str, str, str, str]]) -> None:
        """批量落账：(team_id, source_uri, member, hash, source_ts, state)，单事务。"""
        if not entries:
            return
        now = utc_now()
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO memory_copy"
                " (team_id, source_uri, member, content_hash, copied_at, source_ts, state)"
                " VALUES (?,?,?,?,?,?,?)",
                [(t, u, m, h, now, ts, st) for t, u, m, h, ts, st in entries])

    def record(self, team_id: str, source_uri: str, member: str, digest: str,
               source_ts: str = "", state: str = "active") -> None:
        self.record_many([(team_id, source_uri, member, digest, source_ts, state)])

    def forget(self, team_id: str, source_uri: str | None = None) -> int:
        sql = "DELETE FROM memory_copy WHERE team_id=?"
        args: tuple[Any, ...] = (team_id,)
        if source_uri:
            sql += " AND source_uri=?"
            args += (source_uri,)
        with self._connect() as conn:
            return conn.execute(sql, args).rowcount

    def forget_one(self, team_id: str, source_uri: str, member: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM memory_copy WHERE team_id=? AND source_uri=? AND member=?",
                (team_id, source_uri, member))

    def forget_member(self, team_id: str, member: str) -> int:
        with self._connect() as conn:
            return conn.execute(
                "DELETE FROM memory_copy WHERE team_id=? AND member=?", (team_id, member)).rowcount

    def rows_of(self, team_id: str) -> list[tuple[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT member, source_uri FROM memory_copy WHERE team_id=?", (team_id,)).fetchall()
        return [(str(row["member"]), str(row["source_uri"])) for row in rows]

    def rows_of_member(self, team_id: str, member: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_uri FROM memory_copy WHERE team_id=? AND member=?",
                (team_id, member)).fetchall()
        return [str(row["source_uri"]) for row in rows]

    def oldest_active(self, team_id: str, member: str, count: int,
                      exempt: Iterable[str] = PRUNE_EXEMPT_TYPES) -> list[str]:
        """取最旧的 active 行（按 copied_at），排除豁免类别。"""
        clause = " AND ".join(f"source_uri NOT LIKE '%/memories/{kind}/%'" for kind in exempt)
        sql = ("SELECT source_uri FROM memory_copy"
               " WHERE team_id=? AND member=? AND state='active'")
        if clause:
            sql += " AND " + clause
        sql += " ORDER BY copied_at ASC, source_uri ASC LIMIT ?"
        with self._connect() as conn:
            rows = conn.execute(sql, (team_id, member, max(0, int(count)))).fetchall()
        return [str(row["source_uri"]) for row in rows]

    def count_active(self, team_id: str, member: str,
                     exempt: Iterable[str] = PRUNE_EXEMPT_TYPES) -> int:
        """统计可淘汰的 active 条目（豁免类别不计入上限）。"""
        clause = " AND ".join(f"source_uri NOT LIKE '%/memories/{kind}/%'" for kind in exempt)
        sql = ("SELECT COUNT(*) AS n FROM memory_copy"
               " WHERE team_id=? AND member=? AND state='active'")
        if clause:
            sql += " AND " + clause
        with self._connect() as conn:
            row = conn.execute(sql, (team_id, member)).fetchone()
        return int(row["n"]) if row else 0

    def mark_pruned(self, team_id: str, member: str, uris: list[str]) -> None:
        """标墓碑：不删行，保留内容指纹，避免下一轮把同一版本重新写回来。"""
        if not uris:
            return
        with self._connect() as conn:
            conn.executemany(
                "UPDATE memory_copy SET state='pruned'"
                " WHERE team_id=? AND member=? AND source_uri=?",
                [(team_id, member, uri) for uri in uris])

    def depth(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT team_id, COUNT(*) AS n FROM memory_copy WHERE state='active' GROUP BY team_id"
            ).fetchall()
        return {str(row["team_id"]): int(row["n"]) for row in rows}


class MemoryCopyService:
    """把团队 commit 产物复制到成员个人记忆（读 → 合并 → 写 → 淘汰）。"""

    def __init__(self, client: OVClient, sync: Any, store: MemoryCopyStore, *,
                 copy_types: Iterable[str] = DEFAULT_COPY_TYPES,
                 parallel: int = 4,
                 per_member_limit: int = DEFAULT_PER_MEMBER_LIMIT,
                 prune_batch: int = DEFAULT_PRUNE_BATCH,
                 retention_days: int = 0) -> None:
        self.client = client
        self.sync = sync                      # 复用 sessions_of / members_of
        self.store = store
        self.copy_types = tuple(str(t).strip() for t in copy_types if str(t).strip())
        self.parallel = max(1, int(parallel))
        self.per_member_limit = max(0, int(per_member_limit))
        self.prune_batch = max(1, int(prune_batch))
        self.retention_days = max(0, int(retention_days))
        self.last_report: dict[str, Any] = {}

    # ---------- 产物发现 ----------

    def latest_archive(self, team: Any, session_id: str) -> str:
        user = team.memory_user
        base = ARCHIVE_DIR.format(user=user, sid=session_id)
        try:
            nodes = self.client.list_tree(self.client.user_key(user), base)
        except OVError:
            return ""
        best, best_no = "", -1
        for node in nodes:
            rel = str(node.get("rel_path") or node.get("uri") or "")
            match = re.search(r"archive_(\d+)", rel)
            if match and int(match.group(1)) > best_no:
                best_no, best = int(match.group(1)), f"{base}/archive_{match.group(1)}"
        return best

    def diff_of(self, team: Any, archive_uri: str) -> dict[str, Any]:
        if not archive_uri:
            return {}
        key = self.client.user_key(team.memory_user)
        try:
            raw = self.client._request("GET", "/api/v1/content/read", key,
                                       params={"uri": f"{archive_uri}/memory_diff.json"})
        except OVError:
            return {}
        try:
            return json.loads(raw) if isinstance(raw, str) else (raw or {})
        except ValueError:
            return {}

    # ---------- 操作展开 ----------

    def _ops(self, diff: dict[str, Any], *, team_id: str, rank: int = 0) -> list[dict[str, Any]]:
        """把一份 diff 展开成操作列表（含删除），带排序键 ts/rank。"""
        operations = (diff or {}).get("operations") or {}
        ts = str((diff or {}).get("extracted_at") or "")
        out: list[dict[str, Any]] = []
        for kind in ("adds", "updates", "deletes"):
            for item in operations.get(kind) or []:
                uri = str(item.get("uri") or "")
                if not uri:
                    continue
                relative = _relative(uri, "")
                memory_type = str(item.get("memory_type") or relative.split("/")[0])
                # profile 是成员自己的画像，团队版本写进去会覆盖真人画像，永久排除
                if relative.startswith("profile") or memory_type == "profile":
                    continue
                if self.copy_types and memory_type not in self.copy_types:
                    continue
                deleting = kind == "deletes"
                if not deleting and not item.get("after"):
                    continue
                out.append({"team_id": team_id, "uri": uri,
                            "kind": "delete" if deleting else "write",
                            "memory_type": memory_type,
                            "text": "" if deleting else str(item["after"]),
                            "ts": ts, "rank": int(rank)})
        return out

    def collect_entries(self, team: Any, session_ids: list[str]) -> list[dict[str, Any]]:
        """阶段一：并行读各会话的 diff，展开成操作列表。"""
        lock = threading.Lock()
        entries: list[dict[str, Any]] = []
        errors: list[str] = []

        def one(session_id: str) -> None:
            try:
                archive = self.latest_archive(team, session_id)
                if not archive:
                    return
                rank = int(re.search(r"archive_(\d+)", archive).group(1)) \
                    if re.search(r"archive_(\d+)", archive) else 0
                ops = self._ops(self.diff_of(team, archive), team_id=team.team_id, rank=rank)
            except Exception as exc:                  # 单会话失败不影响整轮
                with lock:
                    errors.append(f"{session_id}: {str(exc)[:160]}")
                return
            with lock:
                entries.extend(ops)

        if not session_ids:
            return entries
        with ThreadPoolExecutor(max_workers=self.parallel, thread_name_prefix="memcopy-read") as pool:
            list(pool.map(one, session_ids))
        if errors:
            self.last_report.setdefault("errors", []).extend(errors)
        return entries

    # ---------- 落盘 ----------

    def _dest(self, member: str, code: str, memory_type: str, relative: str) -> str:
        """标准类别目录 + 团队前缀文件名。

        类别以「源文件实际所在目录」为准：diff 里的 memory_type 偶尔和真实路径不一致，
        按 memory_type 落盘会让同一份记忆出现在两个类别里。
        """
        by_path = relative.split("/")[0]
        category = CATEGORY_DIR.get(by_path) or CATEGORY_DIR.get(memory_type, "experiences")
        name = _clean_name(relative.rsplit("/", 1)[-1])
        return f"{DEST_ROOT.format(member=member, category=category)}/{code}-{name}"

    def _write_one(self, team: Any, op: dict[str, Any], member: str, code: str,
                   known: dict[str, dict[str, str]]) -> tuple[str, tuple[str, str, str, str, str, str] | None]:
        """写一份产物给一个成员；返回 (动作, 待落账行)。"""
        relative = _relative(op["uri"], team.memory_user)
        if not relative:
            return "skip", None
        content = _clean(op["text"])
        # 幂等指纹只认「团队内容」，不含复制时间，否则每轮都会被当成变更
        digest = _digest(f"{team.name}\n{op['uri']}\n{content}")
        row = known.get(op["uri"]) or {}
        if row.get("hash") == digest and row.get("state") == "pruned":
            return "skip", None            # 这一版已淘汰，不再回流（墓碑）
        if row.get("hash") == digest:
            return "skip", None            # 已是当前版本
        if row.get("source_ts") and op["ts"] and row["source_ts"] > op["ts"]:
            return "skip", None            # 库里更新，不能拿旧的覆盖
        body = PROVENANCE.format(team=team.name, source_uri=op["uri"], at=utc_now()) + content
        dest = self._dest(member, code, op["memory_type"], relative)
        try:
            self.client.write_text(self.client.user_key(member), dest, body)
        except OVError as exc:
            raise OVError(exc.status, f"{member} {relative}: {exc.message}") from exc
        known[op["uri"]] = {"hash": digest, "state": "active", "source_ts": op["ts"]}
        return "copied", (team.team_id, op["uri"], member, digest, op["ts"], "active")

    def _delete_one(self, team: Any, op: dict[str, Any], member: str, code: str,
                    known: dict[str, dict[str, str]]) -> str:
        if op["uri"] not in known:
            return "skip"                  # 没复制过，不用删
        relative = _relative(op["uri"], team.memory_user)
        if not relative:
            return "skip"
        dest = self._dest(member, code, op["memory_type"], relative)
        try:
            self.client.delete_path(self.client.user_key(member), dest)
        except OVError as exc:
            if getattr(exc, "status", 0) != 404:
                raise OVError(exc.status, f"{member} {relative}: {exc.message}") from exc
        self.store.forget_one(team.team_id, op["uri"], member)
        known.pop(op["uri"], None)
        return "deleted"

    def apply_ops(self, team: Any, ops: list[dict[str, Any]], *,
                  dry_run: bool = False) -> dict[str, Any]:
        """阶段三：每条操作写给团队全部成员（一个 uri 只写一次）。"""
        result = {"copied": 0, "skipped": 0, "deleted": 0, "failed": 0, "errors": []}
        members = self.sync.members_of(team)
        if not members or not ops:
            return result
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        known = {member: self.store.states(team.team_id, member) for member in members}
        pending: list[tuple[str, str, str, str, str, str]] = []
        for op in ops:
            for member in members:
                try:
                    if op["kind"] == "delete":
                        action = self._delete_one(team, op, member, code, known[member])
                        result["deleted" if action == "deleted" else "skipped"] += 1
                    else:
                        if dry_run:
                            result["copied"] += 1
                            continue
                        action, row = self._write_one(team, op, member, code, known[member])
                        result["copied" if action == "copied" else "skipped"] += 1
                        if row:
                            pending.append(row)
                except OVError as exc:
                    result["failed"] += 1
                    result["errors"].append(str(exc.message)[:200])
        if not dry_run:
            self.store.record_many(pending)
        return result

    def alive_uris(self, team: Any) -> dict[str, str] | None:
        """团队空间 memories 下现存的文件：uri → modTime；列不出来返回 None。"""
        try:
            nodes = self.client.list_tree(self.client.user_key(team.memory_user),
                                          f"viking://user/{team.memory_user}/memories")
        except OVError:
            return None
        return {str(node.get("uri")): _norm_ts(node.get("modTime"))
                for node in nodes if node.get("uri") and not node.get("isDir")}

    def reconcile(self, team: Any, *, alive: set[str] | None = None,
                  dry_run: bool = False) -> dict[str, int]:
        """以团队空间实际文件集为准对账：源文件没了，就删成员副本。

        覆盖三种情况：手工在团队空间删文件、删除发生在更早的归档（我们只读最新归档）、
        记忆被重命名/重组导致旧 uri 消失。
        """
        result = {"reconciled": 0, "reconcile_failed": 0}
        alive_now = alive if alive is not None else self.alive_uris(team)
        if not alive_now:
            return result                      # 列不出来或空目录：宁可不动
        alive = alive_now.keys()

        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        members = set(self.sync.members_of(team))
        gone = [(member, uri) for member, uri in self.store.rows_of(team.team_id)
                if member in members and uri not in alive]
        for member, uri in gone:
            relative = _relative(uri, code)
            if not relative:
                continue
            dest = self._dest(member, code, relative.split("/")[0], relative)
            try:
                if not dry_run:
                    try:
                        self.client.delete_path(self.client.user_key(member), dest)
                    except OVError as exc:
                        if getattr(exc, "status", 0) != 404:
                            raise
                    self.store.forget_one(team.team_id, uri, member)
                result["reconciled"] += 1
            except OVError:
                result["reconcile_failed"] += 1
        return result

    def member_files(self, member: str, code: str) -> set[str]:
        """成员三个类别目录下、带团队前缀的文件：`类别/文件名` 集合。"""
        names: set[str] = set()
        for category in set(CATEGORY_DIR.values()):
            try:
                nodes = self.client.list_tree(self.client.user_key(member),
                                              f"viking://user/{member}/memories/{category}")
            except OVError:
                continue
            for node in nodes:
                name = str(node.get("uri") or "").rsplit("/", 1)[-1]
                if not node.get("isDir") and name.startswith(f"{code}-"):
                    names.add(f"{category}/{name}")
        return names

    def backfill(self, team: Any, *, alive: dict[str, str] | None = None,
                 dry_run: bool = False) -> dict[str, int]:
        """给「台账里还没有这份文件」的成员补历史副本。

        解决两个场景：① 晚加入的成员拿不到「最新归档里已不再提及」的历史产物；
        ② 加入后中间漏掉的个别文件。判据是「团队空间现存 − 该成员台账」，
        不必回扫全部归档（团队记忆本身都来自 commit）。
        """
        result = {"backfilled": 0, "backfill_failed": 0}
        members = self.sync.members_of(team)
        if not members:
            return result
        alive_now = alive if alive is not None else self.alive_uris(team)
        if not alive_now:
            return result
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        candidates: dict[str, tuple[str, str, str]] = {}
        for uri, mod in alive_now.items():
            relative = _relative(uri, team.memory_user)
            if not relative.endswith(".md"):
                continue
            kind = relative.split("/")[0]
            if kind not in CATEGORY_DIR:       # 只补我们确实会复制的三类
                continue
            if relative.startswith("profile"):
                continue
            candidates[uri] = (relative, kind, mod)
        if not candidates:
            return result

        for member in members:
            known = self.store.states(team.team_id, member)
            present = self.member_files(member, code)
            missing = []
            for uri, (rel, kind, mod) in candidates.items():
                name = f"{code}-{_clean_name(rel.rsplit('/', 1)[-1])}"
                slot = f"{CATEGORY_DIR[kind]}/{name}"
                if uri in known and slot in present:
                    continue                  # 台账有、文件在正确类别 → 正常
                missing.append((uri, rel, kind, mod))   # 缺台账、缺文件或类别错位都要补
            if not missing:
                continue
            records: list[tuple[str, str, str, str, str, str]] = []
            for uri, relative, kind, mod in missing:
                try:
                    raw = self.client.read_content(team.memory_user, uri)
                except OVError:
                    result["backfill_failed"] += 1
                    continue
                content = _clean(raw if isinstance(raw, str) else str(raw))
                digest = _digest(f"{team.name}\n{uri}\n{content}")
                dest = self._dest(member, code, kind, relative)
                if not dry_run:
                    body = PROVENANCE.format(team=team.name, source_uri=uri, at=utc_now()) + content
                    try:
                        self.client.write_text(self.client.user_key(member), dest, body)
                    except OVError:
                        result["backfill_failed"] += 1
                        continue
                    records.append((team.team_id, uri, member, digest, mod, "active"))
                result["backfilled"] += 1
            if records:
                self.store.record_many(records)
        return result

    def clean_orphans(self, team: Any, *, alive: dict[str, str] | None = None,
                      dry_run: bool = False) -> dict[str, int]:
        """清掉成员侧「团队前缀但团队空间已没有对应源」的副本（含类别错位的残留）。

        只处理带 `<团队标识>-` 前缀的文件，且团队记忆目录必须可读，避免误删。
        """
        result = {"orphans_removed": 0, "orphan_failed": 0}
        alive_now = alive if alive is not None else self.alive_uris(team)
        if not alive_now:
            return result
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        expect: set[str] = set()
        for uri in alive_now:
            relative = _relative(uri, team.memory_user)
            category = relative.split("/")[0]
            if category not in CATEGORY_DIR or not relative.endswith(".md"):
                continue
            name = f"{code}-{_clean_name(relative.rsplit('/', 1)[-1])}"
            expect.add(f"{CATEGORY_DIR[category]}/{name}")

        for member in self.sync.members_of(team):
            rows = self.store.rows_of_member(team.team_id, member)
            for category in set(CATEGORY_DIR.values()):
                try:
                    nodes = self.client.list_tree(self.client.user_key(member),
                                                  f"viking://user/{member}/memories/{category}")
                except OVError:
                    continue
                for node in nodes:
                    name = str(node.get("uri") or "").rsplit("/", 1)[-1]
                    if node.get("isDir") or not name.startswith(f"{code}-"):
                        continue
                    if f"{category}/{name}" in expect:
                        continue
                    dest = f"viking://user/{member}/memories/{category}/{name}"
                    if not dry_run:
                        try:
                            self.client.delete_path(self.client.user_key(member), dest)
                        except OVError as exc:
                            if getattr(exc, "status", 0) != 404:
                                result["orphan_failed"] += 1
                                continue
                        for uri in rows:                      # 清掉对应的台账行
                            rel = _relative(uri, team.memory_user)
                            if f"{code}-{_clean_name(rel.rsplit('/', 1)[-1])}" == name:
                                self.store.forget_one(team.team_id, uri, member)
                    result["orphans_removed"] += 1
        return result

    def prune(self, team: Any, *, dry_run: bool = False) -> dict[str, int]:
        """超上限时淘汰最旧副本（留墓碑，避免下一轮重新写回）。"""
        result = {"pruned": 0, "failed": 0}
        if self.per_member_limit <= 0:
            return result
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        for member in self.sync.members_of(team):
            excess = self.store.count_active(team.team_id, member) - self.per_member_limit
            if excess <= 0:
                continue
            uris = self.store.oldest_active(team.team_id, member, min(excess, self.prune_batch))
            for uri in uris:
                memory_type = _relative(uri, team.memory_user).split("/")[0]
                relative = _relative(uri, team.memory_user)
                dest = self._dest(member, code, memory_type, relative)
                try:
                    if not dry_run:
                        self.client.delete_path(self.client.user_key(member), dest)
                except OVError as exc:
                    if getattr(exc, "status", 0) != 404:
                        result["failed"] += 1
                        continue
                if not dry_run:
                    self.store.mark_pruned(team.team_id, member, [uri])
                result["pruned"] += 1
        return result

    # ---------- 兼容入口 ----------

    def copy_session(self, team: Any, session_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        """单会话复制（保留给调试与旧调用方）。"""
        entries = self.collect_entries(team, [session_id])
        ops = merge_ops(entries)
        one = self.apply_ops(team, ops, dry_run=dry_run)
        return {"session_id": session_id, "written": one["copied"], "skipped": one["skipped"],
                "failed": one["failed"], "files": len(ops), "errors": one["errors"]}

    def purge_team(self, team: Any, *, limit: int = 2000) -> dict[str, int]:
        """删团队前清掉成员空间里的成品副本，避免团队没了记忆还在。"""
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        removed = failed = 0
        for member, source_uri in self.store.rows_of(team.team_id)[:limit]:
            memory_type = _relative(source_uri, code).split("/")[0]
            relative = _relative(source_uri, code)
            if not relative:
                continue
            dest = self._dest(member, code, memory_type, relative)
            try:
                self.client.delete_path(self.client.user_key(member), dest)
                removed += 1
            except OVError:
                failed += 1
        self.store.forget(team.team_id)
        return {"removed_copies": removed, "failed_copies": failed}

    def purge_member(self, team: Any, member: str) -> dict[str, int]:
        """成员离开团队时清掉他空间里的团队副本。

        两条路都走：① 按台账删（知道源 URI 的）；② 按文件名前缀兜底扫三个类别目录，
        清掉「台账早就没有、但文件还在」的历史残留——只认可信的团队前缀，不动成员自己的记忆。
        """
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        removed = failed = 0
        for source_uri in self.store.rows_of_member(team.team_id, member):
            relative = _relative(source_uri, code)
            if not relative:
                continue
            memory_type = relative.split("/")[0]
            dest = self._dest(member, code, memory_type, relative)
            try:
                self.client.delete_path(self.client.user_key(member), dest)
                removed += 1
            except OVError as exc:
                if getattr(exc, "status", 0) != 404:
                    failed += 1
        # 前缀兜底：台账缺行的历史副本也要清干净
        for category in set(CATEGORY_DIR.values()):
            try:
                nodes = self.client.list_tree(self.client.user_key(member),
                                              f"viking://user/{member}/memories/{category}")
            except OVError:
                continue
            for node in nodes:
                name = str(node.get("uri") or "").rsplit("/", 1)[-1]
                if node.get("isDir") or not name.startswith(f"{code}-"):
                    continue
                dest = f"viking://user/{member}/memories/{category}/{name}"
                try:
                    self.client.delete_path(self.client.user_key(member), dest)
                    removed += 1
                except OVError as exc:
                    if getattr(exc, "status", 0) != 404:
                        failed += 1
        self.store.forget_member(team.team_id, member)
        return {"removed_copies": removed, "failed_copies": failed}

    # ---------- 一轮 ----------

    def run_round(self, teams: dict[str, Any], *, session_limit: int = 0,
                  dry_run: bool = False) -> dict[str, Any]:
        """一轮：读 → 合并 → 写 → 淘汰。"""
        started = time.time()
        report: dict[str, Any] = {"mode": "products", "teams": sorted(teams), "sessions": 0,
                                  "files": 0, "deduped": 0, "copied": 0, "skipped": 0,
                                  "deleted": 0, "reconciled": 0, "stale_ops": 0, "backfilled": 0, "orphans_removed": 0, "pruned": 0, "failed": 0, "errors": [],
                                  "dry_run": dry_run}
        session_total = 0
        for team in teams.values():
            sessions = self.sync.sessions_of(team)
            if session_limit > 0:
                sessions = sessions[:session_limit]
            session_total += len(sessions)
            entries = self.collect_entries(team, [row["session_id"] for row in sessions])
            ops = merge_ops(entries)
            report["deduped"] += max(0, len(entries) - len(ops))
            # 团队空间里已经不存在的源文件：不写，直接算作过期操作（否则写完又要被对账删掉）
            alive = self.alive_uris(team)
            if alive:
                stale = [op for op in ops if op["kind"] == "write" and op["uri"] not in alive]
                if stale:
                    report["stale_ops"] += len(stale)
                    ops = [op for op in ops if op not in stale]
            report["files"] += len(ops)
            one = self.apply_ops(team, ops, dry_run=dry_run)
            for field in ("copied", "skipped", "deleted", "failed"):
                report[field] += one[field]
            report["errors"].extend(one["errors"])
            if not dry_run:
                orphans = self.clean_orphans(team, alive=alive)
                report["orphans_removed"] += orphans["orphans_removed"]
                if orphans["orphan_failed"]:
                    report["errors"].append(f"{team.team_id} 孤儿清理失败 {orphans['orphan_failed']} 条")
                back = self.backfill(team, alive=alive)
                report["backfilled"] += back["backfilled"]
                if back["backfill_failed"]:
                    report["errors"].append(f"{team.team_id} 回填失败 {back['backfill_failed']} 条")
                rec = self.reconcile(team, alive=alive)
                report["reconciled"] += rec["reconciled"]
                if rec["reconcile_failed"]:
                    report["errors"].append(f"{team.team_id} 对账删除失败 {rec['reconcile_failed']} 条")
                pruned = self.prune(team)
                report["pruned"] += pruned["pruned"]
                if pruned["failed"]:
                    report["errors"].append(f"{team.team_id} 淘汰失败 {pruned['failed']} 条")
        report["sessions"] = session_total
        report["elapsed_seconds"] = round(time.time() - started, 1)
        report["finished_at"] = utc_now()
        report["queue"] = self.store.depth()
        self.last_report = report
        return report
