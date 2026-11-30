"""案例 → 已分享文档的映射：徽章只认「生效中」的分享。"""

import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                            # noqa: E402
from src.core import db                                     # noqa: E402
from src.domain import compose_cases                        # noqa: E402


class ComposeShareCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.user = f"badge_{uuid.uuid4().hex[:8]}"
        self.bundle = f"compose:{uuid.uuid4().hex[:12]}"
        self.case_uri = f"viking://user/{self.user}/memories/cases/x.md"

    def tearDown(self):
        with db.connect() as conn:
            conn.execute("DELETE FROM compose_share_cases WHERE user_id = ?", (self.user,))
            conn.execute("DELETE FROM shared_assets WHERE owner_user_id = ?", (self.user,))

    def _share(self, status="active"):
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO shared_assets (share_id, owner_user_id, category, src_uri,"
                " src_hash, src_version, share_uri, sync_policy, status, shared_at, synced_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, self.user, "cases",
                 f"viking://resources/share/{self.user}/_distilled/x.md",
                 "hash", 1, f"viking://resources/share/{self.user}/_distilled/x.md",
                 self.bundle, status, "2026-11-30T00:00:00+08:00",
                 "2026-11-30T00:00:00+08:00"))

    def test_mapping_alone_is_not_shared(self):
        """只记映射、没有生效中的分享 → 不算已分享。"""
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        self.assertEqual(compose_cases.shared_case_uris(self.user), set())

    def test_active_share_marks_case(self):
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        self._share("active")
        self.assertEqual(compose_cases.shared_case_uris(self.user), {self.case_uri})
        self.assertEqual(compose_cases.shared_bundle_for(self.user, self.case_uri), self.bundle)

    def test_revoked_share_not_counted(self):
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        self._share("revoked")
        self.assertEqual(compose_cases.shared_case_uris(self.user), set())

    def test_forget_clears_mapping(self):
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        self._share("active")
        compose_cases.forget(self.bundle)
        self.assertEqual(compose_cases.shared_case_uris(self.user), set())

    def test_remember_is_idempotent(self):
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        compose_cases.remember(self.user, self.bundle, self.case_uri)
        self._share("active")
        self.assertEqual(compose_cases.shared_case_uris(self.user), {self.case_uri})


if __name__ == "__main__":
    unittest.main()
