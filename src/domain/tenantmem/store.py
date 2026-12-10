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
from types import TracebackType
from typing import Any

from src.core import db


class TenantMemoryStore:
    """归集批次与逐条结果的账本。"""

    def _connect(self):
        """一个 with 块 = 一个事务，连接由池子管理。"""
        return db.connect()

    # ---- 批次 ----

    def start_batch(self, *, mode: str, user_id: str, started_at: str,
                    rule_id: str = "", space_uri: str = "") -> int:
        """开一个批次。

        规则执行时传 rule_id / space_uri：批次本身就是「这条规则在这个租户下
        写了一轮」的凭证，规则卡片直接按 rule_id 查，不用反推目录归属。
        """
        with self._connect() as conn:
            # SQLite 用 cursor.lastrowid；PG 用 RETURNING
            return conn.execute_returning_id(
                "INSERT INTO collect_batch (mode, status, user_id, rule_id, space_uri, started_at) "
                "VALUES (?, 'running', ?, ?, ?, ?) RETURNING id",
                (mode, user_id, rule_id, space_uri, started_at),
            )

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
    def _batch_dict(row: dict[str, Any]) -> dict[str, Any]:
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
                "INSERT INTO collect_row "
                "(batch_id, user_id, uri, tenant, action, target, content_hash, "
                " matched_alias, title, rule_id, space_uri, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (batch_id, uri) DO UPDATE SET"
                " user_id = excluded.user_id, tenant = excluded.tenant,"
                " action = excluded.action, target = excluded.target,"
                " content_hash = excluded.content_hash,"
                " matched_alias = excluded.matched_alias,"
                " title = excluded.title, rule_id = excluded.rule_id,"
                " space_uri = excluded.space_uri, recorded_at = excluded.recorded_at",
                (batch_id, result.user_id, result.uri, result.tenant, result.action,
                 result.target, result.content_hash, result.matched_alias,
                 result.title, getattr(result, "rule_id", "") or "",
                 getattr(result, "space_uri", "") or "", recorded_at),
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

    # ---- 规则卡片 ----

    def latest_batch_of_rule(self, rule_id: str) -> dict[str, Any] | None:
        """这条规则最近一次执行（卡片上「上次执行 11-24 10:32」就是它）。"""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM collect_batch WHERE rule_id = ? ORDER BY id DESC LIMIT 1",
                (rule_id,),
            ).fetchone()
        return self._batch_dict(row) if row else None

    def rows_of_rule(self, rule_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        """这条规则命中过的记忆，按时间倒序。

        取的是**账本**不是目录：目录里的文件可能被人手工改过，
        而账本记的是「什么时候、从谁、写到了哪」，这才是规则卡片的可信来源。
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM collect_row WHERE rule_id = ?"
                " ORDER BY recorded_at DESC, title LIMIT ?",
                (rule_id, limit),
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def rule_summary(self, rule_id: str, *, limit: int = 200) -> dict[str, Any]:
        """规则卡片的数据部分：命中量、贡献者、落点、时间。"""
        rows = self.rows_of_rule(rule_id, limit=limit)
        copied = [r for r in rows if r.get("action") in ("copied", "skipped")]
        return {
            "rule_id": rule_id,
            "hits": len(copied),
            "contributors": sorted({r.get("user_id") or "" for r in copied} - {""}),
            "tenants": sorted({r.get("tenant") or "" for r in copied} - {""}),
            "spaces": sorted({r.get("space_uri") or "" for r in copied} - {""}),
            "latest_batch": self.latest_batch_of_rule(rule_id),
            "memories": [
                {"title": r.get("title") or "", "user_id": r.get("user_id") or "",
                 "uri": r.get("uri") or "", "target": r.get("target") or "",
                 "tenant": r.get("tenant") or "", "action": r.get("action") or "",
                 "recorded_at": r.get("recorded_at") or ""}
                for r in copied[:limit]
            ],
        }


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
