"""health 里的模型通道状态：能看出「配没配」，但绝不回显密钥。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.views.api_routes import _vlm_status                    # noqa: E402


class VlmStatusTests(unittest.TestCase):
    def test_reports_configured_without_secret(self):
        status = _vlm_status()
        self.assertIn("configured", status)
        self.assertIn("model", status)
        self.assertIn("api_host", status)
        self.assertIn("missing", status)
        # 任何字段都不能带出密钥
        dumped = str(status)
        self.assertNotIn("sk-", dumped)
        self.assertNotIn("api_key", dumped)

    def test_missing_env_are_named(self):
        fake = {"api_base": "", "api_key": "", "model": ""}
        import src.domain.compose as compose_mod
        original = compose_mod.vlm_settings
        from src.views import api_routes
        try:
            compose_mod.vlm_settings = lambda: fake   # 模块内延迟导入，打补丁即可
            status = api_routes._vlm_status()
        finally:
            compose_mod.vlm_settings = original
        self.assertFalse(status["configured"])
        self.assertEqual(set(status["missing"]),
                         {"OV_VLM_API_BASE", "OV_VLM_API_KEY", "OV_VLM_MODEL"})


if __name__ == "__main__":
    unittest.main()
