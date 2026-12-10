"""守门测试：加了新表就必须升 SCHEMA_VERSION。

这是 P0 的核心约束。历史故障（`project_decisions` 缺表导致页面 500）的根因就是
「DDL 加了表，版本号没变，启动检查只看版本号」。现在把这条规则固化成测试：
只要 DDL 里的表数变了而版本号没跟着变，测试就红。

维护方式：
- 加/删表 → 同步改 `EXPECTED_TABLE_COUNT`
- 同时把 `src/core/schema.py` 的 SCHEMA_VERSION +1
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import schema                                  # noqa: E402

# 与 DDL 表数量绑定：改动 schema.pg.sql 后必须先改这里，强迫作者思考版本号
EXPECTED_TABLE_COUNT = 15
# 与 src/core/schema.py 的 SCHEMA_VERSION 绑定
EXPECTED_SCHEMA_VERSION = 2


class SchemaVersionGuardTests(unittest.TestCase):
    def test_table_count_matches_ddl(self):
        actual = len(schema.expected_tables())
        self.assertEqual(
            actual, EXPECTED_TABLE_COUNT,
            f"DDL 表数从 {EXPECTED_TABLE_COUNT} 变成 {actual}："
            "请同步 SCHEMA_VERSION +1，并更新本测试的 EXPECTED_TABLE_COUNT",
        )

    def test_schema_version_matches(self):
        self.assertEqual(
            schema.SCHEMA_VERSION, EXPECTED_SCHEMA_VERSION,
            "改 SCHEMA_VERSION 时必须同步更新本测试（提醒：老库需要跑 init_db.py）",
        )

    def test_init_db_uses_shared_source(self):
        """init_db.py 不许再自己手写表清单（否则又会漂移）。"""
        from pathlib import Path

        text = (Path(__file__).resolve().parents[1] / "scripts" / "init_db.py") \
            .read_text(encoding="utf-8")
        self.assertIn("from src.core.schema import", text)
        self.assertNotIn("EXPECTED_TABLES = (", text,
                         "表清单必须来自 src.core.schema，不能手写第二份")


if __name__ == "__main__":
    unittest.main()
