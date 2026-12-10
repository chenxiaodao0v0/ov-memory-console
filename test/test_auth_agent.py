"""agent 接口的 apply_token 鉴权：令牌只能对应一个人，假令牌 401。

鉴权分两层：
1. **闸门**（app._token_ok，见 test_auth_token / test_auth_http）：
   必须带控制台 token 或 apply token，裸 user 参数一律拒绝；
2. **身份**（agentviews，本文件）：apply token 查库反查 user，查不到就 401，
   前端传的 user 不得覆盖它。

第 2 层用真 PostgreSQL 验证（`member_by_token` 是真实 SQL）。
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pgfixture                                             # noqa: E402
from src.core.ovclient import OVError                        # noqa: E402
from src.domain.agentcfg import AgentStore                   # noqa: E402
from src.views.agentviews import route_agent_bundle, route_agent_identity  # noqa: E402


def make_client(service):
    client = mock.Mock()
    client.agent_service = service
    return client


def service_with(user_id: str | None):
    """假 service：member_by_token 返回 user_id（None 表示令牌无效）。"""
    service = mock.Mock()
    service.store.member_by_token.return_value = (
        None if user_id is None else {"user_id": user_id})
    service.bundle.side_effect = lambda user: {"user_id": user}
    service.set_identity.side_effect = lambda user, identity: {
        "user_id": user, "active_identity": identity, "config_version": 1}
    return service


class ApplyTokenIdentityTests(unittest.TestCase):
    def test_valid_token_resolves_its_own_user(self):
        service = service_with("alice")
        out = route_agent_bundle(make_client(service), {"token": ["tok-1"]}, None)
        self.assertEqual(out["user_id"], "alice")
        service.store.member_by_token.assert_called_once_with("tok-1")

    def test_invalid_token_is_401(self):
        service = service_with(None)
        with self.assertRaises(OVError) as ctx:
            route_agent_bundle(make_client(service), {"token": ["bad"]}, None)
        self.assertEqual(ctx.exception.status, 401)

    def test_token_user_cannot_be_overridden_by_query_user(self):
        """令牌指向 alice，query 里写 bob 也只能拿到 alice 的数据。"""
        service = service_with("alice")
        out = route_agent_bundle(make_client(service),
                                 {"token": ["tok-1"], "user": ["bob"]}, None)
        self.assertEqual(out["user_id"], "alice")

    def test_identity_switch_uses_token_user(self):
        service = service_with("alice")
        out = route_agent_identity(make_client(service), {}, {
            "token": "tok-1", "identity": "personal", "user": "bob"})
        self.assertEqual(out["user_id"], "alice")
        self.assertEqual(out["active_identity"], "personal")

    def test_identity_switch_invalid_token_is_401(self):
        service = service_with(None)
        with self.assertRaises(OVError) as ctx:
            route_agent_identity(make_client(service), {},
                                 {"token": "bad", "identity": "personal"})
        self.assertEqual(ctx.exception.status, 401)

    def test_identity_requires_identity_field(self):
        service = service_with("alice")
        with self.assertRaises(OVError) as ctx:
            route_agent_identity(make_client(service), {}, {"token": "tok-1"})
        self.assertEqual(ctx.exception.status, 400)

    def test_service_not_assembled_is_503(self):
        client = mock.Mock()
        client.agent_service = None
        with self.assertRaises(OVError) as ctx:
            route_agent_bundle(client, {"token": ["tok"]}, None)
        self.assertEqual(ctx.exception.status, 503)


class AgentStoreTokenTests(unittest.TestCase):
    """真库：apply_token 是唯一索引 + 重签后旧令牌失效。"""

    @classmethod
    def setUpClass(cls):
        pgfixture.setup()

    def setUp(self):
        self.store = AgentStore()
        with pgfixture.db.connect() as conn:
            conn.execute("DELETE FROM agent_members WHERE user_id LIKE 'auth_%'")

    def tearDown(self):
        with pgfixture.db.connect() as conn:
            conn.execute("DELETE FROM agent_members WHERE user_id LIKE 'auth_%'")

    def test_token_roundtrip_and_rotation(self):
        user = "auth_alice"
        self.store.ensure_member(user)
        old = self.store.bump_version(user, apply_token="tok-old")["apply_token"]
        self.assertEqual(old, "tok-old")
        self.assertEqual(self.store.member_by_token("tok-old")["user_id"], user)

        self.store.bump_version(user, apply_token="tok-new")
        self.assertIsNone(self.store.member_by_token("tok-old"),
                          "重签后旧令牌必须失效")
        self.assertEqual(self.store.member_by_token("tok-new")["user_id"], user)

    def test_unknown_and_blank_token(self):
        self.assertIsNone(self.store.member_by_token("never-issued"))
        self.assertIsNone(self.store.member_by_token(""))


if __name__ == "__main__":
    unittest.main()
