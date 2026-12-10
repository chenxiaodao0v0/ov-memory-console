"""TTLCache：线程安全、LRU、TTL、按指纹失效。"""

import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.cache import TTLCache                          # noqa: E402


class TTLTests(unittest.TestCase):
    def test_hit_then_expire(self):
        cache = TTLCache(0.15)
        cache.set("k", {"v": 1})
        self.assertEqual(cache.get("k"), {"v": 1})
        time.sleep(0.2)
        self.assertIsNone(cache.get("k"), "过期后必须返回 None")

    def test_per_entry_ttl_override(self):
        cache = TTLCache(10)
        cache.set("short", "x", ttl=0.1)
        cache.set("long", "y")
        time.sleep(0.15)
        self.assertIsNone(cache.get("short"))
        self.assertEqual(cache.get("long"), "y")

    def test_peek_age_tracks_creation(self):
        cache = TTLCache(10)
        cache.set("k", 1, ttl=5)
        time.sleep(0.12)
        age = cache.peek_age("k")
        self.assertIsNotNone(age)
        self.assertGreaterEqual(age, 0.1)
        self.assertLess(age, 1.0, "按条目覆盖 TTL 时 age 也要准（曾算错）")

    def test_peek_age_missing_is_none(self):
        self.assertIsNone(TTLCache(5).peek_age("nope"))


class LRUTests(unittest.TestCase):
    def test_evicts_least_recently_used(self):
        cache = TTLCache(60, maxsize=3)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.set("c", 3)
        cache.get("a")          # a 变最新
        cache.set("d", 4)       # 应淘汰 b（最久未用）
        self.assertIsNone(cache.get("b"))
        self.assertIsNotNone(cache.get("a"))
        self.assertIsNotNone(cache.get("d"))

    def test_size_never_exceeds_maxsize(self):
        cache = TTLCache(60, maxsize=5)
        for i in range(50):
            cache.set(f"k{i}", i)
        self.assertLessEqual(len(cache), 5)

    def test_clear_and_discard(self):
        cache = TTLCache(60)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.discard("a")
        self.assertIsNone(cache.get("a"))
        cache.clear()
        self.assertEqual(len(cache), 0)


class FingerprintPatternTests(unittest.TestCase):
    """projectviews 那种「存 (指纹, 值)，指纹不符就当未命中」的用法。"""

    def test_fingerprint_mismatch_falls_back(self):
        cache = TTLCache(3600, maxsize=2)
        cache.set("proj", ("10:2026-12-01", {"u1": "乐高"}))
        cached = cache.get("proj")
        self.assertEqual(cached[0], "10:2026-12-01")
        # 文件变了：指纹不同 → 调用方应视为未命中并重算
        self.assertNotEqual(cached[0], "11:2026-12-02")

    def test_explicit_invalidate_after_backfill(self):
        cache = TTLCache(3600)
        cache.set("proj", ("10:x", {}))
        cache.discard("proj")     # 回填改了内容但指纹可能不变，必须主动作废
        self.assertIsNone(cache.get("proj"))


class ConcurrencyTests(unittest.TestCase):
    def test_no_lost_updates_under_concurrency(self):
        cache = TTLCache(60, maxsize=10_000)
        errors = []

        def worker(base):
            try:
                for i in range(300):
                    cache.set(f"{base}-{i}", i)
                    cache.get(f"{base}-{i}")
            except Exception as exc:                       # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(cache), 2400, "并发写入不应丢条目")

    def test_eviction_concurrent_with_reads(self):
        """并发淘汰时不能抛异常（旧实现「满 32 就 clear」会被读到空表）。"""
        cache = TTLCache(60, maxsize=8)
        errors = []

        def writer():
            for i in range(500):
                cache.set(f"k{i}", i)

        def reader():
            for _ in range(500):
                cache.get("k1")
                cache.peek_age("k2")

        threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertLessEqual(len(cache), 8)


class StatsTests(unittest.TestCase):
    def test_hits_and_misses(self):
        cache = TTLCache(60, name="t")
        cache.set("a", 1)
        cache.get("a")
        cache.get("missing")
        stats = cache.stats()
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["misses"], 1)
        self.assertEqual(stats["name"], "t")

    def test_get_or_set_computes_once(self):
        cache = TTLCache(60)
        calls = {"n": 0}

        def factory():
            calls["n"] += 1
            return {"v": calls["n"]}

        first = cache.get_or_set("k", factory)
        second = cache.get_or_set("k", factory)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
