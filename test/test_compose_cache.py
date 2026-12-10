"""案例列表的缓存：清单 60 秒、单篇元信息 5 分钟，refresh 可穿透。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.domain import compose as compose_mod      # noqa: E402


BODY = """# 案例
## Task Signature
按角色描述的做法

## Linked Experiences
- [经验A](../experiences/a.md)
"""


class FakeClient:
    def __init__(self, count: int = 3):
        self.list_calls = 0
        self.read_calls = 0
        self.count = count

    def user_key(self, user):
        return "key"

    def list_memories(self, user, category):
        self.list_calls += 1
        return [{"uri": f"viking://user/{user}/memories/cases/c{i}.md",
                 "mod_time": "2026-11-30T10:00:00.000Z"} for i in range(self.count)]

    def read_uri(self, key, uri, raw=False):
        self.read_calls += 1
        return BODY


class ComposeCacheTests(unittest.TestCase):
    def setUp(self):
        compose_mod._INVENTORY_CACHE.clear()
        compose_mod._META_CACHE.clear()
        self.client = FakeClient()
        self.user = "cache_test_user"

    def tearDown(self):
        compose_mod._INVENTORY_CACHE.clear()
        compose_mod._META_CACHE.clear()

    def test_inventory_cached_for_second_call(self):
        compose_mod._case_inventory(self.client, self.user)
        compose_mod._case_inventory(self.client, self.user)
        self.assertEqual(self.client.list_calls, 1)

    def test_refresh_bypasses_inventory_cache(self):
        compose_mod._case_inventory(self.client, self.user)
        compose_mod._case_inventory(self.client, self.user, refresh=True)
        self.assertEqual(self.client.list_calls, 2)

    def test_meta_cached_across_pages(self):
        compose_mod.list_cases(self.client, self.user, page=1, size=3)
        reads_first = self.client.read_calls
        compose_mod.list_cases(self.client, self.user, page=1, size=3)
        self.assertEqual(self.client.read_calls, reads_first, "第二页刷新不该再读正文")

    def test_refresh_rereads_meta(self):
        compose_mod.list_cases(self.client, self.user, page=1, size=3)
        reads_first = self.client.read_calls
        compose_mod.list_cases(self.client, self.user, page=1, size=3, refresh=True)
        self.assertEqual(self.client.read_calls, reads_first * 2)

    def test_cache_entry_expires(self):
        compose_mod._META_CACHE.set(("k", "v"), {"x": 1}, ttl=-1)
        self.assertIsNone(compose_mod._META_CACHE.get(("k", "v")))

    def test_meta_cache_bounded(self):
        """TTLCache 自带 LRU 上限（原实现是手写 FIFO 淘汰）。"""
        for i in range(compose_mod.META_CACHE_MAX + 50):
            compose_mod._META_CACHE.set((f"u{i}", "v"), {"x": i})
        self.assertLessEqual(len(compose_mod._META_CACHE),
                             compose_mod.META_CACHE_MAX)


if __name__ == "__main__":
    unittest.main()
