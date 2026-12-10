"""记忆代理安装包：定位最新产物、解析版本、下载信息。"""

import os
import tempfile
import time
import unittest
from pathlib import Path

from src.domain.agent_installer import (
    DOWNLOAD_PATH,
    installer_info,
    latest_installer,
    version_from_name,
)


class VersionFromNameTests(unittest.TestCase):
    def test_standard_name(self):
        self.assertEqual(version_from_name("ov-memory-agent-0.2.6-x64.exe"), "0.2.6")

    def test_no_version(self):
        self.assertEqual(version_from_name("agent.exe"), "")


class LatestInstallerTests(unittest.TestCase):
    def _touch(self, folder: Path, name: str, size: int, mtime: float) -> Path:
        path = folder / name
        path.write_bytes(b"x" * size)
        os.utime(path, (mtime, mtime))
        return path

    def test_picks_newest_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            old = self._touch(folder, "agent-0.2.5-x64.exe", 10, time.time() - 1000)
            new = self._touch(folder, "agent-0.2.6-x64.exe", 10, time.time())
            self._touch(folder, "agent-0.2.6-x64.exe.blockmap", 10, time.time() + 100)
            self.assertEqual(latest_installer(folder), new)
            self.assertNotEqual(latest_installer(folder), old)

    def test_ignores_blockmap_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._touch(folder, "agent-0.2.6-x64.exe.blockmap", 10, time.time())
            self._touch(folder, "agent-empty-x64.exe", 0, time.time())
            self.assertIsNone(latest_installer(folder))

    def test_missing_dir(self):
        self.assertIsNone(latest_installer(Path(tempfile.gettempdir()) / "no-such-dir-xyz"))


class InstallerInfoTests(unittest.TestCase):
    def test_unavailable_shape(self):
        # 注意：传 None 表示「去默认目录找最新的」，这里要用一个确定不存在的路径
        with tempfile.TemporaryDirectory() as tmp:
            info = installer_info(Path(tmp) / "missing.exe")
        self.assertFalse(info["available"])
        self.assertEqual(info["download_path"], DOWNLOAD_PATH)

    def test_available_includes_size_and_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "ov-memory-agent-0.2.6-x64.exe"
            path.write_bytes(b"x" * (2 * 1024 * 1024))
            info = installer_info(path)
        self.assertTrue(info["available"])
        self.assertEqual(info["version"], "0.2.6")
        self.assertEqual(info["size"], 2 * 1024 * 1024)
        self.assertEqual(info["size_mb"], 2.0)
        self.assertEqual(info["download_path"], DOWNLOAD_PATH)


if __name__ == "__main__":
    unittest.main()
