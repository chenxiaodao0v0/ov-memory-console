"""App 案例分享 API 的安全边界与路由测试。

核心不变量：
1. user 只能从 apply_token 反查，前端传的 user 被忽略（不能看别人的）
2. URI 必须是本人个人空间，团队空间/别人的空间一律拒绝
3. 三条路由已注册且免控制台 token
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.views.agentviews import _assert_personal_uri, _agent_user
from src.views.api_routes import ROUTES
from src.core.ovclient import OVError


class ShareSafetyTest(unittest.TestCase):
    def test_personal_uri_accepted(self):
        uri = "viking://user/alice/memories/cases/foo.md"
        self.assertEqual(_assert_personal_uri("alice", uri), uri)

    def test_other_user_uri_rejected(self):
        with self.assertRaises(OVError) as ctx:
            _assert_personal_uri("alice", "viking://user/bob/memories/cases/foo.md")
        self.assertEqual(ctx.exception.status, 400)

    def test_team_uri_rejected(self):
        for uri in [
            "viking://user/team-abc/memories/cases/foo.md",
            "viking://resources/team-memory/cases/foo.md",
            "viking://agent/skills/x.md",
        ]:
            with self.subTest(uri=uri), self.assertRaises(OVError):
                _assert_personal_uri("alice", uri)

    def test_user_from_token_not_from_body(self):
        """前端伪造 user=bob，服务端仍返回 token 对应的 alice。"""
        service = mock.Mock()
        service.store.member_by_token.return_value = {"user_id": "alice"}
        client = mock.Mock()
        client.agent_service = service
        payload = {"token": "tok", "user": "bob"}
        self.assertEqual(_agent_user(client, payload), "alice")
        # 确认忽略了 body 里的 user
        service.store.member_by_token.assert_called_once_with("tok")

    def test_invalid_token_rejected(self):
        service = mock.Mock()
        service.store.member_by_token.return_value = None
        client = mock.Mock()
        client.agent_service = service
        with self.assertRaises(OVError) as ctx:
            _agent_user(client, {"token": "bad"})
        self.assertEqual(ctx.exception.status, 401)

    def test_routes_registered(self):
        for method, path in [
            ("GET", "/api/agent/share/cases"),
            ("POST", "/api/agent/share/original"),
            ("POST", "/api/agent/share/distill"),
            ("POST", "/api/agent/share/content"),
        ]:
            self.assertIn((method, path), ROUTES)

    def test_content_route_rejects_other_user_uri(self):
        """详情 API 复用 _assert_personal_uri：别人的案例不能读。"""
        from src.views.agentviews import route_agent_share_content
        service = mock.Mock()
        service.store.member_by_token.return_value = {"user_id": "alice"}
        client = mock.Mock()
        client.agent_service = service
        with self.assertRaises(OVError) as ctx:
            route_agent_share_content(client, {}, {"token": "tok",
                "uri": "viking://user/bob/memories/cases/x.md"})
        self.assertEqual(ctx.exception.status, 400)


    def test_case_team_from_backflow_note(self):
        """回流案例正文带团队标记，个人原创案例没有。"""
        from src.domain.compose import _case_team
        self.assertEqual(_case_team("[回流] 团队「控制台联调验证」的会话 x，同步到你的空间。"),
                         "控制台联调验证")
        self.assertEqual(_case_team("普通个人案例正文"), "")


    def test_prefix_filter_stays_in_personal_space(self):
        """前缀筛选只在本人个人空间做，不切到团队空间。"""
        from src.views.agentviews import route_agent_share_cases
        service = mock.Mock()
        service.store.member_by_token.return_value = {"user_id": "alice"}
        client = mock.Mock()
        client.agent_service = service
        with mock.patch("src.domain.compose.list_cases", return_value={"total": 0, "cases": []}) as lc:
            r = route_agent_share_cases(client, {"prefix": ["team-console-verify"]}, {"token": "tok"})
            self.assertEqual(lc.call_args[0][1], "alice")   # 始终是本人
            self.assertEqual(lc.call_args[1]["prefix"], "team-console-verify")

if __name__ == "__main__":
    unittest.main()