"""生成式大模型判定器单测：提示拼装、JSON 解析、阈值与待复核策略。

不调真实模型（网络/凭据不可控），只测纯函数部分。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.semantic import (
    ProjectOption, Verdict, genllm,
)


def opts():
    return [
        ProjectOption("sbux-null-field", "星巴克课程空值字段治理",
                      "修复账号类型、用户状态为空导致的报表过滤问题"),
        ProjectOption("fuyao-doc", "福耀改善提案数据文档交付",
                      "产出业务逻辑说明、数据字典、ER 图、PDF 交付包"),
    ]


MEMORY = {"title": "starbucks_full_null_field_remediation",
          "summary": "remediate 9.23 million empty account_type rows",
          "text": "诊断并修复星巴克课程明细表的账号类型空值，按桶回填"}


class PromptTests(unittest.TestCase):
    def test_prompt_lists_all_cards_and_none(self):
        text = genllm._prompt(MEMORY, opts())
        self.assertIn("sbux-null-field", text)
        self.assertIn("fuyao-doc", text)
        self.assertIn("id: none", text)

    def test_prompt_includes_memory_content(self):
        text = genllm._prompt(MEMORY, opts())
        self.assertIn(MEMORY["title"], text)
        self.assertIn("account_type", text)

    def test_prompt_truncates_body(self):
        big = {"title": "t", "summary": "s", "text": "字" * (genllm.BODY_LIMIT + 2000)}
        text = genllm._prompt(big, opts())
        self.assertLessEqual(len(text), genllm.BODY_LIMIT + 1500)

    def test_missing_goal_does_not_crash(self):
        text = genllm._prompt(MEMORY, [ProjectOption("bare-01", "裸项目")])
        self.assertIn("bare-01", text)


class ParseTests(unittest.TestCase):
    VALID = {"sbux-null-field", "fuyao-doc", "none"}

    def test_plain_json(self):
        got = genllm._parse('{"project_id": "sbux-null-field", "confidence": 0.98,'
                            ' "reason": "空值治理"}', self.VALID)
        self.assertEqual(got[0], "sbux-null-field")
        self.assertAlmostEqual(got[1], 0.98)

    def test_fenced_json(self):
        got = genllm._parse('```json\n{"project_id": "fuyao-doc", "confidence": 1}\n```',
                            self.VALID)
        self.assertEqual(got[0], "fuyao-doc")

    def test_unknown_project_rejected(self):
        """模型编出一个不存在的项目名时必须拒绝，不能当真值。"""
        self.assertIsNone(genllm._parse('{"project_id": "made-up", "confidence": 1}',
                                        self.VALID))

    def test_garbage_rejected(self):
        self.assertIsNone(genllm._parse("这不是 JSON", self.VALID))

    def test_confidence_clamped(self):
        got = genllm._parse('{"project_id": "none", "confidence": 7}', self.VALID)
        self.assertAlmostEqual(got[1], 1.0)
        got2 = genllm._parse('{"project_id": "none", "confidence": -3}', self.VALID)
        self.assertAlmostEqual(got2[1], 0.0)


class JudgePolicyTests(unittest.TestCase):
    """不调模型的策略测试：通过替换 _chat 注入假回复。"""

    def setUp(self):
        self._orig_chat = genllm._chat
        self._orig_settings = genllm.vlm_settings

    def tearDown(self):
        genllm._chat = self._orig_chat
        genllm.vlm_settings = self._orig_settings

    def _fake(self, payload: str):
        # **kwargs：真实 _chat 还接受 attempts / total_budget 等重试参数，
        # 签名写死会让调用点 TypeError 被宽泛 except 吞掉，表现为"判定退化"。
        genllm._chat = lambda messages, settings, timeout=120, **_kw: payload
        genllm.vlm_settings = lambda: {"api_key": "k", "api_base": "http://x", "model": "m"}

    def test_high_confidence_still_review_by_default(self):
        """置信度饱和 → 默认仍标待复核，不自动归集。"""
        self._fake('{"project_id": "sbux-null-field", "confidence": 1.0, "reason": "空值"}')
        verdict = genllm.judge(MEMORY, opts())
        self.assertEqual(verdict.project_id, "sbux-null-field")
        self.assertEqual(verdict.decision, "review")

    def test_can_enable_auto(self):
        self._fake('{"project_id": "sbux-null-field", "confidence": 0.99}')
        verdict = genllm.judge(MEMORY, opts(), force_review=False, auto=0.9)
        self.assertEqual(verdict.decision, "auto")

    def test_none_goes_inbox(self):
        self._fake('{"project_id": "none", "confidence": 1.0, "reason": "无关"}')
        verdict = genllm.judge(MEMORY, opts())
        self.assertEqual(verdict.decision, "inbox")
        self.assertFalse(verdict.project_id)

    def test_model_failure_degrades_to_inbox(self):
        """模型挂了不猜，返回 inbox 并说明原因。"""
        def boom(messages, settings, timeout=120):
            raise RuntimeError("网络断了")

        genllm._chat = boom
        genllm.vlm_settings = lambda: {"api_key": "k", "api_base": "http://x", "model": "m"}
        verdict = genllm.judge(MEMORY, opts())
        self.assertEqual(verdict.decision, "inbox")
        self.assertIn("失败", verdict.reason)

    def test_no_projects_skips_model(self):
        called = []
        genllm._chat = lambda *a, **k: called.append(1) or "{}"
        verdict = genllm.judge(MEMORY, [])
        self.assertEqual(verdict.decision, "inbox")
        self.assertEqual(called, [])


class AvailabilityTests(unittest.TestCase):
    def test_reports_missing_key(self):
        original = genllm.vlm_settings
        try:
            genllm.vlm_settings = lambda: {"api_key": "", "api_base": "", "model": ""}
            ok, detail = genllm.available()
            self.assertFalse(ok)
            self.assertIn("api_key", detail)
        finally:
            genllm.vlm_settings = original


if __name__ == "__main__":
    unittest.main()
