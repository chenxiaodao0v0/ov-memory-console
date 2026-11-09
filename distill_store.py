"""提炼任务台账（SQLite）。

存在本地库里而不是浏览器 localStorage，解决三件事：
- 换浏览器/换机器还能看到历史
- 失败可精确追溯（参数、错误、任务 ID）
- 能查重：同一用户同一类型短时间内不重复跑

与 OpenViking 无关：这张表只记「我们发起了什么、结果如何」，
素材和产物始终在 OpenViking 侧，不复制、不暂存。
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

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
  created_at   TEXT NOT NULL,
  finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS ix_distill_user ON distill_runs(user_id, created_at DESC);
"""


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
    created_at: str
    finished_at: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "user_id": self.user_id, "category": self.category,
            "since": self.since, "until": self.until, "file_count": self.file_count,
            "task_id": self.task_id, "status": self.status,
            "adds": self.adds, "updates": self.updates, "deletes": self.deletes,
            "error": self.error, "instruction": self.instruction,
            "created_at": self.created_at, "finished_at": self.finished_at,
        }


class DistillStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, *, user_id: str, category: str, since: str | None,
               until: str | None, file_count: int, task_id: str | None,
               instruction: str | None) -> DistillRun:
        run = DistillRun(
            run_id=uuid.uuid4().hex, user_id=user_id, category=category,
            since=since, until=until, file_count=file_count, task_id=task_id,
            status=STATUS_PENDING, adds=0, updates=0, deletes=0,
            error=None, instruction=instruction, created_at=utc_now(), finished_at=None,
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO distill_runs (run_id, user_id, category, since, until, file_count,"
                " task_id, status, adds, updates, deletes, error, instruction, created_at, finished_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run.run_id, run.user_id, run.category, run.since, run.until, run.file_count,
                 run.task_id, run.status, 0, 0, 0, None, run.instruction, run.created_at, None),
            )
        return run

    def finish(self, run_id: str, *, status: str, adds: int = 0, updates: int = 0,
               deletes: int = 0, error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE distill_runs SET status=?, adds=?, updates=?, deletes=?, error=?,"
                " finished_at=? WHERE run_id=?",
                (status, adds, updates, deletes, (error or None), utc_now(), run_id),
            )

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

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> DistillRun:
        return DistillRun(
            run_id=row["run_id"], user_id=row["user_id"], category=row["category"],
            since=row["since"], until=row["until"], file_count=row["file_count"],
            task_id=row["task_id"], status=row["status"],
            adds=row["adds"], updates=row["updates"], deletes=row["deletes"],
            error=row["error"], instruction=row["instruction"],
            created_at=row["created_at"], finished_at=row["finished_at"],
        )
