"""模型端点配置的解析顺序：环境变量 > 控制台配置 vlm 段 > ov.conf 文件。

容器部署（公司环境）没有 ov.conf，只能靠环境变量注入密钥，
所以这条优先级必须有测试兜住。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain import compose

ENV_NAMES = ("OV_VLM_API_BASE", "OV_VLM_API_KEY", "OV_VLM_MODEL",
             "VLM_API_BASE", "VLM_API_KEY", "VLM_MODEL")


class VlmSettingsTests(unittest.TestCase):
    def setUp(self):
        self._saved = {name: os.environ.pop(name, None) for name in ENV_NAMES}

    def tearDown(self):
        for name, value in self._saved.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value

    def test_env_wins(self):
        os.environ["OV_VLM_API_BASE"] = "https://env.example/v1"
        os.environ["OV_VLM_API_KEY"] = "env-key"
        os.environ["OV_VLM_MODEL"] = "env-model"
        cfg = compose.vlm_settings()
        self.assertEqual(cfg["api_base"], "https://env.example/v1")
        self.assertEqual(cfg["api_key"], "env-key")
        self.assertEqual(cfg["model"], "env-model")

    def test_config_section_used_when_no_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({
                "vlm": {"api_base": "https://cfg.example/v1",
                        "api_key": "cfg-key", "model": "cfg-model"}
            }), encoding="utf-8")
            with mock.patch("src.paths.ROOT", root):
                cfg = compose.vlm_settings()
        self.assertEqual(cfg["api_key"], "cfg-key")
        self.assertEqual(cfg["model"], "cfg-model")

    def test_env_overrides_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(json.dumps({
                "vlm": {"api_base": "https://cfg.example/v1",
                        "api_key": "cfg-key", "model": "cfg-model"}
            }), encoding="utf-8")
            os.environ["OV_VLM_MODEL"] = "env-model"
            with mock.patch("src.paths.ROOT", root):
                cfg = compose.vlm_settings()
        self.assertEqual(cfg["api_key"], "cfg-key")
        self.assertEqual(cfg["model"], "env-model", "环境变量应覆盖配置文件")

    def test_short_vlm_env_alias(self):
        os.environ["VLM_API_BASE"] = "https://alias.example/v1"
        os.environ["VLM_API_KEY"] = "alias-key"
        os.environ["VLM_MODEL"] = "alias-model"
        cfg = compose.vlm_settings()
        self.assertEqual(cfg["api_key"], "alias-key")

    def test_chat_rejects_incomplete_config(self):
        with self.assertRaises(Exception):
            compose._chat([{"role": "user", "content": "hi"}], {"api_base": "x"})


if __name__ == "__main__":
    unittest.main()
