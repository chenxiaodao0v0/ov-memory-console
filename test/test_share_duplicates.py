"""共享清单重复诊断：团队历史记录应被识别并可一键清理。"""

import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                            # noqa: E402
from src.core import db                                     # noqa: E402
from src.domain.share import ShareService, ShareStore       # noqa: E402

OWNER = "dupe_owner"


def _insert(conn, *, team_id, status="active", category="cases",
            src="viking://user/dupe_owner/memories/cases/x.md"):
    share_uri = (f"viking://resources/team-memory/old/{OWNER}/{category}/x.md"
                 if team_id else f"viking://resources/share/{OWNER}/{category}/x.md")
    conn.execute(
        "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
        " src_hash, src_version, share_uri, sync_policy, status, shared_at,"
        " synced_at, revoked_at, last_checked_at, team_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uuid.uuid4().hex, OWNER, category, src, "h", 1, share_uri,
         "follow", status, "2026-12-01T10:00:00+08:00",
         "2026-12-01T10:00:00+08:00", None, "2026-12-01T10:00:00+08:00", team_id))


class ShareDuplicateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.store = ShareStore()
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id = ?", (OWNER,))
        with db.connect() as conn:
            _insert(conn, team_id=None)                    # 全员区正本
            _insert(conn, team_id="legacy-team")           # 团队历史副本（重复内容来源）

    def tearDown(self):
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id = ?", (OWNER,))

    def test_report_finds_team_history(self):
        service = ShareService(client=None, store=self.store)
        report = service.duplicate_report()
        teams = [row for row in report["teams"] if row["owner_user_id"] == OWNER]
        self.assertEqual(len(teams), 1)
        self.assertEqual(teams[0]["team_id"], "legacy-team")

    def test_dedupe_revokes_team_history(self):
        service = ShareService(client=None, store=self.store)
        fixed = service.dedupe()
        self.assertGreaterEqual(fixed["team_revoked"], 1)
        report = service.duplicate_report()
        self.assertEqual([r for r in report["teams"] if r["owner_user_id"] == OWNER], [])
        # 全员区正本仍生效
        rows = service.list_shares(owner=OWNER, include_revoked=False)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["share_uri"].startswith("viking://resources/share/"))

    def test_page_list_excludes_team_history(self):
        service = ShareService(client=None, store=self.store)
        rows = service.list_shares(owner=OWNER, include_revoked=True)
        self.assertEqual([r["share_uri"] for r in rows],
                         [f"viking://resources/share/{OWNER}/cases/x.md"])


if __name__ == "__main__":
    unittest.main()
