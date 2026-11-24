"""租户记忆归集 · 批次账本

**为什么需要这份账本**：界面上有个「归集并写入」按钮，写进去的东西必须能撤回来。
源记忆不会被动，但副本一旦写进租户共享空间，撤不回来就是个风险敞口。

**为什么不从目录反推该删什么**：租户目录里混着多个批次的产物、
也可能有人手工放进去的文件。靠遍历目录猜「哪些是这次写的」迟早误删。
所以每写一条就记一行，撤销时按行删，删多少、删哪些都是确定的。

批次只记录、不保存内容——副本删掉后，源记忆还在个人空间，随时可以重新归集。
"""

from __future__ import annotations

import json
import sqlite3
from types import TracebackType
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS collect_batch (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mode        TEXT NOT NULL,             -- apply | dryrun
    status      TEXT NOT NULL,             -- running | done | failed | rolled_back
    user_id     TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT DEFAULT '',
    stats       TEXT DEFAULT ''            -- JSON
);

CREATE TABLE IF NOT EXISTS collect_row (
    batch_id      INTEGER NOT NULL,
    user_id       TEXT NOT NULL,
    uri           TEXT NOT NULL,           -- 源记忆 URI
    tenant        TEXT DEFAULT '',
    action        TEXT NOT NULL,           -- copied | indexed | skipped | unmasked | suspect
    target        TEXT DEFAULT '',         -- 副本 URI（撤销时删这个）
    content_hash  TEXT DEFAULT '',
    matched_alias TEXT DEFAULT '',
    title         TEXT DEFAULT '',
    recorded_at   TEXT DEFAULT '',
    PRIMARY KEY (batch_id, uri)
);

CREATE INDEX IF NOT EXISTS idx_collect_row_target ON collect_row(target);
CREATE INDEX IF NOT EXISTS idx_collect_batch_time ON collect_batch(started_at);
"""


class TenantMemoryStore:
    """归集批次与逐条结果的账本。"""

    def __init__(self, db_path: Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # ---- 批次 ----

    def start_batch(self, *, mode: str, user_id: str, started_at: str) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO collect_batch (mode, status, user_id, started_at) "
                "VALUES (?, 'running', ?, ?)",
                (mode, user_id, started_at),
            )
            return int(cursor.lastrowid)

    def finish_batch(self, batch_id: int, *, status: str, stats: dict[str, Any],
                     finished_at: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE collect_batch SET status = ?, stats = ?, finished_at = ? WHERE id = ?",
                (status, json.dumps(stats, ensure_ascii=False), finished_at, batch_id),
            )

    def get_batch(self, batch_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM collect_batch WHERE id = ?", (batch_id,)).fetchone()
        return self._batch_dict(row) if row else None

    def list_batches(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM collect_batch ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._batch_dict(row) for row in rows]

    @staticmethod
    def _batch_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = {key: row[key] for key in row.keys()}
        raw = item.pop("stats", "") or ""
        try:
            item["stats"] = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            item["stats"] = {}
        return item

    # ---- 逐条结果 ----

    def record_row(self, batch_id: int, result: Any, *, recorded_at: str) -> None:
        """记一条结果。result 是 collector.EntryResult。

        只记有外部影响的（copied）和需要排查的（error/suspect）；
        skipped 也记，方便核对「这次为什么没动」。
        """
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO collect_row "
                "(batch_id, user_id, uri, tenant, action, target, content_hash, "
                " matched_alias, title, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (batch_id, result.user_id, result.uri, result.tenant, result.action,
                 result.target, result.content_hash, result.matched_alias,
                 result.title, recorded_at),
            )

    def rows_of(self, batch_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM collect_row WHERE batch_id = ? ORDER BY target", (batch_id,)
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def set_status(self, batch_id: int, status: str) -> None:
        """改批次状态。rolled_back=删干净了；partial=还有残留，可再撤一次。"""
        with self._connect() as conn:
            conn.execute(
                "UPDATE collect_batch SET status = ? WHERE id = ?", (status, batch_id)
            )


class batch_scope:
    """批次上下文：进出自动落状态，异常也记 failed，不留 running 僵尸。"""

    def __init__(self, store: TenantMemoryStore, *, mode: str, user_id: str,
                 started_at: str) -> None:
        self.store = store
        self.mode = mode
        self.user_id = user_id
        self.started_at = started_at
        self.batch_id = 0

    def __enter__(self) -> "batch_scope":
        self.batch_id = self.store.start_batch(
            mode=self.mode, user_id=self.user_id, started_at=self.started_at)
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool:
        from src.domain.tenantmem.collector import now_stamp

        status = "failed" if exc_type else "done"
        self.store.finish_batch(self.batch_id, status=status, stats={},
                                finished_at=now_stamp())
        return False
