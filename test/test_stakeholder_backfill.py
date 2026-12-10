"""回填干系人后，统计缓存必须失效（否则「点了回填但标签不出现」）。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import src.views.projectviews as projectviews                    # noqa: E402
import src.domain.tenantmem.stakeholder as stakeholder          # noqa: E402


class FakeClient:
    def admin_key(self):
        return ("k", "admin")


class BackfillCacheTests(unittest.TestCase):
    def setUp(self):
        projectviews._TENANT_CACHE.clear()

    def tearDown(self):
        projectviews._TENANT_CACHE.clear()

    def _call(self, dry_run=False):
        with mock.patch.object(stakeholder, "backfill_project",
                               return_value={"project_id": "signup", "scanned": 46,
                                             "hit": 1, "changed": 1}):
            return projectviews.route_project_stakeholder_backfill(
                FakeClient(), {"id": ["signup"]}, {"dry_run": dry_run})

    def test_backfill_invalidates_tenant_cache(self):
        projectviews._TENANT_CACHE.set("signup", ("fp-old", {"u": "旧结果"}))
        self._call(dry_run=False)
        self.assertIsNone(projectviews._TENANT_CACHE.get("signup"),
                         "回填后统计缓存必须作废，否则胶囊还是旧标签")

    def test_dry_run_keeps_cache(self):
        projectviews._TENANT_CACHE.set("signup", ("fp", {"u": "旧结果"}))
        self._call(dry_run=True)
        self.assertIsNotNone(projectviews._TENANT_CACHE.get("signup"), "只读演练不该动缓存")

    def test_other_projects_untouched(self):
        projectviews._TENANT_CACHE.set("signup", ("fp", {}))
        projectviews._TENANT_CACHE.set("aitr", ("fp2", {}))
        self._call()
        self.assertIsNotNone(projectviews._TENANT_CACHE.get("aitr"))




class CustomCustomerMatchTests(unittest.TestCase):
    """自定义客户（不在白名单里）也要能参与干系人回填。"""

    def test_literal_match_without_alias_table(self):
        from src.domain.tenantmem.stakeholder import stakeholders_for
        body = "本次改动涉及蜜雪冰城门店的报名数据权限过滤。"
        self.assertEqual(stakeholders_for(body, ("蜜雪冰城",), {}), "蜜雪冰城")

    def test_multiple_customers_joined(self):
        from src.domain.tenantmem.stakeholder import stakeholders_for
        body = "乐高与蜜雪冰城两个客户的需求都要兼容。"
        self.assertEqual(stakeholders_for(body, ("乐高", "蜜雪冰城"), {}), "乐高、蜜雪冰城")

    def test_no_mention_returns_empty(self):
        from src.domain.tenantmem.stakeholder import stakeholders_for
        self.assertEqual(stakeholders_for("与客户无关的通用改动", ("蜜雪冰城",), {}), "")


if __name__ == "__main__":
    unittest.main()
