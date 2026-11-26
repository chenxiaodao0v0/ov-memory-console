"""完整判定流程单测：L1 定案 → L2 语义 → 标签兜底 → 落点四象限。

全部离线（StubProvider），不依赖 Jev 服务。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.semantic import (                          # noqa: E402
    ChoiceOutcome, ProjectOption, StubProvider, judge_labels, landing_uri,
    labels_from_keywords, match_by_keyword, narrow_projects,
)

ANTA = ProjectOption("anta-peilian-01", "安踏AI陪练一期",
                     "12月前上线陪练功能，覆盖销售话术训练",
                     ("安踏",), ("AI陪练",), "2026-11-01", "")
FUYAO = ProjectOption("fuyao-inventory-01", "福耀库存同步联调",
                      "库存字段映射与门店对账",
                      ("福耀",), ("库存同步",), "2026-11-10", "")
PROJECTS = [ANTA, FUYAO]


class L1Tests(unittest.TestCase):
    def test_title_with_project_name_wins(self):
        """标题直接写着项目名 → 0 成本定案，不必问模型。"""
        hit = match_by_keyword({"title": "安踏AI陪练一期上线复盘"}, PROJECTS)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.project_id, "anta-peilian-01")

    def test_customer_plus_product_combo(self):
        """标题同时含客户名和产品名，也是很硬的信号。"""
        hit = match_by_keyword({"title": "福耀 库存同步 联调记录"}, PROJECTS)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.project_id, "fuyao-inventory-01")

    def test_ambiguous_match_gives_up(self):
        """两个项目都命中说明横跨项目，确定性规则无权重裁决，交给 L2。"""
        hit = match_by_keyword({"title": "安踏AI陪练 与 福耀库存同步 方案对比"}, PROJECTS)
        self.assertIsNone(hit)

    def test_body_mention_does_not_decide(self):
        """正文提到项目名不定案——实测关键词法的误判主要就出在这里。"""
        hit = match_by_keyword({"title": "某次讨论纪要", "summary": "安踏AI陪练一期"},
                               PROJECTS)
        self.assertIsNone(hit)

    def test_no_title_no_hit(self):
        self.assertIsNone(match_by_keyword({}, PROJECTS))

    def test_single_customer_only_is_not_enough(self):
        """只出现客户名不算定案，否则「顺带提到客户」又会误归。"""
        self.assertIsNone(match_by_keyword({"title": "福耀那边的沟通"}, PROJECTS))


class NarrowTests(unittest.TestCase):
    """L1 预筛：用租户/产品线索 + 项目时间窗缩小候选集。"""

    def test_label_match_narrows(self):
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[])
        self.assertEqual([p.project_id for p in result.candidates], ["anta-peilian-01"])
        self.assertTrue(result.described)

    def test_product_match_narrows(self):
        result = narrow_projects(PROJECTS, customers=[], products=["库存同步"])
        self.assertEqual([p.project_id for p in result.candidates], ["fuyao-inventory-01"])

    def test_no_clue_keeps_all(self):
        """没有线索不等于无关：项目可能没配标签，或记忆用了别的说法。"""
        result = narrow_projects(PROJECTS, customers=[], products=[])
        self.assertEqual(len(result.candidates), 2)
        self.assertFalse(result.described)

    def test_unmatched_label_drops_tagged_projects(self):
        """写着「福耀」的记忆不该在「安踏陪练」上浪费一次调用。"""
        result = narrow_projects(PROJECTS, customers=["福耀"], products=[])
        self.assertEqual([p.project_id for p in result.candidates], ["fuyao-inventory-01"])

    def test_untagged_project_always_kept(self):
        """没配任何标签的项目只能靠语义判定，不能被标签筛掉。"""
        bare = ProjectOption("bare-01", "某个没配标签的项目", "目标")
        result = narrow_projects(list(PROJECTS) + [bare], customers=["安踏"], products=[])
        self.assertIn("bare-01", [p.project_id for p in result.candidates])

    def test_memory_predating_project_excluded(self):
        """记忆日期早于项目开始 → 不可能是它的产物。"""
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[],
                                memory_date="2026-10-01")
        self.assertEqual(result.candidates, ())

    def test_memory_after_start_kept(self):
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[],
                                memory_date="2026-11-20")
        self.assertEqual(len(result.candidates), 1)

    def test_grace_days_keeps_pre_start_memory(self):
        """立项前的调研也属于这个项目时，把宽限天数调大即可。"""
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[],
                                memory_date="2026-10-25", grace_days=10)
        self.assertEqual(len(result.candidates), 1)

    def test_grace_zero_excludes(self):
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[],
                                memory_date="2026-10-25", grace_days=0)
        self.assertEqual(result.candidates, ())

    def test_missing_date_does_not_exclude(self):
        """日期缺失时不能误排除（大量记忆取不到日期）。"""
        result = narrow_projects(PROJECTS, customers=["安踏"], products=[],
                                memory_date="")
        self.assertEqual(len(result.candidates), 1)


class LandingTests(unittest.TestCase):
    def test_project_wins(self):
        kind, uri = landing_uri("anta-peilian-01", ("安踏",), ("AI陪练",))
        self.assertEqual(kind, "project")
        self.assertIn("projects/anta-peilian-01/memory", uri)

    def test_customer_only_goes_inbox(self):
        kind, uri = landing_uri("", ("星巴克",), ())
        self.assertEqual(kind, "inbox")
        self.assertIn("_inbox/星巴克", uri)

    def test_customer_beats_product(self):
        """客户比产品更接近归属：客户明确时先落客户收件箱。"""
        kind, _ = landing_uri("", ("福耀",), ("库存同步",))
        self.assertEqual(kind, "inbox")

    def test_product_only_goes_products(self):
        kind, uri = landing_uri("", (), ("AI陪练",))
        self.assertEqual(kind, "product")
        self.assertIn("products/AI陪练/memory", uri)

    def test_nothing_means_drop(self):
        kind, uri = landing_uri("", (), ())
        self.assertEqual(kind, "drop")
        self.assertEqual(uri, "")


class LabelTests(unittest.TestCase):
    def test_multi_label_from_probabilities(self):
        """Choice 返回整条概率分布，按阈值筛出多个标签（模拟多标签）。"""
        class Provider:
            def ask_choice(self, state, instructions, criteria):
                if "客户" in instructions:
                    return ChoiceOutcome("安踏", 0.91,
                                         (("安踏", 0.91), ("福耀", 0.74), ("none", 0.02)))
                return ChoiceOutcome("none", 0.6, (("none", 0.6), ("AI陪练", 0.35)))

            def ask_noul(self, state, instructions):     # pragma: no cover
                raise AssertionError("不应使用 Noul")

        labels = judge_labels({"title": "x"}, Provider(),
                              customer_options=["安踏", "福耀"],
                              product_options=["AI陪练"], threshold=0.70)
        self.assertEqual(labels.customers, ("安踏", "福耀"))
        self.assertEqual(labels.products, ())

    def test_customer_cap_is_three(self):
        class Provider:
            def ask_choice(self, state, instructions, criteria):
                return ChoiceOutcome("a", 0.9, tuple(
                    (f"c{i}", 0.9 - i * 0.01) for i in range(6)))

            def ask_noul(self, state, instructions):     # pragma: no cover
                raise AssertionError

        labels = judge_labels({"title": "x"}, Provider(),
                              customer_options=[f"c{i}" for i in range(6)],
                              product_options=[], threshold=0.7)
        self.assertEqual(len(labels.customers), 3)

    def test_product_cap_is_two(self):
        class Provider:
            def ask_choice(self, state, instructions, criteria):
                return ChoiceOutcome("p0", 0.9, (("p0", 0.9), ("p1", 0.8), ("p2", 0.75)))

            def ask_noul(self, state, instructions):     # pragma: no cover
                raise AssertionError

        labels = judge_labels({"title": "x"}, Provider(),
                              customer_options=[], product_options=["p0", "p1", "p2"],
                              threshold=0.7)
        self.assertEqual(len(labels.products), 2)

    def test_empty_axis_skipped(self):
        """候选为空的那一轴不该发请求。"""
        provider = StubProvider()
        labels = judge_labels({"title": "x"}, provider,
                              customer_options=[], product_options=[], threshold=0.7)
        self.assertEqual(labels.customers, ())
        self.assertEqual(labels.products, ())
        self.assertEqual(provider.calls, [])


class KeywordLabelTests(unittest.TestCase):
    TENANTS = {"星巴克": ["starbucks", "sbux"], "宝胜": ["ps"]}

    def test_customer_from_uri_slug(self):
        """真实记忆的客户名常见于英文 slug，只在 URI 里。"""
        customers, _ = labels_from_keywords(
            {"title": "空值清扫", "uri": "viking://x/starbucks_course_fix.md"},
            self.TENANTS, [])
        self.assertEqual([e.label for e in customers], ["星巴克"])
        self.assertEqual(customers[0].field, "uri")

    def test_chinese_name_in_title(self):
        customers, _ = labels_from_keywords(
            {"title": "星巴克空值清扫异常排查"}, self.TENANTS, [])
        self.assertEqual(customers[0].label, "星巴克")

    def test_short_alias_does_not_match_inside_word(self):
        """ps(宝胜) 不能命中 snapshot —— 实测就是这么误标的。"""
        customers, _ = labels_from_keywords(
            {"title": "memory_agent_snapshot_rollback_fix"}, self.TENANTS, [])
        self.assertEqual(customers, ())

    def test_product_detected(self):
        _, products = labels_from_keywords(
            {"title": "AI陪练评分算法讨论"}, self.TENANTS, ["AI陪练", "库存同步"])
        self.assertEqual([e.label for e in products], ["AI陪练"])

    def test_customer_cap(self):
        tenants = {f"c{i}": [f"c{i}x"] for i in range(6)}
        customers, _ = labels_from_keywords(
            {"title": "c0 c1 c2 c3 c4 c5"}, tenants, [])
        self.assertLessEqual(len(customers), 3)


class PaddingTests(unittest.TestCase):
    """预筛后只剩 1 个候选时要补对照项，否则模型会变保守。"""

    PROJECTS = [
        {"project_id": "p-sbux", "name": "星巴克课程数据修复",
         "goal": "修复课程学习数据重复计数", "customers": ["星巴克"],
         "products": [], "started_at": "2026-11-01", "ended_at": ""},
        {"project_id": "p-anta", "name": "安踏AI陪练一期",
         "goal": "12月前上线陪练功能", "customers": ["安踏"],
         "products": [], "started_at": "2026-11-01", "ended_at": ""},
        {"project_id": "p-fuyao", "name": "福耀库存同步联调",
         "goal": "库存字段映射联调", "customers": ["福耀"],
         "products": [], "started_at": "2026-11-01", "ended_at": ""},
    ]

    def _decide(self, memory, projects):
        from src.domain.tenantmem.features import build_feature
        from src.domain.tenantmem.project_service import decide_memory
        feature = build_feature({"uri": "viking://x/a.md", "user_id": "alice",
                                 "category": "cases"},
                                f"# {memory['title']}\n\n{memory['summary']}")
        recorder = StubProvider()
        # 显式指定 jev 后端，才能在单测里用 StubProvider（不调真实模型）
        settings = {"auto_threshold": 0.9, "review_threshold": 0.7,
                    "date_grace_days": 0, "judge_provider": "jev",
                    "force_review": False, "use_prefilter": False}
        decide_memory(feature, projects, recorder, settings, {"星巴克": ["starbucks"]})
        return recorder

    def test_single_candidate_gets_padded_to_three(self):
        """只有「星巴克」相关项目命中时，要补足 3 个选项。"""
        recorder = self._decide(
            {"title": "星巴克课程数据可见性修复", "summary": "修复重复计数"}, self.PROJECTS)
        self.assertTrue(recorder.calls, "应当发起一次 Choice 调用")
        criteria = recorder.calls[0]["criteria"]
        self.assertEqual(len(criteria), 4, f"应为 3 个项目 + none，实际 {criteria}")

    def test_no_clue_uses_all_projects(self):
        recorder = self._decide({"title": "无关技术文档", "summary": "连接池调优"},
                                self.PROJECTS)
        criteria = recorder.calls[0]["criteria"]
        self.assertEqual(len(criteria), 4)      # 3 个项目 + none

    def test_all_options_are_readable_names(self):
        """选项键必须是名称，不能是 ID —— 实测 ID 键 4 条只中 1 条。"""
        recorder = self._decide(
            {"title": "星巴克课程数据可见性修复", "summary": "修复重复计数"}, self.PROJECTS)
        keys = list(recorder.calls[0]["criteria"])
        self.assertIn("星巴克课程数据修复", keys)
        self.assertNotIn("p-sbux", keys)


if __name__ == "__main__":
    unittest.main()
