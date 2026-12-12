"""Unit tests for the front-end LRU cache."""
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "frontend"))
from cache import LRUCache  # noqa: E402


class Basics(unittest.TestCase):
    def test_miss_then_hit(self):
        c = LRUCache(4)
        self.assertEqual(c.get("a"), (False, None))
        c.put("a", 1)
        self.assertEqual(c.get("a"), (True, 1))
        s = c.stats()
        self.assertEqual((s["hits"], s["misses"], s["hit_rate"]), (1, 1, 0.5))

    def test_invalidate_removes_entry(self):
        c = LRUCache(4)
        c.put("a", 1)
        self.assertTrue(c.invalidate("a"))
        self.assertEqual(c.get("a"), (False, None))
        self.assertFalse(c.invalidate("a"))          # nothing left to remove

    def test_clear(self):
        c = LRUCache(4)
        c.put("a", 1)
        c.put("b", 2)
        c.clear()
        self.assertEqual(c.stats()["size"], 0)


class Eviction(unittest.TestCase):
    def test_least_recently_used_is_evicted(self):
        c = LRUCache(2)
        c.put("a", 1)
        c.put("b", 2)
        c.get("a")                 # a is now more recent than b
        c.put("c", 3)              # evicts b
        self.assertTrue(c.get("a")[0])
        self.assertFalse(c.get("b")[0])
        self.assertTrue(c.get("c")[0])
        self.assertEqual(c.stats()["evictions"], 1)

    def test_size_never_exceeds_limit(self):
        c = LRUCache(3)
        for i in range(20):
            c.put(i, i)
        self.assertEqual(c.stats()["size"], 3)

    def test_limit_must_be_positive(self):
        with self.assertRaises(ValueError):
            LRUCache(0)


class StaleReadProtection(unittest.TestCase):
    def test_value_fetched_before_an_invalidation_is_not_stored(self):
        c = LRUCache(4)
        t = c.ticket("a")          # reader starts fetching
        c.invalidate("a")          # a write happens meanwhile
        self.assertFalse(c.put("a", "old value", t))
        self.assertEqual(c.get("a"), (False, None))
        self.assertEqual(c.stats()["rejected_puts"], 1)

    def test_value_fetched_after_an_invalidation_is_stored(self):
        c = LRUCache(4)
        c.invalidate("a")
        self.assertTrue(c.put("a", "fresh", c.ticket("a")))
        self.assertEqual(c.get("a"), (True, "fresh"))

    def test_clear_also_rejects_pending_fetches(self):
        c = LRUCache(4)
        t = c.ticket("a")
        c.clear()
        self.assertFalse(c.put("a", "x", t))


class Threads(unittest.TestCase):
    def test_parallel_use_keeps_the_limit(self):
        c = LRUCache(10)
        def work(n):
            for i in range(500):
                c.put((n, i % 30), i)
                c.get((n, i % 30))
                if i % 7 == 0:
                    c.invalidate((n, i % 30))
        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertLessEqual(c.stats()["size"], 10)


if __name__ == "__main__":
    unittest.main()
