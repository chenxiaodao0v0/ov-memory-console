"""统一特征提取层单元测试。

用真实结构做用例（cases 的 Task Signature、events 的一级 Summary、
中文别名小标题、路径日期分层），不碰 OpenViking，可离线跑。

    python -m unittest discover -s test -v
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.features import (
    extract_title,                 # noqa: E402
    build_feature, cheap_hit, extract_date, extract_link_categories,
    extract_summary, extract_summary_detail, section_body,
)

CASE_BODY = """# tenant_memory_engine_p2_project_distill

## Task Signature
完成租户记忆引擎二期 P2 项目记忆提炼功能开发，基于已归集的租户记忆

## Input
{"tenant": "星巴克"}

## Rubric
- 每条结论必须带源链接

## Evidence
实测提炼出 4 个项目
"""

CASE_NO_SIGNATURE = """# 某个案例

## Summary
一句话说清这条案例讲了什么

## Input
{}
"""

EXPERIENCE_BODY = """# 租户项目记忆提炼全链路开发

## Situation
- 触发场景：需要把零散经验归纳成可复用的项目卡

## Approach
分两阶段
"""

EVENT_BODY = """# Summary
2026-11-23 在本地完成租户记忆归集全链路真机验证，命中 20 条全部正确写入

# 2026-11-23 (Monday) ChatLog:
**user**: 开始吧
**assistant**: 好
"""

ENTITY_BODY = """# chat-ai

Frontend repo at `D:\\front\\chat-ai` containing the chat-train package.

## Description
- Uses `@epaas-fe/ai` at `0.1.74-snapshot`

