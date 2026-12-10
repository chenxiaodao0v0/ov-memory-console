"""模型通道的 TLS：内网自签证书要能用（跟随 OV 开关 / 企业 CA），且错误要说清。"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ssl                                                    # noqa: E402

from src.domain import compose                                # noqa: E402


class VlmTlsSwitchTests(unittest.TestCase):
    def setUp(self):
        self._saved = {name: os.environ.get(name) for name in
                       (compose.VLM_TLS_VERIFY_ENV, "OV_TLS_VERIFY", compose.VLM_CA_ENV)}
        for name in self._saved:
            os.environ.pop(name, None)
        compose._SSL_CONTEXTS.clear()

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        compose._SSL_CONTEXTS.clear()

    def _verify_mode(self) -> int:
        return compose.vlm_ssl_context().verify_mode

    def test_explicit_vlm_switch_wins(self):
        os.environ[compose.VLM_TLS_VERIFY_ENV] = "0"
        os.environ["OV_TLS_VERIFY"] = "1"
        self.assertEqual(self._verify_mode(), ssl.CERT_NONE)

    def test_follows_ov_switch_when_not_set(self):
        os.environ["OV_TLS_VERIFY"] = "0"
        self.assertEqual(self._verify_mode(), ssl.CERT_NONE)

    def test_default_is_verify(self):
        with mock.patch.object(compose, "Path", Path):
            with mock.patch("src.paths.ROOT", Path(tempfile.mkdtemp())):
                self.assertEqual(self._verify_mode(), ssl.CERT_REQUIRED)

    def test_follows_console_config_tls_verify(self):
        """容器里 config.json 由 Secret 挂载：OV 关了校验，模型通道也要跟着关。"""
        root = Path(tempfile.mkdtemp())
        (root / "config.json").write_text(json.dumps({"tls_verify": False}), encoding="utf-8")
        with mock.patch("src.paths.ROOT", root):
            self.assertEqual(self._verify_mode(), ssl.CERT_NONE)

    def test_ca_file_is_actually_loaded(self):
        """OV_VLM_CA_FILE 指向的证书必须真的被读（路径错就该报错，而不是悄悄跳过）。"""
        os.environ[compose.VLM_TLS_VERIFY_ENV] = "1"
        os.environ[compose.VLM_CA_ENV] = os.path.join(tempfile.gettempdir(), "no-such-ca.pem")
        with self.assertRaises(FileNotFoundError):
            compose.vlm_ssl_context()


class VlmCertificateErrorTests(unittest.TestCase):
    def test_cert_error_is_not_reported_as_timeout(self):
        """自签证书失败要说「证书校验失败 + 怎么关」，不能混成超时。"""
        settings = {"api_base": "https://127.0.0.1:9/v1", "api_key": "k", "model": "m"}
        with mock.patch.object(compose, "vlm_settings", return_value=settings):
            with mock.patch.object(compose.urllib.request, "urlopen",
                                   side_effect=_ssl_error()):
                with self.assertRaises(compose.OVError) as ctx:
                    compose._chat([{"role": "user", "content": "x"}], settings)
        message = ctx.exception.message
        self.assertIn("证书校验失败", message)
        self.assertIn(compose.VLM_TLS_VERIFY_ENV, message)
        self.assertIn(compose.VLM_CA_ENV, message)
        self.assertNotIn("超时", message)


def _ssl_error():
    import urllib.error

    class Reason:
        def __str__(self):
            return ("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:"
                    " self signed certificate (_ssl.c:1007)")

    return urllib.error.URLError(Reason())


if __name__ == "__main__":
    unittest.main()
