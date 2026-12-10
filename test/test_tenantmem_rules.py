"""租户记忆归集 · 判定规则单元测试。

全部用真实数据做用例（真实租户名、真实记忆标题、真实误报样本），
不碰 OpenViking，可离线跑：

    python -m unittest discover -s test -v

用例只覆盖有独立边界价值的分支，不测 getter、不重复断言常量。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.rules import (                   # noqa: E402
    TenantIndex, build_tenant_patterns, compile_tenants, detect_suspect,
    is_generic_title, match_alias, match_tenant,
)

# 真实租户白名单（从 team-ai 的 exe-business-docs 目录名抽取）
TENANTS = {
    "星巴克": ["starbucks", "sbux"],
    "乐高": ["lego"],
    "福耀": ["fuyao"],
    "喜茶": ["heytea"],
    "波司登": ["bsd"],
    "快乐蜂": ["jfcchina"],
}
INDEX = compile_tenants(TENANTS)


def entry(title: str = "", summary: str = "", text: str = "") -> dict:
    return {"uri": "viking://user/x/memories/cases/y.md", "category": "cases",
            "title": title, "summary": summary, "text": text}


class CompileTests(unittest.TestCase):
    def test_tenant_name_itself_is_an_alias(self):
        """配置只写英文别名时，中文名也该能命中。"""
        index = compile_tenants({"星巴克": ["starbucks"]})
        hit = match_tenant(entry(title="星巴克考试错题集"), index)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.tenant, "星巴克")

    def test_aliases_sorted_by_length_desc(self):
        """长别名必须排在前面，否则短别名会抢走匹配。"""
        index = compile_tenants({"星巴克": ["sbux"]})
        lengths = [len(alias) for alias, _ in index.aliases]
        self.assertEqual(lengths, sorted(lengths, reverse=True))

    def test_empty_config_does_not_crash(self):
        index = compile_tenants({})
        self.assertIsNone(match_tenant(entry(title="星巴克需求"), index))
        self.assertEqual(index.aliases, ())


class MatchAliasTests(unittest.TestCase):
    def test_english_needs_word_boundary(self):
        """lego 不能匹配 college —— 实测这类误配很常见。"""
        self.assertFalse(match_alias("college student system", "lego"))
        self.assertTrue(match_alias("LEGO 需求", "lego"))
        self.assertTrue(match_alias("给lego做的", "lego"))

    def test_english_suffix_boundary(self):
        """lego 不能匹配 legoo（后面还跟着字母）。"""
        self.assertFalse(match_alias("legoo platform", "lego"))

    def test_chinese_uses_substring(self):
        self.assertTrue(match_alias("星巴克咖啡门店", "星巴克"))

    def test_empty_inputs(self):
        self.assertFalse(match_alias("", "星巴克"))
        self.assertFalse(match_alias("星巴克", ""))


class MatchTenantTests(unittest.TestCase):
    def test_chinese_title_hit(self):
        hit = match_tenant(entry(title="EXEPD-223483 星巴克考试习题错题集需求"), INDEX)
        self.assertEqual(hit.tenant, "星巴克")
        self.assertEqual(hit.source, "title")

    def test_english_alias_hit(self):
        hit = match_tenant(entry(title="starbucks 认证师变化"), INDEX)
        self.assertEqual(hit.tenant, "星巴克")
        self.assertEqual(hit.alias, "starbucks")

    def test_title_wins_over_text(self):
        """标题写了星巴克、正文提到乐高时，以标题为准。"""
        hit = match_tenant(
            entry(title="星巴克考试习题错题集", text="参考了乐高的做法"), INDEX)
        self.assertEqual(hit.tenant, "星巴克")
        self.assertEqual(hit.source, "title")

    def test_summary_used_when_title_has_nothing(self):
        hit = match_tenant(
            entry(title="考试习题错题集", summary="为福耀做的错题集"), INDEX)
        self.assertEqual(hit.tenant, "福耀")
        self.assertEqual(hit.source, "summary")

    def test_longer_alias_wins(self):
        """同时出现「星巴克」和「星巴克咖啡」时取更长的，避免歧义。"""
        index = compile_tenants({"星巴克": ["星巴克咖啡", "星巴克"]})
        hit = match_tenant(entry(title="星巴克咖啡门店改造"), index)
        self.assertEqual(hit.alias, "星巴克咖啡")

    def test_no_hit_on_technical_title(self):
        """纯技术任务标题不该命中任何租户 —— 这是 95% 的常态。"""
        for title in ("aihub首字延迟归因", "pre环境发布验证",
                      "压缩提交丢失后补推分支", "BRK2023166根因坐实"):
            self.assertIsNone(match_tenant(entry(title=title), INDEX), title)

    def test_upper_case_alias_matches(self):
        hit = match_tenant(entry(title="BSD 波司登报表"), INDEX)
        self.assertEqual(hit.tenant, "波司登")


class PatternTests(unittest.TestCase):
    """正文 grep 用的正则构造（P0）。"""

    def test_english_alias_gets_word_boundary(self):
        """服务端 grep 也要词边界，否则 lego 会搜出 college。"""
        patterns = build_tenant_patterns(INDEX)
        self.assertIn("(?<![A-Za-z0-9])lego(?![A-Za-z0-9])", patterns["乐高"])

    def test_chinese_alias_has_no_boundary(self):
        patterns = build_tenant_patterns(INDEX)
        self.assertIn("星巴克", patterns["星巴克"])

    def test_all_tenants_have_pattern(self):
        patterns = build_tenant_patterns(INDEX)
        self.assertEqual(set(patterns), set(TENANTS))

    def test_pattern_matches_expected_text(self):
        """正则要真的能搜到目标词，且搜不到干扰词。"""
        import re
        pattern = build_tenant_patterns(INDEX)["乐高"]
        self.assertTrue(re.search(pattern, "给 lego 做的需求"))
        self.assertFalse(re.search(pattern, "college student"))

    def test_empty_index(self):
        self.assertEqual(build_tenant_patterns(compile_tenants({})), {})


class MatchedInTests(unittest.TestCase):
    """匹配途径标记（P0）：区分标题强匹配和正文弱匹配。"""

    def test_default_is_title(self):
        hit = match_tenant(entry(title="星巴克需求"), INDEX)
        self.assertEqual(hit.matched_in, "title")

    def test_can_mark_as_text(self):
        """正文命中的由调用方标成 text，供界面筛出来复核。"""
        hit = match_tenant(entry(title="技术任务", text="参考了星巴克的做法"), INDEX)
        self.assertEqual(hit.source, "text")
        marked = type(hit)(tenant=hit.tenant, alias=hit.alias,
                           source=hit.source, matched_in="text")
        self.assertEqual(marked.matched_in, "text")


class GenericTitleTests(unittest.TestCase):
    """通用标题判定：正文弱匹配的前置过滤（P0）。"""

    def test_known_generic_titles(self):
        """实测多条记忆标题都叫 Summary，只靠正文会互相抢写同一个文件。"""
        for title in ("Summary", "summary", "Overview", "摘要", "概览", "README"):
            self.assertTrue(is_generic_title(title), title)

    def test_too_short_is_generic(self):
        self.assertTrue(is_generic_title("abc"))
        self.assertTrue(is_generic_title(""))
        self.assertTrue(is_generic_title("   "))

    def test_business_title_is_not_generic(self):
        for title in ("福耀改善提案数据字典生成", "starbucks_course_data_visibility_fix"):
            self.assertFalse(is_generic_title(title), title)


class SuspectTests(unittest.TestCase):
    def test_stopword_not_reported(self):
        """压缩（gzip）这类括号注音是噪声，不该进人工确认队列。"""
        self.assertIsNone(detect_suspect(entry(title="压缩（gzip）提交丢失"), INDEX))

    def test_unknown_tenant_reported(self):
        """格式像租户、不在名单里 → 报出来给人确认。"""
        got = detect_suspect(entry(title="南京银行（njcb）报表优化"), INDEX)
        self.assertIsNotNone(got)
        self.assertEqual(got.hint_zh, "南京银行")
        self.assertEqual(got.hint_en, "njcb")

    def test_known_tenant_not_reported(self):
        """已在白名单的租户不重复报 —— 它已经能被归集了。"""
        self.assertIsNone(detect_suspect(entry(title="星巴克（starbucks）需求"), INDEX))

    def test_only_title_is_scanned(self):
        """正文不参与疑似检测：那里括号注音太多，会淹没真信号。"""
        self.assertIsNone(
            detect_suspect(entry(title="aihub延迟", text="南京银行（njcb）相关"), INDEX))


if __name__ == "__main__":
    unittest.main()
