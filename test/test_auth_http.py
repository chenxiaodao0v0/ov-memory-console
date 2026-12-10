"""鉴权闸门的 HTTP 层测试：真起一个 ConsoleServer，验证状态码。

单元测试（test_auth_token.py）验证 `_token_ok` 的判定；
这里验证**分发顺序**——鉴权必须发生在路由执行之前，且 401 不能泄露业务错误。
"""

import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as console_app                                   # noqa: E402
from src.core.ovclient import OVError                        # noqa: E402

TOKEN = "ovs-http-test-token"


class _StubClient:
    """只提供鉴权与探针路由需要的最小面。"""

    def __init__(self, token: str):
        self.config = SimpleNamespace(console_token=token)
        self.startup_error = "stub 降级：用于测试鉴权顺序"

    def admin_key(self):
        raise OVError(503, "stub 不该被调用")

    def resolve_account(self):
        return "test"


class _Server:
    """在随机端口起一个真 HTTP 服务，带一条探针路由。"""

    PROBE = "/api/__auth_probe__"

    def __init__(self, token: str):
        self.client = _StubClient(token)
        self.server = console_app.ConsoleServer(("127.0.0.1", 0), self.client)
        self.port = self.server.server_address[1]
        # 探针路由：走得越深说明鉴权越靠后
        self._registered = []
        for method in ("GET", "POST"):
            console_app.ROUTES[(method, self.PROBE)] = self._probe
            self._registered.append((method, self.PROBE))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @staticmethod
    def _probe(client, query, body):
        return {"reached": True, "user": (query.get("user") or [""])[0],
                "body_token": bool((body or {}).get("token"))}

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        for key in self._registered:
            console_app.ROUTES.pop(key, None)

    def call(self, path, method="GET", token=None, body=None):
        headers = {}
        if token:
            headers["X-Console-Token"] = token
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}


class HttpAuthGateTests(unittest.TestCase):
    def test_protected_route_requires_token(self):
        with _Server(TOKEN) as srv:
            status, payload = srv.call(srv.PROBE)
        self.assertEqual(status, 401)
        self.assertNotIn("reached", payload, "未鉴权请求不该执行路由")

    def test_correct_token_reaches_route(self):
        with _Server(TOKEN) as srv:
            status, payload = srv.call(srv.PROBE, token=TOKEN)
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("reached"))

    def test_wrong_token_does_not_reach_route(self):
        with _Server(TOKEN) as srv:
            status, payload = srv.call(srv.PROBE, token=TOKEN + "-x")
        self.assertEqual(status, 401)
        self.assertNotIn("reached", payload)

    def test_health_is_public_even_without_token(self):
        with _Server(TOKEN) as srv:
            status, _payload = srv.call("/api/health")
        # 免 token 放行后进入路由；stub 的 startup_error 让它显式返回 503
        self.assertEqual(status, 503, "应通过鉴权、由路由给出降级原因")

    def test_query_token_does_not_bypass(self):
        with _Server(TOKEN) as srv:
            status, payload = srv.call(f"{srv.PROBE}?token={TOKEN}")
        self.assertEqual(status, 401)
        self.assertNotIn("reached", payload)

    def test_bare_user_parameter_does_not_bypass(self):
        """历史漏洞：/api/agent/bundle?user=alice 曾能匿名读到别人档案。"""
        with _Server(TOKEN) as srv:
            for path in (f"{srv.PROBE}?user=alice",):
                status, payload = srv.call(path)
                self.assertEqual(status, 401)
                self.assertNotIn("reached", payload)

    def test_unknown_route_returns_404_before_auth(self):
        with _Server(TOKEN) as srv:
            status, _ = srv.call("/api/__nope__")
        self.assertEqual(status, 404)

    def test_invalid_json_body_is_rejected_without_executing(self):
        """POST 先读 body；非法 JSON 直接 400，不执行路由。"""
        with _Server(TOKEN) as srv:
            req = urllib.request.Request(
                f"http://127.0.0.1:{srv.port}{srv.PROBE}", data=b"{not json",
                headers={"Content-Type": "application/json",
                         "X-Console-Token": TOKEN}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=15)
        self.assertEqual(ctx.exception.code, 400)

    def test_no_console_token_configured_opens_everything(self):
        """本地开发模式：未配 token 时全放行（含 agent 接口）。"""
        with _Server("") as srv:
            status, payload = srv.call(f"{srv.PROBE}?user=alice")
        self.assertEqual(status, 200)
        self.assertTrue(payload.get("reached"))


if __name__ == "__main__":
    unittest.main()
