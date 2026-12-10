"""连接诊断专项：失败时必须说清「连哪、为什么」，且不能泄漏密码。

平台侧能看到的只有我们返回的那一行文本。`PoolTimeout: pool initialization
incomplete after 5.0 sec` 这种话等于没说——线上实测就卡在「数据库不可用」，
看不出是域名、端口、认证还是 SSL。这条路径一旦退化，排障就退回猜。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core import db  # noqa: E402

# 本机 1 号端口不会有服务监听：连上去立刻被拒，不必等超时
DEAD_DSN = "postgresql://ovtest:s3cret@127.0.0.1:1/ov_console"


class TargetHintTests(unittest.TestCase):
    def test_password_never_appears(self) -> None:
        hint = db._target_hint(DEAD_DSN)
        self.assertIn("127.0.0.1:1/ov_console", hint)
        self.assertIn("ovtest", hint)
        self.assertNotIn("s3cret", hint)

    def test_unparsable_dsn_is_reported(self) -> None:
        # 端口不是数字时 urlsplit 取 .port 会抛 ValueError，这里要退化成可读提示
        self.assertIn("无法解析", db._target_hint("postgresql://u:p@127.0.0.1:abc/db"))

    def test_conninfo_form_is_summarized(self) -> None:
        # 密码带 @ # % 时推荐用 libpq 的 keyword/value 形式，日志也要能读懂
        hint = db._target_hint(
            "host=pgm.example port=6543 dbname=ov_console user=ovc password='p@ss w#rd'")
        self.assertIn("pgm.example:6543/ov_console", hint)
        self.assertIn("ovc", hint)
        self.assertNotIn("p@ss", hint)

    def test_unencoded_at_neither_misleads_nor_leaks(self) -> None:
        # libpq 按第一个 @ 切 userinfo：密码里的 @ 会把「密码@主机」整段当成主机名。
        # 这时既不能报出看似正确的主机（会把人带偏），也不能把密码打进日志。
        hint = db._target_hint("postgresql://ovc:s3cr@et@h.example:5432/db")
        self.assertNotIn("s3cr", hint)
        self.assertIn("URL 编码", hint)

    def test_prefixed_conninfo_still_summarizes(self) -> None:
        # 误把 keyword 形式接在 `postgresql://` 后面时，摘要不能退化成 `?:5432/host=...`
        hint = db._target_hint(
            "postgresql://host=pgm.example port=5432 dbname=ov_console "
            "user=ovc password=s3cret")
        self.assertIn("pgm.example:5432/ov_console", hint)
        self.assertIn("ovc", hint)
        self.assertNotIn("s3cret", hint)


class ProbeTests(unittest.TestCase):
    def test_probe_surfaces_real_cause(self) -> None:
        error = db._probe_error(DEAD_DSN)
        self.assertTrue(error, "端口不通时必须拿到非空的真实原因")
        lowered = error.lower()
        self.assertTrue("connection" in lowered or "timeout" in lowered,
                        f"原因不像连接类错误：{error}")


class ConfigureTests(unittest.TestCase):
    def test_configure_reports_target_and_cause(self) -> None:
        if db._pool is not None:  # configure 进程内只生效一次，别去动别人的池子
            self.skipTest("连接池已初始化，失败文案由 ProbeTests 覆盖")
        with self.assertRaises(db.DBError) as ctx:
            db.configure(DEAD_DSN)
        message = str(ctx.exception)
        self.assertIn("127.0.0.1:1/ov_console", message)
        self.assertIn("ovtest", message)
        self.assertNotIn("s3cret", message)


if __name__ == "__main__":
    unittest.main()
