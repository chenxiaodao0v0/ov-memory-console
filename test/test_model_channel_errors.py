"""模型通道不可用时，错误必须说清缺什么（而不是只留类名「OVError」）。"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.semantic import genllm                # noqa: E402

TIMELINE = [{"index": 1, "date": "2026-12-01", "category": "cases",
             "title": "方案定稿", "summary": "走 ePaaS 直连"}]
PROJECT = {"name": "测试项目", "goal": "目标", "customers": ["客户A"]}


class ModelChannelErrorTests(unittest.TestCase):
    def test_milestone_reports_missing_env_names(self):
        with mock.patch.object(genllm, "vlm_settings", return_value={}):
            milestones, dropped, error = genllm.extract_milestones(PROJECT, TIMELINE)
        self.assertEqual(milestones, [])
        self.assertEqual(dropped, 0)
        for name in ("OV_VLM_API_BASE", "OV_VLM_API_KEY", "OV_VLM_MODEL"):
            self.assertIn(name, error)
        self.assertNotIn("OVError", error)

    def test_milestone_reports_partial_missing(self):
        settings = {"api_base": "https://x/v1", "api_key": "", "model": "m"}
        with mock.patch.object(genllm, "vlm_settings", return_value=settings):
            _, _, error = genllm.extract_milestones(PROJECT, TIMELINE)
        self.assertIn("OV_VLM_API_KEY", error)
        self.assertNotIn("OV_VLM_API_BASE", error)

    def test_milestone_keeps_transport_error_detail(self):
        """端点不可达/502 时，要把真实原因带出来，而不是只报类名。"""
        settings = {"api_base": "http://127.0.0.1:9/v1", "api_key": "k", "model": "m"}
        with mock.patch.object(genllm, "vlm_settings", return_value=settings):
            _, _, error = genllm.extract_milestones(PROJECT, TIMELINE)
        self.assertTrue(error.startswith("大模型调用失败："))
        self.assertNotEqual(error.strip(), "大模型调用失败：OVError")
        self.assertGreater(len(error), len("大模型调用失败：OVError"))

    def test_judge_reports_missing_env(self):
        class FakeProject:
            project_id = "p1"
            name = "项目"
            goal = "目标"
            customers = ()
            products = ()
            started_at = ""
            ended_at = ""

        with mock.patch.object(genllm, "vlm_settings", return_value={}):
            verdict = genllm.judge({"title": "t", "summary": "s", "text": "b"},
                                   [FakeProject()])
        self.assertIn("OV_VLM_API_BASE", verdict.reason)
        self.assertEqual(verdict.decision, "inbox")


if __name__ == "__main__":
    unittest.main()
