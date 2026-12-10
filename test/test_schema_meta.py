"""schema 单一事实源：表清单来自 DDL、缺表可检测、status 有缓存。

这些用例**不依赖数据库**（用假连接），保证任何环境都能跑；
真实的缺表检测由 CI 里的 PostgreSQL service 覆盖。
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import db, schema                              # noqa: E402


class _FakeRow(dict):
    pass


class _FakeConn:
    def __init__(self, tables):
        self._tables = list(tables)
        self.queries = 0

    def execute(self, sql, args=()):
        self.queries += 1
        return self

    def fetchall(self):
        return [_FakeRow(name=name) for name in self._tables]


class ExpectedTablesTests(unittest.TestCase):
    def test_tables_come_from_ddl(self):
        tables = schema.expected_tables()
        self.assertGreaterEqual(len(tables), 15, "应解析出全部表")
        for name in ("schema_version", "shared_assets", "project_decisions",
                     "compose_share_cases"):
            self.assertIn(name, tables)

    def test_no_duplicate_names(self):
        tables = schema.expected_tables()
        self.assertEqual(len(tables), len(set(tables)))

    def test_commented_create_table_is_ignored(self):
        tmp = mock.patch.object(schema, "SCHEMA_FILE")
        fake = tmp.start()
        fake.read_text.return_value = (
            "-- CREATE TABLE IF NOT EXISTS commented_out (id int);\n"
            "CREATE TABLE IF NOT EXISTS real_one (id int);\n"
        )
        try:
            self.assertEqual(schema.expected_tables(), ("real_one",))
        finally:
            tmp.stop()

    def test_missing_when_ddl_unreadable(self):
        with mock.patch.object(schema, "SCHEMA_FILE") as fake:
            fake.read_text.side_effect = OSError("boom")
            self.assertEqual(schema.expected_tables(), ())


class MissingTablesTests(unittest.TestCase):
    def test_reports_only_absent_tables(self):
        present = list(schema.EXPECTED_TABLES)
        present.remove("project_decisions")
        missing = schema.missing_tables(_FakeConn(present))
        self.assertEqual(missing, ["project_decisions"])

    def test_all_present_returns_empty(self):
        self.assertEqual(schema.missing_tables(_FakeConn(schema.EXPECTED_TABLES)), [])

    def test_query_failure_is_not_fatal(self):
        class Broken:
            def execute(self, *a, **k):
                raise RuntimeError("no permission")

        self.assertEqual(schema.missing_tables(Broken()), [],
                         "诊断失败不能阻断启动")


class SchemaStatusTests(unittest.TestCase):
    def setUp(self):
        schema.invalidate()

    def tearDown(self):
        schema.invalidate()

    def test_status_shape(self):
        present = list(schema.EXPECTED_TABLES)
        present.remove("teams")
        called = {"n": 0}

        def fake_missing(conn=None):
            called["n"] += 1
            return ["teams"]

        with mock.patch.object(schema, "missing_tables", fake_missing), \
                mock.patch.object(db, "schema_version", return_value=2):
            first = schema.status()
            second = schema.status()          # 命中 30 秒缓存

        self.assertEqual(called["n"], 1, "TTL 内应复用结论，避免 health 探针压库")
        self.assertFalse(first["ok"])
        self.assertEqual(first["missing"], ["teams"])
        self.assertEqual(first["version"], 2)
        self.assertEqual(first["expected"], len(schema.EXPECTED_TABLES))
        self.assertEqual(second["ok"], first["ok"])

    def test_force_bypasses_cache(self):
        called = {"n": 0}

        def fake_missing(conn=None):
            called["n"] += 1
            return []

        with mock.patch.object(schema, "missing_tables", fake_missing), \
                mock.patch.object(db, "schema_version", return_value=2):
            schema.status()
            schema.status(force=True)
        self.assertEqual(called["n"], 2)

    def test_invalidate_clears_cache(self):
        called = {"n": 0}

        def fake_missing(conn=None):
            called["n"] += 1
            return []

        with mock.patch.object(schema, "missing_tables", fake_missing), \
                mock.patch.object(db, "schema_version", return_value=2):
            schema.status()
            schema.invalidate()
            schema.status()
        self.assertEqual(called["n"], 2)

    def test_returned_dict_is_a_copy(self):
        with mock.patch.object(schema, "missing_tables", return_value=[]), \
                mock.patch.object(db, "schema_version", return_value=2):
            first = schema.status()
            first["missing"].append("被外部改了")
            self.assertEqual(schema.status()["missing"], [])


if __name__ == "__main__":
    unittest.main()
