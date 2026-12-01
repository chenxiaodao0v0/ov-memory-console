"""gateway_models 必须和 _request 一样应用 tls_verify。

内网自签证书环境（OV_TLS_VERIFY=false）下若 gateway_models 漏传 context，
bind 会 CERTIFICATE_VERIFY_FAILED 并被误报成"钥匙失效"。
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import src.core.ovclient as ovclient


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps({"data": [{"id": "m1"}, {"id": "m2"}]}).encode("utf-8")


class GatewayModelsTlsTest(unittest.TestCase):
    def _client(self, tls_verify):
        client = object.__new__(ovclient.OVClient)
        client.config = mock.Mock()
        client.config.server_url = "https://ov.example.com"
        client.config.tls_verify = tls_verify
        client.config.request_timeout_seconds = 10
        return client

    def test_gateway_models_passes_ssl_context(self):
        client = self._client(tls_verify=False)
        with mock.patch.object(ovclient.urllib.request, "urlopen", return_value=FakeResponse()) as up:
            names = client.gateway_models("ovgw_test")
        self.assertEqual(names, ["m1", "m2"])
        # 关键断言：urlopen 收到了 context，且该 context 关闭了校验
        kwargs = up.call_args.kwargs
        self.assertIn("context", kwargs)
        self.assertEqual(kwargs["context"].verify_mode, ovclient.ssl.CERT_NONE)

    def test_gateway_models_uses_default_verify_when_enabled(self):
        client = self._client(tls_verify=True)
        with mock.patch.object(ovclient.urllib.request, "urlopen", return_value=FakeResponse()) as up:
            client.gateway_models("ovgw_test")
        kwargs = up.call_args.kwargs
        self.assertEqual(kwargs["context"].verify_mode, ovclient.ssl.CERT_REQUIRED)


if __name__ == "__main__":
    unittest.main()
