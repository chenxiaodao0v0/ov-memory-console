"""待归入台账：判定结论落库、归入按台账写盘（不调模型）。"""

import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                                     # noqa: E402
from unittest import mock                                            # noqa: E402

from src.core import db                                              # noqa: E402
from src.core.ovclient import OVError                                # noqa: E402
from src.domain.tenantmem import decisions                           # noqa: E402
from src.domain.tenantmem.collector import content_hash              # noqa: E402
from src.domain.tenantmem.project_service import MemoryDecision      # noqa: E402

BODY = "# 星巴克学时去重\n正文"


def row(uri: str, *, project_id="p1", landing_kind="project",
        body_hash=None) -> dict:
    decision = MemoryDecision(title="学时去重", owner="alice", uri=uri,
                              stage="l2", project_id=project_id,
                              probability=0.92, confidence=0.92,
                              decision="review", landing_kind=landing_kind,
                              landing_uri="viking://resources/projects/p1/memory" if landing_kind == "project" else "viking://resources/projects/_inbox/星巴克",
                              stakeholder="星巴克")
    return decisions.row_from_decision(
        decision, {"uri": uri, "category": "cases", "mod_time": "2026-12-01T00:00:00Z"},
        content_hash(BODY) if body_hash is None else body_hash)


class FakeClient:
    def __init__(self, body=BODY, fail=False):
        self.body = body
        self.fail = fail

    def admin_key(self):
        return ("admin-key", "admin")

    def read_content(self, user, uri):
        if self.fail:
            raise OVError(404, "记忆不存在")
        return self.body


class PendingLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.uri = f"viking://user/alice/memories/cases/{uuid.uuid4().hex}.md"
        decisions.discard()

    def tearDown(self):
        decisions.discard()

    def test_upsert_is_idempotent_by_uri(self):
        """同一记忆重复判定只更新结论，不堆重复行。"""
        decisions.upsert([row(self.uri)])
        changed = row(self.uri)
        changed["project_id"] = "p2"
        changed["confidence"] = 0.51
        decisions.upsert([changed])

        rows = decisions.list_pending()
        mine = [item for item in rows if item["uri"] == self.uri]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["project_id"], "p2")
        self.assertAlmostEqual(mine[0]["confidence"], 0.51)

    def test_summary_groups_by_project(self):
        decisions.upsert([row(self.uri), row(self.uri + ".b", project_id="p2")])
        data = decisions.summary()
        self.assertEqual(data["total"], 2)
        self.assertEqual({group["project_id"] for group in data["groups"]}, {"p1", "p2"})

    def test_apply_writes_without_model_call(self):
        decisions.upsert([row(self.uri)])
        stores = []
        with mock.patch.object(decisions, "_store",
                               side_effect=lambda *a: stores.append(a) or True), \
             mock.patch("src.domain.tenantmem.incremental.save_watermark") as save_wm:
            result = decisions.apply_pending(FakeClient())

        self.assertEqual(result["applied"], 1)
        self.assertEqual(len(stores), 1)
        self.assertEqual(decisions.list_pending(), [])
        save_wm.assert_called_once_with("2026-12-01T00:00:00Z")

    def test_changed_body_marks_stale_and_keeps_pending_out_of_watermark(self):
        decisions.upsert([row(self.uri)])
        with mock.patch.object(decisions, "_store") as store, \
             mock.patch("src.domain.tenantmem.incremental.save_watermark") as save_wm:
            result = decisions.apply_pending(FakeClient(body="# 被改过的正文"))

        store.assert_not_called()
        self.assertEqual(result["stale"], 1)
        save_wm.assert_not_called()

    def test_unreadable_memory_marks_failed(self):
        decisions.upsert([row(self.uri)])
        with mock.patch.object(decisions, "_store") as store, \
             mock.patch("src.domain.tenantmem.incremental.save_watermark") as save_wm:
            result = decisions.apply_pending(FakeClient(fail=True))

        store.assert_not_called()
        self.assertEqual(result["failed"], 1)
        save_wm.assert_not_called()

    def test_discard_removes_pending(self):
        decisions.upsert([row(self.uri)])
        self.assertEqual(decisions.discard(), 1)
        self.assertEqual(decisions.summary()["total"], 0)



class JudgeQueuesPendingTests(unittest.TestCase):
    """判定跑完要落 pending；已 pending 的记忆不再重复判。"""

    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        decisions.discard()
        self.uri = f"viking://user/alice/memories/cases/{uuid.uuid4().hex}.md"

    def tearDown(self):
        decisions.discard()

    def _judge(self, *, apply=False, incremental=False):
        from src.domain.tenantmem import batch_judge

        decision = MemoryDecision(title="学时去重", owner="alice", uri=self.uri,
                                  stage="l2", project_id="p1", probability=0.9,
                                  confidence=0.9, decision="review",
                                  landing_kind="project",
                                  landing_uri="viking://resources/projects/p1/memory")
        candidate = {"user": "alice",
                     "entry": {"uri": self.uri, "category": "cases",
                               "mod_time": "2026-12-01T00:00:00Z"},
                     "score": 0.9}
        with mock.patch.object(batch_judge, "list_projects",
                               return_value=[{"project_id": "p1", "name": "P1"}]), \
             mock.patch.object(batch_judge, "collect_all_candidates",
                               return_value=[dict(candidate)]), \
             mock.patch.object(batch_judge, "decide_memory", return_value=decision), \
             mock.patch.object(batch_judge, "jev_settings",
                               return_value={"judge_provider": "genllm",
                                             "judge_limit": 10, "judge_max_seconds": 5,
                                             "judge_workers": 1, "search_min_score": 0.0}), \
             mock.patch("src.domain.tenantmem.semantic.genllm.available",
                        return_value=(True, "stub")), \
             mock.patch.object(batch_judge, "_store", return_value=True), \
             mock.patch("src.domain.tenantmem.incremental.load_watermark",
                        return_value=""), \
             mock.patch("src.domain.tenantmem.incremental.scan_memory_index",
                        return_value=({}, "")), \
             mock.patch("src.domain.tenantmem.incremental.save_watermark"):
            return batch_judge.judge_all_projects(
                FakeClient(), "k", apply=apply, incremental=incremental)

    def test_judge_writes_pending_with_digest(self):
        report = self._judge()
        self.assertEqual(report.judged, 1)
        rows = decisions.list_pending()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["uri"], self.uri)
        self.assertEqual(rows[0]["content_hash"], content_hash(BODY))
        self.assertEqual(report.queued, 1)

    def test_incremental_skips_pending_memory(self):
        decisions.upsert([row(self.uri)])
        report = self._judge(incremental=True)
        self.assertEqual(report.judged, 0, "增量判定里已有结论的记忆不该再判一次")
        self.assertEqual(report.search_stats.get("skipped_pending"), 1)
        self.assertEqual(len(decisions.list_pending()), 1)

    def test_full_mode_judges_pending_memory_again(self):
        """全量是「重判」语义：pending 也要重新判，否则用户会看到候选只剩几条。"""
        decisions.upsert([row(self.uri)])
        report = self._judge(incremental=False)
        self.assertEqual(report.judged, 1)
        self.assertFalse(report.search_stats.get("skipped_pending"))

    def test_apply_does_not_leave_pending(self):
        report = self._judge(apply=True)
        self.assertEqual(report.wrote, 1)
        self.assertEqual(decisions.summary()["total"], 0, "落盘成功就不该再留待归入")

if __name__ == "__main__":
    unittest.main()
