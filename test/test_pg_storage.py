"""存储层专项：只测「从 SQLite 换到 PG」会变的那几个点。

每一项都对应设计文档里的一个坑，而不是泛泛的 CRUD：

1. 占位符转换必须先把 `%` 转义成 `%%`（memcopy 的 LIKE 里有字面量百分号）
2. `NOT LIKE '%/memories/cases/%'` 这条真实 SQL 在 PG 下能跑
3. `INSERT OR REPLACE` → `ON CONFLICT DO UPDATE` 的语义一致
4. `lastrowid` → `RETURNING id`
5. `rowid` → 主键元组 + `SKIP LOCKED`，两次 claim 不重叠
6. 全员区唯一索引：同一记忆不能重复共享到全员区，但可以同时共享到团队
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import psycopg                                              # noqa: E402

import pgfixture                                            # noqa: E402
from src.core import db                                     # noqa: E402
from src.domain.memcopy import MemoryCopyStore              # noqa: E402
from src.domain.teamsync import TeamSyncStore               # noqa: E402
from src.domain.tenantmem.store import TenantMemoryStore    # noqa: E402


class PlaceholderTests(unittest.TestCase):
    def test_percent_is_escaped_before_question_mark(self) -> None:
        converted = db.to_pyformat("SELECT 1 WHERE a LIKE '%/x/%' AND b=?")
        self.assertEqual(converted, "SELECT 1 WHERE a LIKE '%%/x/%%' AND b=%s")

    def test_order_matters(self) -> None:
        # 顺序反了（先 ? 后 %）会把刚生成的 %s 再转义成 %%s，这里锁死正确结果
        converted = db.to_pyformat("a=?")
        self.assertEqual(converted, "a=%s")
        self.assertNotIn("%%s", converted)


class MemcopyTests(unittest.TestCase):
    def setUp(self) -> None:
        pgfixture.reset()
        self.store = MemoryCopyStore()

    def test_like_with_literal_percent_runs(self) -> None:
        """真实走一遍带 '%/memories/cases/%' 的 SQL。"""
        self.store.record("t1", "viking://user/TeamRD/memories/experiences/a.md", "alice", "h1")
        self.store.record("t1", "viking://user/TeamRD/memories/cases/x.md", "alice", "h2")
        picked = self.store.oldest_active("t1", "alice", 10)
        self.assertEqual(picked, ["viking://user/TeamRD/memories/experiences/a.md"])
        self.assertEqual(self.store.count_active("t1", "alice"), 1)

    def test_replace_semantics_match(self) -> None:
        uri = "viking://user/TeamRD/memories/experiences/a.md"
        self.store.record("t1", uri, "alice", "h1", source_ts="2026-01-01T00:00:00", state="active")
        self.store.record("t1", uri, "alice", "h2", source_ts="2026-02-02T00:00:00", state="pruned")

        with db.connect() as conn:
            rows = conn.execute(
                "SELECT content_hash, state, source_ts FROM memory_copy"
                " WHERE team_id=? AND member=?", ("t1", "alice")).fetchall()
        # INSERT OR REPLACE 不新增行；所有列都按新值覆盖
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["content_hash"], "h2")
        self.assertEqual(rows[0]["state"], "pruned")
        self.assertEqual(rows[0]["source_ts"], "2026-02-02T00:00:00")


class IdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        pgfixture.reset()
        self.store = TenantMemoryStore()

    def test_returning_id_and_sequence(self) -> None:
        first = self.store.start_batch(mode="apply", user_id="alice", started_at="t1")
        second = self.store.start_batch(mode="apply", user_id="alice", started_at="t2")
        self.assertEqual((first, second), (1, 2))
        self.assertEqual(self.store.get_batch(second)["status"], "running")

    def test_collect_row_upsert_keeps_one_row(self) -> None:
        from types import SimpleNamespace

        batch = self.store.start_batch(mode="apply", user_id="alice", started_at="t1")
        row = SimpleNamespace(user_id="alice", uri="viking://u/a.md", tenant="星巴克",
                              action="copied", target="viking://t/a.md", content_hash="h1",
                              matched_alias="星巴克", title="A")
        self.store.record_row(batch, row, recorded_at="t1")
        row.action = "skipped"
        self.store.record_row(batch, row, recorded_at="t2")

        rows = self.store.rows_of(batch)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "skipped")


class ClaimTests(unittest.TestCase):
    def setUp(self) -> None:
        pgfixture.reset()
        self.store = TeamSyncStore()

    def test_two_claims_do_not_overlap(self) -> None:
        for index in range(3):
            self.store.enqueue("t1", f"s{index}", "alice")

        first = self.store.claim("w1", 2, 600, ("t1",))
        second = self.store.claim("w2", 2, 600, ("t1",))

        keys = lambda rows: {(r["team_id"], r["session_id"], r["personal_user"]) for r in rows}
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 1)
        self.assertFalse(keys(first) & keys(second))
        self.assertEqual(len(keys(first) | keys(second)), 3)

    def test_claim_returns_running_rows(self) -> None:
        self.store.enqueue("t1", "s1", "alice")
        claimed = self.store.claim("w1", 5, 600, ("t1",))
        self.assertEqual(claimed[0]["status"], "running")
        self.assertEqual(claimed[0]["worker"], claimed[0]["worker"])  # 带 worker token
        self.assertTrue(claimed[0]["worker"].startswith("w1:"))


class ShareIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        pgfixture.reset()

    def _insert(self, share_id: str, team_id: str | None) -> None:
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
                " src_hash, share_uri, shared_at, synced_at, team_id)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (share_id, "alice", "cases", "viking://user/alice/cases/a.md", "h",
                 f"viking://resources/share/alice/cases/{share_id}.md", "t", "t", team_id))

    def test_duplicate_global_share_rejected(self) -> None:
        self._insert("s1", None)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self._insert("s2", None)

    def test_global_and_team_share_coexist(self) -> None:
        self._insert("s1", None)
        self._insert("s3", "t1")   # 同一条记忆共享到团队，必须允许
        with db.connect() as conn:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM shared_assets WHERE status <> 'revoked'"
            ).fetchone()["n"]
        self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
