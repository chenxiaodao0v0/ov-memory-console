"""语义判定层单测：字段口径、阈值分流、降级。

全部离线跑（StubProvider），不需要 Jev 服务 —— 这是这套设计能保持可测的关键。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.semantic import (                          # noqa: E402
    AUTO_THRESHOLD, NONE_LABEL, REVIEW_THRESHOLD, ChoiceOutcome,
    HttpJevProvider, JevError, ProjectOption, StubProvider, build_criteria,
    build_label_map,
    build_state, decide, format_verdict, runner_up, verdict_from,
)

PROJECTS = [
    ProjectOption("anta-peilian-01", "安踏AI陪练一期", "12月前上线陪练功能，覆盖销售话术训练"),
    ProjectOption("fuyao-inventory-01", "福耀库存同步联调", "库存字段映射与门店对账"),
]

MEMORY = {"title": "拜访小美确认排期",
          "summary": "2026-11-23 拜访安踏小美，确认 AI陪练 12 月上线排期",
          "category": "events", "date": "2026-11-23"}


class ParseTests(unittest.TestCase):
    def test_single_peak_goes_auto(self):
        """单峰分布（概率集中在一个选项）→ 自动归集。"""
        outcome = ChoiceOutcome(
            choice="anta-peilian-01", probability=0.99,
            probabilities=(("anta-peilian-01", 0.99), ("none", 0.01)),
            confidence=0.95)
        verdict = verdict_from(outcome)
        self.assertEqual(verdict.decision, "auto")
        self.assertEqual(verdict.project_id, "anta-peilian-01")

    def test_flat_distribution_downgrades_despite_high_probability(self):
        """**关键**：选中项概率 0.71 但分布平坦（confidence 低）→ 必须落 inbox。

        实测公司端点：负例「星巴克待办回滚」probability=0.521、confidence=0.001；
        另一条误判 DNS 的 probability=0.780、confidence=0.240。
        若按 probability 分档会进复核甚至自动；按 confidence 才正确落收件箱。
        """
        outcome = ChoiceOutcome(
            choice="anta-peilian-01", probability=0.78,
            probabilities=(("anta-peilian-01", 0.78), ("none", 0.22)),
            confidence=0.24)
        verdict = verdict_from(outcome)
        self.assertEqual(verdict.decision, "inbox")
        self.assertIn("分布分散", verdict.reason)

    def test_parse_keeps_probability_and_confidence_separate(self):
        """两个字段语义不同，不能混：probability=选中项概率，confidence=分布集中度。"""
        from src.domain.tenantmem.semantic.provider import _parse_choice
        outcome = _parse_choice({
            "choice": "anta-peilian-01", "confidence": 0.320,
            "answer_confidence": 0.684,
            "probabilities": {"anta-peilian-01": 0.684, "none": 0.316}})
        self.assertAlmostEqual(outcome.probability, 0.684)
        self.assertAlmostEqual(outcome.confidence, 0.320)
        self.assertEqual(verdict_from(outcome).decision, "inbox")

    def test_missing_confidence_falls_back_to_probability(self):
        """服务端不返回 confidence 时退回 probability，避免全部判成低置信。"""
        from src.domain.tenantmem.semantic.provider import _parse_choice
        outcome = _parse_choice({"choice": "a", "answer_confidence": 0.9,
                                 "probabilities": {"a": 0.9, "none": 0.1}})
        self.assertAlmostEqual(outcome.confidence, 0.9)
        self.assertEqual(verdict_from(outcome).decision, "auto")

    def test_falls_back_to_max_probability_when_answer_confidence_missing(self):
        from src.domain.tenantmem.semantic.provider import _parse_choice
        outcome = _parse_choice({"choice": "b", "probabilities": {"a": 0.2, "b": 0.8}})
        self.assertAlmostEqual(outcome.probability, 0.8)

    def test_probabilities_sorted_desc(self):
        from src.domain.tenantmem.semantic.provider import _parse_choice
        outcome = _parse_choice({"choice": "a", "probabilities": {"a": 0.3, "b": 0.7}})
        self.assertEqual([name for name, _ in outcome.probabilities], ["b", "a"])

    def test_probability_of(self):
        outcome = ChoiceOutcome("a", 0.6, (("a", 0.6), ("b", 0.4)))
        self.assertAlmostEqual(outcome.probability_of("b"), 0.4)
        self.assertAlmostEqual(outcome.probability_of("zzz"), 0.0)


class ThresholdTests(unittest.TestCase):
    def test_auto_band(self):
        verdict = verdict_from(ChoiceOutcome("anta-peilian-01", 0.95,
                                             confidence=AUTO_THRESHOLD))
        self.assertEqual(verdict.decision, "auto")

    def test_review_band(self):
        verdict = verdict_from(ChoiceOutcome("anta-peilian-01", 0.85,
                                             confidence=0.60))
        self.assertEqual(verdict.decision, "review")
        self.assertTrue(verdict.landed)          # review 也要落，只是标待复核

    def test_below_review_goes_inbox(self):
        """置信度太低不硬归：错归等于记忆进错目录，而目录带 ACL。"""
        verdict = verdict_from(ChoiceOutcome("anta-peilian-01", 0.75,
                                             confidence=0.30))
        self.assertEqual(verdict.decision, "inbox")
        self.assertEqual(verdict.project_id, "")
        self.assertFalse(verdict.landed)

    def test_none_choice_goes_inbox(self):
        verdict = verdict_from(ChoiceOutcome(NONE_LABEL, 0.97))
        self.assertEqual(verdict.decision, "inbox")
        self.assertFalse(verdict.landed)

    def test_empty_choice_goes_inbox(self):
        self.assertEqual(verdict_from(ChoiceOutcome("", 0.9)).decision, "inbox")

    def test_boundary_exactly_review_threshold(self):
        self.assertEqual(verdict_from(ChoiceOutcome("p", 0.9,
                                                    confidence=REVIEW_THRESHOLD)).decision,
                         "review")
        self.assertEqual(verdict_from(ChoiceOutcome("p", 0.9,
                                                    confidence=REVIEW_THRESHOLD - 0.01)).decision,
                         "inbox")


class CriteriaTests(unittest.TestCase):
    def test_none_always_present(self):
        """没有 none 选项，模型会把无关记忆硬塞进某个项目。"""
        criteria = build_criteria(PROJECTS)
        self.assertIn(NONE_LABEL, criteria)
        self.assertEqual(len(criteria), 3)

    def test_describe_includes_name_and_goal(self):
        text = PROJECTS[0].describe()
        self.assertIn("安踏AI陪练一期", text)
        self.assertIn("12月前上线", text)

    def test_keys_are_readable_names_not_ids(self):
        """实测：criteria 键用项目 ID 时 4 条只命中 1；用中文名 4/4 命中。

        模型是拿「键的文本」和 state 做匹配的，ID 这种无语义字符串会害它瞎猜。
        """
        criteria = build_criteria(PROJECTS)
        self.assertIn("安踏AI陪练一期", criteria)
        self.assertNotIn("anta-peilian-01", criteria)

    def test_label_map_round_trip(self):
        mapping = build_label_map(PROJECTS)
        self.assertEqual(mapping["安踏AI陪练一期"], "anta-peilian-01")

    def test_duplicate_names_get_suffix(self):
        same = [ProjectOption("id-a", "同名项目", "g"),
                ProjectOption("id-b", "同名项目", "g")]
        criteria = build_criteria(same)
        mapping = build_label_map(same)
        self.assertEqual(len(criteria), 3)          # 两个标签 + none
        self.assertEqual(mapping["同名项目"], "id-a")
        self.assertEqual(mapping["同名项目（2）"], "id-b")

    def test_decide_maps_label_back_to_id(self):
        """返回给上层的必须是 project_id，不能是 criteria 标签。"""
        provider = StubProvider(choices={"拜访小美确认排期": ("安踏AI陪练一期", 0.97)})
        verdict = decide(MEMORY, PROJECTS, provider)
        self.assertEqual(verdict.project_id, "anta-peilian-01")

    def test_describe_falls_back_to_id(self):
        self.assertEqual(ProjectOption("p1").describe(), "p1")


class StateTests(unittest.TestCase):
    def test_structured_not_prompt_string(self):
        state = build_state(MEMORY)
        self.assertIsInstance(state, dict)
        self.assertEqual(state["title"], "拜访小美确认排期")
        self.assertEqual(state["summary"], MEMORY["summary"])

    def test_metadata_fields_excluded(self):
        """实测：带上 category/date 会把置信度从 0.99 打到 0.44，纯噪声。"""
        state = build_state(MEMORY)
        self.assertNotIn("category", state)
        self.assertNotIn("date", state)
        self.assertNotIn("body", state)

    def test_body_used_only_when_summary_missing(self):
        state = build_state({"title": "t", "text": "字" * 5000})
        self.assertIn("summary", state)
        self.assertLessEqual(len(state["summary"]), 1200)

    def test_empty_memory_still_produces_state(self):
        self.assertTrue(build_state({}))


class DecideTests(unittest.TestCase):
    def test_happy_path(self):
        provider = StubProvider(choices={"拜访小美确认排期": ("anta-peilian-01", 0.96)})
        verdict = decide(MEMORY, PROJECTS, provider)
        self.assertEqual(verdict.project_id, "anta-peilian-01")
        self.assertEqual(verdict.decision, "auto")

    def test_no_projects_skips_model(self):
        """没有候选项目时不该浪费一次调用。"""
        provider = StubProvider()
        verdict = decide(MEMORY, [], provider)
        self.assertEqual(verdict.decision, "inbox")
        self.assertEqual(provider.calls, [])

    def test_provider_failure_degrades_to_inbox(self):
        """判定服务挂了：不猜、不硬塞，等下一轮。"""
        verdict = decide(MEMORY, PROJECTS, StubProvider(fail=True))
        self.assertEqual(verdict.decision, "inbox")
        self.assertIn("不可用", verdict.reason)

    def test_sends_structured_state(self):
        provider = StubProvider()
        decide(MEMORY, PROJECTS, provider)
        sent = provider.calls[0]
        self.assertEqual(sent["kind"], "choice")
        self.assertIsInstance(sent["state"], dict)
        self.assertIn(NONE_LABEL, sent["criteria"])


class FormatTests(unittest.TestCase):
    def test_auto_format(self):
        text = format_verdict(verdict_from(ChoiceOutcome("anta-peilian-01", 0.96,
                                                         confidence=0.93)))
        self.assertIn("anta-peilian-01", text)
        self.assertIn("auto", text)

    def test_inbox_format(self):
        text = format_verdict(verdict_from(ChoiceOutcome(NONE_LABEL, 0.9)))
        self.assertIn("inbox", text)

    def test_runner_up(self):
        outcome = ChoiceOutcome("a", 0.6, (("a", 0.6), ("b", 0.3), ("c", 0.1)))
        self.assertEqual(runner_up(outcome), ("b", 0.3))


class HttpProviderTests(unittest.TestCase):
    def test_requires_base_url(self):
        with self.assertRaises(JevError):
            HttpJevProvider("")

    def test_unreachable_raises_jev_error(self):
        """连不上要抛 JevError，让上层降级，而不是当作匹配失败。"""
        provider = HttpJevProvider("http://127.0.0.1:59999", timeout=1)
        with self.assertRaises(JevError):
            provider.ask_choice({"title": "x"}, "属于哪个项目？", {"a": "A", "none": "无"})


if __name__ == "__main__":
    unittest.main()
