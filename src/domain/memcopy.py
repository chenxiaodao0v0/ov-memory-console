"""团队记忆成品复制：把团队身份 commit 之后的产物直接写进成员个人记忆。

为什么不用「重放原材料」：
- 原材料重放要给每个成员各跑一次 OV 提炼，实测单次 12–96 s，成本随成员数线性放大；
- 而 commit 已经产出了提炼好的 markdown（会话归档里的 `memory_diff.json`），
  复制只是写文件 + 建索引，秒级、零 LLM 调用。

产物来源：`viking://user/<memory_user>/sessions/<sid>/history/archive_NNN/memory_diff.json`
  {"operations": {"adds": [{"uri","memory_type","after"}],
                  "updates": [{"uri","memory_type","before","after"}],
                  "deletes": [{"uri","memory_type","before"}]}}

落地位置：`viking://user/<member>/memories/团队/<team_code>/<相对路径>`
  - 相对路径保留团队侧的分类结构（cases/ / experiences/ / entities/ ...）；
  - 正文加来源头，避免个人 AI 把团队结论误当自己的经历；
  - 台账按 (team_id, source_uri, member) 记内容 hash，同内容不重复写。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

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

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_copy (
    team_id   TEXT NOT NULL,
    source_uri TEXT NOT NULL,
    member    TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    copied_at TEXT NOT NULL,
    PRIMARY KEY (team_id, source_uri, member)
);
"""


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
    return PRIVACY_TOKEN.sub("_", name)


