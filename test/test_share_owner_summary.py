"""共享清单左栏：按分享者聚合（条数、类别分布、最近分享时间）。"""

import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                            # noqa: E402
from src.core import db                                     # noqa: E402
from src.domain.share import ShareService, ShareStore       # noqa: E402


OWNERS = ("owner_a", "owner_b", "owner_quiet")


def _row(owner: str, status: str, category: str, shared_at: str,
         team_id: str | None = None) -> dict:
    return {"share_id": uuid.uuid4().hex, "owner_user_id": owner,
            "category": category,
            "src_uri": f"viking://user/{owner}/memories/{category}/x.md",
            "src_hash": "h", "src_version": 1,
            "share_uri": f"viking://resources/share/{owner}/{category}/x.md",
            "sync_policy": "follow", "status": status,
            "shared_at": shared_at, "synced_at": shared_at,
            "revoked_at": None, "last_checked_at": shared_at, "team_id": team_id}


class OwnerSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.store = ShareStore()
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id LIKE 'owner_%'")
        rows = [
            _row("owner_a", "active", "cases", "2026-11-30T10:00:00+08:00"),
            _row("owner_a", "active", "experiences", "2026-11-29T10:00:00+08:00"),
            _row("owner_a", "revoked", "cases", "2026-11-01T10:00:00+08:00"),
            _row("owner_b", "active", "cases", "2026-12-01T09:00:00+08:00"),
        ]
        with db.connect() as conn:
            for row in rows:
                conn.execute(
                    "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
                    " src_hash, src_version, share_uri, sync_policy, status, shared_at,"
                    " synced_at, revoked_at, last_checked_at, team_id)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (row["share_id"], row["owner_user_id"], row["category"], row["src_uri"],
                     row["src_hash"], row["src_version"], row["share_uri"],
                     row["sync_policy"], row["status"], row["shared_at"],
                     row["synced_at"], row["revoked_at"], row["last_checked_at"],
                     row["team_id"]))

    def tearDown(self):
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id LIKE 'owner_%'")

    def test_active_only_hides_revoked_counters(self):
        service = ShareService(client=None, store=self.store)
        rows = service.owner_summary(include_revoked=False)
        by_owner = {row["owner"]: row for row in rows}
        self.assertEqual(by_owner["owner_a"]["active"], 2)
        self.assertEqual(by_owner["owner_a"]["revoked"], 0)
        self.assertEqual(by_owner["owner_a"]["categories"], {"cases": 1, "experiences": 1})

    def test_include_revoked_counts_both(self):
        service = ShareService(client=None, store=self.store)
        rows = service.owner_summary(include_revoked=True)
        by_owner = {row["owner"]: row for row in rows}
        self.assertEqual(by_owner["owner_a"]["active"], 2)
        self.assertEqual(by_owner["owner_a"]["revoked"], 1)
        self.assertEqual(by_owner["owner_a"]["total"], 3)

    def test_last_shared_at_is_latest(self):
        service = ShareService(client=None, store=self.store)
        by_owner = {r["owner"]: r for r in service.owner_summary(include_revoked=True)}
        self.assertEqual(by_owner["owner_a"]["last_shared_at"], "2026-11-30T10:00:00+08:00")
        self.assertEqual(by_owner["owner_b"]["last_shared_at"], "2026-12-01T09:00:00+08:00")

    def test_sorted_by_active_desc(self):
        service = ShareService(client=None, store=self.store)
        # 测试库可能残留其它用例的数据，只看本用例的 owner_ 前缀
        owners = [row["owner"] for row in service.owner_summary(include_revoked=True)
                  if row["owner"].startswith("owner_")]
        self.assertEqual(owners, ["owner_a", "owner_b"])



    def test_team_records_excluded_from_page(self):
        """团队共享已下线：清单/聚合都不该再出现团队历史记录（避免同一记忆重复）。"""
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
                " src_hash, src_version, share_uri, sync_policy, status, shared_at,"
                " synced_at, revoked_at, last_checked_at, team_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, "owner_a", "cases",
                 "viking://user/owner_a/memories/cases/team.md", "h", 1,
                 "viking://resources/team-memory/old/owner_a/cases/team.md",
                 "follow", "active", "2026-12-01T10:00:00+08:00",
                 "2026-12-01T10:00:00+08:00", None, "2026-12-01T10:00:00+08:00",
                 "legacy-team"))
        service = ShareService(client=None, store=self.store)
        rows = service.list_shares(owner="owner_a", include_revoked=True)
        self.assertFalse(any("team-memory" in r["share_uri"] for r in rows))
        owners = {r["owner"]: r for r in service.owner_summary(include_revoked=True)}
        self.assertEqual(owners["owner_a"]["active"], 2)


if __name__ == "__main__":
    unittest.main()
