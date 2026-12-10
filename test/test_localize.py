"""中文化能力单测：判断是否需要翻译、解析模型返回、导读块。

不发网络请求 —— 模型调用在 scripts/localize_memories.py 里，属真机验证。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.localize import (                          # noqa: E402
    _parse, chinese_block, has_chinese, needs_translation,
)


class DetectionTests(unittest.TestCase):
    def test_has_chinese(self):
        self.assertTrue(has_chinese("星巴克课程修复"))
        self.assertFalse(has_chinese("starbucks_course_fix"))
        self.assertFalse(has_chinese(""))

    def test_english_slug_needs_translation(self):
        self.assertTrue(needs_translation("starbucks_course_access_fix",
                                          "Diagnose why data is not visible"))

    def test_chinese_title_skips(self):
        """中文标题的记忆零成本跳过。"""
        self.assertFalse(needs_translation("星巴克空值清扫异常排查", ""))

    def test_chinese_summary_skips_even_if_title_english(self):
        """标题英文但摘要已中文的（混写记忆）也不必再翻。"""
        self.assertFalse(needs_translation("some_slug", "这次修的是星巴克课程数据"))

    def test_empty_memory_skips(self):
        self.assertFalse(needs_translation("", ""))


class ParseTests(unittest.TestCase):
    def test_plain_json(self):
        result = _parse('{"title": "星巴克课程修复", "summary": "修复重复计数"}')
        self.assertEqual(result[0], "星巴克课程修复")

    def test_fenced_json(self):
        """模型常把 JSON 包在 ``` 里。"""
        result = _parse('```json\n{"title": "标题", "summary": "摘要"}\n```')
        self.assertEqual(result, ("标题", "摘要"))

    def test_json_with_leading_text(self):
        result = _parse('好的，结果如下：\n{"title": "标题", "summary": "摘要"}')
        self.assertEqual(result[0], "标题")

    def test_missing_title_returns_none(self):
        self.assertIsNone(_parse('{"summary": "只有摘要"}'))

    def test_garbage_returns_none(self):
        self.assertIsNone(_parse("模型返回了一段话，不是 JSON"))

    def test_lengths_capped(self):
        long_title = "标" * 100
        result = _parse(f'{{"title": "{long_title}", "summary": "摘要"}}')
        self.assertLessEqual(len(result[0]), 40)


class BlockTests(unittest.TestCase):
    def test_block_has_title_and_summary(self):
        block = chinese_block("星巴克课程修复", "修了重复计数")
        self.assertIn("# 星巴克课程修复", block)
        self.assertIn("> 修了重复计数", block)

    def test_block_marks_original_follows(self):
        """必须明确标出「以下为原文」，避免读者以为正文被翻译改过。"""
        block = chinese_block("标题", "")
        self.assertIn("以下为原文，未改动", block)

    def test_block_without_summary(self):
        block = chinese_block("标题", "")
        self.assertNotIn(">", block)


if __name__ == "__main__":
    unittest.main()