## Deployment
k8s
"""


class SummaryTests(unittest.TestCase):
    def test_cases_uses_task_signature_first(self):
        """cases 的信息密度最高处在 Task Signature，不是正文开头。"""
        summary, source = extract_summary_detail("cases", CASE_BODY)
        self.assertEqual(source, "section:task_signature")
        self.assertIn("P2 项目记忆提炼", summary)

    def test_cases_falls_back_to_summary_section(self):
        summary, source = extract_summary_detail("cases", CASE_NO_SIGNATURE)
        self.assertEqual(source, "section:summary")
        self.assertIn("一句话说清", summary)

    def test_experiences_uses_situation(self):
        summary, source = extract_summary_detail("experiences", EXPERIENCE_BODY)
        self.assertEqual(source, "section:situation")
        self.assertIn("触发场景", summary)

    def test_events_uses_top_level_summary(self):
        """events 的写法是一级 `# Summary`，再是 `# 日期 ChatLog:`。"""
        summary, source = extract_summary_detail("events", EVENT_BODY)
        self.assertEqual(source, "h1:summary")
        self.assertIn("真机验证", summary)
        self.assertNotIn("ChatLog", summary)

    def test_entities_uses_lead_paragraph(self):
        summary, source = extract_summary_detail("entities", ENTITY_BODY)
        self.assertEqual(source, "h1:lead")
        self.assertIn("Frontend repo", summary)
        self.assertNotIn("Deployment", summary)

    def test_unknown_structure_falls_back_to_body(self):
        """结构完全缺失时截正文，不报错也不返回空。"""
        summary, source = extract_summary_detail("cases", "只是一段没有小节的正文内容")
        self.assertEqual(source, "fallback")
        self.assertTrue(summary)

    def test_chinese_aliases(self):
        """结构漂移靠别名兜住：同一个含义在不同版本里写法不同。"""
        body = "# 某经验\n\n## 情境\n中文写法的小节标题\n"
        summary, source = extract_summary_detail("experiences", body)
        self.assertEqual(source, "section:situation")
        self.assertIn("中文写法", summary)

    def test_numbered_heading_is_tolerated(self):
        """`## 1. Summary` 这种带编号的写法也要认。"""
        body = "# 案例\n\n## 1. Summary\n带编号的小节\n"
        summary, source = extract_summary_detail("cases", body)
        self.assertEqual(source, "section:summary")
        self.assertIn("带编号", summary)

    def test_section_stops_at_same_level_heading(self):
        body = ("# x\n\n## Task Signature\n第一段\n\n"
                "## Input\n不该被带进来\n")
        chunk = section_body(body, ("task signature",))
        self.assertIn("第一段", chunk)
        self.assertNotIn("不该被带进来", chunk)

    def test_summary_never_empty_for_nonempty_body(self):
        for category in ("cases", "experiences", "events", "entities", "unknown"):
            self.assertTrue(extract_summary(category, "有正文但没结构"),
                            f"{category} 不应返回空摘要")


class LinkCategoryTests(unittest.TestCase):
    def test_real_link_format_carries_category(self):
        """实测格式：`[名字](../experiences/xxx.md)`，路径里带类别。"""
        body = ("# 案例\n\n## Linked Experiences\n"
                "- [租户记忆规则引擎全链路开发](../experiences/租户记忆规则引擎全链路开发.md)\n"
                "- [另一条案例](../cases/yyy.md)\n")
        self.assertEqual(extract_link_categories(body), ("experiences", "cases"))

    def test_dedup_keeps_first_order(self):
        body = ("- [a](../experiences/a.md)\n- [b](../experiences/b.md)\n"
                "- [c](../entities/c.md)\n")
        self.assertEqual(extract_link_categories(body), ("experiences", "entities"))

    def test_absolute_path_links_also_work(self):
        body = "- [x](/memories/cases/x.md)"
        self.assertEqual(extract_link_categories(body), ("cases",))

    def test_no_links_returns_empty(self):
        self.assertEqual(extract_link_categories("# 无链接\n只是一段正文"), ())

    def test_unknown_segment_ignored(self):
        """链接到 projects/ 或 docs/ 不是记忆类别，不能算进去。"""
        body = "- [x](../projects/README.md) - [y](../memory/foo.md)"
        self.assertEqual(extract_link_categories(body), ())


class DateTests(unittest.TestCase):
    def test_path_date_wins(self):
        """events 的路径日期是写入时定的，比正文里随口提到的更可靠。"""
        uri = "viking://user/alice/memories/events/2026/11/23/记忆规则引擎.md"
        self.assertEqual(extract_date(uri, "正文提到 2026-10-01 的会议"), "2026-11-23")

    def test_body_date_fallback(self):
        self.assertEqual(extract_date("viking://x/cases/y.md", "2026-11-24 做了某事"),
                         "2026-11-24")

    def test_missing_date_returns_empty(self):
        self.assertEqual(extract_date("viking://x/cases/y.md", "没有日期"), "")


class TitleTests(unittest.TestCase):
    def test_title_from_h1(self):
        feature = build_feature({"uri": "viking://x/foo.md", "category": "cases"},
                                "# 真实标题\n正文")
        self.assertEqual(feature.title, "真实标题")

    def test_title_falls_back_to_filename(self):
        feature = build_feature({"uri": "viking://x/foo-bar.md", "category": "cases"},
                                "没有一级标题")
        self.assertEqual(feature.title, "foo-bar")


class FeatureTests(unittest.TestCase):
    def test_chars_is_real_char_length_not_bytes(self):
        """size 是字节数，中文一字 3 字节，用它判断长文会系统性偏大三倍。"""
        body = "中文" * 10
        feature = build_feature({"uri": "viking://x/a.md", "category": "cases",
                                 "size": 60}, body)
        self.assertEqual(feature.chars, 20)

    def test_match_input_exposes_uri(self):
        """filename_contains 条件依赖 uri，match_input 必须带上。"""
        feature = build_feature({"uri": "viking://x/星巴克-错题.md", "category": "cases"},
                                "# 标题")
        self.assertEqual(feature.match_input()["uri"], "viking://x/星巴克-错题.md")


class CheapHitTests(unittest.TestCase):
    def test_any_of_keywords_are_checked(self):
        """实测踩过：忘了捞 any_of 时 needles 为空，预筛会对全量放行。"""
        class Cond:
            title_contains = ("AI陪练",)
            text_contains = ()
            summary_contains = ()
            filename_contains = ()

        class Rule:
            match = type("M", (), {"categories": (), "title_contains": (),
                                   "text_contains": (), "summary_contains": (),
                                   "filename_contains": ()})()
            any_of = (Cond(),)

        self.assertTrue(cheap_hit(Rule(), {"uri": "viking://x/AI陪练方案.md",
                                           "category": "cases"}))
        self.assertFalse(cheap_hit(Rule(), {"uri": "viking://x/无关.md",
                                            "category": "cases"}))


if __name__ == "__main__":
    unittest.main()

class GenericTitleTests(unittest.TestCase):
    """events 的正文一律以 `# Summary` 开头，标题不能直接用它。

    线上踩过：ALL events 的标题都变成 "Summary" —— 界面满屏 Summary、
    副本文件名互相覆盖、判定时拿不到有意义的标题。
    """

    def test_summary_heading_falls_back_to_filename(self):
        title = extract_title("# Summary\n\n今天做了 X",
                              "viking://user/u/memories/events/2026/11/16/陪练默认时长确认.md")
        self.assertEqual(title, "陪练默认时长确认")

    def test_generic_english_headings_fallback(self):
        for generic in ("Summary", "Untitled", "Overview", "README"):
            title = extract_title(f"# {generic}\n\n正文",
                                  "viking://user/u/memories/cases/真实名字.md")
            self.assertEqual(title, "真实名字", f"{generic} 应回退到文件名")

    def test_chinese_generic_headings_fallback(self):
        for generic in ("摘要", "总结", "概览"):
            title = extract_title(f"# {generic}\n\n正文",
                                  "viking://user/u/memories/cases/中文名字.md")
            self.assertEqual(title, "中文名字")

    def test_real_title_still_used(self):
        title = extract_title("# 陪练系统设计\n\n正文",
                              "viking://user/u/memories/cases/x.md")
        self.assertEqual(title, "陪练系统设计")
