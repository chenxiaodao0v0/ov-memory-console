"""租户白名单：环境变量优先、非法 JSON 回落、只读文件给可执行提示。"""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVError                        # noqa: E402
from src.views import tenantviews                            # noqa: E402


class TenantWhitelistEnvTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop(tenantviews.TENANTS_ENV, None)
        tenantviews._WHITELIST_CACHE.clear()

    def tearDown(self):
        os.environ.pop(tenantviews.TENANTS_ENV, None)
        tenantviews._WHITELIST_CACHE.clear()

    def test_env_wins_over_file(self):
        os.environ[tenantviews.TENANTS_ENV] = json.dumps(
            {"测试客户": ["test", "ts"]}, ensure_ascii=False)
        self.assertEqual(tenantviews._tenants(None), {"测试客户": ["test", "ts"]})

    def test_aliases_are_trimmed_and_empties_dropped(self):
        os.environ[tenantviews.TENANTS_ENV] = json.dumps(
            {" 乐高 ": [" lego ", "", "  "]}, ensure_ascii=False)
        self.assertEqual(tenantviews._tenants(None), {"乐高": ["lego"]})

    def test_invalid_json_falls_back_to_file(self):
        os.environ[tenantviews.TENANTS_ENV] = "{不是 JSON"
        tenants = tenantviews._tenants(None)
        self.assertTrue(tenants, "非法 JSON 应回落到 config.json / 内置兜底")

    def test_empty_env_falls_back(self):
        os.environ[tenantviews.TENANTS_ENV] = "   "
        self.assertTrue(tenantviews._tenants(None))


class TenantWhitelistSaveTests(unittest.TestCase):
    def test_readonly_config_gives_actionable_error(self):
        """容器里 /app/config.json 只读：保存要能看懂下一步做什么。"""
        config_path = tenantviews._config_path()
        with mock.patch.object(type(config_path), "write_text",
                               side_effect=OSError("Read-only file system")):
            with self.assertRaises(OVError) as ctx:
                tenantviews.route_tenant_whitelist(
                    None, {}, {"tenants": {"乐高": ["lego"]}})
        message = ctx.exception.message
        self.assertIn(tenantviews.TENANTS_ENV, message)
        self.assertIn("只读", message)
        self.assertNotIn("Read-only file system", message)




class DefaultTenantsTests(unittest.TestCase):
    def test_default_covers_company_customers(self):
        """公司环境不改任何配置时，兜底名单也要覆盖现有客户。"""
        defaults = tenantviews.DEFAULT_TENANTS
        self.assertGreaterEqual(len(defaults), 25, "内置名单应覆盖公司现有客户")
        for name in ("乐高", "星巴克", "福耀", "喜茶", "万和", "中国双汇", "雅迪"):
            self.assertIn(name, defaults)
        self.assertIn("lego", defaults["乐高"])

    def test_env_still_overrides_defaults(self):
        os.environ[tenantviews.TENANTS_ENV] = json.dumps(
            {"只有这个": ["only"]}, ensure_ascii=False)
        try:
            self.assertEqual(tenantviews._tenants(None), {"只有这个": ["only"]})
        finally:
            os.environ.pop(tenantviews.TENANTS_ENV, None)

    def test_default_matches_local_config(self):
        """内置名单必须和本地 config.json 一致，避免两处漂移。"""
        import json as _json
        from pathlib import Path
        local = _json.loads((Path(__file__).resolve().parents[1] / "config.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(tenantviews.DEFAULT_TENANTS, local["tenant_tenants"])


if __name__ == "__main__":
    unittest.main()
