"""提炼任务台账（SQLite）。

存在本地库里而不是浏览器 localStorage，解决三件事：
- 换浏览器/换机器还能看到历史
- 失败可精确追溯（参数、错误、任务 ID）
- 能查重：同一用户同一类型短时间内不重复跑

与 OpenViking 无关：这张表只记「我们发起了什么、结果如何」，
素材和产物始终在 OpenViking 侧，不复制、不暂存。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.core.sqliteutil import connect as sqlite_connect

TZ = timezone(timedelta(hours=8))

STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS distill_runs (
  run_id       TEXT PRIMARY KEY,
  user_id      TEXT NOT NULL,
  category     TEXT NOT NULL,
  since        TEXT,
  until        TEXT,
  file_count   INTEGER NOT NULL DEFAULT 0,
  task_id      TEXT,
  status       TEXT NOT NULL,
  adds         INTEGER NOT NULL DEFAULT 0,
  updates      INTEGER NOT NULL DEFAULT 0,
  deletes      INTEGER NOT NULL DEFAULT 0,
  error        TEXT,
  instruction  TEXT,
  output_uris  TEXT,
  added_uris   TEXT,
  updated_uris TEXT,
  published_team TEXT,
  published_uris TEXT,
  deleted_uris TEXT,
  scope_uris   TEXT,
  snapshot_dir TEXT,
  divergence_uris TEXT,
  created_at   TEXT NOT NULL,
  finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_distill_user ON distill_runs(user_id, created_at DESC);
"""


def _split_uris(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    return [str(x) for x in data] if isinstance(data, list) else []


def utc_now() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


@dataclass
class DistillRun:
    run_id: str
    user_id: str
    category: str
    since: str | None
    until: str | None
    file_count: int
    task_id: str | None
    status: str
    adds: int
    updates: int
    deletes: int
    error: str | None
    instruction: str | None
    output_uris: str | None
    created_at: str
    finished_at: str | None
    added_uris: str | None = None
    updated_uris: str | None = None
    deleted_uris: str | None = None
    scope_uris: str | None = None
    snapshot_dir: str | None = None
    divergence_uris: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "user_id": self.user_id, "category": self.category,
            "since": self.since, "until": self.until, "file_count": self.file_count,
            "task_id": self.task_id, "status": self.status,
            "adds": self.adds, "updates": self.updates, "deletes": self.deletes,
            "error": self.error, "instruction": self.instruction,
            "output_uris": _split_uris(self.output_uris),
            "added_uris": _split_uris(self.added_uris),
            "updated_uris": _split_uris(self.updated_uris),
            "deleted_uris": _split_uris(self.deleted_uris),
            "scope_uris": _split_uris(self.scope_uris),
            "snapshot_dir": self.snapshot_dir,
            "divergence_uris": _split_uris(self.divergence_uris),
            "created_at": self.created_at, "finished_at": self.finished_at,
        }


class DistillStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(distill_runs)").fetchall()}
            if "output_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN output_uris TEXT")
            if "added_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN added_uris TEXT")
            if "updated_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN updated_uris TEXT")
            if "published_team" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN published_team TEXT")
            if "published_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN published_uris TEXT")
            if "deleted_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN deleted_uris TEXT")
            if "scope_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN scope_uris TEXT")
            if "snapshot_dir" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN snapshot_dir TEXT")
            if "divergence_uris" not in cols:
                conn.execute("ALTER TABLE distill_runs ADD COLUMN divergence_uris TEXT")

    def _connect(self):
        """短连接：WAL + busy_timeout，用完自动关闭。"""
        return sqlite_connect(self.path, row_factory=sqlite3.Row)

    def create(self, *, user_id: str, category: str, since: str | None,
               until: str | None, file_count: int, task_id: str | None,
               instruction: str | None,
               scope_uris: list[str] | None = None,
               snapshot_dir: str | None = None) -> DistillRun:
        run = DistillRun(
            run_id=uuid.uuid4().hex, user_id=user_id, category=category,
            since=since, until=until, file_count=file_count, task_id=task_id,
            status=STATUS_PENDING, adds=0, updates=0, deletes=0,
            error=None, instruction=instruction, output_uris=None,
            created_at=utc_now(), finished_at=None,
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO distill_runs (run_id, user_id, category, since, until, file_count,"
                " task_id, status, adds, updates, deletes, error, instruction, created_at, finished_at,"
                " scope_uris, snapshot_dir)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run.run_id, run.user_id, run.category, run.since, run.until, run.file_count,
                 run.task_id, run.status, 0, 0, 0, None, run.instruction, run.created_at, None,
                 json.dumps(scope_uris, ensure_ascii=False) if scope_uris else None,
                 snapshot_dir),
            )
        return run

    def finish(self, run_id: str, *, status: str, adds: int = 0, updates: int = 0,
               deletes: int = 0, error: str | None = None,
               added_uris: list[str] | None = None,
               updated_uris: list[str] | None = None,
               deleted_uris: list[str] | None = None,
               finished_at: str | None = None) -> None:
        added = list(added_uris or [])
        updated = list(updated_uris or [])
        deleted = list(deleted_uris or [])
        union = added + updated
        with self._connect() as conn:
            conn.execute(
                "UPDATE distill_runs SET status=?, adds=?, updates=?, deletes=?, error=?,"
                " output_uris=?, added_uris=?, updated_uris=?, deleted_uris=?, finished_at=? WHERE run_id=?",
                (status, adds, updates, deletes, (error or None),
                 json.dumps(union, ensure_ascii=False) if union else None,
                 json.dumps(added, ensure_ascii=False) if added else None,
                 json.dumps(updated, ensure_ascii=False) if updated else None,
                 json.dumps(deleted, ensure_ascii=False) if deleted else None,
                 finished_at or utc_now(), run_id),
            )

    def mark_divergence(self, run_id: str, uris: list[str]) -> None:
        """记下本次提炼产出里带分歧标注的条目，供界面直接查询，不用再扫全库。"""
        with self._connect() as conn:
            conn.execute("UPDATE distill_runs SET divergence_uris=? WHERE run_id=?",
                         (json.dumps(uris, ensure_ascii=False) if uris else None, run_id))

    def all_divergence_uris(self, user_id: str) -> list[str]:
        """某用户历史上所有带分歧标注的产出 URI（去重）。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT divergence_uris FROM distill_runs WHERE user_id=?"
                " AND divergence_uris IS NOT NULL", (user_id,)).fetchall()
        seen: list[str] = []
        for row in rows:
            for uri in _split_uris(row["divergence_uris"]):
                if uri not in seen:
                    seen.append(uri)
        return seen

    def mark_published(self, run_id: str, team_id: str, team_name: str,
                       uris: list[str]) -> None:
        """记下本次产出发布到了哪个团队、哪些文件。"""
        with self._connect() as conn:
            conn.execute(
                "UPDATE distill_runs SET published_team=?, published_uris=? WHERE run_id=?",
                (f"{team_name}（{team_id}）",
                 json.dumps(uris, ensure_ascii=False) if uris else None, run_id),
            )

    def stale_pending(self, minutes: int = 3, limit: int = 10) -> list[dict[str, Any]]:
        """找出「还挂着 pending/running、但开始已超过 N 分钟」的记录。

        这些是前端关页面后没人轮询的遗留：任务其实早跑完了，账本却一直停在 pending。
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, user_id, task_id, created_at FROM distill_runs"
                " WHERE status IN ('pending','running') AND task_id IS NOT NULL"
                " ORDER BY created_at LIMIT ?",
                (limit,),
            ).fetchall()
        cutoff = datetime.now(TZ) - timedelta(minutes=minutes)
        out = []
        for row in rows:
            try:
                created = datetime.fromisoformat(row["created_at"])
            except ValueError:
                continue
            if created < cutoff:
                out.append(dict(row))
        return out

    def link_mapping_source(self, user_id: str) -> dict[str, list[str]] | None:
        """最近一次「既删又增」的运行，用于推断旧名→新名映射。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT deleted_uris, added_uris FROM distill_runs"
                " WHERE user_id=? AND status='completed'"
                " AND deleted_uris IS NOT NULL AND added_uris IS NOT NULL"
                " ORDER BY created_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if row is None:
            return None
        return {"deleted_uris": json.loads(row["deleted_uris"]),
                "added_uris": json.loads(row["added_uris"])}

    def get(self, run_id: str) -> DistillRun | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM distill_runs WHERE run_id=?", (run_id,)).fetchone()
        return self._row_to_run(row) if row else None

    def find_by_task(self, task_id: str) -> DistillRun | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM distill_runs WHERE task_id=? ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        return self._row_to_run(row) if row else None

    def recent(self, user_id: str | None = None, limit: int = 20) -> list[DistillRun]:
        sql = "SELECT * FROM distill_runs"
        params: list[Any] = []
        if user_id:
            sql += " WHERE user_id=?"
            params.append(user_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_run(r) for r in rows]

    def last_run_within(self, user_id: str, category: str, minutes: int) -> DistillRun | None:
        """查同一用户同一分类最近一次未超时完成/进行中的任务，用于防重复。"""
        cutoff = (datetime.now(TZ) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM distill_runs WHERE user_id=? AND category=? AND created_at>=?"
                " AND status IN (?,?) ORDER BY created_at DESC LIMIT 1",
                (user_id, category, cutoff, STATUS_PENDING, STATUS_RUNNING),
            ).fetchone()
        return self._row_to_run(row) if row else None

    def last_completed(self, user_id: str, category: str) -> "DistillRun | None":
        """最近一次「真正产出过」的提炼，作为增量基线。

        必须要求 adds+updates>0：某次跑了但没产出（模型判断无需整合）时，
        若把它的时间当作新基线，那批记忆就永远不会再被提炼。
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM distill_runs WHERE user_id=? AND category=? AND status=?"
                " AND (adds + updates) > 0 ORDER BY created_at DESC LIMIT 1",
                (user_id, category, STATUS_COMPLETED),
            ).fetchone()
        return self._row_to_run(row) if row else None

    def all_uris_by_kind(self, user_id: str) -> tuple[set[str], set[str]]:
        """返回 (新增过的 URI 集合, 仅被改写的 URI 集合)，跨所有分类。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT added_uris, updated_uris, output_uris FROM distill_runs"
                " WHERE user_id=? AND status=?",
                (user_id, STATUS_COMPLETED),
            ).fetchall()
        added: set[str] = set()
        updated: set[str] = set()
        legacy: set[str] = set()
        for row in rows:
            a = set(_split_uris(row["added_uris"]))
            u = set(_split_uris(row["updated_uris"]))
            if a or u:
                added |= a
                updated |= u
            else:
                legacy |= set(_split_uris(row["output_uris"]))
        # 新增过的一律算产物；其余（改写或旧记录）算改写
        return added, (updated | legacy) - added

    def all_output_uris(self, user_id: str, category: str) -> set[str]:
        """历史上所有产出的 URI，增量提炼时要排除它们（否则会把自己的产物当新记忆）。"""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT output_uris FROM distill_runs WHERE user_id=? AND category=?"
                " AND output_uris IS NOT NULL",
                (user_id, category),
            ).fetchall()
        out: set[str] = set()
        for row in rows:
            out.update(_split_uris(row[0]))
        return out

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> DistillRun:
        return DistillRun(
            run_id=row["run_id"], user_id=row["user_id"], category=row["category"],
            since=row["since"], until=row["until"], file_count=row["file_count"],
            task_id=row["task_id"], status=row["status"],
            adds=row["adds"], updates=row["updates"], deletes=row["deletes"],
            error=row["error"], instruction=row["instruction"],
            output_uris=row["output_uris"],
            created_at=row["created_at"], finished_at=row["finished_at"],
            added_uris=row["added_uris"] if "added_uris" in row.keys() else None,
            updated_uris=row["updated_uris"] if "updated_uris" in row.keys() else None,
            deleted_uris=row["deleted_uris"] if "deleted_uris" in row.keys() else None,
            scope_uris=row["scope_uris"] if "scope_uris" in row.keys() else None,
            snapshot_dir=row["snapshot_dir"] if "snapshot_dir" in row.keys() else None,
            divergence_uris=row["divergence_uris"] if "divergence_uris" in row.keys() else None,
        )
