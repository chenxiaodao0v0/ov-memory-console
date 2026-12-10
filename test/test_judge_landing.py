"""无归属（drop）记忆：判定不落档、不进食归台账，归入时算「跳过」不算失败。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                                    # noqa: E402
from src.core import db                                             # noqa: E402
from src.domain.tenantmem import decisions                          # noqa: E402
from src.domain.tenantmem.semantic.attribution import landing_uri   # noqa: E402


class FakeClient:
    def admin_key(self):
        return ("k", "admin")

    def read_content(self, user, uri):
        return "正文"


class LandingQuadrantTests(unittest.TestCase):
    def test_no_project_no_label_is_drop(self):
        self.assertEqual(landing_uri("", [], []), ("drop", ""))

    def test_project_wins(self):
        kind, uri = landing_uri("p1", ["客户A"], ["产品B"])
        self.assertEqual(kind, "project")
        self.assertIn("/projects/p1/", uri)

    def test_customer_without_project_goes_inbox(self):
        kind, uri = landing_uri("", ["客户A"], [])
        self.assertEqual(kind, "inbox")
        self.assertIn("_inbox", uri)

    def test_product_alone_is_drop(self):
        """产品只是标签，不再单独落档（2026-12-07 起）。"""
        self.assertEqual(landing_uri("", [], ["产品B"]), ("drop", ""))

    def test_customer_still_beats_product(self):
        kind, uri = landing_uri("", ["客户A"], ["产品B"])
        self.assertEqual(kind, "inbox")


class ApplyPendingDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        decisions._table_ready = False
        decisions.ensure_table()
        decisions.discard()

    def tearDown(self):
        decisions.discard()

    def _insert(self, uri: str, landing_kind: str) -> None:
        decisions.upsert([{
            "uri": uri, "owner": "u", "title": "t", "category": "events",
            "project_id": "", "landing_kind": landing_kind, "landing_uri": "",
            "confidence": 0.3, "stage": "none", "decision_kind": "inbox",
            "stakeholder": "", "reason": "无归属", "content_hash": "h",
            "mod_time": "m", "status": decisions.PENDING, "error": "",
            "judged_at": "2026-12-01T10:00:00+08:00", "applied_at": "",
        }])

    def test_drop_row_is_skipped_not_failed(self):
        class NoReadClient:
            """drop 行不该去读正文：读了就说明顺序错了。"""

            def admin_key(self):
                raise AssertionError("drop 行不应读取正文或调用 OV")

        self._insert("viking://user/u/memories/events/drop.md", "drop")
        counts = decisions.apply_pending(NoReadClient())
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(counts["applied"], 0)
        self.assertEqual(counts["remaining"], 0, "无归属行应离开待归入")

    def test_mixed_rows_only_drop_is_skipped(self):
        class FakeClient:
            def admin_key(self):
                return ("k", "admin")

            def read_content(self, user, uri):
                return "正文"

        self._insert("viking://user/u/memories/events/drop.md", "drop")
        counts = decisions.apply_pending(FakeClient())
        self.assertEqual(counts["skipped"], 1)
        self.assertEqual(counts["failed"], 0)
        self.assertEqual(decisions.list_pending(), [])



    def test_drop_rows_are_visible_in_summary(self):
        """无归属行要能在待归入清单里看到，否则 total 与列表条数对不上。"""
        self._insert("viking://user/u/memories/events/drop1.md", "drop")
        self._insert("viking://user/u/memories/events/drop2.md", "drop")
        data = decisions.summary()
        drop_groups = [g for g in data["labelled"] if g["landing_kind"] == "drop"]
        self.assertEqual(len(drop_groups), 1, "同一落点合成一组")
        self.assertEqual(len(drop_groups[0]["items"]), 2)
        self.assertEqual(data["total"], 2)

    def test_apply_only_selected_uris(self):
        """多选归入：只处理选中的几条，其余留在待归入。"""
        keep_uri = "viking://user/u/memories/events/keep.md"
        pick_uri = "viking://user/u/memories/events/pick.md"
        self._insert(keep_uri, "drop")
        self._insert(pick_uri, "drop")
        counts = decisions.apply_pending(FakeClient(), [pick_uri])
        self.assertEqual(counts["skipped"], 1)
        remaining = [row["uri"] for row in decisions.list_pending()]
        self.assertEqual(remaining, [keep_uri])


if __name__ == "__main__":
    unittest.main()