class MemoryCopyStore:
    """成品复制台账：记录每个 (团队, 源记忆, 成员) 已复制到哪个内容版本。"""

    def __init__(self, db_path: str | Path) -> None:
        self.path = str(db_path)
        with self._connect() as conn:
            conn.execute(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def hash_of(self, team_id: str, source_uri: str, member: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT content_hash FROM memory_copy WHERE team_id=? AND source_uri=? AND member=?",
                (team_id, source_uri, member)).fetchone()
        return str(row["content_hash"]) if row else ""

    def hashes(self, team_id: str, member: str) -> dict[str, str]:
        """一次取出某成员已复制的全部内容指纹，避免上千次开关连接。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT source_uri, content_hash FROM memory_copy WHERE team_id=? AND member=?",
                (team_id, member)).fetchall()
        return {str(row["source_uri"]): str(row["content_hash"]) for row in rows}

    def record_many(self, entries: list[tuple[str, str, str, str]]) -> None:
        """批量落账：(team_id, source_uri, member, hash)，单事务。"""
        if not entries:
            return
        now = utc_now()
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO memory_copy"
                " (team_id, source_uri, member, content_hash, copied_at) VALUES (?,?,?,?,?)",
                [(t, u, m, h, now) for t, u, m, h in entries])

    def record(self, team_id: str, source_uri: str, member: str, digest: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO memory_copy"
                " (team_id, source_uri, member, content_hash, copied_at) VALUES (?,?,?,?,?)",
                (team_id, source_uri, member, digest, utc_now()))

    def forget(self, team_id: str, source_uri: str | None = None) -> int:
        sql = "DELETE FROM memory_copy WHERE team_id=?"
        args: tuple[Any, ...] = (team_id,)
        if source_uri:
            sql += " AND source_uri=?"
            args += (source_uri,)
        with self._connect() as conn:
            return conn.execute(sql, args).rowcount

    def rows_of(self, team_id: str) -> list[tuple[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT member, source_uri FROM memory_copy WHERE team_id=?", (team_id,)).fetchall()
        return [(str(row["member"]), str(row["source_uri"])) for row in rows]

    def depth(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT team_id, COUNT(*) AS n FROM memory_copy GROUP BY team_id")
        return {str(row["team_id"]): int(row["n"]) for row in rows}


class MemoryCopyService:
    """把团队 commit 产物复制到成员个人记忆。"""

    def __init__(self, client: OVClient, sync: Any, store: MemoryCopyStore, *,
                 copy_types: Iterable[str] = DEFAULT_COPY_TYPES,
                 parallel: int = 4) -> None:
        self.client = client
        self.sync = sync                      # 复用 sessions_of / members_of
        self.store = store
        self.copy_types = tuple(str(t).strip() for t in copy_types if str(t).strip())
        self.parallel = max(1, int(parallel))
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

    # ---------- 复制 ----------

    def _ops(self, diff: dict[str, Any]) -> list[dict[str, Any]]:
        operations = (diff or {}).get("operations") or {}
        out: list[dict[str, Any]] = []
        for kind in ("adds", "updates"):
            for item in operations.get(kind) or []:
                uri = str(item.get("uri") or "")
                if not uri or not item.get("after"):
                    continue
                relative = _relative(uri, "")
                kind_name = str(item.get("memory_type") or relative.split("/")[0])
                # profile 是成员自己的画像，团队版本写进去会覆盖真人画像，永久排除
                if relative.startswith("profile") or kind_name == "profile":
                    continue
                if self.copy_types and kind_name not in self.copy_types:
                    continue
                out.append({"kind": kind, "uri": uri, "text": str(item["after"])})
        return out

    def _dest(self, member: str, code: str, op: dict[str, Any] | None, relative: str) -> str:
        """标准类别目录 + 团队前缀文件名；cases 归并到 experiences（cases 不被召回）。"""
        kind = str((op or {}).get("memory_type") or relative.split("/")[0])
        category = CATEGORY_DIR.get(kind, "experiences")
        name = _clean_name(relative.rsplit("/", 1)[-1])
        return f"{DEST_ROOT.format(member=member, category=category)}/{code}-{name}"

    def copy_session(self, team: Any, session_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        """把一个会话的 commit 产物复制给团队所有成员。"""
        members = self.sync.members_of(team)
        result = {"session_id": session_id, "written": 0, "skipped": 0,
                  "failed": 0, "files": 0, "errors": []}
        if not members:
            return result
        archive = self.latest_archive(team, session_id)
        if not archive:
            return result
        ops = self._ops(self.diff_of(team, archive))
        result["files"] = len(ops)
        if not ops:
            return result
        known = {member: self.store.hashes(team.team_id, member) for member in members}
        pending: list[tuple[str, str, str, str]] = []
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        for op in ops:
            relative = _relative(op["uri"], team.memory_user)
            if not relative:
                continue
            content = _clean(op["text"])
            # 幂等指纹只认「团队内容」，不含复制时间，否则每轮都会被当成变更
            digest = _digest(f"{team.name}\n{op['uri']}\n{content}")
            body = PROVENANCE.format(team=team.name, source_uri=op["uri"], at=utc_now()) + content
            for member in members:
                if known[member].get(op["uri"]) == digest:
                    result["skipped"] += 1
                    continue
                if dry_run:
                    result["written"] += 1
                    continue
                dest = self._dest(member, code, op, relative)
                try:
                    self.client.write_text(self.client.user_key(member), dest, body)
                except OVError as exc:
                    result["failed"] += 1
                    result["errors"].append(f"{member} {relative}: {exc.message}")
                    continue
                pending.append((team.team_id, op["uri"], member, digest))
                known[member][op["uri"]] = digest
                result["written"] += 1
        if not dry_run:
            self.store.record_many(pending)
        return result

    def purge_team(self, team: Any, *, limit: int = 2000) -> dict[str, int]:
        """删团队前清掉成员空间里的成品副本，避免团队没了记忆还在。"""
        code = getattr(team, "memory_user", "") or getattr(team, "slug", "")
        removed = failed = 0
        for member, source_uri in self.store.rows_of(team.team_id)[:limit]:
            relative = _relative(source_uri, code)
            if not relative:
                continue
            dest = self._dest(member, code, None, relative)
            try:
                self.client.delete_path(self.client.user_key(member), dest)
                removed += 1
            except OVError:
                failed += 1
        self.store.forget(team.team_id)
        return {"removed_copies": removed, "failed_copies": failed}

    def run_round(self, teams: dict[str, Any], *, session_limit: int = 0,
                  dry_run: bool = False) -> dict[str, Any]:
        """一轮：团队 × 会话（每个会话一次性写给全部成员）。"""
        started = time.time()
        report: dict[str, Any] = {"mode": "products", "teams": sorted(teams),
                                  "sessions": 0, "files": 0, "copied": 0, "skipped": 0,
                                  "failed": 0, "errors": [], "dry_run": dry_run}
        jobs: list[tuple[Any, str]] = []
        for team in teams.values():
            sessions = self.sync.sessions_of(team)
            if session_limit > 0:
                sessions = sessions[:session_limit]
            jobs.extend((team, row["session_id"]) for row in sessions)
        report["sessions"] = len(jobs)
        if not jobs:
            report["elapsed_seconds"] = round(time.time() - started, 1)
            self.last_report = report
            return report

        lock = threading.Lock()

        def work(job: tuple[Any, str]) -> None:
            team, session_id = job
            try:
                one = self.copy_session(team, session_id, dry_run=dry_run)
            except Exception as exc:                      # 单会话失败不影响整轮
                with lock:
                    report["errors"].append(f"{session_id}: {str(exc)[:160]}")
                return
            with lock:
                for field in ("written", "skipped", "failed", "files"):
                    report["copied" if field == "written" else field] += one[field]
                report["errors"].extend(one["errors"])

        with ThreadPoolExecutor(max_workers=self.parallel, thread_name_prefix="memcopy") as pool:
            list(pool.map(work, jobs))

        report["elapsed_seconds"] = round(time.time() - started, 1)
        report["finished_at"] = utc_now()
        report["queue"] = self.store.depth()
        self.last_report = report
        return report
