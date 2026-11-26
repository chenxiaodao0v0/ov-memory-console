"""候选收集（语义检索版）的回归测试。

历史坑（别再走回去）：
    1. 字面关键词当预筛 → 没命中就永远进不了 L2。实测同一张卡片，
       按客户名筛出 7 条噪声、按主题词才有 94 条，差 13 倍。
    2. 扫描上限卡在「读元数据」阶段 → 排在后面的用户全被漏掉
       （8780 条里命中 7 条，只看到 800 以内的 1 条）。
    3. 检索按 key 的用户维度走 → 必须逐用户检索再合并，
       管理员 key 全局搜只覆盖他自己的记忆（交集仅 1/89）。
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.ovclient import OVError                                 # noqa: E402
from src.domain.tenantmem.project_service import (                     # noqa: E402
    JUDGE_LIMIT, _search_query, collect_candidates,
)

PROJECT = {"project_id": "aitr", "name": "AI陪练", "goal": "完善AI陪练功能",
           "customers": ["乐高", "喜茶"], "products": ["AI陪练"]}


def hit(uri: str, score: float, kind: str = "memories", user: str = "") -> dict:
    return {"uri": f"viking://user/{user}/memories/cases/{uri}.md" if user else uri,
            "score": score, "kind": kind}


class FakeClient:
    """最小 OVClient 桩：search / user_key / users / read_content / list_tree。"""

    def __init__(self, hits_by_user: dict[str, list[dict]],
                 fail_users: set[str] | None = None):
        self._hits = hits_by_user
        self._fail = fail_users or set()
        self.reads: list[str] = []
        self.queries: list[str] = []

    def users(self):
        return [{"user_id": user} for user in self._hits]

    def user_key(self, user):
        if user in self._fail:
            raise OVError(403, "没有这个用户")
        return f"key-{user}"

    def search(self, key, query, target_uri=None, limit=10, score_threshold=0.0):
        self.queries.append(query)
        user = key.replace("key-", "", 1)
        if user in self._fail:
            raise OVError(500, "检索失败")
        return {"hits": self._hits.get(user, [])[:limit], "total": 0}

    def read_content(self, user, uri):
        self.reads.append(uri)
        return f"正文:{uri}"

    def list_tree(self, key, uri):
        raise OVError(404, "目录不存在")


class QueryTests(unittest.TestCase):
    def test_query_contains_name_and_goal(self):
        query = _search_query(PROJECT)
        self.assertIn("AI陪练", query)
        self.assertIn("完善AI陪练功能", query, "目标必须参与检索，否则语义锚点不够")

    def test_query_falls_back_to_id(self):
        self.assertEqual(_search_query({"project_id": "x-1"}), "x-1")


class CollectTests(unittest.TestCase):
    def test_merges_all_users(self):
        client = FakeClient({
            "u1": [{"uri": "viking://user/u1/memories/cases/陪练时长接入.md",
                    "score": 0.95, "kind": "memories"}],
            "u2": [{"uri": "viking://user/u2/memories/cases/陪练系统.md",
                    "score": 0.90, "kind": "memories"}],
        })
        got = collect_candidates(client, "k", PROJECT, limit=10)
        self.assertEqual(len(got), 2, "每个用户的检索结果都要合并，不能只取一个用户")

    def test_no_scan_limit_drops_nothing(self):
        """不设扫描上限：命中一百多条也要全都进候选池（只受 limit 截断）。"""
        hits = [{"uri": f"viking://user/u1/memories/cases/陪练-{i:03d}.md",
                 "score": 0.9 - i * 0.001, "kind": "memories"} for i in range(150)]
        client = FakeClient({"u1": hits})
        got = collect_candidates(client, "k", PROJECT, limit=200,
                                 per_user=200)
        self.assertEqual(len(got), 150)

    def test_sorted_by_score(self):
        client = FakeClient({"u1": [
            {"uri": "viking://user/u1/memories/cases/低.md", "score": 0.62, "kind": "memories"},
            {"uri": "viking://user/u1/memories/cases/高.md", "score": 0.94, "kind": "memories"},
        ]})
        got = collect_candidates(client, "k", PROJECT, limit=10)
        self.assertIn("高", got[0]["entry"]["uri"])
        self.assertAlmostEqual(got[0]["score"], 0.94)

    def test_dedupes_same_uri_keeps_best_score(self):
        same = "viking://user/u1/memories/cases/重复.md"
        client = FakeClient({
            "u1": [{"uri": same, "score": 0.70, "kind": "memories"}],
            "u2": [{"uri": same, "score": 0.88, "kind": "memories"}],
        })
        got = collect_candidates(client, "k", PROJECT, limit=10)
        self.assertEqual(len(got), 1, "同一份记忆的副本要按 URI 去重")
        self.assertAlmostEqual(got[0]["score"], 0.88)

    def test_ignores_resources_and_skills(self):
        client = FakeClient({"u1": [
            {"uri": "viking://resources/projects/x/_project.md", "score": 0.99,
             "kind": "resources"},
            {"uri": "viking://user/u1/memories/cases/陪练.md", "score": 0.80,
             "kind": "memories"},
        ]})
        got = collect_candidates(client, "k", PROJECT, limit=10)
        self.assertEqual(len(got), 1)
        self.assertIn("陪练", got[0]["entry"]["uri"])

    def test_failed_user_does_not_break_others(self):
        client = FakeClient({
            "u1": [{"uri": "viking://user/u1/memories/cases/陪练A.md",
                    "score": 0.9, "kind": "memories"}],
            "u2": [{"uri": "viking://user/u2/memories/cases/陪练B.md",
                    "score": 0.9, "kind": "memories"}],
        }, fail_users={"u2"})
        got = collect_candidates(client, "k", PROJECT, limit=10)
        self.assertEqual(len(got), 1, "一个用户检索失败不影响其它用户")

    def test_does_not_preload_bodies(self):
        """collect_candidates 只返回元数据：几百个候选全读正文要几分钟。"""
        hits = [{"uri": f"viking://user/u1/memories/cases/陪练-{i}.md",
                 "score": 0.9, "kind": "memories"} for i in range(30)]
        client = FakeClient({"u1": hits})
        got = collect_candidates(client, "k", PROJECT, limit=5, per_user=30)
        self.assertEqual(len(got), 5)
        self.assertEqual(client.reads, [], "候选阶段不该读正文，正文由判定线程按需读")

    def test_default_limit_is_judge_limit(self):
        # 造得比 JUDGE_LIMIT 多，才能验出默认截断生效
        total = JUDGE_LIMIT + 50
        hits = [{"uri": f"viking://user/u1/memories/cases/陪练-{i}.md",
                 "score": 0.9, "kind": "memories"} for i in range(total)]
        client = FakeClient({"u1": hits})
        got = collect_candidates(client, "k", PROJECT, per_user=total)
        self.assertEqual(len(got), JUDGE_LIMIT)

    def test_min_score_filters_low_hits(self):
        """相似度下限：低分长尾不进本轮（但没被丢弃，调低还能判到）。"""
        client = FakeClient({"u1": [
            {"uri": "viking://user/u1/memories/cases/高分.md", "score": 0.91, "kind": "memories"},
            {"uri": "viking://user/u1/memories/cases/中分.md", "score": 0.82, "kind": "memories"},
            {"uri": "viking://user/u1/memories/cases/低分.md", "score": 0.74, "kind": "memories"},
        ]})
        stats = {}
        got = collect_candidates(client, "k", PROJECT, limit=10, min_score=0.80, stats=stats)
        self.assertEqual(len(got), 2)
        self.assertEqual(stats["below_threshold"], 1)
        self.assertEqual(stats["matched"], 3)

    def test_min_score_zero_keeps_all(self):
        client = FakeClient({"u1": [
            {"uri": "viking://user/u1/memories/cases/a.md", "score": 0.60, "kind": "memories"},
            {"uri": "viking://user/u1/memories/cases/b.md", "score": 0.95, "kind": "memories"},
        ]})
        got = collect_candidates(client, "k", PROJECT, limit=10, min_score=0)
        self.assertEqual(len(got), 2)

    def test_limit_applies_after_threshold(self):
        """先按阈值过滤，再按相似度取前 N —— 不能先截断再过滤。"""
        hits = [{"uri": f"viking://user/u1/memories/cases/h-{i}.md",
                 "score": 0.9 - i * 0.01, "kind": "memories"} for i in range(20)]
        client = FakeClient({"u1": hits})
        stats = {}
        got = collect_candidates(client, "k", PROJECT, limit=5, per_user=20,
                                 min_score=0.85, stats=stats)
        # 0.90~0.86 共 5 条达线，正好取 5
        self.assertEqual(len(got), 5)
        self.assertTrue(all(h["score"] >= 0.85 for h in got))

    def test_query_used_for_every_user(self):
        client = FakeClient({"u1": [], "u2": []})
        collect_candidates(client, "k", PROJECT, limit=5)
        self.assertEqual(len(client.queries), 2)
        self.assertTrue(all("完善AI陪练功能" in q for q in client.queries))


if __name__ == "__main__":
    unittest.main()
