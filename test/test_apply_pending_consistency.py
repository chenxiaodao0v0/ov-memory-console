"""双写一致性：OV 写成功但台账标记失败时，不能中断整批、也不能假装成功。

背景：`apply_pending` 是「写 OpenViking → 写 PostgreSQL 台账」两步。
第二步失败时，旧实现会把异常抛出去中断整批（前面几条已标 applied，
后面一条没处理），用户看到半新半旧的状态。
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                             # noqa: E402
from src.core import db                                      # noqa: E402
from src.domain.tenantmem import decisions                   # noqa: E402


class FakeClient:
    """read_content 可配置；admin_key 按需。"""

    def __init__(self):
        self.reads = 0

    def admin_key(self):
        return ("k", "admin")

    def read_content(self, user, uri):
        self.reads += 1
        return f"正文 {uri}"


def _unused(*a, **k):
    raise AssertionError("不该走到写盘")


class MarkFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        decisions._table_ready = False
        decisions.ensure_table()
        decisions.discard()

    def tearDown(self):
        decisions.discard()

    def _pending(self, uri: str, landing: str = "drop") -> None:
        decisions.upsert([{
            "uri": uri, "owner": "u", "title": "t", "category": "events",
            "project_id": "", "landing_kind": landing, "landing_uri": "",
            "confidence": 0.3, "stage": "none", "decision_kind": "inbox",
            "stakeholder": "", "reason": "r", "content_hash": "h",
            "mod_time": "m", "status": decisions.PENDING, "error": "",
            "judged_at": "2026-12-09T10:00:00+08:00", "applied_at": "",
        }])

    def test_mark_failure_does_not_abort_batch(self):
        """第一条标记失败，后面几条仍要处理完。"""
        uri1 = "viking://user/u/memories/events/a.md"
        uri2 = "viking://user/u/memories/events/b.md"
        uri3 = "viking://user/u/memories/events/c.md"
        for uri in (uri1, uri2, uri3):
            self._pending(uri)

        real_mark = decisions.mark

        def flaky_mark(uri, status, error=""):
            if uri == uri1:
                raise RuntimeError("数据库连接被掐断")
            return real_mark(uri, status, error)

        with mock.patch.object(decisions, "mark", flaky_mark), \
                mock.patch.object(decisions.time, "sleep", lambda *_: None):
            counts = decisions.apply_pending(FakeClient())

        self.assertEqual(counts["skipped"], 3, "三条都应处理（都是无归属）")
        self.assertEqual(counts["mark_failed"], 1, "失败的那条要计入 mark_failed")
        self.assertEqual(counts["remaining"], 1, "标记失败的行应留在待归入里")

    def test_mark_failure_is_retried(self):
        self._pending("viking://user/u/memories/events/a.md")
        calls = {"n": 0}
        real_mark = decisions.mark

        def flaky(uri, status, error=""):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("临时故障")
            return real_mark(uri, status, error)

        with mock.patch.object(decisions, "mark", flaky), \
                mock.patch.object(decisions.time, "sleep", lambda *_: None):
            counts = decisions.apply_pending(FakeClient())

        self.assertGreaterEqual(calls["n"], 2, "应重试")
        self.assertEqual(counts["mark_failed"], 0, "重试成功后不算失败")
        self.assertEqual(counts["remaining"], 0)

    def test_no_write_path_gets_admin_key_when_all_drop(self):
        """整批无归属时不该要写盘权限（也不该读正文）。"""
        for i in range(3):
            self._pending(f"viking://user/u/memories/events/d{i}.md")

        class NoTouchClient:
            def admin_key(self):
                raise AssertionError("不该取管理员钥匙")

            def read_content(self, user, uri):
                raise AssertionError("drop 行不该读正文")

        counts = decisions.apply_pending(NoTouchClient())
        self.assertEqual(counts["skipped"], 3)
        self.assertEqual(counts["failed"], 0)

    def test_counts_always_expose_mark_failed(self):
        """返回值结构稳定：前端依赖 mark_failed 提示补台账。"""
        counts = decisions.apply_pending(FakeClient())
        self.assertIn("mark_failed", counts)


if __name__ == "__main__":
    unittest.main()
