"""批量判定的候选并集逻辑测试。

守的规则：
    1. 一条记忆只出现一次（同一记忆被多个项目命中时合并，分数取最高）
    2. `judge_limit` 在批量模式下的语义是「每个项目最多取多少条」
    3. 相似度下限先过滤，再按 per_project 截断
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest import mock                                            # noqa: E402

from src.core.ovclient import OVError                                 # noqa: E402
from src.domain.tenantmem import batch_judge                          # noqa: E402
from src.domain.tenantmem.batch_judge import collect_all_candidates   # noqa: E402
from src.domain.tenantmem.project_service import MemoryDecision       # noqa: E402

PROJECTS = [
    {"project_id": "aitr", "name": "AI陪练", "goal": "完善AI陪练功能"},
    {"project_id": "payment", "name": "支付对接", "goal": "完善支付对接"},
]


class FakeClient:
    """按 (user, query) 返回固定搜索结果。query 里带项目名，用它区分项目。"""

    def __init__(self, hits_by_query: dict[str, list[dict]],
                 fail_users: set[str] | None = None):
        self._hits = hits_by_query
        self._fail = fail_users or set()
        self.queries: list[str] = []

    def users(self):
        return [{"user_id": "u1"}]

    def user_key(self, user):
        if user in self._fail:
            raise OVError(403, "没有这个用户")
        return f"key-{user}"

    def search(self, key, query, target_uri=None, limit=10, score_threshold=0.0):
        self.queries.append(query)
        for prefix, hits in self._hits.items():
            if prefix in query:
                return {"hits": hits[:limit], "total": 0}
        return {"hits": [], "total": 0}

    def list_tree(self, key, uri):
        raise OVError(404, "目录不存在")


def mem(uri: str, score: float) -> dict:
    return {"uri": f"viking://user/u1/memories/cases/{uri}.md",
            "score": score, "kind": "memories"}


class UnionTests(unittest.TestCase):
    def test_same_memory_from_two_projects_appears_once(self):
        """一条记忆同时被两个项目命中时只判一次，分数取最高。"""
        client = FakeClient({
            "AI陪练": [mem("陪练时长接入", 0.86)],
            "支付对接": [mem("陪练时长接入", 0.91)],
        })
        got = collect_all_candidates(client, "k", PROJECTS, per_user=50,
                                     min_score=0.0, per_project=100)
        self.assertEqual(len(got), 1, "并集必须按 URI 去重，不能一条记忆判两遍")
        self.assertAlmostEqual(got[0]["score"], 0.91, msg="取各项目里的最高分")
        self.assertEqual(got[0]["projects"], {"aitr", "payment"})

    def test_distinct_memories_from_each_project_are_merged(self):
        client = FakeClient({
            "AI陪练": [mem("陪练系统", 0.95)],
            "支付对接": [mem("支付回调", 0.93)],
        })
        got = collect_all_candidates(client, "k", PROJECTS, per_user=50,
                                     min_score=0.0, per_project=100)
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0]["score"], 0.95, msg="按分数降序")
        self.assertEqual(got[0]["projects"], {"aitr"})

    def test_per_project_limit(self):
        """judge_limit 在批量模式下的语义 = 每个项目最多取多少条。"""
        client = FakeClient({
            "AI陪练": [mem(f"陪练-{i}", 0.9 - i * 0.001) for i in range(20)],
            "支付对接": [mem(f"支付-{i}", 0.8 - i * 0.001) for i in range(20)],
        })
        got = collect_all_candidates(client, "k", PROJECTS, per_user=50,
                                     min_score=0.0, per_project=5)
        self.assertEqual(len(got), 10, "每个项目各取 5 条 → 并集 10 条")

    def test_min_score_filters_before_limit(self):
        """先按相似度过滤，再按 per_project 截断（顺序反了会漏掉高分的）。"""
        client = FakeClient({
            "AI陪练": [mem("高", 0.95), mem("低1", 0.70), mem("低2", 0.72)],
            "支付对接": [],
        })
        stats = {}
        got = collect_all_candidates(client, "k", PROJECTS, per_user=50,
                                     min_score=0.80, per_project=1, stats=stats)
        self.assertEqual(len(got), 1)
        self.assertIn("高", got[0]["uri"], "截断前必须先过滤，否则可能把高分挤掉")
        self.assertEqual(stats["below_threshold"], 2)

    def test_each_project_searched_once(self):
        client = FakeClient({"AI陪练": [], "支付对接": []})
        collect_all_candidates(client, "k", PROJECTS, per_user=10, min_score=0.0,
                               per_project=10)
        self.assertEqual(len(client.queries), 2, "每个项目各检索一次")
        self.assertIn("完善AI陪练功能", client.queries[0])
        self.assertIn("完善支付对接", client.queries[1])

    def test_failed_user_does_not_break_batch(self):
        client = FakeClient({"AI陪练": [mem("陪练系统", 0.95)], "支付对接": []},
                            fail_users={"u1"})
        got = collect_all_candidates(client, "k", PROJECTS, per_user=10,
                                     min_score=0.0, per_project=10)
        self.assertEqual(got, [], "单个用户检索失败不应抛异常，只是没结果")


class WriteBodyTests(unittest.TestCase):
    """归入路径的守门测试：落盘用的 item 必须带 body。

    （线上踩过：judge_one 读了正文却没写回 item，干跑没事，--apply 第一笔就
      KeyError: 'body'，整个归入任务直接崩掉。）
    """

    class Client:
        def users(self):
            return []

        def read_content(self, user, uri):
            return "记忆正文"

        def admin_key(self):
            return ("admin-key", "admin")

    def test_apply_passes_body_to_store(self):
        captured = {}
        decision = MemoryDecision(title="T", owner="u1", uri="u://1",
                                  stage="l2", project_id="p1", probability=0.9,
                                  decision="review", landing_kind="project")
        with mock.patch.object(batch_judge, "list_projects",
                               return_value=[{"project_id": "p1", "name": "P1",
                                              "goal": "目标"}]), \
             mock.patch.object(batch_judge, "collect_all_candidates",
                               return_value=[{"user": "u1",
                                              "entry": {"uri": "u://1"},
                                              "score": 0.9}]), \
             mock.patch.object(batch_judge, "decide_memory",
                               return_value=decision), \
             mock.patch.object(batch_judge, "jev_settings",
                               return_value={"judge_provider": "genllm",
                                             "judge_limit": 10,
                                             "judge_max_seconds": 5,
                                             "judge_workers": 1,
                                             "search_min_score": 0.0,
                                             "auto_threshold": 0.9,
                                             "review_threshold": 0.7}), \
             mock.patch("src.domain.tenantmem.semantic.genllm.available",
                        return_value=(True, "stub-model")), \
             mock.patch.object(batch_judge, "_store",
                               side_effect=lambda *a: captured.update(item=a[3]) or True):
            report = batch_judge.judge_all_projects(self.Client(), "k", apply=True)

        self.assertEqual(report.judged, 1)
        self.assertEqual(report.wrote, 1)
        self.assertIn("body", captured.get("item", {}),
                      "落盘的 item 必须带 body，否则算 digest 时 KeyError")
        self.assertEqual(captured["item"]["body"], "记忆正文")


if __name__ == "__main__":
    unittest.main()

class MetaMemoryTests(unittest.TestCase):
    """OV 的元数据文件不是记忆，不能进候选。

    线上漏进过：memories/profile.md（个人档案）、
    memories/events/**/.overview.md（OV 自动生成的目录概览）。
    """

    def test_meta_memories_are_skipped(self):
        from src.domain.tenantmem.project_service import _safe_search

        class C:
            def user_key(self, user):
                return "k"

            def search(self, key, query, target_uri=None, limit=10, score_threshold=0.0):
                return {"hits": [
                    {"uri": "viking://user/u/memories/profile.md", "score": 0.99,
                     "kind": "memories"},
                    {"uri": "viking://user/u/memories/events/2026/11/20/.overview.md",
                     "score": 0.97, "kind": "memories"},
                    {"uri": "viking://user/u/memories/events/2026/11/20/真实事件.md",
                     "score": 0.9, "kind": "memories"},
                ]}

        hits = _safe_search(C(), "u", "q", 10)
        self.assertEqual(len(hits), 1, "profile.md 与 .overview.md 都不该是候选")
        self.assertIn("真实事件", hits[0]["uri"])


class CategoryDeriveTests(unittest.TestCase):
    """检索结果不带 category 时必须从 URI 推导。

    线上踩过：`_safe_search` 直接 `hit.get("category")` 拿空串，
    于是 exclude_categories 成了**静默失效**的空过滤（配置了也不生效）。
    """

    def test_category_derived_from_uri(self):
        from src.domain.tenantmem.project_service import _safe_search

        class C:
            def user_key(self, user):
                return "k"

            def search(self, key, query, target_uri=None, limit=10, score_threshold=0.0):
                # 故意不返回 category
                return {"hits": [
                    {"uri": "viking://user/u/memories/trajectories/x.md",
                     "score": 0.9, "kind": "memories"},
                    {"uri": "viking://user/u/memories/cases/y.md",
                     "score": 0.8, "kind": "memories"},
                ]}

        hits = _safe_search(C(), "u", "q", 10)
        self.assertEqual(hits[0]["entry"]["category"], "trajectories")
        self.assertEqual(hits[1]["entry"]["category"], "cases")


class CategoryFilterTests(unittest.TestCase):
    """exclude_categories：默认全参与，配了才砍。"""

    def test_default_keeps_all_categories(self):
        client = FakeClient({"AI陪练": [mem("陪练系统", 0.95)], "支付对接": []})
        got = collect_all_candidates(client, "k", PROJECTS, per_user=10,
                                     min_score=0.0, per_project=10)
        self.assertEqual(len(got), 1)

    def test_excluded_category_dropped(self):
        events_hit = {"uri": "viking://user/u1/memories/events/2026/11/16/陪练.md",
                      "score": 0.95, "kind": "memories", "category": "events"}
        case_hit = {"uri": "viking://user/u1/memories/cases/陪练系统.md",
                    "score": 0.93, "kind": "memories", "category": "cases"}
        client = FakeClient({"AI陪练": [events_hit, case_hit], "支付对接": []})
        stats = {}
        got = collect_all_candidates(client, "k", PROJECTS, per_user=10,
                                     min_score=0.0, per_project=10,
                                     exclude_categories=["events"], stats=stats)
        self.assertEqual(len(got), 1)
        self.assertIn("cases", got[0]["uri"])
        self.assertEqual(stats["category_dropped"], 1)

class IncrementalJudgeTests(unittest.TestCase):
    """增量模式：只判「水位之后新增/变更」且被检索命中的候选。

    **必须 hermetic**：判定会把结论写进 project_decisions 台账，而增量模式
    又会按「已有 pending」过滤候选。不清台账的话，第二次跑（或别的用例先
    configure 了数据库）会用自己的残留把候选滤空，于是走到「没有新增候选」
    分支并推进水位 —— 表现为与本次改动无关的偶发失败。
    """

    def setUp(self):
        from src.core import db
        from src.domain.tenantmem import decisions

        if db.configured():
            decisions.ensure_table()
            decisions.discard()          # 清掉上一次运行/别的用例留下的 pending

    def tearDown(self):
        self.setUp()                      # 跑完也还原，别污染后续用例

    class Client:
        def users(self):
            return []

        def read_content(self, user, uri):
            return "正文"

        def admin_key(self):
            return ("admin-key", "admin")

    def test_only_fresh_candidates_are_judged(self):
        old_uri = "viking://user/u1/memories/events/2026/11/20/旧记忆.md"
        new_uri = "viking://user/u1/memories/events/2026/12/01/新记忆.md"
        candidates = [
            {"user": "u1", "entry": {"uri": old_uri}, "score": 0.9},
            {"user": "u1", "entry": {"uri": new_uri}, "score": 0.9},
        ]
        decisions = []
        decision = MemoryDecision(title="T", owner="u1", uri=new_uri,
                                  stage="l2", project_id="p1", probability=0.9,
                                  decision="review", landing_kind="project")

        def fake_decide(feature, projects, provider, settings, tenants):
            decisions.append(getattr(feature, "uri", ""))
            return decision

        with mock.patch.object(batch_judge, "list_projects",
                               return_value=[{"project_id": "p1", "name": "P1",
                                              "goal": "目标"}]), \
             mock.patch.object(batch_judge, "collect_all_candidates",
                               return_value=candidates), \
             mock.patch.object(batch_judge, "decide_memory", side_effect=fake_decide), \
             mock.patch.object(batch_judge, "jev_settings",
                               return_value={"judge_provider": "genllm",
                                             "judge_limit": 10,
                                             "judge_max_seconds": 5,
                                             "judge_workers": 1,
                                             "search_min_score": 0.0,
                                             "auto_threshold": 0.9,
                                             "review_threshold": 0.7}), \
             mock.patch("src.domain.tenantmem.semantic.genllm.available",
                        return_value=(True, "stub-model")), \
             mock.patch("src.domain.tenantmem.incremental.load_watermark",
                        return_value="2026-11-25T00:00:00Z"), \
             mock.patch("src.domain.tenantmem.incremental.scan_memory_index",
                        return_value=({old_uri: ("events", "2026-11-20T00:00:00Z"),
                                       new_uri: ("events", "2026-12-01T00:00:00Z")},
                                      "2026-12-01T00:00:00Z")), \
             mock.patch("src.domain.tenantmem.incremental.save_watermark") as save_wm:
            report = batch_judge.judge_all_projects(self.Client(), "k", incremental=True)

        self.assertEqual(report.judged, 1, "只应判水位之后的那一条")
        self.assertIn("新记忆", report.judged_uris[0])
        self.assertEqual(len(decisions), 1)
        # 只判定没归入：水位必须原地不动，否则这批「待归入」下一轮就进不了候选
        save_wm.assert_not_called()
        self.assertIn("水位未推进", report.message)

    def _run(self, *, apply, store_ok=True, scan_failed=0):
        """跑一次增量判定，返回 (report, save_watermark mock)。"""
        new_uri = "viking://user/u1/memories/events/2026/12/01/新记忆.md"
        candidates = [{"user": "u1", "entry": {"uri": new_uri}, "score": 0.9}]
        decision = MemoryDecision(title="T", owner="u1", uri=new_uri,
                                  stage="l2", project_id="p1", probability=0.9,
                                  decision="review", landing_kind="project")

        def fake_scan(client, stats=None, **kwargs):
            if stats is not None and scan_failed:
                stats["failed_users"] = scan_failed
            return ({new_uri: ("events", "2026-12-01T00:00:00Z")},
                    "2026-12-01T00:00:00Z")

        with mock.patch.object(batch_judge, "list_projects",
                               return_value=[{"project_id": "p1", "name": "P1"}]), \
             mock.patch.object(batch_judge, "collect_all_candidates",
                               return_value=candidates), \
             mock.patch.object(batch_judge, "decide_memory", return_value=decision), \
             mock.patch.object(batch_judge, "jev_settings",
                               return_value={"judge_provider": "genllm",
                                             "judge_limit": 10,
                                             "judge_max_seconds": 5,
                                             "judge_workers": 1,
                                             "search_min_score": 0.0}), \
             mock.patch("src.domain.tenantmem.semantic.genllm.available",
                        return_value=(True, "stub-model")), \
             mock.patch("src.domain.tenantmem.incremental.load_watermark",
                        return_value="2026-11-25T00:00:00Z"), \
             mock.patch("src.domain.tenantmem.incremental.scan_memory_index",
                        side_effect=fake_scan), \
             mock.patch.object(batch_judge, "_store", return_value=store_ok), \
             mock.patch("src.domain.tenantmem.incremental.save_watermark") as save_wm:
            report = batch_judge.judge_all_projects(
                self.Client(), "k", incremental=True, apply=apply)
        return report, save_wm

    def test_apply_success_advances_watermark(self):
        report, save_wm = self._run(apply=True)
        self.assertEqual(report.wrote, 1)
        save_wm.assert_called_once_with("2026-12-01T00:00:00Z")

    def test_write_failure_blocks_watermark(self):
        report, save_wm = self._run(apply=True, store_ok=False)
        save_wm.assert_not_called()
        self.assertIn("写入未全部成功", report.message)

    def test_scan_failure_blocks_watermark(self):
        report, save_wm = self._run(apply=True, scan_failed=1)
        save_wm.assert_not_called()
        self.assertIn("扫描失败", report.message)

    def test_no_fresh_memories_skips_judging(self):
        with mock.patch.object(batch_judge, "list_projects",
                               return_value=[{"project_id": "p1", "name": "P1"}]), \
             mock.patch.object(batch_judge, "jev_settings",
                               return_value={"judge_provider": "genllm",
                                             "judge_limit": 10,
                                             "judge_max_seconds": 5,
                                             "judge_workers": 1,
                                             "search_min_score": 0.0}), \
             mock.patch("src.domain.tenantmem.semantic.genllm.available",
                        return_value=(True, "stub-model")), \
             mock.patch("src.domain.tenantmem.incremental.load_watermark",
                        return_value="2026-12-01T00:00:00Z"), \
             mock.patch("src.domain.tenantmem.incremental.scan_memory_index",
                        return_value=({}, "2026-11-01T00:00:00Z")), \
             mock.patch.object(batch_judge, "collect_all_candidates") as collect, \
             mock.patch("src.domain.tenantmem.incremental.save_watermark"):
            report = batch_judge.judge_all_projects(self.Client(), "k", incremental=True)

        collect.assert_not_called()
        self.assertEqual(report.judged, 0)
        self.assertIn("没有新增记忆", report.message)


class IncrementalTests(unittest.TestCase):
    """增量模式：按 modTime 水位挑新记忆，不再走语义检索。"""

    def test_pick_new_filters_by_watermark(self):
        from src.domain.tenantmem.incremental import pick_new

        index = {
            "viking://user/u1/memories/events/2026/11/26/新.md": ("events", "2026-11-26T10:00:00Z"),
            "viking://user/u1/memories/events/2026/11/20/旧.md": ("events", "2026-11-20T10:00:00Z"),
        }
        new = pick_new(index, since="2026-11-25T00:00:00Z")
        self.assertEqual(len(new), 1)
        self.assertIn("新.md", new[0]["entry"]["uri"])
        self.assertEqual(new[0]["user"], "u1")

    def test_pick_new_respects_allowed_categories(self):
        from src.domain.tenantmem.incremental import pick_new

        index = {
            "viking://user/u1/memories/events/2026/11/26/a.md": ("events", "2026-11-26T10:00:00Z"),
            "viking://user/u1/memories/cases/2026/11/26/b.md": ("cases", "2026-11-26T10:00:00Z"),
        }
        new = pick_new(index, since="", allowed_categories={"events"})
        self.assertEqual(len(new), 1)
        self.assertIn("a.md", new[0]["entry"]["uri"])

    def test_pick_new_skips_meta_and_uncategorized(self):
        from src.domain.tenantmem.incremental import pick_new

        index = {
            "viking://user/u1/memories/events/2026/11/26/.overview.md":
                ("events", "2026-11-26T10:00:00Z"),
            "viking://user/u1/memories/profile.md": ("", "2026-11-26T10:00:00Z"),
        }
        self.assertEqual(pick_new(index, since=""), [])

    def test_pick_new_sorted_by_time_desc(self):
        from src.domain.tenantmem.incremental import pick_new

        index = {
            "viking://user/u1/memories/events/2026/11/20/a.md": ("events", "2026-11-20T10:00:00Z"),
            "viking://user/u1/memories/events/2026/11/26/b.md": ("events", "2026-11-26T10:00:00Z"),
        }
        new = pick_new(index, since="")
        self.assertIn("b.md", new[0]["entry"]["uri"])

    def test_watermark_roundtrip(self):
        from src.domain.tenantmem import incremental as inc

        original = inc.load_watermark()
        try:
            inc.save_watermark("2026-11-26T12:00:00Z")
            self.assertEqual(inc.load_watermark(), "2026-11-26T12:00:00Z")
        finally:
            inc.save_watermark(original)
