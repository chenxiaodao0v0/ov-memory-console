"""候选收集的回归测试。

守两个已经踩过的坑：
    1. needles 被逗号串拆成单字 → 预筛失效（全池 100% 命中）
    2. 扫描上限在「读元数据」阶段就 return → 排在后面的用户全被漏掉
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain.tenantmem.project_service import (                        # noqa: E402
    JUDGE_LIMIT, _needles, collect_candidates,
)


class FakeClient:
    """最小 OVClient 桩：只实现 collect_candidates 用到的方法。"""

    def __init__(self, memories_by_user: dict[str, list[dict]],
                 bodies: dict[str, str] | None = None):
        self._memories = memories_by_user
        self._bodies = bodies or {}
        self.reads: list[str] = []

    def users(self):
        return [{"user_id": user} for user in self._memories]

    def list_memories(self, user: str):
        return self._memories.get(user, [])

    def read_content(self, user: str, uri: str):
        self.reads.append(uri)
        return self._bodies.get(uri, "正文")

    def list_tree(self, key, uri):
        from src.core.ovclient import OVError

        raise OVError(404, "目录不存在")


def entry(name: str, mod_time: str = "2026-11-26T00:00:00.000Z") -> dict:
    return {"uri": f"viking://user/u/memories/cases/{name}.md",
            "category": "cases", "mod_time": mod_time}


PROJECT = {"project_id": "aitr", "name": "AI陪练",
           "customers": ["乐高", "喜茶"], "products": ["AI陪练"]}

# 配了关键词的同一张卡片：客户名不再参与预筛
KEYWORDED = {**PROJECT, "keywords": ["peil", "陪练"]}


class NeedlesTests(unittest.TestCase):
    def test_list_fields_stay_whole(self):
        needles = _needles(PROJECT)
        self.assertIn("AI陪练", needles)
        self.assertIn("乐高", needles)
        self.assertIn("喜茶", needles)
        # 别名要带上（真实记忆文件名多是英文 slug）
        self.assertIn("lego", needles)
        self.assertIn("heytea", needles)

    def test_comma_string_customers_not_split_into_chars(self):
        """卡里的客户是逗号串时不能拆成单字 —— 单字会让预筛全命中。"""
        project = {"project_id": "x", "name": "AI陪练",
                   "customers": "乐高, 喜茶, 波司登", "products": "AI陪练"}
        needles = _needles(project)
        self.assertIn("乐高", needles)
        self.assertIn("波司登", needles)
        for single in ("乐", "高", "喜", "茶", "波", "司", "登", ","):
            self.assertNotIn(single, needles, f"{single!r} 不该成为预筛词")


class KeywordScopeTests(unittest.TestCase):
    """客户是标签不是筛选键：配了关键词就不能再按客户捞。"""

    def test_keywords_drop_customers(self):
        needles = _needles(KEYWORDED)
        self.assertIn("peil", needles)
        self.assertIn("陪练", needles)
        self.assertNotIn("喜茶", needles, "配了关键词后客户名不该再当筛选词")
        self.assertNotIn("heytea", needles)

    def test_customer_only_memory_not_collected_when_keywords_set(self):
        """真实场景：喜茶名下的报名/证书工作，与 AI陪练无关，不该进候选。"""
        memories = {"u1": [entry("喜茶报名付费二开需求分析"),
                           entry("喜茶证书字段隐藏系统分析"),
                           entry("p_peil_training_report_summary")]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", KEYWORDED, limit=10)
        uris = [item["entry"]["uri"] for item in got]
        self.assertEqual(len(got), 1)
        self.assertIn("peil", uris[0])
        self.assertFalse(any("喜茶" in u for u in uris), "客户名命中的噪声必须被排除")

    def test_topic_memory_collected_via_keyword(self):
        memories = {"u1": [entry("陪练时长接入方案"), entry("人均陪练次数口径说明")]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", KEYWORDED, limit=10)
        self.assertEqual(len(got), 2)


class CollectTests(unittest.TestCase):
    def test_matches_beyond_old_scan_limit_are_collected(self):
        """命中项排在 800 条之后时仍然要被收集（公司池真实场景）。"""
        filler = [entry(f"noise-{i:04d}") for i in range(900)]
        target = [entry("AI陪练上线复盘"), entry("乐高报名审核")]
        client = FakeClient({"u1": filler, "u2": target})
        got = collect_candidates(client, "k", PROJECT, limit=10)
        uris = [item["entry"]["uri"] for item in got]
        self.assertEqual(len(got), 2, "900 条噪声之后的两条命中必须被收集")
        self.assertTrue(any("陪练上线复盘" in u for u in uris))
        self.assertTrue(any("乐高报名审核" in u for u in uris))

    def test_body_reads_capped_by_limit(self):
        """命中很多时只给前 limit 条读正文，避免把池子读穿。"""
        memories = {"u1": [entry(f"AI陪练-{i:02d}") for i in range(30)]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", PROJECT, limit=5)
        self.assertEqual(len(got), 5)
        self.assertEqual(len(client.reads), 5)

    def test_prefers_recent_memories(self):
        """命中超量时按修改时间倒序，优先判最近在做的。"""
        memories = {"u1": [entry("AI陪练-old", "2026-01-01T00:00:00.000Z"),
                           entry("AI陪练-new", "2026-11-26T00:00:00.000Z")]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", PROJECT, limit=1)
        self.assertEqual(len(got), 1)
        self.assertIn("AI陪练-new", got[0]["entry"]["uri"])

    def test_no_needle_match_yields_nothing(self):
        client = FakeClient({"u1": [entry("完全无关的数据库调优")]})
        self.assertEqual(collect_candidates(client, "k", PROJECT, limit=10), [])

    def test_scan_limit_still_bounds_metadata_scan(self):
        """scan_limit 仍生效，避免超大池扫不完。"""
        memories = {"u1": [entry(f"AI陪练-{i:03d}") for i in range(50)]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", PROJECT, limit=10, scan_limit=8)
        self.assertLessEqual(len(got), 8)

    def test_default_limit_is_judge_limit(self):
        memories = {"u1": [entry(f"AI陪练-{i:03d}") for i in range(50)]}
        client = FakeClient(memories)
        got = collect_candidates(client, "k", PROJECT)
        self.assertEqual(len(got), JUDGE_LIMIT)


if __name__ == "__main__":
    unittest.main()
