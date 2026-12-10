"""失效共享记录：账本还在、文件已不存在 → 能扫出来并一键撤销。"""

import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                            # noqa: E402
from src.core import db                                     # noqa: E402
from src.core.ovclient import OVError                       # noqa: E402
from src.domain.share import ShareService, ShareStore       # noqa: E402

OWNER = "missing_owner"
MISSING_URI = (f"viking://resources/team-memory/test/gone/{OWNER}/cases/gone.md")
OK_URI = f"viking://resources/share/{OWNER}/cases/ok.md"


class FakeClient:
    """list_tree：gone 目录抛 404，share 目录返回 ok.md。"""

    def admin_key(self):
        return ("admin-key", "admin")

    def list_tree(self, key, uri):
        if "team-memory" in uri:
            raise OVError(404, f"Directory not found: {uri}")
        if uri.endswith(f"/share/{OWNER}/cases"):
            return [{"uri": OK_URI, "isDir": False}]
        return []


def _insert(share_id: str, share_uri: str, status: str = "active") -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
            " src_hash, src_version, share_uri, sync_policy, status, shared_at,"
            " synced_at, revoked_at, last_checked_at, team_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (share_id, OWNER, "cases", f"viking://user/{OWNER}/memories/cases/x.md",
             "h", 1, share_uri, "follow", status, "2026-12-01T10:00:00+08:00",
             "2026-12-01T10:00:00+08:00", None, "2026-12-01T10:00:00+08:00",
             "legacy-team" if "team-memory" in share_uri else None))


class ShareMissingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.store = ShareStore()
        self.service = ShareService(client=FakeClient(), store=self.store)
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id = ?", (OWNER,))
        _insert(uuid.uuid4().hex.replace("-", "")[:16], MISSING_URI)
        _insert(uuid.uuid4().hex.replace("-", "")[:16], OK_URI)

    def tearDown(self):
        with db.connect() as conn:
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id = ?", (OWNER,))

    def test_find_missing_detects_absent_file(self):
        missing = self.service.find_missing()
        mine = [row for row in missing if row["owner_user_id"] == OWNER]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["share_uri"], MISSING_URI)

    def test_revoke_missing_only_touches_missing(self):
        result = self.service.revoke_missing()
        self.assertGreaterEqual(result["revoked"], 1)
        self.assertEqual(self.service.find_missing(), [])
        # 文件仍在的记录保持生效
        rows = self.service.list_shares(owner=OWNER, include_revoked=False)
        self.assertEqual([r["share_uri"] for r in rows], [OK_URI])

    def test_revoke_missing_is_idempotent(self):
        self.service.revoke_missing()
        again = self.service.revoke_missing()
        self.assertEqual(again["revoked"], 0)


if __name__ == "__main__":
    unittest.main()
