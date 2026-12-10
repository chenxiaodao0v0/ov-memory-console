"""共享目标收口：只允许全员共享区（resources/share/<user>）。

2026-12-01 起团队空间不再是共享目标；要共享到团队，在团队页里点共享，
落点同样是 share/<user>。后端两个入口（/api/share 与 /api/jobs kind=share）
都必须拒绝 team_id，而不是静默降级。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVError                       # noqa: E402
from src.domain.share import ShareService                  # noqa: E402
from src.views.jobviews import route_job_start             # noqa: E402


class ShareServiceTargetTests(unittest.TestCase):
    def test_share_rejects_team_scope(self):
        service = ShareService(client=None, store=None)
        with self.assertRaises(OVError) as ctx:
            service.share("alice", ["viking://user/alice/memories/cases/a.md"],
                          team_id="rd-team")
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("全员共享区", ctx.exception.message)


class JobShareTargetTests(unittest.TestCase):
    def test_job_share_rejects_team_scope(self):
        with self.assertRaises(OVError) as ctx:
            route_job_start(None, {}, {
                "kind": "share", "user": "alice",
                "uris": ["viking://user/alice/memories/cases/a.md"],
                "team_id": "rd-team",
            })
        self.assertEqual(ctx.exception.status, 400)

    def test_job_share_without_team_still_works(self):
        """不传 team_id 时应该进入正常流程（用假 client 验证确实被调用）。"""
        called = {}

        def start(kind, label, items, worker, actor="", job_id=None):
            called.update({"kind": kind, "label": label, "items": items,
                           "actor": actor, "worker": worker})
            return {"id": job_id or "job-1", "kind": kind, "label": label}

        class FakeJobs:
            set_result = staticmethod(lambda *a, **k: None)

        FakeJobs.start = staticmethod(start)

        import src.views.jobviews as jobviews
        from types import SimpleNamespace

        import tempfile
        from pathlib import Path

        audit_log = Path(tempfile.gettempdir()) / "ov-test-share-targets.log"
        fake_client = SimpleNamespace(config=SimpleNamespace(audit_log=audit_log),
                                      share_service=None)
        original = jobviews.jobs
        jobviews.jobs = FakeJobs
        try:
            out = route_job_start(fake_client, {}, {
                "kind": "share", "user": "alice",
                "uris": ["viking://user/alice/memories/cases/a.md"],
            })
        finally:
            jobviews.jobs = original
        self.assertEqual(out["kind"], "share")
        self.assertEqual(called["label"], "全员共享区")
        self.assertEqual(len(called["items"]), 1)


if __name__ == "__main__":
    unittest.main()
