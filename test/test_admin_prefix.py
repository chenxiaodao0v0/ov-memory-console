"""控制台挂在 /admin 子路径下时的路由测试。

平台部署时网关把路径原样透传给控制台（不剥前缀），请求到 ConsoleHandler
仍是 /admin/api/...。_dispatch 统一剥掉前缀，让控制台自身无需认识 /admin。
"""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import ConsoleHandler


class FakeClient:
    class Config:
        console_token = ""

    config = Config()


class AdminPrefixTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ConsoleHandler)
        cls.server.client = FakeClient()
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def _get(self, path):
        """返回 (status, body_text, final_url)；HTTP 错误也读回 body 便于断言。"""
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8"), resp.geturl()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8"), ""

    def test_admin_index_redirects_to_trailing_slash(self):
        """/admin 必须 302 到 /admin/，否则相对路径的 CSS/JS 会打到域名根路径。"""
        status, body, url = self._get("/admin")
        self.assertEqual(status, 200)
        self.assertTrue(url.endswith("/admin/"), url)
        self.assertIn("<!doctype html>", body.lower())

    def test_admin_slash_serves_html(self):
        status, body, _ = self._get("/admin/")
        self.assertEqual(status, 200)
        self.assertIn("<!doctype html>", body.lower())

    def test_unknown_admin_route_reports_stripped_path(self):
        """报错里显示剥掉前缀后的路径，证明 /admin 没进路由层。"""
        status, body, _ = self._get("/admin/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("未知路由 GET /api/does-not-exist", body)
        self.assertNotIn("/admin/api/does-not-exist", body)

    def test_root_unknown_route_still_works(self):
        """本地 8765 直连（无 /admin）行为不变。"""
        status, body, _ = self._get("/api/does-not-exist")
        self.assertEqual(status, 404)
        self.assertIn("未知路由 GET /api/does-not-exist", body)


if __name__ == "__main__":
    unittest.main()
