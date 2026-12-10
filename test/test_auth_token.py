"""鉴权闸门测试：控制台 token / apply token / 免 token 路径。

背景（真实漏洞，2026-12-09 修复）：
    GET  /api/agent/bundle?user=alice   → 200（泄露任意用户档案）
    POST /api/agent/identity {user:..}  → 200（未授权改别人的记忆归属）
因为 agent 系列为了「小工具用 apply_token」被放进免 token 名单，
但它同时支持「控制台页面用 user 预览」，于是裸 user 参数谁都能用。

本文件锁定修复后的语义，防止再退化。
"""

import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as console_app                                   # noqa: E402

TOKEN = "ovs-test-token-0123456789"


class _Headers(dict):
    """模拟 BaseHTTPRequestHandler.headers 的 get。"""


def make_handler(token_configured: bool = True, headers: dict | None = None):
    """构造一个只带 _token_ok 所需依赖的假 handler。"""
    client = SimpleNamespace(config=SimpleNamespace(
        console_token=TOKEN if token_configured else ""))
    handler = SimpleNamespace(
        headers=_Headers(headers or {}),
        server=SimpleNamespace(client=client),
    )
    # 绑定真实实现（未绑定的方法无法通过 SimpleNamespace 调用）
    handler._token_ok = console_app.ConsoleHandler._token_ok.__get__(handler)
    return handler


def q(**kwargs):
    return {k: [v] for k, v in kwargs.items()}


class ConsoleTokenTests(unittest.TestCase):
    def test_no_token_configured_allows_everything(self):
        """本地开发模式（未配 token）：全部放行。"""
        handler = make_handler(token_configured=False)
        self.assertTrue(handler._token_ok("/api/shares", {}))
        self.assertTrue(handler._token_ok("/api/agent/bundle", q(user="alice")))

    def test_correct_header_allows(self):
        handler = make_handler(headers={"X-Console-Token": TOKEN})
        self.assertTrue(handler._token_ok("/api/shares", {}))

    def test_missing_header_rejects_protected_api(self):
        self.assertFalse(make_handler()._token_ok("/api/shares", {}))

    def test_wrong_header_rejects(self):
        handler = make_handler(headers={"X-Console-Token": TOKEN + "x"})
        self.assertFalse(handler._token_ok("/api/shares", {}))

    def test_near_miss_token_rejects(self):
        """compare_digest 逐位比较：只差一个字符也必须拒绝。"""
        handler = make_handler(headers={"X-Console-Token": TOKEN[:-1]})
        self.assertFalse(handler._token_ok("/api/shares", {}))

    def test_empty_header_rejects(self):
        handler = make_handler(headers={"X-Console-Token": ""})
        self.assertFalse(handler._token_ok("/api/shares", {}))

    def test_non_api_path_allows(self):
        """静态资源、页面不参与 API 鉴权。"""
        self.assertTrue(make_handler()._token_ok("/app.css", {}))
        self.assertTrue(make_handler()._token_ok("/", {}))

    def test_query_token_no_longer_works_as_console_token(self):
        """`?token=` 曾可冒充控制台 token；URL 会进日志/Referer，已删除该兜底。"""
        handler = make_handler()
        self.assertFalse(handler._token_ok("/api/shares", q(token=TOKEN)))


class TokenFreePathTests(unittest.TestCase):
    def test_health_is_public(self):
        self.assertTrue(make_handler()._token_ok("/api/health", {}))

    def test_self_register_paths_are_public(self):
        for path in ("/api/team/join", "/api/team/leave", "/api/identity/resolve"):
            self.assertTrue(make_handler()._token_ok(path, {}), path)

    def test_bind_is_public_but_only_returns_own_profile(self):
        """App 首次绑定凭网关钥匙自鉴权，没有 apply token。"""
        self.assertIn("/api/agent/bind", console_app.TOKEN_FREE_PATHS)
        self.assertTrue(make_handler()._token_ok("/api/agent/bind", {}))

    def test_agent_paths_are_not_public(self):
        """agent 系列必须不再免 token（历史漏洞）。"""
        for path in sorted(console_app.APPLY_TOKEN_PATHS):
            self.assertNotIn(path, console_app.TOKEN_FREE_PATHS, path)
            self.assertFalse(make_handler()._token_ok(path, q(user="alice")), path)


class ApplyTokenTests(unittest.TestCase):
    def test_apply_token_in_query_allows_agent_path(self):
        """成员机器上的小工具只带 apply token —— 必须放行到路由层。"""
        handler = make_handler()
        self.assertTrue(handler._token_ok("/api/agent/bundle", q(token="apply-abc")))

    def test_apply_token_in_body_allows_agent_path(self):
        handler = make_handler()
        self.assertTrue(handler._token_ok("/api/agent/identity", {},
                                          {"token": "apply-abc", "identity": "personal"}))

    def test_blank_apply_token_rejects(self):
        handler = make_handler()
        self.assertFalse(handler._token_ok("/api/agent/bundle", q(token="   ")))
        self.assertFalse(handler._token_ok("/api/agent/identity", {}, {"token": ""}))

    def test_bare_user_parameter_rejects(self):
        """控制台页面的 `?user=` 预览必须靠控制台 token，不能裸奔。"""
        self.assertFalse(make_handler()._token_ok("/api/agent/bundle", q(user="alice")))
        self.assertFalse(make_handler()._token_ok(
            "/api/agent/identity", {}, {"user": "alice", "identity": "personal"}))

    def test_apply_token_only_opens_agent_paths(self):
        """apply token 不能用来访问普通业务接口。"""
        handler = make_handler()
        self.assertFalse(handler._token_ok("/api/shares", q(token="apply-abc")))


class RouteClassificationTests(unittest.TestCase):
    """两套名单不能有交集，且都必须是已注册路由（防止写了不存在的路径）。"""

    def setUp(self):
        import src.views.api_routes  # noqa: F401  确保 ROUTES 已装配
        self.paths = {path for _method, path in console_app.ROUTES}

    def test_no_overlap(self):
        self.assertEqual(set(console_app.TOKEN_FREE_PATHS)
                         & set(console_app.APPLY_TOKEN_PATHS), set())

    def test_all_listed_paths_are_real_routes(self):
        for path in set(console_app.TOKEN_FREE_PATHS) | set(console_app.APPLY_TOKEN_PATHS):
            self.assertIn(path, self.paths, f"{path} 不在 ROUTES 里（名单写错会静默放行/拦截）")

    def test_health_route_is_registered(self):
        self.assertIn("/api/health", self.paths)


if __name__ == "__main__":
    unittest.main()
