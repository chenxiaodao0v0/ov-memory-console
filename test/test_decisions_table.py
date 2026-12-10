"""待归入台账：老库缺表时应自愈，权限不足时给可执行提示（不再甩 UndefinedTable）。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pgfixture                                                   # noqa: E402
from src.core import db                                            # noqa: E402
from src.core.ovclient import OVError                              # noqa: E402
from src.domain.tenantmem import decisions                         # noqa: E402


class DecisionsTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        decisions._table_ready = False
        with db.connect() as conn:
            conn.execute("DROP TABLE IF EXISTS project_decisions")

    def tearDown(self):
        # 表是共享的：删掉后必须还回去，否则后续用例的 TRUNCATE 会报 UndefinedTable
        decisions._table_ready = False
        decisions.ensure_table()

    def _table_exists(self) -> bool:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT to_regclass('project_decisions') AS name").fetchone()
        return bool(row and row["name"])

    def test_missing_table_is_created_on_first_read(self):
        self.assertFalse(self._table_exists())
        self.assertEqual(decisions.summary()["total"], 0)
        self.assertTrue(self._table_exists())

    def test_created_table_matches_schema_columns(self):
        decisions.ensure_table()
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name='project_decisions'").fetchall()
        names = {row["column_name"] for row in rows}
        self.assertEqual(names, set(decisions._COLUMNS))
        self.assertEqual(len(decisions._COLUMNS), 18)

    def test_upsert_and_list_after_self_heal(self):
        decisions.upsert([{
            "uri": "viking://user/u/memories/cases/a.md", "owner": "u",
            "title": "t", "category": "cases", "project_id": "", "landing_kind": "inbox",
            "landing_uri": "", "confidence": 0.9, "stage": "l2", "decision_kind": "store",
            "stakeholder": "", "reason": "r", "content_hash": "h", "mod_time": "m",
            "status": decisions.PENDING, "error": "", "judged_at": "now", "applied_at": "",
        }])
        rows = decisions.list_pending()
        self.assertEqual(len(rows), 1)
        decisions.discard()

    def test_ensure_table_is_idempotent(self):
        decisions.ensure_table()
        decisions._table_ready = False           # 强制再走一次检查
        decisions.ensure_table()                 # 已存在 → 不应报错

    def test_ddl_failure_gives_actionable_error(self):
        """没有建表权限时要能看懂，而不是把 psycopg 的 UndefinedTable 甩给用户。"""
        decisions._table_ready = False
        with mock.patch.object(db, "connect", side_effect=RuntimeError("permission denied")):
            with self.assertRaises(OVError) as ctx:
                decisions.list_pending()
        self.assertEqual(ctx.exception.status, 500)
        self.assertIn("init_db.py", ctx.exception.message)
        self.assertNotIn("UndefinedTable", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
