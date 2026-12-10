"""模型调用容错：可重试错误退避重试、不可重试立刻失败、总预算不被放大。"""

import json
import os
import sys
import urllib.error
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain import compose                                # noqa: E402

SETTINGS = {"api_base": "https://vlm.example/v1", "api_key": "k", "model": "m"}
MESSAGES = [{"role": "user", "content": "hi"}]


class _Resp:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload


def _ok(content="结果"):
    return _Resp({"choices": [{"message": {"content": content}}]})


def _http_error(code, body=b"boom"):
    class _FakeHTTP(urllib.error.HTTPError):
        def read(self, amt=None):
            return body

    return _FakeHTTP("https://vlm.example", code, "err", {}, None)


class RetryBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        patcher = mock.patch.object(compose.time, "sleep", self.sleeps.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _call(self, **kwargs):
        return compose._chat(MESSAGES, SETTINGS, **kwargs)

    def test_retries_5xx_then_succeeds(self):
        side = [_http_error(503), _ok()]
        with mock.patch.object(compose.urllib.request, "urlopen", side_effect=side) as m:
            result = self._call()
        self.assertEqual(result, "结果")
        self.assertEqual(m.call_count, 2, "5xx 应重试一次")
        self.assertEqual(len(self.sleeps), 1)

    def test_does_not_retry_401(self):
        with mock.patch.object(compose.urllib.request, "urlopen",
                               side_effect=_http_error(401)) as m:
            with self.assertRaises(compose.OVError) as ctx:
                self._call()
        self.assertEqual(m.call_count, 1, "鉴权错误重试只会更慢")
        self.assertIn("401", ctx.exception.message)
        self.assertFalse(getattr(ctx.exception, "retryable", True))

    def test_retries_network_error_then_succeeds(self):
        side = [urllib.error.URLError("connection reset"), _ok()]
        with mock.patch.object(compose.urllib.request, "urlopen", side_effect=side) as m:
            self.assertEqual(self._call(), "结果")
        self.assertEqual(m.call_count, 2)

    def test_gives_up_after_attempts(self):
        with mock.patch.object(compose.urllib.request, "urlopen",
                               side_effect=urllib.error.URLError("down")) as m:
            with self.assertRaises(compose.OVError) as ctx:
                self._call(attempts=3)
        self.assertEqual(m.call_count, 3)
        self.assertEqual(ctx.exception.status, 504)
        self.assertIn("不可达", ctx.exception.message)

    def test_certificate_error_not_retried(self):
        """证书是配置问题：重试必然同样失败，要立刻给可执行提示。"""
        reason = mock.Mock()
        reason.__str__ = lambda self: (
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self signed")
        error = urllib.error.URLError(reason)
        with mock.patch.object(compose.urllib.request, "urlopen", side_effect=error) as m:
            with self.assertRaises(compose.OVError) as ctx:
                self._call()
        self.assertEqual(m.call_count, 1)
        self.assertIn("证书校验失败", ctx.exception.message)
        self.assertIn(compose.VLM_CA_ENV, ctx.exception.message)

    def test_empty_choices_is_retryable(self):
        side = [_Resp({"choices": []}), _ok()]
        with mock.patch.object(compose.urllib.request, "urlopen", side_effect=side) as m:
            self.assertEqual(self._call(), "结果")
        self.assertEqual(m.call_count, 2)

    def test_missing_config_not_retried(self):
        for broken in ({}, {"api_base": "", "api_key": "k", "model": "m"}):
            with mock.patch.object(compose.urllib.request, "urlopen") as m:
                with self.assertRaises(compose.OVError) as ctx:
                    compose._chat(MESSAGES, broken)
            self.assertEqual(m.call_count, 0, "缺配置不该发请求")
            self.assertIn("缺少模型配置", ctx.exception.message)

    def test_backoff_grows(self):
        with mock.patch.object(compose.urllib.request, "urlopen",
                               side_effect=urllib.error.URLError("down")):
            with self.assertRaises(compose.OVError):
                self._call(attempts=3)
        self.assertEqual(self.sleeps, [2.0, 4.0], "退避应指数增长")


class BudgetTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(compose.time, "sleep", lambda *_: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_total_budget_caps_wall_clock(self):
        """3 次 × 180 秒 = 9 分钟不可接受：总预算到了就不该再试。"""
        clock = {"now": 1000.0}

        def fake_time():
            clock["now"] += 50           # 每次看时间都过 50 秒
            return clock["now"]

        with mock.patch.object(compose.time, "time", fake_time), \
                mock.patch.object(compose.urllib.request, "urlopen",
                                  side_effect=urllib.error.URLError("slow")) as m:
            with self.assertRaises(compose.OVError):
                compose._chat(MESSAGES, SETTINGS, timeout=60, attempts=5,
                              total_budget=120)
        self.assertLess(m.call_count, 5, "预算耗尽后应提前停止")

    def test_budget_exhausted_message_is_explicit(self):
        clock = {"now": 0.0}

        def fake_time():
            clock["now"] += 1000
            return clock["now"]

        with mock.patch.object(compose.time, "time", fake_time), \
                mock.patch.object(compose.urllib.request, "urlopen",
                                  side_effect=urllib.error.URLError("slow")):
            with self.assertRaises(compose.OVError) as ctx:
                compose._chat(MESSAGES, SETTINGS, attempts=3, total_budget=60)
        self.assertTrue("预算" in ctx.exception.message
                        or "不可达" in ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
