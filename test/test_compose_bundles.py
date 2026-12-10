"""已分享列表：失效（全部撤回）的案例包不再展示。"""

import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.views.composeviews import _bundle_groups      # noqa: E402


def rec(bundle: str, status: str, title: str = "文档A", team_id: str | None = None,
        shared_at: str = "2026-11-30T10:00:00+08:00") -> SimpleNamespace:
    return SimpleNamespace(
        share_id=f"share-{title}-{status}-{team_id}", sync_policy=bundle,
        share_uri=f"viking://resources/share/alice/_distilled/{title}.md",
        status=status, team_id=team_id, shared_at=shared_at)


class BundleGroupsTests(unittest.TestCase):
    def test_fully_revoked_bundle_hidden(self):
        groups = _bundle_groups([rec("compose:a", "revoked"),
                                 rec("compose:a", "revoked")])
        self.assertEqual(groups, [])

    def test_partially_active_bundle_shown(self):
        groups = _bundle_groups([rec("compose:a", "revoked", "文档A"),
                                 rec("compose:a", "active", "文档A")])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["active_count"], 1)
        self.assertEqual(len(groups[0]["targets"]), 2)

    def test_non_bundle_records_ignored(self):
        groups = _bundle_groups([rec("follow", "active"),
                                 rec("compose:ok", "active")])
        self.assertEqual([g["bundle_id"] for g in groups], ["compose:ok"])

    def test_sorted_by_shared_at_desc(self):
        old = rec("compose:old", "active", "旧文档", shared_at="2026-11-01T10:00:00+08:00")
        new = rec("compose:new", "active", "新文档", shared_at="2026-11-30T10:00:00+08:00")
        groups = _bundle_groups([old, new])
        self.assertEqual([g["title"] for g in groups], ["新文档", "旧文档"])

    def test_title_from_share_uri(self):
        groups = _bundle_groups([rec("compose:a", "active", "带标题的文档")])
        self.assertEqual(groups[0]["title"], "带标题的文档")


if __name__ == "__main__":
    unittest.main()
